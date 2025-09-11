import discord
import io
import json

from datetime import date, datetime
from discord.ext import commands
from leonof.db import DbCatalog, DbGamesLorStandings
from leonof.util import make_ordinal


class Catalog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.name = "catalog"

    # Listeners

    # Commands

    @commands.hybrid_group(
        name="catalog",
        with_app_command=True,
        description="Configures catalog"
    )
    async def catalog(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    # /catalog enabled

    @commands.has_guild_permissions(administrator=True)
    @catalog.command(name="enabled")
    async def catalog_enabled(self, ctx, enabled: bool):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        await ext_settings.set("enabled", True if enabled else False)
        await ctx.send("Catalog enabled." if enabled else "Catalog disabled.", ephemeral=True)

    # /catalog profile

    @catalog.group(name="profile")
    async def catalog_profile(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="add")
    async def catalog_profile_add(self, ctx, name: str, dob: str, birthplace: str, avatar: discord.Attachment):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)

        profile = await db_catalog.read(name=name)
        if profile:
            await ctx.send("{name} already exists in the catalog.", ephemeral=True)
        else:
            dob_date = datetime.strptime(dob, '%Y-%m-%d').date()
            await db_catalog.create(name=name, dob=dob_date, birthplace=birthplace, avatar_url=avatar.url)

            embed = discord.Embed(
                title="Profile Added",
                description=f"{name} was added to the catalog.",
                color=discord.Color.blurple()
            )
            embed.set_thumbnail(url=avatar.url)
            await ctx.send(embed=embed)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="update_metadata")
    @discord.app_commands.choices(
        field=[
            discord.app_commands.Choice(name="DOB", value="dob"),
            discord.app_commands.Choice(name="Birthplace", value="birthplace")
        ]
    )
    async def catalog_profile_update_metadata(self, ctx, name: str, field: discord.app_commands.Choice[str], value: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)

        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            await db_catalog.update(name=name, field=field.value, value=value)
            embed = discord.Embed(
                title="Profile Updated",
                description=f"{field.name} was updated to {value} for {name}.",
                color=discord.Color.blurple()
            )
            embed.set_thumbnail(url=profile["avatar_url"])
            await ctx.send(embed=embed)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="update_avatar")
    async def catalog_profile_update_avatar(self, ctx, name: str, avatar: discord.Attachment):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)
        
        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            await db_catalog.update(name=name, field="avatar_url", value=avatar.url)
            embed = discord.Embed(
                title="Avatar Updated",
                description=f"{name}’s avatar was updated.",
                color=discord.Color.blurple()
            )
            embed.set_thumbnail(url=avatar.url)
            await ctx.send(embed=embed)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="update_name")
    async def catalog_profile_update_name(self, ctx, name: str, new_name: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)
        
        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            await db_catalog.update(name=name, field="name", value=new_name)
            embed = discord.Embed(
                title="Name Updated",
                description=f"{name}’s name was updated to {new_name}.",
                color=discord.Color.blurple()
            )
            embed.set_thumbnail(url=profile["avatar_url"])
            await ctx.send(embed=embed)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="remove")
    async def catalog_profile_remove(self, ctx, name: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)

        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            await db_catalog.delete(name=name)

            embed = discord.Embed(
                title="Profile Removed",
                description=f"{name} was removed from the catalog.",
                color=discord.Color.blurple()
            )
            await ctx.send(embed=embed)

    @commands.has_guild_permissions(administrator=True)
    @catalog_profile.command(name="show")
    async def catalog_profile_show(self, ctx, name: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        games_settings = self.bot.guild_settings[ctx.guild.id]["games"].settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)
        profile = await db_catalog.read(name=name)
        if profile:
            embed = discord.Embed(
                title=profile["name"],
                color=discord.Color.blurple()
            )
            embed.set_thumbnail(url=profile["avatar_url"])
            if profile["dob"]:
                today = date.today()
                age = today.year - profile["dob"].year - ((today.month, today.day) < (profile["dob"].month, profile["dob"].day))
                embed.add_field(
                    name="Age",
                    value=age
                )
                birthday_month = profile["dob"].strftime("%B")
                birthday_day = make_ordinal(profile["dob"].day)
                embed.add_field(
                    name="Birthday",
                    value=f"{birthday_month} {birthday_day}"
                )
            if profile["birthplace"]:
                embed.add_field(
                    name="Birthplace",
                    value=profile["birthplace"]
                )
            if profile["socials"]:
                social_field_values = []
                for platform, handles in sorted(profile["socials"].items()):
                    for handle in sorted(handles):
                        if platform.lower() == "instagram":
                            emoji = discord.utils.get(ctx.guild.emojis, name="instagram")
                            if not emoji:
                                emoji = "🤳"
                            social_field_values.append(f"{emoji} [{handle}](https://www.instagram.com/{handle}/)")
                        elif platform.lower() == "tiktok":
                            emoji = discord.utils.get(ctx.guild.emojis, name="tiktok")
                            if not emoji:
                                emoji = "💃"
                            social_field_values.append(f"{emoji} [{handle}](https://www.tiktok.com/@{handle}/)")
                        else:
                            social_field_values.append(f"`{handle}` ({platform})")
                embed.add_field(
                    name="Social Media",
                    value="\n".join(social_field_values),
                    inline=False
                )
            if games_settings["enabled"]:
                game_embed_lines = []
                db_lor_standings = DbGamesLorStandings(self.bot.db, ctx.guild.id)
                lor_standings = await db_lor_standings.read(profile_id=profile["profile_id"])
                if lor_standings:
                    wins = lor_standings["wins"]
                    losses = lor_standings["losses"]
                    draws = lor_standings["draws"]
                else:
                    wins = 0
                    losses = 0
                    draws = 0
                game_embed_lines.append(
                    f"**⬅️ Left or Right ➡️**: "
                    f"{wins} {'Wins' if wins != 1 else 'Win'}, "
                    f"{losses} {'Losses' if losses != 1 else 'Loss'}, "
                    f"{draws} {'Draws' if draws != 1 else 'Draw'}"
                )
                embed.add_field(
                    name="Game Records",
                    value="\n".join(game_embed_lines),
                    inline=False
                )

            await ctx.send(embed=embed)
        else:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)

    # /catalog socials add|remove

    @catalog.group(name="socials")
    async def catalog_socials(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @catalog_socials.command(name="add")
    @discord.app_commands.choices(
        platform=[
            discord.app_commands.Choice(name="Instagram", value="instagram"),
            discord.app_commands.Choice(name="TikTok", value="tiktok")
        ]
    )
    async def catalog_socials_add(self, ctx, name: str, platform: discord.app_commands.Choice[str], handle: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)

        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            socials = profile["socials"]
            if platform.value not in socials:
                socials[platform.value] = []
            if handle not in socials[platform.value]:
                socials[platform.value].append(handle)
                await db_catalog.update_socials(name=name, socials=socials)
                embed = discord.Embed(
                    title="Social Media Added",
                    description=f"{platform.name} handle {handle} was added to {name}.",
                    color=discord.Color.blurple()
                )
            else:
                embed = discord.Embed(
                    title="Social Media Already Exists",
                    description=f"{platform.name} handle {handle} already exists for {name}.",
                    color=discord.Color.blurple()
                )
            embed.set_thumbnail(url=profile["avatar_url"])
            await ctx.send(embed=embed)
                

    @commands.has_guild_permissions(administrator=True)
    @catalog_socials.command(name="remove")
    @discord.app_commands.choices(
        platform=[
            discord.app_commands.Choice(name="Instagram", value="instagram"),
            discord.app_commands.Choice(name="TikTok", value="tiktok")
        ]
    )
    async def catalog_socials_remove(self, ctx, name: str, platform: discord.app_commands.Choice[str], handle: str):
        ext_settings = self.bot.guild_settings[ctx.guild.id][self.name]
        settings = ext_settings.settings
        db_catalog = DbCatalog(self.bot.db, ctx.guild.id)

        profile = await db_catalog.read(name=name)
        if not profile:
            await ctx.send("Couldn't find {name} in the catalog.", ephemeral=True)
        else:
            socials = profile["socials"]
            if platform.value not in socials:
                await ctx.send("There are no {platform.name} handles for {name}.")
            else:
                if handle in socials[platform.value]:
                    socials[platform.value].remove(handle)
                    await db_catalog.update_socials(name=name, socials=socials)
                    embed = discord.Embed(
                        title="Social Media Removed",
                        description=f"{platform.name} handle {handle} was removed from {name}.",
                        color=discord.Color.blurple()
                    )
                else:
                    embed = discord.Embed(
                        title="Social Media Not Found",
                        description=f"Couldn't find {platform.name} handle {handle} for {name}.",
                        color=discord.Color.blurple()
                    )
            embed.set_thumbnail(url=profile["avatar_url"])
            await ctx.send(embed=embed)

    # /catalog settings

    @catalog.group(name="settings")
    async def catalog_settings(self, ctx):
        if not ctx.invoked_subcommand:
            await ctx.send("Invalid subcommand!", ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @catalog_settings.command(name="show")
    async def catalog_settings_show(self, ctx):
        settings = self.bot.guild_settings[ctx.guild.id][self.name].settings
        settings_dict = {k: settings[k] for k in settings.keys()}
        del settings_dict["guild_id"]  # No need to show guild ID
        settings_json = json.dumps(settings_dict, indent=4, default=str)
        settings_io = io.BytesIO(settings_json.encode())
        settings_file = discord.File(settings_io, filename="catalog_settings.json")
        await ctx.send(file=settings_file, ephemeral=True)

    @commands.has_guild_permissions(administrator=True)
    @catalog_settings.command(name="import")
    async def catalog_settings_import(self, ctx, json: str):
        await ctx.send(f"Not implemented yet.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Catalog(bot))
