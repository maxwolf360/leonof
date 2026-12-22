import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from leonof.cogs.moderation import Moderation, blocked_link


class ModerationRegexTest(unittest.IsolatedAsyncioTestCase):
    async def test_moderation_logs_the_blocked_url_with_inline_code(self):
        guild = SimpleNamespace(id=1)
        member = SimpleNamespace(id=2, guild=guild, mention="<@2>")
        moderation = Moderation(SimpleNamespace())
        allowed = "https://example.com/allowed"
        blocked = "https://example.com/blocked?value=1"
        settings = {"enabled": True, "channel_limit": 0, "message_limit": 0, "content_terms": [],
                    "allow_discord_media_links": True, "allow_common_media_links": False}
        cases = (
            ("allowlist", [], [r"/allowed$"], blocked),
            ("blocklist", [], [r"/blocked\?"], blocked),
            ("blocklist", ["other.example"], [], "https://other.example/blocked"),
        )
        for mode, domains, patterns, url in cases:
            with self.subTest(mode=mode, patterns=patterns):
                moderation.message_settings = Mock(return_value=settings | {
                    "link_mode": mode, "link_domains": domains, "link_patterns": patterns,
                })
                message = SimpleNamespace(id=3, guild=guild, channel=SimpleNamespace(id=4), author=member,
                                          content=f"{allowed} {url}", delete=AsyncMock())
                with patch("leonof.cogs.moderation.log_activity", new_callable=AsyncMock) as log:
                    self.assertTrue(await moderation.moderate(message))
                message.delete.assert_awaited_once()
                _, _, feature, entry = log.await_args.args
                self.assertEqual(feature, "moderation")
                self.assertIn(f"`{url}`", entry)
                self.assertNotIn(allowed, entry)

    async def test_discord_media_checkbox_only_adds_attachment_links_to_the_allowlist(self):
        settings = {
            "link_mode": "allowlist", "link_domains": [], "link_patterns": [], "allow_discord_media_links": True,
            "allow_common_media_links": False,
        }
        image = "https://cdn.discordapp.com/attachments/100/200/my%20photo.PNG?ex=123&hm=abc"
        video = "https://media.discordapp.net/attachments/100/200/clip.mp4?width=854"
        self.assertFalse(await blocked_link(f"{image} {video}", settings, 1))
        for other_url in (
            "https://cdn.discordapp.com/emojis/200.png",
            "https://cdn.discordapp.com/attachments/100/200/files.zip?name=photo.png",
            "https://example.com/attachments/100/200/photo.png",
            "https://discord.gg/example",
        ):
            with self.subTest(other_url=other_url):
                self.assertTrue(await blocked_link(f"{image} {other_url}", settings, 1))
        self.assertTrue(await blocked_link(image, settings | {"allow_discord_media_links": False}, 1))
        blocklist = settings | {"link_mode": "blocklist", "link_domains": ["cdn.discordapp.com"]}
        self.assertTrue(await blocked_link(image, blocklist, 1))

    async def test_common_media_checkbox_allows_known_share_and_file_urls(self):
        settings = {"link_mode": "allowlist", "link_domains": [], "link_patterns": [],
                    "allow_discord_media_links": False, "allow_common_media_links": True}
        imgur = "https://imgur.com/a/8VKhvy6"
        common_media = (
            imgur, "https://i.imgur.com/aDC80f1.mp4",
            "https://klipy.com/gifs/example", "https://static1.klipy.com/ii/example/example.gif",
            "https://tenor.com/view/example-gif-1234", "https://media1.tenor.com/m/2wdlar795ZAAAAAd/example.gif",
            "https://media.tenor.com/2wdlar795ZAAAAAd", "https://giphy.com/gifs/example",
            "https://media1.giphy.com/media/v1.example/example/giphy.gif", "https://gph.is/g/Example",
            "https://i.redd.it/example.png", "https://preview.redd.it/example.jpg?width=848",
        )
        self.assertIsNone(await blocked_link(" ".join(common_media), settings, 1))
        for url in (
            "https://example.com/photo.png", "https://imgur.com/about", "https://i.imgur.com/files.zip",
            "https://api.klipy.com/gifs/example", "https://www.reddit.com/r/example/comments/12345",
            "https://discord.gg/example",
        ):
            with self.subTest(url=url):
                self.assertEqual(await blocked_link(f"{imgur} {url}", settings, 1), url)
        self.assertEqual(await blocked_link(imgur, settings | {"allow_common_media_links": False}, 1), imgur)
        blocklist = settings | {"link_mode": "blocklist", "link_domains": ["imgur.com"]}
        self.assertEqual(await blocked_link(imgur, blocklist, 1), imgur)

    async def test_timeout_stops_worker_and_preserves_domain_rules(self):
        settings = {
            "link_mode": "allowlist", "link_domains": ["allowed.example"], "link_patterns": ["example"],
            "allow_discord_media_links": True, "allow_common_media_links": False,
        }
        processes = []

        async def start_worker(*args, **kwargs):
            process = await create_subprocess(*args, **kwargs)
            processes.append(process)
            return process

        create_subprocess = asyncio.create_subprocess_exec
        with (
            patch("leonof.cogs.moderation.REGEX_MATCH", "import time; time.sleep(60)"),
            patch("leonof.cogs.moderation.REGEX_TIMEOUT", 0.25),
            patch("leonof.cogs.moderation.asyncio.create_subprocess_exec", side_effect=start_worker),
        ):
            self.assertFalse(await blocked_link("https://allowed.example", settings, 1))
            with self.assertLogs("leonof.util", level="WARNING"):
                self.assertTrue(await asyncio.wait_for(blocked_link("https://other.example", settings, 1), 5))

        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].returncode)
        self.assertFalse(await blocked_link("https://other.example", settings, 1))
