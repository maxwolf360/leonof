import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.panel import Panel
from leonof.milestones import MilestoneButton


class MilestoneTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_showcase_winner_can_open_and_share_the_milestone(self):
        member = SimpleNamespace(id=11, mention="<@11>", display_name="Winner",
                                 display_avatar=SimpleNamespace(url="https://example.com/avatar.png"))
        guild = SimpleNamespace(id=20, me=object())
        origin = Mock(spec=discord.TextChannel, id=31, type=discord.ChannelType.text)
        origin.permissions_for.return_value = discord.Permissions(view_channel=True)
        destination = Mock(spec=discord.TextChannel, id=32, type=discord.ChannelType.text)
        destination.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True)
        destination.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/20/32/44"))
        guild.get_channel_or_thread = {origin.id: origin, destination.id: destination}.get
        bot = SimpleNamespace(db=object(), guild_settings={guild.id: {}})
        panel = Panel(bot)
        panel.showcase.settings = AsyncMock(return_value={"enabled": True})
        panel.showcase.winning_post = AsyncMock(return_value=(30, 8))
        bot.get_cog = {"Panel": panel}.get
        event = SimpleNamespace(
            id=44, client=bot, guild=guild, guild_id=guild.id, user=SimpleNamespace(id=12),
            channel_id=origin.id, created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock()),
        )
        button = MilestoneButton(guild.id, member.id, "showcase", 43)
        match = button.template.fullmatch(button.custom_id)
        button = await MilestoneButton.from_custom_id(event, button.item, match)

        await button.callback(event)
        event.response.send_message.assert_awaited_once()
        panel.showcase.winning_post.assert_not_awaited()

        event.user = member
        await button.callback(event)
        self.assertTrue(event.response.defer.await_args.kwargs["ephemeral"])
        preview = event.edit_original_response.await_args.kwargs["view"]
        share, = [item for item in preview.walk_children() if isinstance(item, discord.ui.Button)]
        destination.send.assert_not_awaited()

        await share.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        await modal.submit(event, [destination], "Thanks for voting!")
        panel.showcase.winning_post.assert_awaited_with(guild.id, member.id, 43)
        destination.send.assert_awaited_once()
        sent = destination.send.await_args.kwargs
        self.assertIsInstance(sent["view"], discord.ui.LayoutView)
        self.assertTrue(sent["view"].has_components_v2())
        self.assertEqual(sent["allowed_mentions"].to_dict(), {"parse": []})
