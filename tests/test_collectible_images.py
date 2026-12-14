import io
import json
import unittest

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters
from PIL import Image, features

from leonof.cogs.panel import PanelView, ShopBrowseButton
from leonof.collectible_media import collectible_owner
from leonof.collectibles import collectible_id, render_collectible_artwork, tilt_artwork


class CollectibleImageTest(unittest.IsolatedAsyncioTestCase):
    def test_gloss_intensity_and_drop_shadow_are_independent(self):
        source = io.BytesIO()
        size = (96, 128)
        Image.new("RGB", size, "#222222").save(source, "PNG")
        brightness = []
        for intensity in (0, 40, 100):
            artwork = render_collectible_artwork(source.getvalue(), gloss=intensity, drop_shadow=False)
            with Image.open(io.BytesIO(artwork)) as rendered:
                self.assertEqual(rendered.size, size)
                brightness.append(rendered.getchannel("R").getextrema()[1])
        self.assertLess(brightness[0], brightness[1])
        self.assertLess(brightness[1], brightness[2])
        with Image.open(io.BytesIO(render_collectible_artwork(source.getvalue()))) as shadowed:
            self.assertGreater(shadowed.width, size[0])
            self.assertGreater(shadowed.height, size[1])

    def test_perspective_tilt_keeps_antialiased_edges(self):
        source = Image.new("RGBA", (96, 128), "white")
        for rotation in (0, 12):
            with self.subTest(rotation=rotation):
                alpha = tilt_artwork(source, 14, -17, rotation=rotation).getchannel("A")
                left, top, right, bottom = alpha.getbbox()
                self.assertGreater(min(left, top, alpha.width - right, alpha.height - bottom), 0)
                middle = alpha.crop((0, alpha.height // 3, alpha.width, 2 * alpha.height // 3))
                histogram = middle.histogram()
                self.assertGreater(sum(histogram[32:224]), middle.height // 2)

    def test_owner_badge_renders_display_name_emoji_in_color(self):
        source = io.BytesIO()
        Image.new("RGB", (850, 1024), "#555555").save(source, "PNG")
        member = SimpleNamespace(id=11, display_name="Luna 🌙", name="luna")

        artwork = render_collectible_artwork(source.getvalue(), owner=collectible_owner(member))

        with Image.open(io.BytesIO(artwork)) as rendered:
            badge = rendered.crop((rendered.width // 2, 0, rendered.width, rendered.height // 4)).convert("RGB")
            colors = badge.getcolors(badge.width * badge.height)
            self.assertTrue(any(red > 180 and green > 100 and blue < 90 for _, (red, green, blue) in colors))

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
        interaction = SimpleNamespace(guild=guild, user=viewer, channel_id=None)
        view = PanelView(SimpleNamespace(bot=bot), interaction, "collection")
        upload = SimpleNamespace(
            filename="Original artwork.jpg", content_type="image/jpeg",
            to_file=AsyncMock(return_value=discord.File(io.BytesIO(image_bytes), filename="collectible-image.jpg")),
        )

        link = await view.upload_collectible_image(upload, "Test collectible")

        self.assertEqual(link, stored.jump_url)
        with handle_message_parameters(**channel.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            self.assertTrue(payload["flags"] & discord.MessageFlags(components_v2=True).value)
            gallery = next(component for component in payload["components"][0]["components"]
                           if component["type"] == discord.ComponentType.media_gallery.value)
            self.assertEqual(gallery["items"][0]["media"]["url"], f"attachment://{request.files[0].filename}")
            self.assertEqual(request.files[0].fp.read(), image_bytes)

        item = {
            "item_id": 1, "title": "Test collectible", "description": "Description", "image": link,
            "collection_name": "Best Players", "series_number": 1, "collectible_number": 2,
            "owned": True, "purchased_role_id": None, "role_pending": False,
            "gloss": 70, "tilt_x": -8, "tilt_y": 14, "drop_shadow": False, "rotation": -12,
        }
        await view.show_item(item, view.collectible_details(item, {}), None, None, 0)
        expected_format = "WEBP" if features.check("webp") else "PNG"
        with handle_message_parameters(view=view, attachments=view.image_files) as request:
            payload = json.loads(request.multipart[0]["value"])
            section = next(component for component in payload["components"][0]["components"]
                           if component["type"] == discord.ComponentType.section.value)
            self.assertEqual(section["accessory"]["media"]["url"], f"attachment://{request.files[0].filename}")
            expected = render_collectible_artwork(image_bytes, collectible_id(item), collectible_owner(viewer),
                                                  gloss=70, tilt_x=-8, tilt_y=14, drop_shadow=False, rotation=-12)
            self.assertEqual(request.files[0].fp.getvalue(), expected)
            with Image.open(request.files[0].fp) as rendered:
                self.assertEqual((rendered.format, rendered.mode), (expected_format, "RGBA"))
        channel.fetch_message.assert_awaited_once_with(stored.id)
        download.assert_awaited_once_with(url)

    async def test_only_the_owner_can_share_a_personalized_collectible_from_the_collection(self):
        owner = SimpleNamespace(id=123456789012345678, display_name="Collector", name="collector.11")
        owner.mention = f"<@{owner.id}>"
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
            created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
            response=SimpleNamespace(defer=AsyncMock()),
        )
        settings = {"enabled": True, "symbol": "$$", "media_channel_id": None, "unique_badge_emoji": "💎"}
        bot = SimpleNamespace(guild_settings={guild.id: {"currency": SimpleNamespace(settings=settings)}})
        cog = SimpleNamespace(bot=bot)
        item = {
            "item_id": 1, "title": "Test collectible", "description": "Description", "price": 10, "listed": True,
            "draft": False,
            "collection_name": "Best Players", "collection_key": "bestplayers",
            "series_number": 1, "collectible_number": 2,
            "owned": True, "purchased_role_id": 42, "role_pending": False, "unique_series": True,
        }
        db = SimpleNamespace(items=AsyncMock(return_value=[item]))

        async def artwork(item, owner, *, budget):
            return discord.File(io.BytesIO(b"artwork"), filename="collectible.webp")

        for page in ("shop", "manage_shop"):
            view = PanelView(cog, event, page)
            view.load_collectible_image = AsyncMock(side_effect=artwork)
            await view.show_item(item, view.collectible_details(item, settings), None, db, 10)
            self.assertIsNone(view.load_collectible_image.await_args.args[1])
            self.assertFalse(any(isinstance(child, discord.ui.Button)
                                 and child.label in ("Share to this channel", "Choose channel and message")
                                 for child in view.walk_children()))
            for image in view.image_files:
                image.close()
            if page == "manage_shop":
                await view.share_collectible(event, db, item["item_id"], destination.id, "")

        destination.send.assert_not_awaited()
        view = PanelView(cog, event, "collection")
        view.load_collectible_image = AsyncMock(side_effect=artwork)
        caption = "My favorite collectible! @everyone"
        await view.share_collectible(event, db, item["item_id"], destination.id, caption)
        event.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        db.items.assert_awaited_once_with(owner.id, owned_only=True, item_id=item["item_id"])
        self.assertEqual(view.load_collectible_image.await_args.args[1], collectible_owner(owner))
        channel.send.assert_not_awaited()
        shared = destination.send.await_args.kwargs["view"]
        content = "\n".join(item.content for item in shared.walk_children() if isinstance(item, discord.ui.TextDisplay))
        self.assertIn(owner.mention, content)
        self.assertIn(caption, content)
        self.assertEqual(
            {item.scope: item.key for item in shared.walk_children() if isinstance(item, ShopBrowseButton)},
            {
                "collection": ShopBrowseButton.link_key(guild.id, item["collection_key"]),
                "series": ShopBrowseButton.link_key(guild.id, item["collection_key"], item["series_number"]),
            },
        )
        with handle_message_parameters(**destination.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            gallery = next(component for component in payload["components"][0]["components"]
                           if component["type"] == discord.ComponentType.media_gallery.value)
            self.assertEqual(gallery["items"][0]["media"]["url"], f"attachment://{request.files[0].filename}")
            self.assertEqual(payload["allowed_mentions"], {"parse": []})

        db.items.return_value = []
        await view.share_collectible(event, db, item["item_id"], destination.id, "")
        destination.send.assert_awaited_once()
        db.items.return_value = [item]
        destination.permissions_for.side_effect = lambda member: (
            writable if member is guild.me else discord.Permissions(view_channel=True)
        )
        await view.share_collectible(event, db, item["item_id"], destination.id, "")
        destination.send.assert_awaited_once()

    async def test_shop_share_checks_the_current_listing_and_links_to_the_shop(self):
        member = SimpleNamespace(id=11, mention="<@11>")
        channel = Mock(spec=discord.TextChannel, id=20, type=discord.ChannelType.text)
        channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, send_messages=True, attach_files=True,
        )
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/30/20/50"))
        guild = SimpleNamespace(
            id=30, filesize_limit=10 * 1024 * 1024, me=object(), get_channel_or_thread=Mock(return_value=channel),
        )
        event = SimpleNamespace(
            id=50, guild=guild, guild_id=guild.id, user=member, channel=channel, channel_id=channel.id,
            created_at=discord.utils.utcnow(),
            response=SimpleNamespace(
                defer=AsyncMock(), send_modal=AsyncMock(), send_message=AsyncMock(), is_done=Mock(return_value=False),
            ), edit_original_response=AsyncMock(),
        )
        settings = {"enabled": True, "symbol": "$$"}
        bot = SimpleNamespace(guild_settings={guild.id: {"currency": SimpleNamespace(settings=settings)}})
        item = {
            "item_id": 1, "title": "Test collectible", "description": "", "price": 10,
            "collection_name": "Best Players", "collection_key": "bestplayers", "series_number": 1,
            "collectible_number": 2, "listed": True, "owned": False, "role_id": None,
        }
        db = SimpleNamespace(items=AsyncMock(return_value=[item]))
        view = PanelView(SimpleNamespace(bot=bot), event, "shop")
        view.load_collectible_image = AsyncMock(return_value=None)
        await view.show_item(item, view.collectible_details(item, settings), None, db, 0)
        share, share_here = [child for child in view.walk_children()
                            if isinstance(child, discord.ui.Button) and child.label.startswith("Share")]
        self.assertEqual((share.label, share_here.label), ("Share", "Share to this channel"))
        await share.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        self.assertEqual(modal.fields[0][1].default_values[0].id, channel.id)

        view.load_collectible_image.reset_mock()
        for stale_item in (dict(item, listed=False), dict(item, owned=True)):
            db.items.return_value = [stale_item]
            await modal.submit(event, [channel], "")
        channel.send.assert_not_awaited()
        view.load_collectible_image.assert_not_awaited()

        db.items.return_value = [item]
        artwork = discord.File(io.BytesIO(b"artwork"), filename="collectible.webp")
        view.load_collectible_image.return_value = artwork
        await modal.submit(event, [channel], "Take a look!")
        db.items.assert_awaited_with(member.id, owned_only=False, item_id=item["item_id"])
        view.load_collectible_image.assert_awaited_once_with(item, None, budget=guild.filesize_limit)
        channel.send.assert_awaited_once()
        shared = channel.send.await_args.kwargs
        self.assertIs(shared["file"], artwork)
        self.assertEqual(shared["allowed_mentions"].to_dict(), {"parse": []})
        self.assertEqual(
            {child.scope: child.key for child in shared["view"].walk_children() if isinstance(child, ShopBrowseButton)},
            {
                "collection": ShopBrowseButton.link_key(guild.id, item["collection_key"]),
                "series": ShopBrowseButton.link_key(guild.id, item["collection_key"], item["series_number"]),
            },
        )
        artwork.close()

        channel.send.reset_mock()
        event.response.send_modal.reset_mock()
        artwork = discord.File(io.BytesIO(b"artwork"), filename="collectible.webp")
        self.addCleanup(artwork.close)
        view.load_collectible_image.return_value = artwork
        await share_here.callback(event)
        channel.send.assert_awaited_once()
        self.assertIs(channel.send.await_args.kwargs["file"], artwork)
        event.response.send_modal.assert_not_called()

        writable = channel.permissions_for.return_value
        channel.permissions_for.side_effect = lambda member: (
            writable if member is guild.me else discord.Permissions(view_channel=True)
        )
        channel.send.reset_mock()
        await share_here.callback(event)
        channel.send.assert_not_awaited()
        readonly_view = PanelView(SimpleNamespace(bot=bot), event, "shop")
        buttons = await readonly_view.collectible_share_buttons(db, item["item_id"])
        self.assertEqual([button.label for button in buttons], ["Share"])
        await buttons[0].callback(event)
        modal = event.response.send_modal.await_args.args[0]
        self.assertFalse(modal.fields[0][1].default_values)
        channel.permissions_for.side_effect = None

        settings["enabled"] = False
        channel.send.reset_mock()
        await share_here.callback(event)
        await modal.submit(event, [channel], "")
        channel.send.assert_not_awaited()
