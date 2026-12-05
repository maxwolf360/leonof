import io
import json
import unittest

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters
from PIL import Image, features

from leonof.cogs.panel import PanelView, ShopBrowseButton


class CollectibleImageTest(unittest.IsolatedAsyncioTestCase):
    async def test_storage_gallery_works_with_an_empty_attachments_list(self):
        artwork = io.BytesIO()
        Image.new("RGB", (120, 180), "gold").save(artwork, format="JPEG")
        image_bytes = artwork.getvalue()
        url = "https://cdn.discordapp.com/attachments/20/40/collectible-image.jpg?ex=fresh"
        author = SimpleNamespace(id=10)
        viewer = SimpleNamespace(id=11, display_name="Collector", name="collector.11")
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
        view = PanelView(SimpleNamespace(bot=bot), SimpleNamespace(guild=guild, user=viewer), "collection")
        upload = SimpleNamespace(
            filename="Original artwork.jpg", content_type="image/jpeg",
            to_file=AsyncMock(return_value=discord.File(io.BytesIO(image_bytes), filename="collectible-image.jpg")),
        )

        link = await view.upload_collectible_image(upload, "Trading card")

        self.assertEqual(link, stored.jump_url)
        self.assertEqual(stored.attachments, [])
        channel.fetch_message.assert_not_awaited()
        with handle_message_parameters(**channel.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            self.assertTrue(payload["flags"] & (1 << 15))
            gallery = payload["components"][0]["components"][1]
            self.assertEqual(gallery["items"][0]["media"]["url"], "attachment://collectible-image.jpg")
            self.assertEqual(request.files[0].fp.read(), image_bytes)

        item = {
            "item_id": 1, "title": "Trading card", "description": "Description", "image": link,
            "collection_name": "Best Players", "series_number": 1, "collectible_number": 2,
            "owned": True, "purchased_role_id": None, "role_pending": False,
        }
        await view.show_item(item, view.collectible_details(item, {}), None, None, 0)
        expected_format = "WEBP" if features.check("webp") else "PNG"
        with handle_message_parameters(view=view, attachments=view.image_files) as request:
            payload = json.loads(request.multipart[0]["value"])
            section = payload["components"][0]["components"][0]
            self.assertIn("BestPlayers-01-02", section["components"][0]["content"])
            self.assertEqual(section["accessory"]["media"]["url"], f"attachment://collectible-1.{expected_format.lower()}")
            with Image.open(request.files[0].fp) as card:
                self.assertEqual((card.format, card.mode), (expected_format, "RGBA"))
                self.assertGreater(card.width, 120)
                self.assertEqual(card.getpixel((0, 0))[3], 0)
        channel.fetch_message.assert_awaited_once_with(stored.id)
        download.assert_awaited_once_with(url)

    async def test_only_the_owner_can_share_a_personalized_card_from_the_collection(self):
        owner = SimpleNamespace(id=123456789012345678, display_name="Card Collector", name="collector.11")
        owner.mention = f"<@{owner.id}>"
        owner.display_avatar = SimpleNamespace(url=f"https://cdn.discordapp.com/avatars/{owner.id}/avatar.png")
        guild = SimpleNamespace(id=30, filesize_limit=10 * 1024 * 1024, me=object())
        channel = Mock(spec=discord.TextChannel, id=20, type=discord.ChannelType.text)
        channel.send = AsyncMock()
        destination = Mock(spec=discord.TextChannel, id=21, type=discord.ChannelType.text)
        destination.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/30/21/50"))
        writable = discord.Permissions(view_channel=True, send_messages=True, attach_files=True)
        destination.permissions_for.return_value = writable
        guild.get_channel_or_thread = {channel.id: channel, destination.id: destination}.get
        event = SimpleNamespace(
            id=50, guild=guild, guild_id=guild.id, user=owner, channel=channel,
            permissions=discord.Permissions(send_messages=True),
            app_permissions=discord.Permissions(send_messages=True, attach_files=True),
            created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
            response=SimpleNamespace(defer=AsyncMock(), send_modal=AsyncMock()),
        )
        settings = {"symbol": "$$", "media_channel_id": None, "unique_badge_emoji": "💎"}
        bot = SimpleNamespace(guild_settings={guild.id: {"currency": SimpleNamespace(settings=settings)}})
        cog = SimpleNamespace(bot=bot)
        item = {
            "item_id": 1, "title": "Trading card", "description": "Description", "price": 10, "listed": True,
            "draft": False,
            "collection_name": "Best Players", "collection_key": "bestplayers",
            "series_number": 1, "collectible_number": 2,
            "owned": True, "purchased_role_id": 42, "role_pending": False, "unique_series": True,
        }
        db = SimpleNamespace(items=AsyncMock(return_value=[item]))
        badge = ("@Card Collector", "collector.11", "ID 123456789012345678")
        extension = "webp" if features.check("webp") else "png"
        card_details = "### Trading card\n-# BestPlayers-01-02\n**💎 Unique**\nDescription\n**Included role:** <@&42>"

        async def artwork(item, owner, *, budget):
            return discord.File(io.BytesIO(b"artwork"), filename=f"collectible-1.{extension}")

        for page in ("shop", "manage_shop", "collection"):
            view = PanelView(cog, event, page)
            view.load_collectible_image = AsyncMock(side_effect=artwork)
            await view.show_item(item, view.collectible_details(item, settings), None, db, 10)
            share_buttons = [child for child in view.walk_children()
                             if isinstance(child, discord.ui.Button) and child.label == "Share to channel"]
            self.assertEqual(len(share_buttons), int(page == "collection"))
            self.assertEqual(view.load_collectible_image.await_args.args[1], badge if page == "collection" else None)
            section = view.to_components()[0]["components"][0]
            details = section["components"][0]["content"]
            if page == "collection":
                self.assertEqual(details, card_details)
            elif page == "shop":
                self.assertTrue(details.startswith(f"{card_details}\n"))
            for image in view.image_files:
                image.close()

        await share_buttons[0].callback(event)
        event.response.defer.assert_not_awaited()
        modal = event.response.send_modal.await_args.args[0]
        picker, message = [label["component"] for label in modal.to_dict()["components"]]
        self.assertEqual(picker["type"], discord.ComponentType.channel_select.value)
        self.assertEqual(str(picker["default_values"][0]["id"]), str(channel.id))
        self.assertEqual(message["type"], discord.ComponentType.text_input.value)
        self.assertFalse(message["required"])
        await modal.submit(event, [destination], "  My favorite card! @everyone  ")
        event.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        db.items.assert_awaited_once_with(owner.id, owned_only=True, item_id=item["item_id"])
        self.assertEqual(view.load_collectible_image.await_args.args[1], badge)
        channel.send.assert_not_awaited()
        with handle_message_parameters(**destination.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            section, gallery, footer = payload["components"][0]["components"]
            self.assertEqual(section["accessory"]["type"], discord.ComponentType.thumbnail.value)
            self.assertEqual(section["accessory"]["media"]["url"], owner.display_avatar.url)
            self.assertEqual(
                section["components"][0]["content"],
                f"{owner.mention} shared an item from their collection.\n\n"
                f"My favorite card! @everyone\n{card_details}",
            )
            self.assertEqual(gallery["items"][0]["media"]["url"], f"attachment://collectible-1.{extension}")
            self.assertEqual(payload["allowed_mentions"], {"parse": []})
            button, series_button = footer["components"]
            self.assertEqual(button["label"], "View collection in shop")
            self.assertTrue(button["custom_id"].startswith("leonof:shop-collection:"))
            self.assertEqual(series_button["label"], "View series in shop")
            key = ShopBrowseButton.link_key(guild.id, item["collection_key"], item["series_number"])
            self.assertEqual(series_button["custom_id"], f"leonof:shop-series:{key}")

        db.items.return_value = []
        await modal.submit(event, [destination], "")
        destination.send.assert_awaited_once()
        db.items.return_value = [item]
        destination.permissions_for.side_effect = lambda member: (
            writable if member is guild.me else discord.Permissions(view_channel=True)
        )
        await modal.submit(event, [destination], "")
        destination.send.assert_awaited_once()
