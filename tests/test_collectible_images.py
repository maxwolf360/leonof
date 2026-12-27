import asyncio
import io
import json
import unittest

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.http import handle_message_parameters
from PIL import Image, features

from leonof.cogs.currency import Currency, Purchase
from leonof.cogs.panel import Panel, PanelView
from leonof.collectible_media import collectible_owner, load_collectible_image, load_series_preview
from leonof.collectible_views import ShopBrowseButton
from leonof.collectibles import (
    collectible_id, render_collectible_artwork, render_series_preview, series_fan, tilt_artwork,
)
from leonof.media import read_media, save_media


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

    def test_tilt_and_rotation_keep_antialiased_edges(self):
        source = Image.new("RGBA", (96, 128), "white")
        for tilt_x, tilt_y, rotation in ((14, -17, 0), (14, -17, 12), (0, 0, 28)):
            with self.subTest(tilt_x=tilt_x, tilt_y=tilt_y, rotation=rotation):
                alpha = tilt_artwork(source, tilt_x, tilt_y, rotation=rotation).getchannel("A")
                left, top, right, bottom = alpha.getbbox()
                self.assertGreater(min(left, top, alpha.width - right, alpha.height - bottom), 0)
                middle = alpha.crop((0, alpha.height // 3, alpha.width, 2 * alpha.height // 3))
                histogram = middle.histogram()
                self.assertGreater(sum(histogram[32:224]), middle.height // 2)

    async def test_fanned_series_preview_keeps_rotated_cards_at_the_same_scale(self):
        source = io.BytesIO()
        Image.new("RGB", (400, 560), "gold").save(source, "PNG")
        media_dir = Path(self.enterContext(TemporaryDirectory()))
        key = save_media(media_dir, 1, source.getvalue(), ".png")
        items = [{"image": key, "title": "Card", "drop_shadow": False}] * 5

        with patch("leonof.collectible_media.render_series_preview", wraps=render_series_preview) as compose:
            artwork = await load_series_preview(media_dir, 1, items, unique_emoji="✨", budget=1_000_000, layout="fan")
        artwork.close()

        cards = compose.call_args.args[0]
        # Rotation changes each bounding box. The area of the card face should stay the same.
        areas = [sum(card.getchannel("A").histogram()[128:]) for card in cards]
        self.assertGreater(min(areas), max(areas) * .98)

    def test_ten_card_fan_lowers_both_outer_card_faces(self):
        cards = [Image.new("RGBA", (100, 140), "red") for _ in range(10)]
        cards[4] = Image.new("RGBA", (100, 140), "lime")
        outer = Image.new("RGBA", (100, 180))
        outer.paste("blue", (0, 20, 100, 160))
        cards[0] = cards[-1] = outer

        preview = series_fan(cards)
        center_top = preview.getchannel("G").getbbox()[1]
        outer_faces = preview.getchannel("B")
        for left, right in ((0, preview.width // 2), (preview.width // 2, preview.width)):
            outer_top = outer_faces.crop((left, 0, right, preview.height)).getbbox()[1]
            self.assertEqual(outer_top - center_top, 73)

    def test_zoomed_portrait_uses_the_larger_bound_without_upscaling(self):
        for size, expected in (((1800, 2400), (1500, 2100)), ((600, 840), (600, 840))):
            with self.subTest(size=size):
                source = io.BytesIO()
                Image.new("RGB", size, "gold").save(source, "JPEG")
                data = render_collectible_artwork(source.getvalue(), detail=True, crop=True, drop_shadow=False)
                with Image.open(io.BytesIO(data)) as rendered:
                    self.assertEqual(rendered.size, expected)

    def test_owner_badge_renders_display_name_emoji_in_color(self):
        source = io.BytesIO()
        Image.new("RGB", (850, 1024), "#555555").save(source, "PNG")
        member = SimpleNamespace(id=11, display_name="Luna 🌙", name="luna")

        artwork = render_collectible_artwork(source.getvalue(), owner=collectible_owner(member))

        with Image.open(io.BytesIO(artwork)) as rendered:
            badge = rendered.crop((rendered.width // 2, 0, rendered.width, rendered.height // 4)).convert("RGB")
            colors = badge.getcolors(badge.width * badge.height)
            self.assertTrue(any(red > 180 and green > 100 and blue < 90 for _, (red, green, blue) in colors))

    def test_card_vignette_and_frame_keep_transparent_artwork_transparent(self):
        source = io.BytesIO()
        image = Image.new("RGBA", (300, 400), "blue")
        image.paste((0, 0, 0, 0), (90, 5, 210, 390))
        image.save(source, "PNG")
        artwork = render_collectible_artwork(source.getvalue(), drop_shadow=False, gloss=30)
        with Image.open(io.BytesIO(artwork)) as rendered:
            alpha = rendered.getchannel("A")
            self.assertEqual(alpha.getpixel((150, 36)), 0)
            self.assertEqual(alpha.getpixel((150, 370)), 0)
            self.assertEqual(alpha.getpixel((250, 200)), 255)

    async def test_uploaded_media_renders_at_the_size_for_each_view(self):
        artwork = io.BytesIO()
        Image.new("RGB", (960, 1440), "gold").save(artwork, format="JPEG")
        image_bytes = artwork.getvalue()
        viewer = SimpleNamespace(id=11, display_name="Collector", name="collector.11")
        guild = SimpleNamespace(id=30)
        bot = SimpleNamespace(media_dir=Path(self.enterContext(TemporaryDirectory())))
        interaction = SimpleNamespace(guild=guild, user=viewer)
        view = PanelView(SimpleNamespace(bot=bot), interaction, "collection")
        upload = SimpleNamespace(read=AsyncMock(return_value=image_bytes))
        key = await view.upload_collectible_image(upload)
        self.assertEqual(read_media(bot.media_dir, guild.id, key), image_bytes)
        with self.assertRaises(ValueError):
            read_media(bot.media_dir, guild.id + 1, key)

        item = {
            "item_id": 1, "title": "Test collectible", "description": "Description", "image": key,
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
            expected = await asyncio.to_thread(
                render_collectible_artwork, image_bytes, collectible_id(item), collectible_owner(viewer),
                name=item["title"], gloss=70, tilt_x=-8, tilt_y=14, drop_shadow=False, rotation=-12,
                collection_preview=True,
            )
            self.assertEqual(request.files[0].fp.getvalue(), expected)
            with Image.open(request.files[0].fp) as rendered:
                self.assertEqual((rendered.format, rendered.mode), (expected_format, "RGBA"))

        for page, crop, size in (
            ("shop", False, (512, 768)), ("shop", True, (550, 770)),
            ("collection", False, (853, 1280)), ("collection", True, (850, 1190)),
        ):
            with self.subTest(page=page, crop=crop):
                panel = PanelView(view.cog, interaction, page)
                preview_item = dict(item, crop_artwork=crop, gloss=0, tilt_x=0, tilt_y=0, rotation=0)
                await panel.show_item(preview_item, "Collectible", None, None, 0)
                image, = panel.image_files
                try:
                    with Image.open(image.fp) as rendered:
                        self.assertEqual(rendered.size, size)
                finally:
                    image.close()

    async def test_repeat_artwork_reuses_encoded_bytes_and_respects_render_inputs(self):
        media_dir = Path(self.enterContext(TemporaryDirectory()))
        source = io.BytesIO()
        Image.new("RGB", (80, 100), "green").save(source, "PNG")
        media_key = save_media(media_dir, 30, source.getvalue(), ".png")
        item = {"item_id": 1, "image": media_key, "title": "First"}
        owner = ("@Collector", "collector", "ID 11")

        async def render(target, *, budget=1024 * 1024):
            file = await load_collectible_image(media_dir, 30, target, owner, collection_preview=True, budget=budget)
            try:
                return file.fp.getvalue()
            finally:
                file.close()

        with patch("leonof.collectible_media.render_collectible_artwork", wraps=render_collectible_artwork) as draw:
            initial = await render(item)
            self.assertEqual(await render(item), initial)
            draw.assert_called_once()
            self.assertNotEqual(await render(item | {"title": "Updated"}), initial)
            self.assertEqual(await render(item, budget=len(initial)), initial)
            self.assertEqual(draw.call_count, 3)

    async def test_view_original_sends_exact_bytes_after_a_guild_scoped_lookup(self):
        artwork = io.BytesIO()
        Image.new("RGB", (40, 50), "green").save(artwork, "GIF")
        original = artwork.getvalue()
        guild = SimpleNamespace(id=30)
        member = Mock(spec=discord.Member, id=11, guild=guild)
        db = SimpleNamespace(items=AsyncMock())
        currency = SimpleNamespace(settings=lambda guild_id: {"enabled": True}, db=Mock(return_value=db))
        bot = SimpleNamespace(
            media_dir=Path(self.enterContext(TemporaryDirectory())), db=None, guild_settings={guild.id: {}},
            get_cog={"Currency": currency}.get,
        )
        panel = Panel(bot)

        async def read_upload(*, view, attachments, allowed_mentions):
            self.assertEqual(allowed_mentions.to_dict(), {"parse": []})
            self.assertIsInstance(view.children[0].children[1], discord.ui.MediaGallery)
            self.assertEqual(attachments[0].fp.read(), original)

        event = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=member, response=SimpleNamespace(defer=AsyncMock()),
            permissions=discord.Permissions.none(), filesize_limit=len(original),
            edit_original_response=AsyncMock(side_effect=read_upload),
        )
        admin = PanelView(panel, event, "manage_shop")
        media_key = await admin.upload_collectible_image(SimpleNamespace(read=AsyncMock(return_value=original)))
        db.items.return_value = [{
            "item_id": 12, "owned": True, "draft": False, "image": media_key, "title": "Original",
            "description": "", "purchased_role_id": None,
        }]
        await panel.view_collectible_artwork(event, 12, original=True)
        currency.db.assert_called_once_with(guild.id)
        db.items.assert_awaited_once_with(member.id, item_id=12, admin=False)

        event.edit_original_response.side_effect = None
        event.filesize_limit -= 1
        await panel.view_collectible_artwork(event, 12, original=True)
        self.assertEqual(event.edit_original_response.await_args.kwargs["attachments"], [])

        db.items.return_value = []
        await panel.view_collectible_artwork(event, 12, original=True)
        reply = event.edit_original_response.await_args.kwargs
        self.assertEqual(reply["attachments"], [])
        self.assertIn("no longer available", reply["view"].children[0].children[0].content)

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
            id=50, guild=guild, guild_id=guild.id, user=owner, channel=channel, channel_id=channel.id,
            created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
            response=SimpleNamespace(defer=AsyncMock(), send_modal=AsyncMock()),
        )
        settings = {"enabled": True, "symbol": "$$", "unique_badge_emoji": "💎"}
        bot = SimpleNamespace(
            media_dir=object(), guild_settings={guild.id: {"currency": SimpleNamespace(settings=settings)}},
        )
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
            image = discord.File(io.BytesIO(b"artwork"), filename="collectible.webp")
            with patch("leonof.cogs.panel.load_collectible_image", return_value=image) as render:
                await view.show_item(item, view.collectible_details(item, settings), None, db, 10)
            self.assertIsNone(render.await_args.args[3])
            self.assertTrue(render.await_args.kwargs["unique"])
            self.assertEqual(render.await_args.kwargs["unique_emoji"], settings["unique_badge_emoji"])
            self.assertFalse(any(isinstance(child, discord.ui.Button) and child.label == "Share"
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
        button, = [child for child in shared.walk_children() if isinstance(child, ShopBrowseButton)]
        series_key = ShopBrowseButton.link_key(guild.id, item["collection_key"], item["series_number"])
        self.assertEqual((button.scope, button.key), ("series", series_key))
        with handle_message_parameters(**destination.send.await_args.kwargs) as request:
            payload = json.loads(request.multipart[0]["value"])
            intro, gap, details, _ = payload["components"][0]["components"]
            self.assertIn(owner.mention, intro["content"])
            self.assertTrue(intro["content"].endswith(f"*{caption}*"))
            self.assertEqual(gap["type"], discord.ComponentType.separator.value)
            self.assertFalse(gap["divider"])
            self.assertEqual(details["accessory"]["type"], discord.ComponentType.thumbnail.value)
            self.assertEqual(details["accessory"]["media"]["url"], f"attachment://{request.files[0].filename}")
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

        destination.permissions_for.side_effect = None
        owner.guild = guild
        currency = Currency(bot)
        currency.db = Mock(return_value=db)
        currency.ensure_wallet = AsyncMock()
        currency.announce_activity = AsyncMock()
        db.purchase = AsyncMock(return_value=(1, False))
        db.series_bonus_for_purchase = AsyncMock(return_value=None)
        bot.get_cog = {"Currency": currency}.get
        cog.guild_locks = {guild.id: asyncio.Lock()}

        quote = Purchase(item["item_id"], item["title"], item["price"], None, 20)
        checkout = PanelView(cog, event, "shop", purchase=quote)
        await checkout.show_shop(event)
        confirm, = [child for child in checkout.walk_children()
                    if isinstance(child, discord.ui.Button) and child.label == "Confirm purchase"]
        await confirm.callback(event)
        receipt = event.edit_original_response.await_args.kwargs["view"]
        share, = [child for child in receipt.walk_children()
                  if isinstance(child, discord.ui.Button) and child.label == "Share"]
        receipt.load_collectible_image = AsyncMock(side_effect=artwork)
        await share.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        await modal.submit(event, [destination], "")
        self.assertEqual(destination.send.await_count, 2)
        db.items.assert_awaited_with(owner.id, owned_only=True, item_id=item["item_id"])
        self.assertEqual(receipt.load_collectible_image.await_args.args[1], collectible_owner(owner))

    async def test_series_share_places_only_intended_role_pings_after_the_caption(self):
        channel = Mock(spec=discord.TextChannel, id=20)
        channel.permissions_for.return_value = discord.Permissions(
            view_channel=True, send_messages=True, attach_files=True,
        )
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/20/50"))
        role = SimpleNamespace(mentionable=True, is_default=lambda: False)
        guild = SimpleNamespace(id=1, me=object(), get_channel={20: channel}.get, get_role={30: role, 40: role}.get,
                                filesize_limit=8_000_000)
        event = SimpleNamespace(id=50, guild=guild, user=SimpleNamespace(id=11, mention="<@11>"),
                                response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock())
        settings = SimpleNamespace(settings={"symbol": "$$"})
        bot = SimpleNamespace(guild_settings={1: {"currency": settings}}, media_dir=None)
        view = PanelView(SimpleNamespace(bot=bot), event, "manage_shop")
        view.allowed = AsyncMock(return_value=True)
        item = {"collection_key": "test", "collection_name": "Test", "series_number": 1, "collectible_number": 1,
                "unique_series": False, "price": 10}
        db = SimpleNamespace(items=AsyncMock(return_value=[item]), series_rewards=AsyncMock(return_value=(60, 0)))
        artwork = discord.File(io.BytesIO(b"artwork"), filename="series.webp")
        body = "<@&30> Check out <@&40> this series. <@&30> @everyone `<@&70>`"

        with patch("leonof.cogs.panel.load_series_preview", return_value=artwork):
            await view.share_series_preview(event, db, 20, "test", 1, body, role_id=40)

        channel.send.assert_awaited_once()
        post = channel.send.await_args.kwargs
        text = post["view"].children[0].children[0].content
        self.assertIn("**Completion role:** <@&60>", text)
        self.assertTrue(text.endswith("\n\nCheck out this series. @everyone `<@&70>` <@&30> <@&40>"))
        self.assertEqual(post["allowed_mentions"].to_dict(), {"roles": [30, 40], "parse": []})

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
        currency = SimpleNamespace(settings=lambda _: settings)
        await view.show_item(item, view.collectible_details(item, settings), currency, db, 0)
        share, = [child for child in view.walk_children()
                  if isinstance(child, discord.ui.Button) and child.label.startswith("Share")]
        self.assertEqual(share.label, "Share")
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
        button, = [child for child in shared["view"].walk_children() if isinstance(child, ShopBrowseButton)]
        series_key = ShopBrowseButton.link_key(guild.id, item["collection_key"], item["series_number"])
        self.assertEqual((button.scope, button.key), ("series", series_key))
        artwork.close()

        writable = channel.permissions_for.return_value
        channel.permissions_for.side_effect = lambda member: (
            writable if member is guild.me else discord.Permissions(view_channel=True)
        )
        channel.send.reset_mock()
        await share.callback(event)
        modal = event.response.send_modal.await_args.args[0]
        self.assertFalse(modal.fields[0][1].default_values)
        await modal.submit(event, [channel], "")
        channel.send.assert_not_awaited()
        channel.permissions_for.side_effect = None

        settings["enabled"] = False
        await modal.submit(event, [channel], "")
        channel.send.assert_not_awaited()
