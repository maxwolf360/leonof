import io
import json
import unittest

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters

from leonof.cogs.panel import PanelView


class CollectibleImageTest(unittest.IsolatedAsyncioTestCase):
    async def test_storage_gallery_works_with_an_empty_attachments_list(self):
        image_bytes = b"collectible image"
        url = "https://cdn.discordapp.com/attachments/20/40/collectible-image.png?ex=fresh"
        author = SimpleNamespace(id=10)
        guild = SimpleNamespace(id=30, me=author)
        channel = Mock(spec=discord.TextChannel, id=20, guild=guild)
        guild.get_channel = guild.get_channel_or_thread = Mock(return_value=channel)
        channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, send_messages=True, attach_files=True, read_message_history=True,
        )
        download = AsyncMock(return_value=image_bytes)
        state = SimpleNamespace(http=SimpleNamespace(get_from_cdn=download), store_user=Mock(return_value=author))
        stored = discord.Message(state=state, channel=channel, data={
            "id": "50", "type": 0, "content": "", "flags": 1 << 15,
            "author": {"id": "10"}, "attachments": [],
            "components": [{
                "type": 17,
                "components": [{
                    "type": 12,
                    "items": [{"media": {"url": url, "attachment_id": "40"}}],
                }],
            }],
        })
        channel.send = AsyncMock(return_value=stored)
        channel.fetch_message = AsyncMock(return_value=stored)
        settings = SimpleNamespace(settings={"media_channel_id": channel.id})
        bot = SimpleNamespace(user=author, http=state.http, guild_settings={guild.id: {"currency": settings}})
        view = PanelView(SimpleNamespace(bot=bot), SimpleNamespace(guild=guild, user=author), "manage_shop")
        upload = SimpleNamespace(
            filename="Original artwork.png", content_type="image/png",
            to_file=AsyncMock(return_value=discord.File(io.BytesIO(image_bytes), filename="collectible-image.png")),
        )

        link = await view.upload_collectible_image(upload, "Trading card")

        self.assertEqual(link, stored.jump_url)
        self.assertEqual(stored.attachments, [])
        channel.fetch_message.assert_not_awaited()
        with handle_message_parameters(**channel.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            self.assertTrue(payload["flags"] & (1 << 15))
            gallery = payload["components"][0]["components"][1]
            self.assertEqual(gallery["items"][0]["media"]["url"], "attachment://collectible-image.png")

        image = await view.load_collectible_image(link)

        self.assertIsNotNone(image)
        self.assertEqual(image.filename, "collectible-image.png")
        self.assertEqual(image.fp.read(), image_bytes)
        image.close()
        channel.fetch_message.assert_awaited_once_with(stored.id)
        download.assert_awaited_once_with(url)
