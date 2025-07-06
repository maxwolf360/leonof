import discord

from discord.ext import commands
from leonof.util import logger


class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._last_member = None
        # self.channel_id = bot.config["guild"]["welcome_channel"]
        # self.channel = member.guild.get_channel(self.channel_id)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        if self.bot.guild_settings[member.guild.id].settings["welcome_enabled"] == 1:
            logger.debug(f"Looking up welcome channel for guild ID {member.guild.id}")
            welcome_channel_id = self.bot.guild_settings[member.guild.id].settings["welcome_channel_id"]
            logger.debug(f"Got welcome channel ID {welcome_channel_id}")
            welcome_channel = self.bot.get_channel(welcome_channel_id)
            if welcome_channel_id:
                welcome_message = await welcome_channel.send(f'Welcome {member.mention} to **{member.guild.name}**!')
                if self.bot.guild_settings[member.guild.id].settings["welcome_prune"] == 1:
                    logger.debug(f"Storing message {welcome_message.id} for pruning if member leaves")
                    await self.bot.db.execute("INSERT INTO welcome_messages(id, member_id, guild_id, channel_id) VALUES(?, ?, ?, ?)", (welcome_message.id, member.id, member.guild.id, welcome_channel_id))
                    await self.bot.db.commit()
            else:
                logger.warning(f"Couldn't find welcome channel ID for guild {member.guild.id}")
        else:
            logger.debug(f"Welcome messages are disabled for guild {member.guild.id}")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        if self.bot.guild_settings[member.guild.id].settings["welcome_prune"] == 1:
            async with self.bot.db.execute("SELECT * FROM welcome_messages WHERE member_id = ? AND guild_id = ?", (member.id, member.guild.id)) as cur:
                row = await cur.fetchone()
                if not row:  # Does not exist
                    logger.debug(f"Couldn't find welcome message for member {member.id} in guild {member.guild.id}")
                else:
                    logger.debug(f"Deleting message {row['id']} since member left")
                    # Get channel
                    welcome_channel = member.guild.get_channel(row["channel_id"])
                    welcome_message = await welcome_channel.fetch_message(row["id"])
                    await welcome_message.delete()
                    logger.debug(f"Pruned welcome message {welcome_message.id} for member {member.id} in guild {member.guild.id}")
                    await cur.execute("DELETE FROM welcome_messages WHERE id = ?", (row["id"],))
                    await self.bot.db.commit()
        else:
            logger.debug(f"Pruning of welcome message is disabled for guild {member.guild.id}")

    @commands.hybrid_group(
        name="welcome",
        with_app_command=True,
        description="Configures welcome messages"
    )
    async def configure_welcome(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @configure_welcome.command(name="enabled")
    async def welcome_enabled(self, ctx, enabled: bool):
        await self.bot.guild_settings[ctx.guild.id].set("welcome_enabled", 1 if enabled else 0)
        await ctx.send("Welcome messages enabled." if enabled else "Welcome messages disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @configure_welcome.command(name="channel")
    async def welcome_channel(self, ctx, channel: discord.TextChannel):
        await self.bot.guild_settings[ctx.guild.id].set("welcome_channel_id", channel.id)
        await ctx.send(f"Welcome channel set to {channel.mention}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @configure_welcome.command(name="pruning")
    async def welcome_prune(self, ctx, enabled: bool):
        await self.bot.guild_settings[ctx.guild.id].set("welcome_prune", 1 if enabled else 0)
        await ctx.send("Pruning of welcome messages enabled." if enabled else "Pruning of welcome messages disabled.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Welcome(bot))
