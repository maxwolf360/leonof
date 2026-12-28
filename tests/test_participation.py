import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.http import handle_message_parameters

from leonof.cogs.currency import Currency, Purchase
from leonof.cogs.panel import Panel, PanelView


class ParticipationTest(unittest.IsolatedAsyncioTestCase):
    async def test_published_dashboard_opens_participation_settings_privately(self):
        channel = Mock(spec=discord.TextChannel, id=3, mention="<#3>")
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True)
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/3/4"))
        guild = SimpleNamespace(id=1, name="Test server", icon=None, me=object(), get_channel={3: channel}.get)
        panel = Panel(SimpleNamespace(db=object(), guild_settings={guild.id: {}}))
        admin = SimpleNamespace(id=2, mention="<@2>")
        event = SimpleNamespace(id=4, guild=guild, user=admin)
        view = PanelView(panel, event, "settings")
        view.form = Mock()
        view.dashboard_post_form()
        publish = view.form.call_args.args[2]
        await publish(event, [channel], "")

        send = channel.send.await_args.kwargs
        with handle_message_parameters(**send) as params:
            row = params.payload["components"][0]["components"][-1]
            button, = row["components"]
            self.assertEqual(button["label"], "Participation settings")
            self.assertEqual(button["custom_id"], "leonof:dashboard:participation")
        self.assertTrue(send["view"].is_persistent())

        shortcut, = [item for item in send["view"].walk_children() if isinstance(item, discord.ui.Button)]
        member = SimpleNamespace(id=5)
        click = SimpleNamespace(guild=guild, guild_id=guild.id, user=member,
                                response=SimpleNamespace(defer=AsyncMock()))
        with patch.object(PanelView, "render", autospec=True) as render:
            await shortcut.callback(click)
        click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        target, _ = render.await_args.args
        self.assertEqual((target.page, target.owner), ("participation", member.id))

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
