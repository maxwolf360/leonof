import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.currency import Currency, TimedBonusButton, timed_bonus_time
from leonof.cogs.panel import PanelView


class TimedBonusesTest(unittest.IsolatedAsyncioTestCase):
    def test_claim_window_input_uses_utc_or_the_specified_zone(self):
        self.assertEqual(timed_bonus_time("2026-12-25 00:00"), datetime(2026, 12, 25, tzinfo=UTC))
        self.assertEqual(
            timed_bonus_time("2026-12-25 00:00 America/New_York"), datetime(2026, 12, 25, 5, tzinfo=UTC),
        )
        for local_time in ("2027-03-14 02:30", "2027-11-07 01:30"):
            with self.subTest(local_time=local_time), self.assertRaisesRegex(ValueError, "Enter the time in UTC"):
                timed_bonus_time(f"{local_time} America/New_York")

    async def test_successful_claim_posts_once_to_the_payday_announcements_channel(self):
        channel = Mock(spec=discord.TextChannel, send=AsyncMock())
        guild = SimpleNamespace(id=1, get_channel=Mock(return_value=channel))
        member = Mock(spec=discord.Member, guild=guild, id=2, bot=False, mention="<@2>")
        settings = {"enabled": True, "symbol": "coins", "payday_announcements_channel_id": 3}
        currency = Currency(SimpleNamespace(guild_settings={1: {"currency": SimpleNamespace(settings=settings)}}))
        currency.db = Mock(return_value=SimpleNamespace(
            claim_timed_bonus=AsyncMock(side_effect=[(10, 25, "Holiday bonus"), None]),
            timed_bonus=AsyncMock(return_value={"claimed": True}),
        ))
        currency.ensure_wallet = AsyncMock()
        currency.require_participation = AsyncMock()

        self.assertIn("25 coins", await currency.claim_timed_bonus(member, 4))
        self.assertIn("already claimed", await currency.claim_timed_bonus(member, 4))

        guild.get_channel.assert_called_once_with(3)
        channel.send.assert_awaited_once()
        post = channel.send.await_args.kwargs
        self.assertEqual(post["allowed_mentions"].to_dict(), {"parse": []})
        announcement = post["view"].children[0].children[0].content
        self.assertEqual(announcement, "💰 <@2> claimed **Holiday bonus** for **10 coins**!")

    async def test_payday_reports_timed_bonus_payouts_in_the_confirmation_and_announcement(self):
        channel = Mock(spec=discord.TextChannel, send=AsyncMock())
        guild = SimpleNamespace(id=1, get_channel=Mock(return_value=channel))
        member = Mock(spec=discord.Member, guild=guild, id=2, bot=False, mention="<@2>")
        settings = {
            "enabled": True, "symbol": "coins", "payday_amount": 5, "payday_reset_hour": 0,
            "payday_time_zone": "UTC", "payday_announcements_channel_id": 3,
        }
        currency = Currency(SimpleNamespace(guild_settings={1: {"currency": SimpleNamespace(settings=settings)}}))
        bonuses = [{"title": "Holiday bonus", "amount": 10}, {"title": "New year bonus", "amount": 8}]
        currency.db = Mock(return_value=SimpleNamespace(payday=AsyncMock(return_value=(7, 2, 30, bonuses))))
        currency.ensure_wallet = AsyncMock()

        confirmation = await currency.claim_payday(member)

        self.assertIn("Your wallet received **25 coins**", confirmation)
        self.assertIn("**Wallet balance:** 30 coins", confirmation)
        channel.send.assert_awaited_once()
        announcement = channel.send.await_args.kwargs["view"].children[0].children[0].content
        for message in (confirmation, announcement):
            self.assertIn("**Activity bonus:** 2 coins", message)
            self.assertIn("**Timed bonuses:** 18 coins", message)
            self.assertIn("Holiday bonus: 10 coins", message)
            self.assertIn("New year bonus: 8 coins", message)

    async def test_admin_grant_confirms_the_selected_member_and_pays_the_reviewed_amount(self):
        channel = Mock(spec=discord.TextChannel, send=AsyncMock())
        guild = SimpleNamespace(id=1, fetch_member=AsyncMock(), get_channel=Mock(return_value=channel))
        member = Mock(spec=discord.Member, guild=guild, id=2, bot=False, mention="<@2>")
        guild.fetch_member.return_value = member
        admin = SimpleNamespace(id=3, mention="<@3>")
        interaction = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=admin, created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        settings = {"enabled": True, "symbol": "coins", "payday_announcements_channel_id": 4}
        bot = SimpleNamespace(guild_settings={1: {"currency": SimpleNamespace(settings=settings)}})
        currency = Currency(bot)
        db = SimpleNamespace(
            timed_bonus=AsyncMock(return_value={
                "claimed": False, "cancelled": False, "title": "Holiday bonus", "amount": 10,
            }),
            claim_timed_bonus=AsyncMock(return_value=(10, 25, "Holiday bonus")),
        )
        currency.db = Mock(return_value=db)
        currency.ensure_wallet = AsyncMock()
        view = PanelView(SimpleNamespace(bot=bot), interaction, "manage_bonuses", bonus_id=5)
        await view.timed_bonus_grant_form(currency, db)(interaction, [member])
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIn("10 coins", modal.children[0].content)
        db.claim_timed_bonus.assert_not_awaited()

        async def apply_change(event, action, *, private_response):
            self.assertTrue(private_response)
            return await action()

        view.change = apply_change
        interaction.permissions.administrator = False
        interaction.response.is_done = lambda: False
        interaction.response.send_message = AsyncMock()
        self.assertFalse(await modal.interaction_check(interaction))
        db.claim_timed_bonus.assert_not_awaited()

        interaction.permissions.administrator = True
        self.assertTrue(await modal.interaction_check(interaction))
        await modal.submit(interaction, "GRANT")
        guild.fetch_member.assert_awaited_once_with(2)
        db.claim_timed_bonus.assert_awaited_once_with(5, 2, grant_amount=10)
        post = channel.send.await_args.kwargs
        self.assertEqual(post["allowed_mentions"].to_dict(), {"parse": []})
        self.assertIn("<@2> received **10 coins** from **Holiday bonus**", post["view"].children[0].children[0].content)

    async def test_revert_confirmation_targets_the_reviewed_claim_and_rechecks_admin_permission(self):
        guild = SimpleNamespace(id=1)
        member = Mock(spec=discord.Member, guild=guild, id=2, mention="<@2>")
        admin = SimpleNamespace(id=3, mention="<@3>")
        interaction = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=admin, created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        view = PanelView(SimpleNamespace(bot=SimpleNamespace()), interaction, "manage_bonuses", bonus_id=4)
        db = SimpleNamespace(timed_bonus=AsyncMock(return_value={
            "claimed": True, "claim_id": 5, "claimed_amount": 10, "amount": 20, "title": "Holiday bonus",
        }))
        currency = SimpleNamespace(settings=lambda guild_id: {"symbol": "coins"}, revert_claim=AsyncMock())
        await view.claim_revert_form(currency, db, bonus_id=4)(interaction, [member])
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIn("10 coins", modal.children[0].content)
        currency.revert_claim.assert_not_awaited()

        submission = SimpleNamespace(
            guild_id=guild.id, user=admin, permissions=discord.Permissions.none(),
            response=SimpleNamespace(is_done=lambda: False, send_message=AsyncMock()),
        )
        self.assertFalse(await modal.interaction_check(submission))
        currency.revert_claim.assert_not_awaited()

        async def apply_change(event, action, *, private_response):
            self.assertTrue(private_response)
            await action()

        view.change = apply_change
        submission.permissions.administrator = True
        self.assertTrue(await modal.interaction_check(submission))
        await modal.submit(submission, "REVERT")
        currency.revert_claim.assert_awaited_once_with(guild, 2, 5, actor=admin, bonus_id=4)

    async def test_payday_revert_targets_the_members_latest_payday(self):
        guild = SimpleNamespace(id=1)
        member = Mock(spec=discord.Member, guild=guild, id=2, mention="<@2>")
        admin = SimpleNamespace(id=3)
        interaction = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=admin, created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        view = PanelView(SimpleNamespace(bot=SimpleNamespace()), interaction, "payday_revert")
        db = SimpleNamespace(payday_claim=AsyncMock(return_value={
            "claim_id": 5, "claimed_amount": 7, "title": "Payday", "date": interaction.created_at,
        }))
        currency = SimpleNamespace(settings=lambda guild_id: {"symbol": "coins"}, revert_claim=AsyncMock())

        async def apply_change(event, action, *, private_response):
            await action()

        view.change = apply_change
        await view.claim_revert_form(currency, db)(interaction, [member])
        db.payday_claim.assert_awaited_once_with(2)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual(modal.title, "Revert payday claim")
        self.assertIn("7 coins", modal.children[0].content)
        await modal.submit(interaction, "REVERT")
        currency.revert_claim.assert_awaited_once_with(guild, 2, 5, actor=admin, bonus_id=None)

    async def test_share_form_pings_only_the_selected_role_and_routes_to_current_bonus(self):
        role = SimpleNamespace(id=123456789012345678, is_default=lambda: False, mentionable=True)
        role.mention = f"<@&{role.id}>"
        guild = SimpleNamespace(id=1, get_role={role.id: role}.get)
        member = Mock(spec=discord.Member, id=2, guild=guild)
        panel = SimpleNamespace(bot=SimpleNamespace(guild_settings={}), open_panel=AsyncMock())
        interaction = SimpleNamespace(user=member, guild=guild)
        view = PanelView(panel, interaction, "manage_bonuses", bonus_id=3)
        channel = SimpleNamespace(id=4, send=AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com")))
        view.share_channel = AsyncMock(return_value=channel)
        view.form = Mock()
        currency = SimpleNamespace(settings=lambda guild_id: {"enabled": True, "symbol": "coins"})
        now = discord.utils.utcnow()
        bonus = {
            "title": "Holiday bonus", "description": "@everyone <@&234567890123456789> <@345678901234567890>",
            "amount": 10, "starts_at": now, "ends_at": now + timedelta(days=1), "cancelled": False,
        }
        db = SimpleNamespace(timed_bonus=AsyncMock(return_value=bonus))
        view.timed_bonus_share_form(currency, db)
        submit = view.form.call_args.args[2]
        await submit(SimpleNamespace(user=member, id=5), [channel], [role])

        post = channel.send.await_args.kwargs
        self.assertEqual(post["allowed_mentions"].to_dict(), {"roles": [role.id], "parse": []})
        text = post["view"].children[0].children[0].content
        self.assertIn(f"\n{bonus['description']} {role.mention}\n\n**Payout:**", text)
        button = next(item for item in post["view"].walk_children() if isinstance(item, TimedBonusButton))
        click = SimpleNamespace(user=member, guild_id=guild.id, client=SimpleNamespace(get_cog=lambda name: panel))
        match = TimedBonusButton.__discord_ui_compiled_template__.fullmatch(button.custom_id)
        restored = await TimedBonusButton.from_custom_id(click, button.item, match)
        await restored.callback(click)
        panel.open_panel.assert_awaited_once_with(click, "timed_bonuses", bonus_id=3)
