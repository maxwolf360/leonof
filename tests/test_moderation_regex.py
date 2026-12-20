import asyncio
import unittest
from unittest.mock import patch

from leonof.cogs.moderation import blocked_link


class ModerationRegexTest(unittest.IsolatedAsyncioTestCase):
    async def test_discord_media_checkbox_only_adds_attachment_links_to_the_allowlist(self):
        settings = {
            "link_mode": "allowlist", "link_domains": [], "link_patterns": [], "allow_discord_media_links": True,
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

    async def test_timeout_stops_worker_and_preserves_domain_rules(self):
        settings = {
            "link_mode": "allowlist", "link_domains": ["allowed.example"], "link_patterns": ["example"],
            "allow_discord_media_links": True,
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
