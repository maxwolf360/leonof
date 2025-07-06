import json

from discord.ext import commands
from leonof.util import logger


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="localsync", description="Sync commands to this guild")
    @commands.is_owner()
    async def localsync(self, ctx):
        synced = await ctx.bot.tree.sync(guild=ctx.guild)
        await ctx.send(f"Synced {len(synced)} commands to guild {ctx.guild.id}")

    @commands.command(name="globalsync", description="Sync commands to all guilds")
    @commands.is_owner()
    async def globalsync(self, ctx):
        synced = await ctx.bot.tree.sync()
        await ctx.send(f"Synced {len(synced)} commands globally")

    @commands.hybrid_group(
        name="settings",
        with_app_command=True,
        description="Manages settings"
    )
    async def configure_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @configure_settings.command(name="show")
    async def show_settings(self, ctx):
        settings_row = self.bot.guild_settings[ctx.guild.id].settings
        settings_dict = {k: settings_row[k] for k in settings_row.keys()}
        settings_json = json.dumps(settings_dict, indent=4)
        logger.debug(f"Showing settings for guild {ctx.guild.id}")
        await ctx.send(f"```{settings_json}```")


async def setup(bot):
    await bot.add_cog(Admin(bot))
