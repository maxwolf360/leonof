import unittest
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import discord

from leonof.cogs.panel import FEATURES, DashboardPost
from leonof.paid_prompts import DEFAULT_PROMPT_SETTINGS, PaidPrompts, posting_slot


class PaidPromptsTest(unittest.IsolatedAsyncioTestCase):
    async def test_published_admin_dashboard_can_include_prompts_and_a_guild_icon(self):
        dashboard = DashboardPost(None, admin_features=FEATURES, thumbnail="https://example.com/guild.png")
        buttons = {item.custom_id for item in dashboard.walk_children() if isinstance(item, discord.ui.Button)}
        self.assertIn("leonof:settings:paid_prompts", buttons)
        self.assertIn("leonof:settings:dashboard_help", buttons)

    def test_posting_keeps_its_cadence_and_skips_the_daylight_saving_gap(self):
        settings = DEFAULT_PROMPT_SETTINGS | {
            "time_zone": "America/New_York", "posting_days": [6], "window_start": time(2), "window_end": time(4),
        }
        zone = ZoneInfo(settings["time_zone"])
        previous = datetime(2027, 3, 7, 3, 15, tzinfo=zone)
        now = datetime(2027, 3, 13, tzinfo=UTC)
        with patch("leonof.paid_prompts.randrange", return_value=0):
            slot = posting_slot(settings, now, previous=previous)
            self.assertEqual(slot.astimezone(zone), datetime(2027, 3, 14, 3, tzinfo=zone))
            next_slot = posting_slot(settings | {"cadence_weeks": 2}, now, previous=previous)
            self.assertEqual(next_slot.astimezone(zone), datetime(2027, 3, 21, 2, tzinfo=zone))

    async def test_settlement_checks_prompt_thread_replies_before_passing_distinct_entrants_to_db(self):
        starts = datetime(2027, 3, 13, 16, tzinfo=UTC)
        ends = datetime(2027, 3, 14, 16, tzinfo=UTC)
        prompt = {"prompt_id": 6, "message_id": 4, "starts_at": starts, "ends_at": ends,
                  "requirement": "text_and_media"}
        photo = SimpleNamespace(url="https://example.com/photo.png", content_type="image/png")
        album = "https://imgur.com/a/Example"
        gifv = discord.Embed.from_dict({
            "url": album, "type": "gifv",
            "video": {"url": "https://i.imgur.com/example.mp4", "proxy_url": "https://example.com/video.mp4"},
        })

        def reply(member, content, *, attachment=photo, embed=None, bot=False, hours=2):
            return SimpleNamespace(
                author=SimpleNamespace(id=member, bot=bot), content=content,
                created_at=starts + timedelta(hours=hours),
                attachments=[attachment] if attachment else [], embeds=[embed] if embed else [],
                webhook_id=None, is_system=lambda: False,
            )

        async def history(**kwargs):
            yield reply(11, "The first game I watched")
            yield reply(11, "An older photo", hours=1)
            yield reply(12, "Text only", attachment=None)
            yield reply(13, "https://example.com/photo.png")
            yield reply(14, "Reply removed by moderation")
            yield reply(15, "Bot reply", bot=True)
            yield reply(16, f"My first game {album}", attachment=None, embed=gifv)
            yield reply(17, album, attachment=None, embed=gifv)

        thread = Mock(spec=discord.Thread)
        thread.history = Mock(side_effect=history)
        guild = SimpleNamespace(id=1, get_thread={4: thread}.get)
        moderation = SimpleNamespace(blocks_message=AsyncMock(side_effect=lambda msg, **kw: msg.author.id == 14))
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(fetchone=AsyncMock(return_value=(True,)))))
        service = PaidPrompts(SimpleNamespace(db=db, get_cog={"Moderation": moderation}.get), {})

        self.assertTrue(await service.settle(guild, prompt))
        thread.history.assert_called_once_with(limit=None, oldest_first=False, after=starts, before=ends)
        db.execute.assert_awaited_once()
        self.assertEqual(db.execute.await_args.args[1], (1, 6, [11, 16], [starts + timedelta(hours=2)] * 2))
