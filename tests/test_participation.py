import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.http import handle_message_parameters

from leonof.cogs.currency import Currency, Purchase
from leonof.cogs.panel import Panel, PanelView


class ParticipationTest(unittest.IsolatedAsyncioTestCase):
    async def test_published_dashboard_opens_help_and_participation_settings_privately(self):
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
            parts = params.payload["components"][0]["components"]
            self.assertEqual(parts[-2]["type"], discord.ComponentType.separator.value)
            self.assertTrue(parts[-2]["divider"])
            row = parts[-1]
            self.assertEqual([(button["label"], button["custom_id"]) for button in row["components"]], [
                ("Participation settings", "leonof:dashboard:participation"),
                ("Help! What is all this?", "leonof:dashboard:help"),
            ])
        self.assertTrue(send["view"].is_persistent())

        member = SimpleNamespace(id=5)
        shortcuts = [item for item in send["view"].walk_children() if isinstance(item, discord.ui.Button)]
        for shortcut, page in zip(shortcuts, ("participation", "help"), strict=True):
            click = SimpleNamespace(guild=guild, guild_id=guild.id, user=member,
                                    response=SimpleNamespace(defer=AsyncMock()))
            with patch.object(PanelView, "render", autospec=True) as render:
                await shortcut.callback(click)
            click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
            target, _ = render.await_args.args
            self.assertEqual((target.page, target.owner), (page, member.id))

    async def test_private_dashboard_explains_features_and_separates_its_footer(self):
        guild = SimpleNamespace(id=1, name="Test server")
        settings = {
            "currency": SimpleNamespace(settings={"enabled": True, "payday_amount": 5}),
            "reputation": SimpleNamespace(settings={"enabled": True}),
        }
        panel = Panel(SimpleNamespace(db=object(), guild_settings={guild.id: settings}))
        panel.member_prompts_available = AsyncMock(return_value=True)
        event = SimpleNamespace(guild=guild, user=SimpleNamespace(id=2))
        view = PanelView(panel, event, "home")
        await view.show_home(event)

        parts = view.container.children
        displays = [part.content for part in parts if isinstance(part, discord.ui.TextDisplay)]
        self.assertEqual(displays[0], "Welcome to your personal dashboard for **Test server**.")
        self.assertIn("Earn reputation from reactions to your posts", displays[1])
        self.assertIn("Use your wallet to check your balance", displays[2])
        self.assertIn("Reply to paid prompts to earn rewards.", displays[2])
        self.assertIn("Buy items with server currency and see what you own.", displays[3])
        self.assertIsInstance(parts[-2], discord.ui.Separator)
        labels = [item.label for item in parts[-1].children]
        self.assertEqual(labels, ["Participation settings", "Help! What is all this?"])

    async def test_help_reads_payday_prizes_and_level_rules_from_the_server(self):
        guild = SimpleNamespace(id=1)
        event = SimpleNamespace(guild=guild, user=SimpleNamespace(id=2))
        currency = {"enabled": True, "name": "Tickets", "symbol": "tickets", "payday_amount": 7,
                    "payday_activity_threshold": 40}
        settings = {"currency": SimpleNamespace(settings=currency),
                    "reaction_roles": SimpleNamespace(settings={"enabled": True}),
                    "reputation": SimpleNamespace(settings={"enabled": True, "level_points": "activity"})}
        panel = Panel(SimpleNamespace(db=object(), guild_settings={guild.id: settings}))
        panel.battles.settings = AsyncMock(return_value={"enabled": True, "scheduled": True, "winner_prize": 19})
        panel.showcase.settings = AsyncMock(return_value={"enabled": False})
        panel.member_prompts_available = AsyncMock(return_value=False)
        view = PanelView(panel, event, "help")
        with patch("leonof.cogs.panel.DbDashboardHelp.read", return_value=None):
            await view.show_help(event)

        sections = [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]
        text = "\n".join(sections)
        self.assertIn("### What’s currency for?\nKind of just for fun!", text)
        self.assertIn("gift currency in `/wallet`", text)
        self.assertIn("Open `/collection` to see your cards or gift a unique one.", text)
        self.assertIn("**12 tickets** per payday", text)
        self.assertIn("7 tickets in base pay plus up to 5 tickets", text)
        self.assertIn("**19 tickets**", text)
        self.assertIn("### What do reputation points do?\nIt’s just for fun too!", text)
        self.assertIn("Activity points count toward your level.", text)
        self.assertIn("You can unlock server roles at certain levels if the server has set them up.", text)
        self.assertNotIn("### Showcase", text)
        self.assertNotIn("### Paid prompts", text)
        self.assertNotIn("Reaction roles", text)
        advice = next(section for section in sections if section.startswith("### Should I save for a unique card?"))
        self.assertIn("a regular card can get you into battles sooner while you save for a unique one. "
                      "If your card wins, you could earn some extra currency.", advice)

    async def test_help_only_describes_enabled_member_features(self):
        guild = SimpleNamespace(id=1)
        event = SimpleNamespace(guild=guild, user=SimpleNamespace(id=2))
        panel = Panel(SimpleNamespace(db=object(), guild_settings={guild.id: {}}))
        panel.showcase.settings = AsyncMock(return_value={"enabled": True, "winner_per_channel": True,
                                                          "award": 0, "currency_award": 20})
        panel.battles.settings = AsyncMock()
        view = PanelView(panel, event, "help")
        with patch("leonof.cogs.panel.DbDashboardHelp.read", return_value=None):
            await view.show_help(event)

        section, = [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]
        self.assertTrue(section.startswith("### Showcase\n"))
        self.assertIn("Each eligible channel can have a winner.", section)
        self.assertNotIn("20", section)
        panel.battles.settings.assert_not_awaited()

    async def test_admin_can_customize_help_from_the_default_and_restore_it(self):
        guild = SimpleNamespace(id=1)
        panel = Panel(SimpleNamespace(db=object(), guild_settings={guild.id: {}}))
        panel.showcase.settings = AsyncMock(return_value={"enabled": True, "winner_per_channel": True,
                                                          "award": 0, "currency_award": 0})

        def event(member_id, *, administrator=False):
            return SimpleNamespace(guild=guild, guild_id=guild.id, user=SimpleNamespace(id=member_id),
                                   permissions=discord.Permissions(administrator=administrator),
                                   created_at=discord.utils.utcnow(), edit_original_response=AsyncMock(),
                                   response=SimpleNamespace(defer=AsyncMock(), send_modal=AsyncMock(),
                                                            send_message=AsyncMock(), is_done=lambda: False))

        body = None

        def save(value, *, previous):
            nonlocal body
            self.assertEqual(previous, body)
            body = value
            return True

        store = SimpleNamespace(read=AsyncMock(side_effect=lambda: body), save=AsyncMock(side_effect=save))
        admin = event(2, administrator=True)
        member = event(3)
        with patch("leonof.cogs.panel.DbDashboardHelp", return_value=store):
            await panel.open_panel(member, "help")
            original = member.edit_original_response.await_args.kwargs["view"].children[0].children[1].content
            await panel.open_panel(admin, "dashboard_help")
            dashboard = admin.edit_original_response.await_args.kwargs["view"]
            buttons = {item.label: item for item in dashboard.walk_children() if isinstance(item, discord.ui.Button)}
            self.assertTrue(buttons["Restore default"].disabled)
            await buttons["Edit help text"].callback(admin)
            modal = admin.response.send_modal.await_args.args[0]
            self.assertEqual(modal.fields[0][1].default, original)
            self.assertEqual(modal.fields[0][1].style, discord.TextStyle.paragraph)

            await modal.submit(event(2), "This member lost admin permission.")
            store.save.assert_not_awaited()
            await modal.submit(admin, original)
            store.save.assert_not_awaited()
            custom = "## Our server\n\nCustom help with @everyone."
            await modal.submit(admin, custom)
            store.save.assert_awaited_once_with(custom, previous=None)
            await panel.open_panel(member, "help")
            post = member.edit_original_response.await_args.kwargs
            self.assertEqual(post["view"].children[0].children[1].content, custom)
            self.assertEqual(post["allowed_mentions"].to_dict(), {"parse": []})

            dashboard = admin.edit_original_response.await_args.kwargs["view"]
            reset = next(item for item in dashboard.walk_children() if getattr(item, "label", "") == "Restore default")
            self.assertFalse(reset.disabled)
            await reset.callback(admin)
            store.save.assert_awaited_with(None, previous=custom)
            await panel.open_panel(member, "help")
            self.assertEqual(member.edit_original_response.await_args.kwargs["view"].children[0].children[1].content,
                             original)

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
