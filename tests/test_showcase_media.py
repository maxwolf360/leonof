import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

from leonof.cogs.panel import PanelView
from leonof.showcase import DEFAULT_SETTINGS, Showcase, is_entry


class ShowcaseMediaTest(unittest.IsolatedAsyncioTestCase):
    async def test_round_tallies_readable_source_when_another_is_inaccessible(self):
        readable = Mock(spec=discord.TextChannel, id=1)
        blocked = Mock(spec=discord.TextChannel, id=2)
        readable.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
        blocked.permissions_for.return_value = discord.Permissions(view_channel=True)
        guild = SimpleNamespace(id=3, me=object(), get_channel={1: readable, 2: blocked}.get)

        async def list_voters(**kwargs):
            yield SimpleNamespace(id=11, bot=False, system=False)

        def deleted_post(**kwargs):
            response = SimpleNamespace(status=404, reason="Not Found")
            raise discord.NotFound(response, {"code": 10008, "message": "Unknown Message"})

        def post(message_id, voters, *, author=10):
            return SimpleNamespace(
                id=message_id, channel=readable, guild=guild,
                author=SimpleNamespace(id=author, bot=False, system=False),
                created_at=end - timedelta(minutes=10),
                webhook_id=None, is_system=lambda: False, embeds=[],
                attachments=[SimpleNamespace(url="https://example.com/image.png", content_type="image/png")],
                reactions=[SimpleNamespace(emoji="⭐", count=1, normal_count=1, burst_count=0, users=voters)],
            )

        async def history(**kwargs):
            yield post(19, ignored_voters, author=12)
            yield post(18, ignored_voters, author=13)
            yield post(21, deleted_post)
            yield post(20, list_voters)

        readable.history.side_effect = history
        end = discord.utils.utcnow() - timedelta(minutes=1)
        settings = DEFAULT_SETTINGS | {
            "starts_at": end - timedelta(days=7), "ends_at": end, "source_channels": [2, 1],
            "destination_id": 4, "emoji_text": "⭐", "minimum_votes": 1,
        }
        ignored_voters = Mock(side_effect=list_voters)
        preferences = SimpleNamespace(fetchall=AsyncMock(return_value=[(12, True, None), (13, False, end)]))
        db = SimpleNamespace(execute=AsyncMock(side_effect=[preferences, None]))
        showcase = Showcase(SimpleNamespace(db=db, get_cog=lambda _: None), {})

        with self.assertLogs("leonof.util", level="WARNING"):
            await showcase.close_round(guild, settings)

        blocked.history.assert_not_called()
        ignored_voters.assert_not_called()
        self.assertEqual(db.execute.await_count, 2)
        advance = db.execute.await_args.args[1]
        self.assertGreater(advance[1], end)
        self.assertEqual(advance[-1].obj, [{"source_id": 1, "message_id": 20, "author_id": 10, "votes": 1}])

    async def test_opt_out_after_tally_suppresses_an_unpublished_result(self):
        guild = SimpleNamespace(id=1, get_channel=Mock())
        end = discord.utils.utcnow()
        winner = {"source_id": 2, "message_id": 3, "author_id": 4, "round_end": end,
                  "award": 7, "currency_award": 10, "attempted_at": None}
        showcase = Showcase(SimpleNamespace(db=None), {})
        showcase.settings = AsyncMock(return_value=DEFAULT_SETTINGS)
        showcase.finish = AsyncMock()

        with patch("leonof.showcase.DbParticipation") as participation:
            participation.return_value.get = AsyncMock(return_value={"showcase_paused": True})
            await showcase.publish(guild, winner)

        guild.get_channel.assert_not_called()
        showcase.finish.assert_awaited_once_with(guild, winner, award=0, currency_award=0)

    async def test_preview_and_showcase_accept_a_resigned_discord_media_link(self):
        path = "/attachments/100/200/image.png"
        original = f"https://cdn.discordapp.com{path}?ex=old&is=old&hm=old&"
        refreshed = f"https://cdn.discordapp.com{path}?ex=new&is=new&hm=new&"
        proxy = f"https://media.discordapp.net{path}?ex=new&is=new&hm=new&"
        guild = SimpleNamespace(id=30)
        member = SimpleNamespace(id=11, bot=False, system=False, mention="<@11>")
        channel = Mock(spec=discord.TextChannel, id=20, guild=guild)
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
        state = SimpleNamespace(store_user=Mock(return_value=member))
        message = discord.Message(state=state, channel=channel, data={
            "id": "50", "type": 0, "content": original, "author": {"id": "11"},
            "attachments": [],
            "embeds": [{
                "type": "image", "url": original,
                "thumbnail": {"url": refreshed, "proxy_url": proxy, "content_type": "image/png"},
            }],
        })
        channel.fetch_message = AsyncMock(return_value=message)
        guild.get_channel_or_thread = Mock(return_value=channel)
        interaction = SimpleNamespace(
            guild=guild, guild_id=guild.id, user=member, permissions=discord.Permissions(administrator=True),
            response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock(),
        )
        bot = SimpleNamespace(db=None, guild_settings={})
        showcase = Showcase(bot, {})
        showcase.settings = AsyncMock(return_value=DEFAULT_SETTINGS)
        cog = SimpleNamespace(bot=bot, showcase=showcase)
        panel = PanelView(cog, interaction, "showcase")

        self.assertTrue(is_entry(message))
        await panel.preview_showcase_winner(interaction, message.jump_url, "8")

        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        view = interaction.edit_original_response.await_args.kwargs["view"]
        content = "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))
        self.assertIn(message.jump_url, content)
        gallery = next(item for item in view.walk_children() if isinstance(item, discord.ui.MediaGallery))
        self.assertEqual(gallery.items[0].media.url, proxy)
