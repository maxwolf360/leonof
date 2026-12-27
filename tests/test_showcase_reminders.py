import asyncio
import unittest
from collections import defaultdict
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters

from leonof.scheduled_messages import ScheduledMessages
from leonof.showcase import Showcase


class ShowcaseReminderTest(unittest.IsolatedAsyncioTestCase):
    async def test_scheduler_sends_claimed_overall_reminder_to_each_eligible_channel(self):
        channels = {channel_id: Mock(spec=discord.TextChannel, id=channel_id) for channel_id in (21, 22, 24)}
        for channel in channels.values():
            channel.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True)
            post = SimpleNamespace(jump_url=f"https://discord.com/channels/1/{channel.id}/25")
            channel.send = AsyncMock(return_value=post)
        role = SimpleNamespace(mentionable=True, is_default=lambda: False)
        guild = SimpleNamespace(id=1, unavailable=False, me=object(), get_channel=channels.get,
                                get_role={33: role}.get)
        bot = SimpleNamespace(get_guild={1: guild}.get, guild_settings={}, db=object())
        locks = defaultdict(asyncio.Lock)
        showcase = Showcase(bot, locks)
        end = discord.utils.utcnow() + timedelta(hours=2)
        showcase.due_reminders = AsyncMock(return_value=[(1, "22"), (1, "overall")])
        reminder = {"channel_id": 24, "role_id": 33, "ends_at": end, "emoji_id": None, "emoji_text": "⭐",
                    "source_channels": [21, 23, 22, 21], "all_eligible": True, "award": 50, "currency_award": 5}
        showcase.claim_reminder = AsyncMock(side_effect=[None, reminder])

        await ScheduledMessages(bot, locks, showcase).send_showcase_reminders()

        channels[24].send.assert_not_awaited()
        nonces = set()
        for channel_id in (21, 22):
            channel = channels[channel_id]
            channel.send.assert_awaited_once()
            with handle_message_parameters(**channel.send.await_args.kwargs) as request:
                payload = request.payload
                self.assertTrue(payload["flags"] & discord.MessageFlags(components_v2=True).value)
                self.assertEqual(payload["allowed_mentions"], {"roles": [33], "parse": []})
                text = payload["components"][0]["components"][0]["content"]
                self.assertTrue(text.endswith("Vote for your favorites by reacting with ⭐. <@&33>"))
                nonces.add(payload["nonce"])
        self.assertEqual(len(nonces), 2)
