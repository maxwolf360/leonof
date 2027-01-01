import unittest
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import discord

from leonof.cogs.panel import FEATURES, DashboardPost, Panel, PanelView
from leonof.paid_prompts import DEFAULT_PROMPT_SETTINGS, PaidPrompts, posting_slot


class PaidPromptsTest(unittest.IsolatedAsyncioTestCase):
    async def test_published_admin_dashboard_can_include_prompts_and_a_guild_icon(self):
        dashboard = DashboardPost(None, admin_features=FEATURES, thumbnail="https://example.com/guild.png")
        buttons = {item.custom_id for item in dashboard.walk_children() if isinstance(item, discord.ui.Button)}
        self.assertIn("leonof:settings:paid_prompts", buttons)
        self.assertIn("leonof:settings:dashboard_help", buttons)

    async def test_disabling_prompts_hides_an_open_prompt_from_member_dashboards(self):
        guild = SimpleNamespace(id=1, name="Test server", icon=None)
        currency = SimpleNamespace(settings={"enabled": True, "payday_amount": 5})
        panel = Panel(SimpleNamespace(db=object(), guild_settings={1: {"currency": currency}}))
        panel.prompts.current = AsyncMock(return_value={"state": "open"})
        panel.prompts.settings = AsyncMock()
        event = SimpleNamespace(guild=guild, user=SimpleNamespace(id=2))
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                panel.prompts.settings.return_value = {"enabled": enabled}
                home = PanelView(panel, event, "home")
                await home.show_home(event)
                published = await home.published_dashboard_view(admin=False, body="")
                for dashboard in (home, published):
                    labels = [item.label for item in dashboard.walk_children() if isinstance(item, discord.ui.Button)]
                    self.assertEqual("Paid prompts" in labels, enabled)

        stale = PanelView(panel, event, "prompts")
        await stale.show_prompts(event)
        self.assertEqual(stale.container.children[0].content, "Paid prompts are disabled in this server.")
        panel.prompts.current.assert_not_awaited()

    async def test_stopping_and_deleting_an_open_prompt_requires_admin_confirmation(self):
        guild = SimpleNamespace(id=1, get_channel=Mock())
        panel = Panel(SimpleNamespace(db=object(), guild_settings={1: {}}))
        panel.prompts.settings = AsyncMock(return_value=DEFAULT_PROMPT_SETTINGS)
        panel.prompts.manageable = AsyncMock(return_value=[])
        panel.prompts.pending_result = AsyncMock(return_value=None)
        panel.prompts.currency = Mock(return_value={"enabled": True})
        panel.prompts.current = AsyncMock(return_value={
            "prompt_id": 6, "state": "open", "last_error": None, "message_id": 4, "ends_at": discord.utils.utcnow(),
        })
        panel.prompts.stop = AsyncMock(return_value=True)
        event = SimpleNamespace(
            guild=guild, guild_id=1, user=SimpleNamespace(id=2), created_at=discord.utils.utcnow(),
            permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(send_modal=AsyncMock(), defer=AsyncMock(), is_done=lambda: False,
                                     send_message=AsyncMock()),
        )
        view = PanelView(panel, event, "paid_prompts")
        await view.show_paid_prompts(event)

        for label, confirmation in (("Stop prompt", "STOP"), ("Delete prompt", "DELETE")):
            with self.subTest(label=label), patch.object(PanelView, "render", autospec=True):
                button = next(item for item in view.walk_children() if getattr(item, "label", None) == label)
                await button.callback(event)
                modal = event.response.send_modal.await_args.args[0]
                panel.prompts.stop.reset_mock()
                await modal.submit(event, "wrong")
                panel.prompts.stop.assert_not_awaited()
                unprivileged = SimpleNamespace(**(vars(event) | {"permissions": discord.Permissions.none()}))
                await modal.submit(unprivileged, confirmation)
                panel.prompts.stop.assert_not_awaited()
                await modal.submit(event, confirmation)
                panel.prompts.stop.assert_awaited_once_with(1, 6, delete=confirmation == "DELETE")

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
