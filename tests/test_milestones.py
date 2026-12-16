import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.panel import Panel, PanelView
from leonof.milestones import level_notice


class MilestoneTest(unittest.IsolatedAsyncioTestCase):
    async def test_admin_can_share_another_members_current_level(self):
        member = SimpleNamespace(id=11, mention="<@11>", display_name="Member",
                                 display_avatar=SimpleNamespace(url="https://example.com/member.png"))
        channel = Mock(spec=discord.TextChannel, id=31, type=discord.ChannelType.text)
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True)
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/20/31/44"))
        guild = SimpleNamespace(id=20, me=object(), get_channel_or_thread={channel.id: channel}.get)
        level = SimpleNamespace(level=2, points_received=0, activity_points=100,
                                async_init=AsyncMock(), next_level_text=lambda: "15 activity points until next level.")
        reputation = SimpleNamespace(fetch_member=AsyncMock(return_value=member), points_user=Mock(return_value=level))
        extension = SimpleNamespace(settings={"enabled": True})
        bot = SimpleNamespace(db=object(), guild_settings={guild.id: {"reputation": extension}},
                              get_cog={"Reputation": reputation}.get)
        panel = Panel(bot)
        event = SimpleNamespace(
            id=44, guild=guild, guild_id=guild.id, user=SimpleNamespace(id=12, mention="<@12>"),
            channel_id=channel.id, created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
            permissions=discord.Permissions.none(),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), send_modal=AsyncMock(),
                                     is_done=Mock(return_value=False)),
        )
        view = PanelView(panel, event, "points", member_id=member.id)
        await view.show_points(event)
        self.assertNotIn("Share level milestone", [item.label for item in view.walk_children()
                                                   if isinstance(item, discord.ui.Button)])

        event.permissions.administrator = True
        view = PanelView(panel, event, "points", member_id=member.id)
        await view.show_points(event)
        button = next(item for item in view.walk_children()
                      if isinstance(item, discord.ui.Button) and item.label == "Share level milestone")
        await button.callback(event)
        preview = event.edit_original_response.await_args.kwargs["view"]
        share = next(item for item in preview.walk_children()
                     if isinstance(item, discord.ui.Button) and item.label == "Share")
        await share.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        event.permissions.administrator = False
        await modal.submit(event, [channel], "Congratulations!")
        channel.send.assert_not_awaited()

        event.permissions.administrator = True
        level.level = 3
        await modal.submit(event, [channel], "Congratulations!")
        channel.send.assert_awaited_once()
        sent = channel.send.await_args.kwargs
        section = sent["view"].to_components()[0]["components"][0]
        self.assertEqual(section["accessory"]["media"]["url"], member.display_avatar.url)
        heading, text = level_notice(member.mention, 3, progress=level.next_level_text())
        self.assertEqual(section["components"][0]["content"], f"## {heading}\n{text}\n\nCongratulations!")
        self.assertEqual(sent["allowed_mentions"].to_dict(), {"parse": []})
