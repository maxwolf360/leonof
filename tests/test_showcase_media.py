import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.panel import PanelView
from leonof.showcase import DEFAULT_SETTINGS, Showcase, is_entry


class ShowcaseMediaTest(unittest.IsolatedAsyncioTestCase):
    async def test_preview_and_showcase_accept_a_resigned_discord_media_link(self):
        path = "/attachments/100/200/card.png"
        original = f"https://cdn.discordapp.com{path}?ex=old&is=old&hm=old&"
        refreshed = f"https://cdn.discordapp.com{path}?ex=new&is=new&hm=new&"
        proxy = f"https://media.discordapp.net{path}?ex=new&is=new&hm=new&"
        guild = SimpleNamespace(id=30)
        member = SimpleNamespace(id=11, bot=False, system=False, mention="<@11>")
        channel = Mock(spec=discord.TextChannel, id=20, guild=guild)
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
        state = SimpleNamespace(store_user=Mock(return_value=member))
        message = discord.Message(state=state, channel=channel, data={
            "id": "50", "type": 0, "content": original, "author": {"id": "11"},
            "attachments": [],
            "embeds": [{
                "type": "image", "url": original,
                "thumbnail": {"url": refreshed, "proxy_url": proxy, "content_type": "image/png"},
            }],
        })
        channel.fetch_message = AsyncMock(return_value=message)
        guild.get_channel_or_thread = Mock(return_value=channel)
        interaction = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=member, permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock(),
        )
        currency = SimpleNamespace(settings={"enabled": True, "symbol": "credits"})
        bot = SimpleNamespace(db=None, guild_settings={guild.id: {"currency": currency}})
        showcase = Showcase(bot, {})
        showcase.settings = AsyncMock(return_value=DEFAULT_SETTINGS | {"award": 25, "currency_award": 10})
        cog = SimpleNamespace(bot=bot, showcase=showcase)
        panel = PanelView(cog, interaction, "showcase")

        self.assertTrue(is_entry(message))
        await panel.preview_showcase_winner(interaction, message.jump_url, "8")

        view = interaction.edit_original_response.await_args.kwargs["view"]
        text, gallery = view.to_components()[0]["components"]
        self.assertEqual(
            text["content"],
            "## Showcase winner!\n"
            "Congratulations, <@11>! Your message in <#20> won the showcase.\n\n"
            "**Votes:** 8\n"
            "**Bonus reputation points:** 25\n"
            f"**Bonus currency:** 10 credits\n\n{message.jump_url}",
        )
        self.assertEqual(gallery["items"][0]["media"]["url"], proxy)
