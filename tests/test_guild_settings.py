import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from leonof.bot import LeonofBot


class GuildSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_partial_initialization_is_not_visible_and_can_be_retried(self):
        guild = SimpleNamespace(id=1)
        extensions = [{"name": "welcome"}, {"name": "currency"}]
        bot = SimpleNamespace(db=None, guild_settings={}, initial_extensions=extensions)
        welcome = SimpleNamespace(async_init=AsyncMock())
        currency = SimpleNamespace(async_init=AsyncMock(side_effect=[RuntimeError("Load failed"), None]))

        with patch("leonof.bot.LeonofExtensionSettings", side_effect=[welcome, currency, welcome, currency]):
            with self.assertRaises(RuntimeError):
                await LeonofBot.load_guild_settings(bot, guild)
            self.assertNotIn(guild.id, bot.guild_settings)

            await LeonofBot.load_guild_settings(bot, guild)
            await LeonofBot.load_guild_settings(bot, guild)

        self.assertEqual(bot.guild_settings[guild.id], {"welcome": welcome, "currency": currency})
        self.assertEqual(currency.async_init.await_count, 2)
