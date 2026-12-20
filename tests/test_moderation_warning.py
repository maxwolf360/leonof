import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.moderation import Moderation


class ModerationWarningTest(unittest.IsolatedAsyncioTestCase):
    async def test_post_removal_can_warn_its_author_or_stay_quiet(self):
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
        reputation = SimpleNamespace(revoke_post_awards=AsyncMock(return_value=(7, 2)))
        db = SimpleNamespace(execute=AsyncMock())
        bot = SimpleNamespace(db=db, get_cog={"Reputation": reputation}.get, guild_settings={})
        moderation = Moderation(bot)
        link = "https://discord.com/channels/1/22/33"

        with self.assertRaises(ValueError):
            await moderation.moderate_member(moderator, member, current.id, link, warn=True)
        message.delete.assert_not_awaited()
        reputation.revoke_post_awards.assert_not_awaited()
        target.send.assert_not_awaited()

        message.author = member
        await moderation.moderate_member(moderator, member, current.id, link, "Please use <#24>, <@300>.", warn=True)
        message.delete.assert_awaited_once()
        reputation.revoke_post_awards.assert_awaited_once_with(member, 33)
        current.send.assert_not_awaited()
        target.send.assert_awaited_once()
        payload = target.send.await_args.kwargs
        self.assertEqual(payload["allowed_mentions"].to_dict(), {"users": [member.id], "parse": []})
        self.assertIsInstance(payload["view"], discord.ui.LayoutView)

        await moderation.moderate_member(moderator, member, current.id, warn=True)
        current.send.assert_awaited_once()
        reputation.revoke_post_awards.assert_awaited_once()

        with self.assertRaises(ValueError):
            await moderation.moderate_member(moderator, member, current.id, warn=False)
        message.delete.assert_awaited_once()

        target.permissions_for.return_value = discord.Permissions(view_channel=True, manage_messages=True)
        admin = Mock(spec=discord.Member, id=300, guild=guild, top_role=10, mention="<@300>")
        member.top_role = admin.top_role
        member.guild_permissions = discord.Permissions(administrator=True)
        admin.guild_permissions = discord.Permissions(manage_messages=True)
        admin_post = "https://discord.com/channels/1/22/35"
        with self.assertRaises(ValueError):
            await moderation.moderate_member(admin, member, current.id, admin_post, warn=False)
        admin.guild_permissions.administrator = True
        with self.assertRaises(ValueError):
            await moderation.moderate_member(admin, member, current.id, admin_post, warn=True)
        message.delete.assert_awaited_once()
        reputation.revoke_post_awards.assert_awaited_once()

        await moderation.moderate_member(
            admin, member, current.id, admin_post, warn=False,
        )
        self.assertEqual(message.delete.await_count, 2)
        reputation.revoke_post_awards.assert_awaited_with(member, 35)
        target.send.assert_awaited_once()
        current.send.assert_awaited_once()
