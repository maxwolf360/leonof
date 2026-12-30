import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

from leonof.cogs.reputation import ReputationUser
from leonof.milestones import MilestoneButton


class ActivityLevelTest(unittest.IsolatedAsyncioTestCase):
    async def test_manual_points_adjustment_can_skip_the_reputation_notice(self):
        channel = SimpleNamespace(send=AsyncMock())
        guild = SimpleNamespace(id=1, get_channel={20: channel}.get)
        member = SimpleNamespace(id=11, guild=guild, mention="<@11>", avatar=None)
        actor = SimpleNamespace(mention="<@12>")
        bot = SimpleNamespace(db=object())
        settings = {"verbose_messages": True, "verbose_messages_channel_id": 20}
        user = ReputationUser(bot, settings, member, asyncio.Lock())
        user.points_received = 2
        user.async_init = AsyncMock()
        user.db_points.set = AsyncMock()
        user.refresh_progress = AsyncMock()

        with patch("leonof.cogs.reputation.log_activity", new_callable=AsyncMock) as log:
            await user.set_points(5, actor=actor, announce_reputation=False)
            user.db_points.set.assert_awaited_once_with(member.id, "points_received", 5)
            user.refresh_progress.assert_awaited_once_with(announce_level=True, announce_roles=True)
            log.assert_awaited_once()
            channel.send.assert_not_awaited()

            await user.set_points(6, actor=actor)
            channel.send.assert_awaited_once()

    async def test_activity_awards_announce_level_ups_with_the_milestone_button(self):
        cases = (("message", "both", True), ("media", "activity", True), ("reaction", "activity", True),
                 ("message", "reputation", True), ("message", "activity", False))
        for source, point_type, announcements in cases:
            with self.subTest(source=source, point_type=point_type, announcements=announcements):
                level_role = SimpleNamespace(id=30, mention="<@&30>")
                channel = SimpleNamespace(send=AsyncMock())
                guild = SimpleNamespace(id=1, get_channel={20: channel}.get, get_role={30: level_role}.get)
                member = SimpleNamespace(id=11, guild=guild, mention="<@11>", avatar=None, roles=[],
                                         display_avatar=SimpleNamespace(url="https://example.com/member.png"),
                                         add_roles=AsyncMock())
                settings = {
                    "levels": [10, 20], "level_points": point_type, "roles": {"30": 1}, "stack": False,
                    "announcements": announcements, "announcements_channel_id": 20,
                    "activity_message_cooldown_seconds": 10, "activity_reaction_points": 1,
                    "activity_reaction_cap": 10,
                }
                bot = SimpleNamespace(db=object(), guild_settings={})
                user = ReputationUser(bot, settings, member, asyncio.Lock())
                user.db_points.read = AsyncMock(side_effect=[
                    {"points_received": 0, "activity_points": 9}, {"points_received": 0, "activity_points": 10},
                ])
                user.async_init = user.read_points
                user.db_activity_history = SimpleNamespace(award=AsyncMock(return_value=True),
                                                           award_late_media=AsyncMock(return_value=True),
                                                           last_message_award=AsyncMock(return_value=None),
                                                           reaction_points=AsyncMock(return_value=0))
                message = SimpleNamespace(id=21, created_at=discord.utils.utcnow(), jump_url="https://example.com/message")
                if source == "reaction":
                    await user.award_reaction_activity(message, "⭐")
                else:
                    delayed = source == "media"
                    await user.award_message_activity(message, 1, media_points=int(delayed), delayed=delayed)

                if point_type != "reputation":
                    member.add_roles.assert_awaited_once_with(level_role)
                if announcements and point_type != "reputation":
                    role_notice, level_notice = [call.kwargs["view"] for call in channel.send.await_args_list]
                    role_text = role_notice.children[0].children[0].content
                    self.assertEqual(role_text, "## 🏅 Role Earned\n<@11> earned <@&30> at level 1.")
                    view = level_notice
                    button, = [item for item in view.walk_children() if isinstance(item, MilestoneButton)]
                    self.assertEqual((button.owner_id, button.level), (member.id, 1))
                    panel = SimpleNamespace(open_panel=AsyncMock())
                    event = SimpleNamespace(guild_id=guild.id, user=member,
                                            client=SimpleNamespace(get_cog={"Panel": panel}.get))
                    await button.callback(event)
                    original = next(item.content for item in view.walk_children()
                                    if isinstance(item, discord.ui.TextDisplay))
                    self.assertEqual(panel.open_panel.await_args.kwargs["milestone"], ("level_notice", original))
                else:
                    channel.send.assert_not_awaited()
