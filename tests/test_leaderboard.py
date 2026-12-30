import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.http import handle_message_parameters

from leonof.cogs.panel import Panel, PanelView


class LeaderboardTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.leaders = [
            {"member_id": 123456789012345678 + rank, "points_received": 1000 - rank, "activity_points": 0}
            for rank in range(1, 101)
        ]
        settings = {"enabled": True, "level_points": "both", "levels": [10, 100]}
        me = SimpleNamespace(id=8)
        guild = SimpleNamespace(id=1, me=me, get_member=lambda member_id: SimpleNamespace(
            id=member_id, display_name=f"Member {member_id - 123456789012345678}",
        ))
        bot = SimpleNamespace(db=object(), guild_settings={1: {"reputation": SimpleNamespace(settings=settings)}})
        self.panel = Panel(bot)
        self.event = SimpleNamespace(
            id=3, guild=guild, guild_id=1, user=SimpleNamespace(id=2, mention="<@2>"),
            created_at=discord.utils.utcnow(), response=SimpleNamespace(defer=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

    async def test_leaderboard_offers_four_sizes_and_paginates_to_rank_100(self):
        view = PanelView(self.panel, self.event, "leaderboard", index=3, limit=100)
        view.open_page = AsyncMock()
        with patch("leonof.cogs.panel.DbReputationPoints.read_top", return_value=self.leaders) as query:
            await view.show_leaderboard(self.event)
        query.assert_awaited_once_with(100)

        select = next(item for item in view.walk_children() if isinstance(item, discord.ui.Select))
        self.assertEqual([option.label for option in select.options], ["Top 10", "Top 25", "Top 50", "Top 100"])
        self.assertTrue(select.options[-1].default)
        text = "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))
        self.assertIn("76. ", text)
        self.assertIn("100. ", text)
        self.assertIn("Page 4 of 4", text)
        previous = next(item for item in view.walk_children() if getattr(item, "label", "") == "Previous")
        await previous.callback(self.event)
        view.open_page.assert_awaited_once_with(self.event, "leaderboard", index=2, limit=100)

    async def test_long_shared_leaderboard_attaches_the_full_ranking(self):
        view = PanelView(self.panel, self.event, "leaderboard", index=3, limit=100)
        channel = Mock(spec=discord.TextChannel)
        channel.permissions_for.return_value = discord.Permissions(attach_files=True)
        channel.send = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/3/4"))
        view.share_channel = AsyncMock(return_value=channel)
        with patch("leonof.cogs.panel.DbReputationPoints.read_top", return_value=self.leaders):
            await view.share_points_view(self.event, 3, "Nice work, everyone!")

        post = channel.send.await_args.kwargs
        with handle_message_parameters(**post) as request:
            payload = json.loads(request.multipart[0]["value"])
            text, file = payload["components"][0]["components"]
            self.assertEqual(payload["allowed_mentions"], {"parse": []})
            self.assertIn("Nice work, everyone!", text["content"])
            self.assertEqual(file["file"]["url"], "attachment://leaderboard.txt")
            lines = request.files[0].fp.getvalue().decode().splitlines()
            self.assertEqual(len(lines), 100)
            self.assertTrue(lines[0].startswith("1. Member 1 - "))
            self.assertTrue(lines[-1].startswith("100. Member 100 - "))
