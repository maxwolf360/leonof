import unittest
from types import SimpleNamespace

from leonof.settings_transfer import export_settings, preview_settings, read_settings


class SettingsTransferTest(unittest.IsolatedAsyncioTestCase):
    async def test_export_skips_incomplete_moderation_rules_and_switch(self):
        source = {
            "enabled": True, "link_mode": "allowlist", "link_domains": ["allowed.example"],
            "allow_discord_media_links": False,
            "link_patterns": [], "content_terms": ["blocked phrase"],
            "message_window_seconds": 10, "channel_window_seconds": 10, "reaction_window_minutes": 1,
            **{f"{name}_limit": 0 for name in ("message", "channel", "reaction")},
            **{f"{name}_action": "block" for name in ("message", "channel", "reaction", "content")},
            **{f"{name}_timeout_minutes": 1 for name in ("message", "channel", "reaction", "content")},
        }
        cases = (
            ("link_patterns", {},
             {"link_mode": "blocklist", "link_domains": ["blocked.example"], "allow_discord_media_links": True},
             {"link_mode", "link_domains", "link_patterns", "allow_discord_media_links"}),
            ("content_terms", {"content_action": "kick", "content_timeout_minutes": 10},
             {"content_terms": ["local phrase"]}, {"content_terms", "content_action", "content_timeout_minutes"}),
        )
        for field, source_changes, target_changes, omitted in cases:
            with self.subTest(field=field):
                export = source | source_changes | {field: ["a" * 1_000, "b" * 1_000], "message_limit": 5}
                target = source | target_changes | {"enabled": False}
                file, notes = export_settings({"moderation": export})
                document = read_settings(file)
                self.assertTrue((omitted | {"enabled"}).isdisjoint(document["moderation"]))
                self.assertTrue(notes)
                preview = await preview_settings(
                    None, SimpleNamespace(id=1), {"moderation": target}, document, ["moderation"],
                )
                self.assertEqual(preview.changes, {"moderation": {"message_limit": 5}})

    async def test_import_preserves_destination_policy_for_incomplete_older_file(self):
        target = {
            "enabled": False, "link_mode": "off", "link_domains": [], "link_patterns": [],
            "allow_discord_media_links": True,
        }
        imported = {"enabled": True, "link_mode": "allowlist", "link_domains": ["allowed.example"]}
        snapshots = {"moderation": target}
        guild = SimpleNamespace(id=1)

        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertFalse(preview.changes)
        self.assertTrue(preview.notes)

        imported["link_patterns"] = [r"^https://allowed\.example/"]
        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertEqual(preview.changes, {"moderation": imported})

        imported["allow_discord_media_links"] = False
        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertEqual(preview.changes, {"moderation": imported})

    async def test_import_preserves_destination_blocklist_for_incomplete_older_file(self):
        target = {"enabled": False, "content_terms": ["local phrase"], "content_action": "block",
                  "content_timeout_minutes": 1}
        imported = {"enabled": True, "content_action": "kick", "content_timeout_minutes": 10}
        snapshots = {"moderation": target}
        guild = SimpleNamespace(id=1)

        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertFalse(preview.changes)
        self.assertTrue(preview.notes)

        imported["content_terms"] = ["imported phrase"]
        preview = await preview_settings(None, guild, snapshots, {"moderation": imported}, ["moderation"])
        self.assertEqual(preview.changes, {"moderation": imported})
