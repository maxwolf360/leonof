import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from leonof.cogs.currency import TimedBonusButton, timed_bonus_time
from leonof.cogs.panel import PanelView


class TimedBonusesTest(unittest.IsolatedAsyncioTestCase):
    def test_claim_window_input_uses_utc_or_the_specified_zone(self):
        self.assertEqual(timed_bonus_time("2026-12-25 00:00"), datetime(2026, 12, 25, tzinfo=UTC))
        self.assertEqual(
            timed_bonus_time("2026-12-25 00:00 America/New_York"), datetime(2026, 12, 25, 5, tzinfo=UTC),
        )
        for local_time in ("2027-03-14 02:30", "2027-11-07 01:30"):
            with self.subTest(local_time=local_time), self.assertRaisesRegex(ValueError, "Enter the time in UTC"):
                timed_bonus_time(f"{local_time} America/New_York")

    async def test_share_form_pings_only_the_selected_role_and_routes_to_current_bonus(self):
        role = SimpleNamespace(id=123456789012345678, is_default=lambda: False, mentionable=True)
        role.mention = f"<@&{role.id}>"
        guild = SimpleNamespace(id=1, get_role={role.id: role}.get)
        member = Mock(spec=discord.Member, id=2, guild=guild)
        panel = SimpleNamespace(bot=SimpleNamespace(guild_settings={}), open_panel=AsyncMock())
        interaction = SimpleNamespace(user=member, guild=guild)
        view = PanelView(panel, interaction, "manage_bonuses", bonus_id=3)
        channel = SimpleNamespace(id=4, send=AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com")))
        view.share_channel = AsyncMock(return_value=channel)
        view.form = Mock()
        currency = SimpleNamespace(settings=lambda guild_id: {"enabled": True, "symbol": "coins"})
        now = discord.utils.utcnow()
        bonus = {
            "title": "Holiday bonus", "description": "@everyone <@&234567890123456789> <@345678901234567890>",
            "amount": 10, "starts_at": now, "ends_at": now + timedelta(days=1), "cancelled": False,
        }
        db = SimpleNamespace(timed_bonus=AsyncMock(return_value=bonus))
        view.timed_bonus_share_form(currency, db)
        submit = view.form.call_args.args[2]
        await submit(SimpleNamespace(user=member, id=5), [channel], [role])

        post = channel.send.await_args.kwargs
        self.assertEqual(post["allowed_mentions"].to_dict(), {"roles": [role.id], "parse": []})
        button = next(item for item in post["view"].walk_children() if isinstance(item, TimedBonusButton))
        click = SimpleNamespace(user=member, guild_id=guild.id, client=SimpleNamespace(get_cog=lambda name: panel))
        match = TimedBonusButton.__discord_ui_compiled_template__.fullmatch(button.custom_id)
        restored = await TimedBonusButton.from_custom_id(click, button.item, match)
        await restored.callback(click)
        panel.open_panel.assert_awaited_once_with(click, "timed_bonuses", bonus_id=3)
