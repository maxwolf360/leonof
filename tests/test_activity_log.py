import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.activity_log import log_activity


class ActivityLogTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_configured_logged_features_notify_the_role(self):
        channel = Mock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        default_role = object()
        permissions = discord.Permissions(view_channel=True, send_messages=True)
        channel.permissions_for.side_effect = lambda target: (
            discord.Permissions.none() if target is default_role else permissions
        )
        role = SimpleNamespace(id=10, mention="<@&10>", mentionable=True, is_default=lambda: False)
        guild = SimpleNamespace(id=1, me=object(), default_role=default_role,
                                get_channel={2: channel}.get, get_role={role.id: role}.get)
        settings = {"enabled": True, "channel_id": 2, "features": ["moderation", "activity"],
                    "ping_role_id": role.id, "ping_features": ["moderation", "currency"]}
        bot = SimpleNamespace(guild_settings={guild.id: {"panel": SimpleNamespace(settings=settings)}})
        entry = "Example entry mentioning <@22>, <@&33>, and @everyone"

        await log_activity(bot, guild, "moderation", entry)
        payload = channel.send.await_args.kwargs
        self.assertEqual(payload["allowed_mentions"].to_dict(), {"roles": [role.id], "parse": []})
        self.assertFalse(payload.get("silent", False))
        self.assertIsInstance(payload["view"], discord.ui.LayoutView)
        display = next(item for item in payload["view"].walk_children() if isinstance(item, discord.ui.TextDisplay))
        self.assertEqual(display.content, f"**Moderation:** {entry} {role.mention}")

        await log_activity(bot, guild, "activity", entry)
        self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        role.mentionable = False
        await log_activity(bot, guild, "moderation", entry)
        self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].to_dict(), {"parse": []})
        await log_activity(bot, guild, "currency", entry)
        self.assertEqual(channel.send.await_count, 3)
