from discord.ext import commands
from leonof.messages import message_view


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "admin"

    # Commands

    @commands.command(name="localsync", description="Sync commands to this guild")
    @commands.is_owner()
    @commands.guild_only()
    async def localsync(self, ctx):
        synced = await ctx.bot.tree.sync(guild=ctx.guild)
        await ctx.send(view=message_view(f"Synced {len(synced)} commands to guild {ctx.guild.id}."))

    @commands.command(name="globalsync", description="Sync commands to all guilds")
    @commands.is_owner()
    async def globalsync(self, ctx):
        synced = await ctx.bot.tree.sync()
        await ctx.send(view=message_view(f"Synced {len(synced)} commands globally."))


async def setup(bot):
    await bot.add_cog(Admin(bot))
