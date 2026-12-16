import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from leonof.bot import LeonofBot
from leonof.cogs.moderation import Moderation
from leonof.cogs.reputation import Reputation


class ModerationOrderingTest(unittest.IsolatedAsyncioTestCase):
    async def test_reaction_awards_wait_for_the_post_decision(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                settings = {
                    "enabled": True, "reaction_channels": [2], "activity_channels": [2],
                    "reactions": {"⭐": 3}, "activity_reaction_points": 1, "activity_reaction_cap": 3,
                    "max_message_age_minutes": 5,
                }
                guild = SimpleNamespace(id=1)
                channel = SimpleNamespace(id=2, type=discord.ChannelType.text)
                author = SimpleNamespace(id=3, bot=False, system=False)
                member = SimpleNamespace(id=4, bot=False, system=False)
                message = SimpleNamespace(
                    id=5, guild=guild, channel=channel, author=author, content="",
                    created_at=discord.utils.utcnow(), attachments=[object()], delete=AsyncMock(),
                )
                payload = SimpleNamespace(
                    guild_id=guild.id, channel_id=channel.id, message_id=message.id, user_id=member.id,
                    member=member, emoji=discord.PartialEmoji(name="⭐"),
                )
                bot = SimpleNamespace(user=None, guild_settings={1: {"reputation": SimpleNamespace(settings=settings)}})
                moderation = Moderation(bot)
                bot.get_cog = {"Moderation": moderation}.get
                moderation.message_settings = Mock(return_value={"enabled": True})
                moderation.spam_rules = Mock(return_value=[])
                checking = asyncio.Event()
                decide = asyncio.Event()
                finish_enforcement = asyncio.Event()

                async def check_rules(*args):
                    checking.set()
                    await decide.wait()
                    return [("link", "Blocked link")] if rejected else []

                async def enforce(*args, **kwargs):
                    await finish_enforcement.wait()
                    return True

                moderation.enforce = enforce
                reputation = Reputation(bot)
                reputation.fetch_reacted_message = AsyncMock(return_value=message)
                reputation.fetch_member = AsyncMock(return_value=author)
                points = SimpleNamespace(receive_reaction=AsyncMock(), award_reaction_activity=AsyncMock())
                reputation.points_user = Mock(return_value=points)

                with patch("leonof.cogs.moderation.content_rules", side_effect=check_rules):
                    decision = asyncio.create_task(moderation.moderate(message))
                    try:
                        await asyncio.wait_for(checking.wait(), 1)
                        reaction = asyncio.create_task(reputation.on_allowed_reaction_add(payload))
                        await asyncio.sleep(0)
                        self.assertFalse(reaction.done())
                        decide.set()
                        await asyncio.wait_for(reaction, 1)
                        self.assertEqual(points.receive_reaction.await_count, int(not rejected))
                        self.assertEqual(points.award_reaction_activity.await_count, int(not rejected))
                    finally:
                        decide.set()
                        finish_enforcement.set()
                        self.assertEqual(await decision, rejected)

                self.assertEqual(await moderation.message_rejected(guild.id, message.id), rejected)

    async def test_embed_updates_wait_for_an_overlapping_edit_check(self):
        channel = SimpleNamespace(fetch_message=AsyncMock())
        bot = SimpleNamespace(get_channel=lambda _: channel, dispatch=Mock())
        moderation = Moderation(bot)
        bot.get_cog = {"Moderation": moderation}.get
        moderation.settings = Mock(return_value={"enabled": True})
        moderation.message_settings = moderation.settings
        moderation.enforce = AsyncMock(return_value=True)
        message = SimpleNamespace(
            id=5, guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=2),
            author=object(), content="edited", delete=AsyncMock(),
        )
        edit = SimpleNamespace(guild_id=1, channel_id=2, message_id=5, data={"content": "edited"})
        embed = SimpleNamespace(guild_id=1, channel_id=2, message_id=5, data={"embeds": [object()]}, message=message)
        started = asyncio.Event()
        finish = asyncio.Event()

        async def fetch_message(message_id):
            started.set()
            await finish.wait()
            return message

        channel.fetch_message.side_effect = fetch_message
        with patch("leonof.cogs.moderation.content_rules", return_value=[("link", "Blocked link")]):
            edit_task = asyncio.create_task(LeonofBot.on_raw_message_edit(bot, edit))
            embed_task = None
            try:
                await asyncio.wait_for(started.wait(), 1)
                embed_task = asyncio.create_task(LeonofBot.on_raw_message_edit(bot, embed))
                await asyncio.sleep(0)
                self.assertFalse(embed_task.done())
            finally:
                finish.set()
                await asyncio.wait_for(edit_task, 1)
                if embed_task is not None:
                    await asyncio.wait_for(embed_task, 1)
        bot.dispatch.assert_not_called()
        moderation.enforce.assert_awaited_once()
