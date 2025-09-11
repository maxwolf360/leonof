import discord
import io
import json

from datetime import datetime, timedelta, timezone
from discord.ext import commands
from leonof.db import DbCatalog, DbGamesLorRecords, DbGamesLorStandings
from leonof.util import logger
from psycopg.types.json import Jsonb
from typing import TypedDict


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "games"

    # Listeners

    # Commands

    @commands.hybrid_group(
        name="games",
        with_app_command=True,
        description="Configures games"
    )
    async def games(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /games enabled

    @commands.has_guild_permissions(administrator=True)
    @games.command(name="enabled")
    async def games_enabled(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Games enabled." if enabled else "Games disabled.", ephemeral=True)

    # /games set

    @games.group(name="set")
    async def games_set(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_set.command(name="catalog_integration")
    async def games_set_catalog_integration(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("catalog_integration", enabled)
        await ctx.send("Catalog integration enabled." if enabled else "Catalog integration disabled.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_set.command(name="lor_default_duration")
    async def games_set_lor_default_duration(self, ctx, duration: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("lor_default_duration", duration)
        await ctx.send(f"Set left-or-right default duration to {duration}.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_set.command(name="lor_record_results")
    async def games_set_lor_record_results(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        # Only works if catalog is enabled
        catalog_settings = self.bot.guild_settings[ctx.guild.id]["catalog"].settings
        if ext_settings.settings["catalog_integration"] and catalog_settings["enabled"]:
            await ext_settings.set("lor_record_results", enabled)
            await ctx.send("Recording of left-or-right results enabled." if enabled else "Recording of left-or-right results disabled.", ephemeral=True)
        else:
            await ctx.send(
                (
                    "The catalog (`/catalog enabled True`) and catalog integration (`/games set "
                    "catalog_integration True`) must be enabled to record results."
                ),
                ephemeral=True
            )

    @commands.has_guild_permissions(administrator=True)
    @games_set.command(name="lor_ping_role")
    async def games_set_lor_ping_role(self, ctx, role: discord.Role):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("lor_ping_role", role.id)
        await ctx.send(f"Left-or-right ping role set to {role.mention}.", ephemeral=True)

    # /games lor_channels add|remove

    @games.group(name="lor_channels")
    async def games_lor_channels(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_lor_channels.command(name="add")
    async def games_lor_channels_add(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        lor_channels = settings["lor_channels"]
        if channel.id not in lor_channels:
            lor_channels.append(channel.id)
            await ext_settings.set("lor_channels", Jsonb(lor_channels))
            await ctx.send(f"Added channel {channel.name} as a a left-or-right channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is already configured as a a left-or-right channel.", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_lor_channels.command(name="remove")
    async def games_lor_channels_remove(self, ctx, channel: discord.TextChannel):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        lor_channels = settings["lor_channels"]
        if channel.id in lor_channels:
            lor_channels.remove(channel.id)
            await ext_settings.set("lor_channels", Jsonb(lor_channels))
            await ctx.send(f"Removed channel {channel.name} as a a left-or-right channel.", ephemeral=True)
        else:
            await ctx.send(f"Channel {channel.name} is not configured as a a left-or-right channel.", ephemeral=True)

    # /games settings

    @games.group(name="settings")
    async def games_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_settings.command(name="show")
    async def games_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4, default=str)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="games_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @games_settings.command(name="import")
    async def games_settings_import(self, ctx, json: str):
        await ctx.send(f"Not implemented yet.", ephemeral=True)

    # /games lor start|stop

    @games.group(name="lor")
    async def games_lor(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @games_lor.command(name="start")
    async def games_lor_start(
        self,
        ctx,
        left_name: str,
        left_image: discord.Attachment,
        right_name: str,
        right_image: discord.Attachment,
        hours: float|None = None
    ):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        if settings["enabled"] and ctx.channel.id in settings["lor_channels"]:
            # Handle catalog integration if catalog and catalog integration are enabled
            catalog_settings = self.bot.guild_settings[ctx.guild.id]["catalog"].settings
            if settings["catalog_integration"] and catalog_settings["enabled"]:
                db_catalog = DbCatalog(self.bot.db, ctx.guild.id)
                for competitor in [
                    {"position": "left", "name": left_name, "avatar_url": left_image.url},
                    {"position": "right", "name": right_name, "avatar_url": right_image.url}
                ]:
                    profile = await db_catalog.read(name=competitor["name"])
                    if not profile:
                        await db_catalog.create(
                            name=competitor["name"],
                            avatar_url=competitor["avatar_url"]
                        )
                        profile = await db_catalog.read(name=competitor["name"])
                        embed = discord.Embed(
                            title="Profile Added",
                            description=(
                                f"{competitor['name']} is new to the catalog! Consider adding "
                                f"additional information with `/catalog profile update_metadata` "
                                "or social profiles with `/catalog socials add`."
                            ),
                            color=discord.Color.blurple()
                        )
                        embed.set_thumbnail(url=competitor["avatar_url"])
                        await ctx.send(embed=embed, ephemeral=True)
                    if competitor["position"] == "left":
                        left_id = profile["profile_id"]
                    else:
                        right_id = profile["profile_id"]
            else:
                left_id = None
                right_id = None
            # Start game
            if hours:
                duration = timedelta(hours=hours)
            else:
                duration = settings["lor_default_duration"]
            if settings["lor_ping_role"]:
                ping_role = ctx.guild.get_role(settings["lor_ping_role"])
                if not ping_role:
                    ping_role = await ctx.guild.fetch_role(settings["lor_ping_role"])
            else:
                ping_role = None
            # Pass in if catalog integration enabled
            if settings["catalog_integration"] and catalog_settings["enabled"]:
                lor_records_db = DbGamesLorRecords(self.bot.db, ctx.guild.id)
                lor_standings_db = DbGamesLorStandings(self.bot.db, ctx.guild.id)
            else:
                lor_records_db = None
                lor_standings_db = None
            lor_view = LorView(
                left_name=left_name,
                left_image=left_image,
                right_name=right_name,
                right_image=right_image,
                starting_member=ctx.author,
                channel_id=ctx.channel.id,
                duration=duration,
                ping_role=ping_role,
                lor_records_db=lor_records_db,
                lor_standings_db=lor_standings_db,
                left_id=left_id,
                right_id=right_id
            )
            lor_view_message = await ctx.send(view=lor_view)
            lor_view.set_message(lor_view_message)
        else:
            await ctx.send("Games are not enabled on this guild or in this channel.", ephemeral=True)

    @games_lor.command(name="stop")
    async def games_lor_stop(self, ctx, message: discord.Message):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        if settings["enabled"] and ctx.channel.id in settings["lor_channels"]:
            if ctx.author == message.author:
                lor_view = discord.ui.LayoutView.from_message(message)
                first_text_display = True
                result_title = (
                    f"This game was ended early!\n"
                    f"# 🚫 No Result"
                )
                for child in lor_view.children:
                    # Disable buttons
                    if isinstance(child, discord.ui.ActionRow):
                        for action_row_child in child.children:
                            if isinstance(action_row_child, discord.ui.Button):
                                action_row_child.disabled = True
                    if isinstance(child, discord.ui.TextDisplay):
                        if first_text_display:
                            child.content = result_title
                            first_text_display = False
                        else:
                            lor_view.remove_item(child)
                await message.edit(view=lor_view, allowed_mentions=discord.AllowedMentions.none())
                lor_view.stop()
                embed = discord.Embed(
                    title="🛑 Game Stopped",
                    description=f"Stopped the game {message.jump_url} early.",
                    color=discord.Color.blurple()
                )
                await ctx.send(embed=embed)
            else:
                await ctx.send("You can only stop games that you started!", ephemeral=True)
        else:
            await ctx.send("Games are not enabled on this guild or in this channel.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Games(bot))


# View classes

class LorVote(TypedDict):
    mention: str

class LorView(discord.ui.LayoutView):
    def __init__(self,
        left_name: str,
        left_image: discord.Attachment,
        right_name: str,
        right_image: discord.Attachment,
        starting_member: discord.Member,
        channel_id: int,
        duration: timedelta,
        ping_role: discord.Role|None,
        lor_records_db: DbGamesLorRecords|None = None,
        lor_standings_db: DbGamesLorStandings|None = None,
        left_id: int|None = None,
        right_id: int|None = None
    ):
        super().__init__(timeout=duration.total_seconds())
        
        self.left_name = left_name
        self.right_name = right_name
        self.left_id = left_id
        self.right_id = right_id
        self.lor_records_db = lor_records_db
        self.lor_standings_db = lor_standings_db
        self.starting_member = starting_member
        self.channel_id = channel_id
        # Keys should be member IDs, values should be dicts that include at least "mention"
        self.left_votes: dict[int, LorVote] = {}
        self.right_votes: dict[int, LorVote] = {}
        self.message: discord.Message|None = None
        self.followup_message: discord.Message|None = None
        self.epoch_end = int((datetime.now(tz=timezone.utc) + duration).timestamp())

        # Title and description text

        title_content = (
            f"A new Left or Right game has started! Choose your favorite. "
            f"This game will end <t:{self.epoch_end}:R>.\n"
            f"# ⬅️ {left_name} vs. {right_name} ➡️\n"
        )

        if ping_role:
            title_content = f"{ping_role.mention} " + title_content

        self.title_text_display = discord.ui.TextDisplay(
            content=title_content
        )
        self.add_item(self.title_text_display)

        self.score_text_display = discord.ui.TextDisplay(
            content=self.get_votes_recorded()
        )
        self.add_item(self.score_text_display)

        # Images

        media_gallery = discord.ui.MediaGallery()
        media_gallery.add_item(media=left_image.url)
        media_gallery.add_item(media=right_image.url)
        self.add_item(media_gallery)

        # Buttons
        
        action_row = discord.ui.ActionRow()

        self.left_button = discord.ui.Button(emoji="⬅️", custom_id="left_button")
        self.left_button.callback = self.left_button_callback
        action_row.add_item(self.left_button)

        self.right_button = discord.ui.Button(emoji="➡️", custom_id="right_button")
        self.right_button.callback = self.right_button_callback
        action_row.add_item(self.right_button)

        self.cancel_button = discord.ui.Button(emoji="❌", custom_id="cancel_button")
        self.cancel_button.callback = self.cancel_button_callback
        action_row.add_item(self.cancel_button)

        self.add_item(action_row)

    def set_message(self, message: discord.Message):
        self.message = message

    async def on_timeout(self):
        # Disable buttons
        self.left_button.disabled = True
        self.right_button.disabled = True
        self.cancel_button.disabled = True

        # Calculate results
        if len(self.left_votes) > len(self.right_votes):
            winner_bool = False
            result_title = (
                f"This game ended <t:{self.epoch_end}:R>.\n"
                f"# 🎉 {self.left_name} Wins!"
            )
            self.score_text_display.content = self.get_votes_result()
        elif len(self.left_votes) < len(self.right_votes):
            winner_bool = True
            result_title = (
                f"This game ended <t:{self.epoch_end}:R>.\n"
                f"# 🎉 {self.right_name} Wins!"
            )
            self.score_text_display.content = self.get_votes_result()
        else:
            winner_bool = None
            result_title = (
                f"This game ended <t:{self.epoch_end}:R>.\n"
                f"# ⚖️ It's a Tie!"
            )
            self.score_text_display.content = self.get_votes_result()
        self.title_text_display.content = result_title

        # Insert result into database
        if self.lor_records_db:
            try:
                # Creates individual record of this game
                await self.lor_records_db.create(
                    member_id=self.starting_member.id,
                    channel_id=self.channel_id,
                    left_id=self.left_id,
                    right_id=self.right_id,
                    winner=winner_bool,
                    date=datetime.now(tz=timezone.utc)
                )
                # Update standings
                left_standings = await self.lor_records_db.read_standings(profile_id=self.left_id)
                await self.lor_standings_db.upsert(
                    profile_id=self.left_id,
                    wins=left_standings["wins"],
                    losses=left_standings["losses"],
                    draws=left_standings["draws"]
                )
                right_standings = await self.lor_records_db.read_standings(profile_id=self.right_id)
                await self.lor_standings_db.upsert(
                    profile_id=self.right_id,
                    wins=right_standings["wins"],
                    losses=right_standings["losses"],
                    draws=right_standings["draws"]
                )
            except:
                logger.error("Error recording game result")
                pass

        # Update view
        if self.message:
            await self.message.edit(view=self, allowed_mentions=discord.AllowedMentions.none())

    def get_votes_recorded(self):
        all_votes = {**self.left_votes, **self.right_votes}
        all_vote_mentions = sorted([
            v["mention"]
            for v
            in all_votes.values()
        ][0:199])  # Limit to 200
        if all_vote_mentions:
            recorded_text = ", ".join(all_vote_mentions)
            if len(all_votes) > 200:
                recorded_text = recorded_text + f", and {len(all_votes) - 200} more"
        else:
            recorded_text = "No one"
        return f"**Votes received from**: {recorded_text}"

    def get_votes_result(self):
        # Limit lists of voters to 100 each
        left_votes_sorted = sorted([v["mention"] for v in self.left_votes.values()][0:99])
        right_votes_sorted = sorted([v["mention"] for v in self.right_votes.values()][0:99])
        left_votes_text = ", ".join(left_votes_sorted)
        right_votes_text = ", ".join(right_votes_sorted)
        if len(self.left_votes) > 100:
            left_votes_text = left_votes_text + f", and {len(self.left_votes) - 100} more"
        if len(self.right_votes) > 100:
            right_votes_text = right_votes_text + f", and {len(self.right_votes) - 100} more"
        return (
            f"**Final Result**: {len(self.left_votes)}-{len(self.right_votes)}\n"
            f"**Votes for {self.left_name}**: {left_votes_text}\n"
            f"**Votes for {self.right_name}**: {right_votes_text}"
        )

    async def update_votes_recorded(self, interaction: discord.Interaction):
        self.score_text_display.content = self.get_votes_recorded()
        await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())

    async def left_button_callback(self, interaction: discord.Interaction):
        if interaction.user.id not in self.left_votes:
            if interaction.user.id in self.right_votes:
                del self.right_votes[interaction.user.id]
                self.left_votes[interaction.user.id] = {"mention": interaction.user.mention}
                followup_title = "🔁 Vote Changed"
                followup_message = f"Changed your vote to {self.left_name}."
            else:
                self.left_votes[interaction.user.id] = {"mention": interaction.user.mention}
                followup_title = "🗳️ Vote Received"
                followup_message = f"Received your vote for {self.left_name}."
            await self.update_votes_recorded(interaction)
        else:
            followup_title = "🗳️ Vote Received"
            followup_message = f"You already voted for {self.left_name}. Use ❌ if you want to remove your vote."
            await interaction.response.defer()
        followup_embed = discord.Embed(
            title=followup_title,
            description=followup_message,
            color=discord.Color.blurple()
        )
        if self.followup_message:
            await self.followup_message.edit(embed=followup_embed)
        else:
            self.followup_message = await interaction.followup.send(embed=followup_embed, ephemeral=True)

    async def right_button_callback(self, interaction: discord.Interaction):
        if interaction.user.id not in self.right_votes:
            if interaction.user.id in self.left_votes:
                del self.left_votes[interaction.user.id]
                self.right_votes[interaction.user.id] = {"mention": interaction.user.mention}
                followup_title = "🔁 Vote Changed"
                followup_message = f"Changed your vote to {self.right_name}."
            else:
                self.right_votes[interaction.user.id] = {"mention": interaction.user.mention}
                followup_title = "🗳️ Vote Received"
                followup_message = f"Received your vote for {self.right_name}."
            await self.update_votes_recorded(interaction)
        else:
            followup_title = "🗳️ Vote Received"
            followup_message = f"You already voted for {self.right_name}.\nUse the ❌ button if you want to remove your vote."
            await interaction.response.defer()
        followup_embed = discord.Embed(
            title=followup_title,
            description=followup_message,
            color=discord.Color.blurple()
        )
        if self.followup_message:
            await self.followup_message.edit(embed=followup_embed)
        else:
            self.followup_message = await interaction.followup.send(embed=followup_embed, ephemeral=True)

    async def cancel_button_callback(self, interaction: discord.Interaction):
        if interaction.user.id in self.right_votes:
            del self.right_votes[interaction.user.id]
            followup_title = "❌ Vote Removed"
            followup_message = f"Removed your vote for {self.right_name}."
            await self.update_votes_recorded(interaction)
        elif interaction.user.id in self.left_votes:
            del self.left_votes[interaction.user.id]
            followup_title = "❌ Vote Removed"
            followup_message = f"Removed your vote for {self.left_name}."
            await self.update_votes_recorded(interaction)
        else:
            followup_title = "Nothing To Do"
            followup_message = f"You haven't voted yet, so there's no vote to remove."
            await interaction.response.defer()
        followup_embed = discord.Embed(
            title=followup_title,
            description=followup_message,
            color=discord.Color.blurple()
        )
        if self.followup_message:
            await self.followup_message.edit(embed=followup_embed)
        else:
            self.followup_message = await interaction.followup.send(embed=followup_embed, ephemeral=True)
