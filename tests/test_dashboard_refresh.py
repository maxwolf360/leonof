import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
from discord.http import handle_message_parameters

from leonof.cogs.panel import NO_DASHBOARD_FEATURES, Panel, PanelView


class DashboardRefreshTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.channel = Mock(spec=discord.TextChannel, id=3)
        self.channel.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
        self.channel.fetch_message = AsyncMock()
        self.channel.send = AsyncMock()
        self.guild = SimpleNamespace(id=1, name="Test guild", icon=None, get_channel_or_thread={3: self.channel}.get)
        bot = SimpleNamespace(db=object(), guild_settings={1: {}}, user=SimpleNamespace(id=8))
        self.panel = Panel(bot)
        self.event = SimpleNamespace(
            guild=self.guild, guild_id=1, user=SimpleNamespace(id=2, mention="<@2>"),
            permissions=discord.Permissions(administrator=True), created_at=discord.utils.utcnow(),
            response=SimpleNamespace(send_modal=AsyncMock(), defer=AsyncMock()), edit_original_response=AsyncMock(),
        )
        self.link = "https://discord.com/channels/1/3/4"

    def post(self, content, *sections, author=8):
        layout = discord.ui.LayoutView()
        layout.add_item(discord.ui.Container(content, *sections))
        return SimpleNamespace(
            components=[discord.Container(layout.to_components()[0], state=None)],
            author=SimpleNamespace(id=author), channel=self.channel, jump_url=self.link, edit=AsyncMock(),
        )

    async def refresh(self, post, *, link=None):
        self.channel.fetch_message.return_value = post
        view = PanelView(self.panel, self.event, "settings")
        await view.show_settings(self.event)
        button = next(item for item in view.walk_children() if getattr(item, "label", "") == "Refresh dashboard")
        await button.callback(self.event)
        modal = self.event.response.send_modal.await_args.args[0]
        await modal.submit(self.event, link or self.link)

    async def test_refreshes_member_and_admin_dashboards_with_their_intros(self):
        intro = "Welcome, @everyone!\n\nRead the rules before using the dashboard."
        for admin, title, custom_id, updated in (
            (False, "Old Dashboard", "leonof:dashboard:points", "Test guild Dashboard"),
            (True, "Old Server Settings", "leonof:settings:features", "Test guild Admin Dashboard"),
        ):
            with self.subTest(admin=admin):
                header = discord.ui.Section(discord.ui.TextDisplay(f"## {title}\n{intro}"),
                                            accessory=discord.ui.Thumbnail("https://example.com/icon.png"))
                post = self.post(header, discord.ui.ActionRow(discord.ui.Button(label="Shortcut", custom_id=custom_id)))
                await self.refresh(post)
                post.edit.assert_awaited_once()
                with handle_message_parameters(**post.edit.await_args.kwargs) as request:
                    self.assertEqual(request.payload["allowed_mentions"], {"parse": []})
                    first = request.payload["components"][0]["components"][0]
                    self.assertEqual(first["content"], f"## {updated}\n{intro}")
                current = {item.custom_id for item in post.edit.await_args.kwargs["view"].walk_children()
                           if isinstance(item, discord.ui.Button)}
                if admin:
                    self.assertIn("leonof:settings:dashboard_help", current)
                else:
                    self.assertIn("leonof:dashboard:help", current)
                    self.assertNotIn("leonof:dashboard:points", current)
        self.channel.send.assert_not_awaited()

    async def test_refresh_uses_the_current_welcome_for_previous_default_intros(self):
        for intro in (
            "Welcome to your personal dashboard for **Old**.",
            "Open your private dashboard anytime with `/dashboard`.",
        ):
            with self.subTest(intro=intro):
                post = self.post(discord.ui.TextDisplay(f"## Old Dashboard\n{intro}"),
                                 discord.ui.TextDisplay(NO_DASHBOARD_FEATURES))
                await self.refresh(post)
                post.edit.assert_awaited_once()
                first = post.edit.await_args.kwargs["view"].children[0].children[0]
                self.assertEqual(
                    first.content, "## Test guild Dashboard\nWelcome to your personal dashboard for **Test guild**.",
                )

    async def test_refresh_rejects_other_posts_and_cross_server_links(self):
        unrelated = self.post(discord.ui.TextDisplay("## Example Dashboard\nHere is another bot post."))
        other_author = self.post(
            discord.ui.TextDisplay("## Example Dashboard"), discord.ui.TextDisplay(NO_DASHBOARD_FEATURES), author=7,
        )
        await self.refresh(unrelated)
        await self.refresh(other_author)
        await self.refresh(unrelated, link="https://discord.com/channels/9/3/4")
        unrelated.edit.assert_not_awaited()
        other_author.edit.assert_not_awaited()
        self.assertEqual(self.channel.fetch_message.await_count, 2)
