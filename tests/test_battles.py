import unittest
from asyncio import Lock
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import discord
from discord.http import handle_message_parameters

from leonof.battles import (
    DEFAULT_SETTINGS, BattleVoteButton, Battles, battle_schedule_changes, battle_view, member_matchups,
    next_battle_start,
)
from leonof.cogs.panel import PanelView
from leonof.collectible_views import ShopBrowseButton


class BattleTest(unittest.IsolatedAsyncioTestCase):
    async def test_bulk_picker_saves_only_changed_cards_on_its_page(self):
        guild = SimpleNamespace(id=1)
        member = SimpleNamespace(id=11)
        currency = SimpleNamespace(settings={"enabled": True})
        bot = SimpleNamespace(db=object(), guild_settings={1: {"currency": currency}})
        event = SimpleNamespace(guild=guild, guild_id=1, user=member, created_at=discord.utils.utcnow(),
                                response=SimpleNamespace(defer=AsyncMock()))
        cog = SimpleNamespace(bot=bot, guild_locks={1: Lock()})
        view = PanelView(cog, event, "battle_cards", index=1)
        cards = [{"item_id": i, "title": f"Card {i}", "battle_eligible": i == 26} for i in range(26, 52)]
        with (patch("leonof.cogs.panel.DbCurrency.battle_items", return_value=cards) as load,
              patch("leonof.cogs.panel.DbCurrency.set_battle_eligibility", side_effect=lambda _, changes: len(changes))
              as save, patch.object(PanelView, "render", autospec=True) as render):
            await view.show_battle_cards(event)
            load.assert_awaited_once_with(11, limit=26, offset=25)
            picker, = [item for item in view.walk_children() if isinstance(item, discord.ui.Select)]
            self.assertEqual((picker.min_values, picker.max_values), (0, 25))
            self.assertEqual([option.value for option in picker.options if option.default], ["26"])
            self.assertEqual(picker.options[-1].value, "50")

            picker._values = ["26", "28"]
            await picker.callback(event)
            save.assert_awaited_once_with(11, {28: True})
            self.assertEqual(render.await_args.args[0].index, 1)

            picker._values = ["51"]
            await picker.callback(event)
            self.assertEqual(save.await_count, 1)

            picker._values = []
            await picker.callback(event)
            save.assert_awaited_with(11, {26: False})

    async def test_collection_card_toggle_saves_the_opposite_eligibility(self):
        guild = SimpleNamespace(id=1)
        member = SimpleNamespace(id=11, name="Member", display_name="Member")
        currency = SimpleNamespace(settings={"enabled": True})
        bot = SimpleNamespace(guild_settings={1: {"currency": currency}})
        event = SimpleNamespace(guild=guild, guild_id=1, user=member, created_at=discord.utils.utcnow(),
                                response=SimpleNamespace(defer=AsyncMock()))
        cog = SimpleNamespace(bot=bot, guild_locks={1: Lock()})
        db = SimpleNamespace(set_battle_eligibility=AsyncMock(return_value=1))
        item = {"item_id": 4, "owned": True, "draft": False, "role_pending": False}

        for eligible, label in ((True, "Exclude from battles"), (False, "Allow in battles")):
            with self.subTest(eligible=eligible), patch.object(PanelView, "render", autospec=True):
                view = PanelView(cog, event, "collection")
                view.load_collectible_image = AsyncMock(return_value=None)
                await view.show_item(item | {"battle_eligible": eligible}, "Card", None, db, 0, battle_controls=True)
                toggle = next(child for child in view.walk_children() if getattr(child, "label", None) == label)
                await toggle.callback(event)
                db.set_battle_eligibility.assert_awaited_with(11, {4: not eligible})

    async def test_admin_can_open_battle_forms(self):
        channel = Mock(spec=discord.TextChannel, id=20, type=discord.ChannelType.text)
        settings = DEFAULT_SETTINGS | {"enabled": True, "channel_id": 20, "winner_prize": 15}
        battles = SimpleNamespace(settings=AsyncMock(return_value=settings), open_round=AsyncMock(return_value=None))
        guild = SimpleNamespace(id=1, get_channel={20: channel}.get)
        event = SimpleNamespace(
            guild=guild, guild_id=1, user=SimpleNamespace(id=11), created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        currency = SimpleNamespace(settings={"enabled": True, "symbol": "$$"})
        bot = SimpleNamespace(guild_settings={1: {"currency": currency}})
        panel = PanelView(SimpleNamespace(bot=bot, battles=battles), event, "battles")
        await panel.show_battles(event)
        for label, field_count in (("Start a test battle", 5), ("Start a paid battle", 5),
                                   ("Opt in member", 1), ("Edit battle schedule", 5)):
            button = next(item for item in panel.walk_children()
                          if isinstance(item, discord.ui.Button) and item.label == label)
            self.assertFalse(button.disabled)
            await button.callback(event)
            modal = event.response.send_modal.await_args.args[0]
            self.assertEqual(len(modal.to_dict()["components"]), field_count)
            if label == "Edit battle schedule":
                select = modal.fields[-1][1]
                self.assertEqual((select.min_values, select.max_values), (1, 7))
                self.assertTrue(all(option.default for option in select.options))
        battles.settings.return_value = settings | {"enabled": False}
        panel = PanelView(SimpleNamespace(bot=bot, battles=battles), event, "battles")
        await panel.show_battles(event)
        opt_in = next(item for item in panel.walk_children()
                      if isinstance(item, discord.ui.Button) and item.label == "Opt in member")
        self.assertFalse(opt_in.disabled)

    def test_draw_considers_other_members_when_the_first_two_own_the_same_item(self):
        eligible = {11: {1}, 12: {1}, 13: {2, 3}}
        self.assertEqual(member_matchups(eligible, [(12, 13)], {12: 1, 13: 1}), [(11, 13)])
        self.assertEqual(member_matchups({11: {1}, 12: {1}}, [], {}), [])

    async def test_draw_prefers_distinct_collectibles_making_their_debut(self):
        cur = SimpleNamespace(fetchall=AsyncMock(return_value=[(1,), (2,)]))
        service = Battles(SimpleNamespace(db=SimpleNamespace(execute=AsyncMock(return_value=cur))), {})

        self.assertEqual(await service.draw_collectibles(1, {1, 3}, {2, 4}), (3, 4))
        self.assertIn(await service.draw_collectibles(1, {1, 3}, {2, 3}), {(3, 2), (1, 3)})

    def test_battle_schedule_waits_on_enable_and_keeps_its_cadence_for_early_or_delayed_draws(self):
        now = datetime(2026, 12, 16, 20, tzinfo=UTC)
        start_time = time(18, 30)
        paused = DEFAULT_SETTINGS | {"scheduled": True, "next_battle_at": now - timedelta(days=1)}
        self.assertEqual(battle_schedule_changes(paused, {"enabled": True}, now)["next_battle_at"], now)
        first_scheduled = datetime(2026, 12, 17, 18, 30, tzinfo=UTC)
        self.assertEqual(next_battle_start(now, first_scheduled, 2, start_time), first_scheduled)
        self.assertEqual(
            next_battle_start(first_scheduled, first_scheduled, 2, start_time),
            datetime(2026, 12, 19, 18, 30, tzinfo=UTC),
        )
        delayed = datetime(2026, 12, 21, 9, tzinfo=UTC)
        self.assertEqual(
            next_battle_start(delayed, first_scheduled, 2, start_time),
            datetime(2026, 12, 21, 18, 30, tzinfo=UTC),
        )

    async def test_battle_post_button_routes_a_private_vote_to_its_message(self):
        battle = {
            "battle_id": 43, "first_member_id": 11, "second_member_id": 12,
            "first_item": {"title": "First"}, "second_item": {"title": "Second"},
            "ends_at": discord.utils.utcnow() + timedelta(minutes=5), "closed_at": None, "reveal_voters": True,
            "first_votes": None, "second_votes": None, "minimum_votes": 1,
        }
        confirmation = "🗳️ Vote for **Second** recorded. You may change your vote until voting closes."
        service = SimpleNamespace(vote=AsyncMock(return_value=confirmation))
        user = SimpleNamespace(id=13, bot=False, system=False)
        event = SimpleNamespace(
            client=SimpleNamespace(get_cog={"Panel": SimpleNamespace(battles=service)}.get),
            guild_id=1, user=user, message=SimpleNamespace(id=44), response=SimpleNamespace(send_message=AsyncMock()),
        )
        view = battle_view(battle, "attachment://battle.webp")
        buttons = [item for item in view.walk_children() if isinstance(item, BattleVoteButton)]
        self.assertEqual([item.item.label for item in buttons], ["Vote for First", "Vote for Second", "Remove vote"])
        self.assertTrue(view.has_components_v2())
        for button, choice in zip(buttons, (1, 2, 0)):
            match = button.template.fullmatch(button.custom_id)
            restored = await BattleVoteButton.from_custom_id(event, button.item, match)
            await restored.callback(event)
            service.vote.assert_awaited_with(1, 43, 44, 13, choice)
            self.assertTrue(event.response.send_message.await_args.kwargs["ephemeral"])

        battle.update(closed_at=discord.utils.utcnow(), first_votes=1, second_votes=2)
        buttons = [item for item in battle_view(battle).walk_children() if isinstance(item, BattleVoteButton)]
        self.assertTrue(all(item.item.disabled for item in buttons))

    async def test_thread_collectible_opens_its_series_in_the_shop(self):
        thread = SimpleNamespace(guild=SimpleNamespace(filesize_limit=10_000_000), send=AsyncMock())
        item = {
            "title": "First", "collection_name": "Best Players", "collection_key": "bestplayers",
            "series_number": 2, "collectible_number": 3, "description": "Example", "role_id": 50,
        }
        battle = {
            "guild_id": 1, "battle_id": 43, "is_test": False, "first_member_id": 11, "second_member_id": 12,
            "first_item": item, "second_item": item | {"title": "Second", "collectible_number": 4},
        }
        service = Battles(SimpleNamespace(db=None, media_dir=None), {})
        service.find_post = AsyncMock(return_value=None)
        service.save = AsyncMock()
        with patch("leonof.battles.load_battle_collectible", return_value=None):
            await service.post_entries(thread, battle)

        panel = SimpleNamespace(open_panel=AsyncMock())
        event = SimpleNamespace(client=SimpleNamespace(get_cog={"Panel": panel}.get))
        for post in thread.send.await_args_list:
            view = post.kwargs["view"]
            button = next(child for child in view.walk_children()
                          if isinstance(child, ShopBrowseButton) and child.scope == "series")
            match = button.template.fullmatch(button.custom_id)
            restored = await ShopBrowseButton.from_custom_id(event, button.item, match)
            await restored.callback(event)
        key = ShopBrowseButton.link_key(1, "bestplayers", 2)
        self.assertEqual(panel.open_panel.await_args_list, [call(event, "shop", shop_link=("series", key))] * 2)

    async def test_new_battle_post_pings_only_the_configured_role(self):
        channel = Mock(spec=discord.TextChannel, id=20, type=discord.ChannelType.text)
        channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, send_messages=True, read_message_history=True, create_public_threads=True,
            send_messages_in_threads=True, attach_files=True,
        )
        channel.send = AsyncMock()
        role = SimpleNamespace(mentionable=True, is_default=lambda: False)
        guild = SimpleNamespace(id=1, me=object(), get_channel={20: channel}.get, get_role={50: role}.get)
        battle = {
            "guild_id": 1, "battle_id": 43, "first_member_id": 11, "second_member_id": 12,
            "first_item": {"title": "First"}, "second_item": {"title": "Second"},
            "closed_at": None, "ends_at": discord.utils.utcnow() + timedelta(minutes=5), "reveal_voters": False,
        }
        service = Battles(SimpleNamespace(db=None, media_dir=None), {})
        service.settings = AsyncMock(return_value={"ping_role_id": 50})

        with patch("leonof.battles.load_battle_preview", return_value=None):
            for is_test in (False, True):
                await service.post(guild, battle | {"is_test": is_test}, channel)
                with handle_message_parameters(**channel.send.await_args.kwargs) as request:
                    self.assertEqual(request.payload["flags"], discord.MessageFlags(components_v2=True).value)
                    mentions = {"parse": []} if is_test else {"parse": [], "roles": [50]}
                    self.assertEqual(request.payload["allowed_mentions"], mentions)
                    container, = request.payload["components"]
                    text = container["components"][0]["content"]
                    deadline = discord.utils.format_dt(battle["ends_at"], "R")
                    self.assertTrue(text.endswith(f"Voting closes {deadline}." + ("" if is_test else " <@&50>")))

    async def test_battle_edits_retain_the_matchup_attachment(self):
        url = "https://cdn.discordapp.com/attachments/20/45/battle.webp"
        image = discord.Attachment(state=SimpleNamespace(http=None), data={
            "id": "45", "size": 100, "filename": "battle.webp", "url": url, "proxy_url": url,
        })
        role_mention = discord.TextDisplay({"type": 10, "content": "<@&50>"})
        message = SimpleNamespace(attachments=[image], components=[role_mention], edit=AsyncMock())
        battle = {
            "battle_id": 43, "first_member_id": 11, "second_member_id": 12,
            "first_item": {"title": "First"}, "second_item": {"title": "Second"},
            "closed_at": discord.utils.utcnow(), "first_votes": 1, "second_votes": 2, "minimum_votes": 1,
            "ends_at": discord.utils.utcnow(), "reveal_voters": False, "guild_id": 1,
        }
        cur = SimpleNamespace(fetchone=AsyncMock(return_value=(3,)))
        service = Battles(SimpleNamespace(db=SimpleNamespace(execute=AsyncMock(return_value=cur))), {})

        for state in (battle | {"closed_at": None}, battle | {"closed_at": None}, battle):
            await service.edit_post(None, state, message)

            with handle_message_parameters(**message.edit.await_args.kwargs) as request:
                payload = request.payload
                parts = payload["components"][0]["components"]
                self.assertEqual(len(payload["components"]), 1)
                gallery = next(part for part in parts if part["type"] == discord.ComponentType.media_gallery.value)
                self.assertEqual([attachment["id"] for attachment in payload["attachments"]], [image.id])
                self.assertEqual(gallery["items"][0]["media"]["url"], f"attachment://{image.filename}")
                self.assertEqual(payload["allowed_mentions"], {"parse": []})
                if state["closed_at"] is None:
                    self.assertIn("**Votes submitted:** 3", parts[0]["content"])
                    self.assertNotIn("**Final score:**", parts[0]["content"])
                    self.assertTrue(parts[0]["content"].endswith(". <@&50>"))
                    message.components = [discord.Container(payload["components"][0], state=None)]
                else:
                    self.assertNotIn("<@&50>", parts[0]["content"])

    async def test_result_retry_uses_the_settled_prize(self):
        message = object()
        channel = SimpleNamespace(fetch_message=AsyncMock(side_effect=[OSError("Discord unavailable"), message]))
        guild = SimpleNamespace(id=1, get_channel=lambda _: channel)
        cur = SimpleNamespace(fetchone=AsyncMock(return_value=("paid",)))
        db = SimpleNamespace(execute=AsyncMock(return_value=cur))
        service = Battles(SimpleNamespace(db=db, guild_settings={}), {})
        service.edit_post = AsyncMock()
        service.save = AsyncMock()
        battle = {
            "battle_id": 43, "channel_id": 20, "message_id": 45, "entries_posted": True, "reveal_voters": False,
            "closed_at": discord.utils.utcnow(), "is_test": False, "winner_prize": 15, "prize_status": None,
        }

        with self.assertRaises(OSError):
            await service.sync(guild, battle)
        self.assertEqual(battle["prize_status"], "paid")
        service.edit_post.assert_not_awaited()

        await service.sync(guild, battle)
        db.execute.assert_awaited_once_with("SELECT settle_battle_prize(%s, %s)", (1, 43))
        service.edit_post.assert_awaited_once_with(guild, battle, message)
