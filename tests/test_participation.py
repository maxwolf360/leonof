import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from leonof.cogs.currency import Currency, Purchase
from leonof.cogs.panel import PanelView


class ParticipationTest(unittest.IsolatedAsyncioTestCase):
    async def test_member_can_edit_each_preference_in_their_private_dashboard(self):
        guild = SimpleNamespace(id=1)
        member = Mock(spec=discord.Member, id=2, guild=guild, bot=False, system=False)
        event = SimpleNamespace(guild=guild, guild_id=1, user=member, created_at=discord.utils.utcnow(),
                                response=SimpleNamespace(send_modal=AsyncMock()))
        bot = SimpleNamespace(db=object())
        view = PanelView(SimpleNamespace(bot=bot), event, "participation")
        store = SimpleNamespace(get=AsyncMock(return_value={"currency_paused": True, "showcase_paused": False}),
                                save=AsyncMock())

        async def change(interaction, save, *, private_response):
            self.assertEqual(await save(), "Participation settings saved.")

        view.change = change
        with patch("leonof.cogs.panel.DbParticipation", return_value=store) as database:
            await view.show_participation(event)
            button = next(item for item in view.walk_children() if isinstance(item, discord.ui.Button))
            await button.callback(event)
            modal = event.response.send_modal.await_args.args[0]
            database.assert_called_once_with(bot.db, guild.id)
        self.assertEqual([label.component.default for label in modal.children], [False, True])
        await modal.submit(event, True, False)
        store.save.assert_awaited_once_with(member.id, currency_paused=False, showcase_paused=True)

    async def test_old_purchase_confirmation_reports_that_currency_is_paused(self):
        member = SimpleNamespace(id=2, guild=SimpleNamespace(id=1))
        currency = Currency(SimpleNamespace(db=object()))
        currency.ensure_wallet = AsyncMock()
        currency.announce_activity = AsyncMock()
        purchases = SimpleNamespace(purchase=AsyncMock(return_value=None))
        currency.db = Mock(return_value=purchases)

        with patch("leonof.cogs.currency.DbParticipation") as participation:
            participation.return_value.get = AsyncMock(return_value={"currency_paused": True})
            with self.assertRaisesRegex(ValueError, "Your currency participation is off"):
                await currency.confirm_purchase(member, Purchase(3, "Card", 10, None, 20))

        purchases.purchase.assert_awaited_once_with(member.id, 3, 10, None, 20, "Card")
        currency.announce_activity.assert_not_awaited()
