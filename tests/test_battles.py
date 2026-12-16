import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters

from leonof.battles import BattleVoteButton, Battles, battle_view
from leonof.cogs.panel import PanelView


class BattleTest(unittest.IsolatedAsyncioTestCase):
    async def test_admin_can_open_the_test_form(self):
        channel = Mock(spec=discord.TextChannel, id=20, type=discord.ChannelType.text)
        settings = {"enabled": True, "channel_id": 20, "minimum_votes": 1, "reveal_voters": False}
        battles = SimpleNamespace(settings=AsyncMock(return_value=settings))
        guild = SimpleNamespace(id=1, get_channel={20: channel}.get)
        event = SimpleNamespace(
            guild=guild, guild_id=1, user=SimpleNamespace(id=11), created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        panel = PanelView(SimpleNamespace(bot=SimpleNamespace(), battles=battles), event, "battles")
        await panel.show_battles(event)
        button = next(item for item in panel.walk_children()
                      if isinstance(item, discord.ui.Button) and item.label == "Start a test battle")
        await button.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        self.assertEqual(len(modal.to_dict()["components"]), 5)

    async def test_battle_post_button_routes_a_private_vote_to_its_message(self):
        battle = {
            "battle_id": 43, "first_member_id": 11, "second_member_id": 12,
            "first_item": {"title": "First"}, "second_item": {"title": "Second"},
            "ends_at": discord.utils.utcnow() + timedelta(minutes=5), "closed_at": None, "reveal_voters": True,
            "first_votes": None, "second_votes": None, "minimum_votes": 1,
        }
        service = SimpleNamespace(vote=AsyncMock(return_value="Vote recorded."))
        user = SimpleNamespace(id=13, bot=False, system=False)
        event = SimpleNamespace(
            client=SimpleNamespace(get_cog={"Panel": SimpleNamespace(battles=service)}.get),
            guild_id=1, user=user, message=SimpleNamespace(id=44), response=SimpleNamespace(send_message=AsyncMock()),
        )
        view = battle_view(battle, "attachment://battle.webp")
        buttons = [item for item in view.walk_children() if isinstance(item, BattleVoteButton)]
        self.assertEqual([item.item.label for item in buttons], ["Vote for First", "Vote for Second"])
        self.assertTrue(view.has_components_v2())
        button = buttons[1]
        match = button.template.fullmatch(button.custom_id)
        restored = await BattleVoteButton.from_custom_id(event, button.item, match)
        await restored.callback(event)
        service.vote.assert_awaited_once_with(1, 43, 44, 13, 2)
        self.assertTrue(event.response.send_message.await_args.kwargs["ephemeral"])

        battle.update(closed_at=discord.utils.utcnow(), first_votes=1, second_votes=2)
        buttons = [item for item in battle_view(battle).walk_children() if isinstance(item, BattleVoteButton)]
        self.assertTrue(all(item.item.disabled for item in buttons))

    async def test_result_edit_retains_the_matchup_attachment(self):
        url = "https://cdn.discordapp.com/attachments/20/45/battle.webp"
        image = discord.Attachment(state=SimpleNamespace(http=None), data={
            "id": "45", "size": 100, "filename": "battle.webp", "url": url, "proxy_url": url,
        })
        message = SimpleNamespace(attachments=[image], edit=AsyncMock())
        battle = {
            "battle_id": 43, "first_member_id": 11, "second_member_id": 12,
            "first_item": {"title": "First"}, "second_item": {"title": "Second"},
            "closed_at": discord.utils.utcnow(), "first_votes": 1, "second_votes": 2, "minimum_votes": 1,
        }
        service = Battles(SimpleNamespace(db=None), {})

        await service.publish_result(None, battle, message)

        with handle_message_parameters(**message.edit.await_args.kwargs) as request:
            payload = request.payload
            gallery = next(
                part for part in payload["components"][0]["components"]
                if part["type"] == discord.ComponentType.media_gallery.value
            )
            self.assertEqual([attachment["id"] for attachment in payload["attachments"]], [image.id])
            self.assertEqual(gallery["items"][0]["media"]["url"], f"attachment://{image.filename}")
