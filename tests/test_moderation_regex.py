import asyncio
import unittest
from unittest.mock import patch

from leonof.cogs.moderation import blocked_link


class ModerationRegexTest(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_stops_worker_and_preserves_domain_rules(self):
        settings = {"link_mode": "allowlist", "link_domains": ["allowed.example"], "link_patterns": ["example"]}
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
