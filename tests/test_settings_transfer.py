import unittest
from types import SimpleNamespace

from leonof.settings_transfer import export_settings, preview_settings, read_settings


class SettingsTransferTest(unittest.IsolatedAsyncioTestCase):
    async def test_export_skips_entire_link_policy_when_a_list_is_too_long(self):
        source = {
            "enabled": True, "link_mode": "allowlist", "link_domains": ["allowed.example"],
            "link_patterns": ["a" * 1_000, "b" * 1_000], "content_terms": ["blocked phrase"],
            "message_window_seconds": 10, "channel_window_seconds": 10, "reaction_window_minutes": 1,
            **{f"{name}_limit": 0 for name in ("message", "channel", "reaction")},
            **{f"{name}_action": "block" for name in ("message", "channel", "reaction", "content")},
            **{f"{name}_timeout_minutes": 1 for name in ("message", "channel", "reaction", "content")},
        }
        target = source | {
            "enabled": False, "link_mode": "blocklist", "link_domains": ["blocked.example"],
            "link_patterns": [], "content_terms": [],
        }
        file, notes = export_settings({"moderation": source})
        document = read_settings(file)
        omitted = {"enabled", "link_mode", "link_domains", "link_patterns"}
        self.assertTrue(omitted.isdisjoint(document["moderation"]))
        self.assertTrue(notes)
        preview = await preview_settings(None, SimpleNamespace(id=1), {"moderation": target}, document, ["moderation"])
        self.assertEqual(preview.changes, {"moderation": {"content_terms": ["blocked phrase"]}})

    async def test_import_preserves_destination_policy_for_incomplete_older_file(self):
        target = {"enabled": False, "link_mode": "off", "link_domains": [], "link_patterns": []}
        imported = {"enabled": True, "link_mode": "allowlist", "link_domains": ["allowed.example"]}
        snapshots = {"moderation": target}
        guild = SimpleNamespace(id=1)

        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertFalse(preview.changes)
        self.assertTrue(preview.notes)

        imported["link_patterns"] = [r"^https://allowed\.example/"]
        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertEqual(preview.changes, {"moderation": imported})
