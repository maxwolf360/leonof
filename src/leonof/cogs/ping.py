from discord.ext import commands
from leonof.util import logger


class Ping(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "ping"

    # Commands

    @commands.hybrid_command(name="ping", with_app_command=True, description="Ping Leonof")
    async def ping(self, ctx):
        await ctx.send("Pong 🏓")


async def setup(bot):
    await bot.add_cog(Ping(bot))
