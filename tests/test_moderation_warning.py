import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.moderation import Moderation


class ModerationWarningTest(unittest.IsolatedAsyncioTestCase):
    async def test_warning_routes_to_the_post_and_only_pings_its_author(self):
        current = Mock(spec=discord.TextChannel, id=21)
        target = Mock(spec=discord.TextChannel, id=22)
        guild = SimpleNamespace(id=1, owner_id=100, me=object(), get_channel_or_thread={21: current, 22: target}.get)
        moderator = Mock(spec=discord.Member, id=100, guild=guild)
        member = Mock(spec=discord.Member, id=200, guild=guild, bot=False, system=False, mention="<@200>")
        for channel in (current, target):
            channel.permissions_for.return_value = discord.Permissions(
                view_channel=True, send_messages=True, manage_messages=True,
            )
            channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/22/34"))
        message = SimpleNamespace(author=moderator, delete=AsyncMock())
        target.fetch_message = AsyncMock(return_value=message)
        reputation = SimpleNamespace(revoke_warned_post=AsyncMock(return_value=(7, 2)))
        db = SimpleNamespace(execute=AsyncMock())
        bot = SimpleNamespace(db=db, get_cog={"Reputation": reputation}.get, guild_settings={})
        moderation = Moderation(bot)
        link = "https://discord.com/channels/1/22/33"

        with self.assertRaises(ValueError):
            await moderation.warn_member(moderator, member, current.id, link)
        message.delete.assert_not_awaited()
        reputation.revoke_warned_post.assert_not_awaited()
        target.send.assert_not_awaited()

        message.author = member
        await moderation.warn_member(moderator, member, current.id, link, "Please use <#24>, <@300>.")
        message.delete.assert_awaited_once()
        reputation.revoke_warned_post.assert_awaited_once_with(member, 33)
        current.send.assert_not_awaited()
        target.send.assert_awaited_once()
        payload = target.send.await_args.kwargs
        self.assertEqual(payload["allowed_mentions"].to_dict(), {"users": [member.id], "parse": []})
        self.assertIsInstance(payload["view"], discord.ui.LayoutView)

        await moderation.warn_member(moderator, member, current.id)
        current.send.assert_awaited_once()
        reputation.revoke_warned_post.assert_awaited_once()
