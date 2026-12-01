import bisect

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands
from psycopg.errors import UniqueViolation

from leonof.cogs.reputation import earned_role_ids, level_points
from leonof.currency_db import DbCurrency, POINT_COLUMNS
from leonof.db import DbReputationPoints
from leonof.messages import message_view
from leonof.util import LeonofGuildMember, logger


def amount_label(amount, settings):
    return f"{amount:,} {discord.utils.escape_markdown(settings['symbol'])}"


def payday_window(reset_hour, time_zone, now):
    zone = ZoneInfo(time_zone)
    today = datetime.combine(now.astimezone(zone).date(), time(reset_hour), tzinfo=zone)
    reset = today.astimezone(UTC)
    if now < reset:
        return (today - timedelta(days=1)).astimezone(UTC), reset
    return reset, (today + timedelta(days=1)).astimezone(UTC)


@dataclass(frozen=True)
class Exchange:
    source: str
    points: int
    rate: int
    units: int
    currency: str
    old_level: int
    new_level: int
    lost_roles: tuple[int, ...]
    exchange_id: UUID = field(default_factory=uuid4, compare=False)


class Currency(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def settings(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get("currency")
        return extension.settings if extension else {}

    def db(self, guild_id):
        return DbCurrency(self.bot.db, guild_id)

    async def ensure_wallet(self, member, db):
        await LeonofGuildMember(self.bot.db, member, member.guild).async_init()
        await db.create_wallet(member.id)

    async def claim_payday(self, member):
        settings = self.settings(member.guild.id)
        if not settings.get("enabled") or not settings["payday_amount"]:
            return "Payday is disabled in this server."
        db = self.db(member.guild.id)
        await self.ensure_wallet(member, db)
        hour, zone = settings["payday_reset_hour"], settings["payday_time_zone"]
        starts_at, ends_at = payday_window(hour, zone, discord.utils.utcnow())
        amount = await db.payday(member.id, hour, zone, starts_at, ends_at)
        if amount is not None:
            return f"Payday claimed. Your wallet received **{amount_label(amount, settings)}**."
        wallet = await db.wallet(member.id)
        settings = self.settings(member.guild.id)
        if not settings.get("enabled") or not settings["payday_amount"]:
            return "Payday is disabled in this server."
        starts_at, ends_at = payday_window(settings["payday_reset_hour"], settings["payday_time_zone"], discord.utils.utcnow())
        if wallet["last_payday"] is not None and wallet["last_payday"] >= starts_at:
            return f"You can claim your next payday {discord.utils.format_dt(ends_at, 'R')}."
        return "Payday availability changed. Check your wallet and try again."

    @app_commands.command(name="payday", description="Claim your server's currency allowance")
    @app_commands.guild_only()
    async def payday(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        result = await self.claim_payday(interaction.user)
        await interaction.edit_original_response(view=message_view(result), allowed_mentions=discord.AllowedMentions.none())

    async def exchange_quote(self, member, source, points):
        guild_id = member.guild.id
        currency = self.settings(guild_id)
        if not currency.get("enabled"):
            raise ValueError("Currency is disabled in this server.")
        reputation = self.bot.get_cog("Reputation")
        settings = reputation.settings_for(guild_id) if reputation else {}
        if not settings:
            raise ValueError("Points are unavailable in this server.")
        if source not in POINT_COLUMNS:
            raise ValueError("Choose reputation or activity points.")
        rate = currency["points_per_currency"]
        units, remainder = divmod(points, rate)
        if units <= 0 or remainder:
            raise ValueError(f"Enter a positive multiple of {rate:,} points.")
        row = await DbReputationPoints(self.bot.db, guild_id).read(member.id)
        row = row or {"points_received": 0, "activity_points": 0}
        column = POINT_COLUMNS[source]
        available = row[column] or 0
        if source == "reputation":
            available -= await self.db(guild_id).pending_reputation(member.id)
        if points > available:
            raise ValueError(f"You have {max(0, available):,} {source} points available to exchange.")
        new_points = {**row, column: row[column] - points}
        thresholds = settings["levels"]
        before = bisect.bisect(thresholds, level_points(settings, row))
        after = bisect.bisect(thresholds, level_points(settings, new_points))
        earned = earned_role_ids(settings, after)
        lost = tuple(sorted(
            role.id for role in member.roles if str(role.id) in settings["roles"] and str(role.id) not in earned
        ))
        return Exchange(source, points, rate, units, amount_label(units, currency), before, after, lost)

    async def confirm_exchange(self, member, quote):
        guild_id = member.guild.id
        reputation = self.bot.get_cog("Reputation")
        user = reputation.points_user(reputation.settings_for(guild_id), member)
        async with user.lock:
            current = await self.exchange_quote(member, quote.source, quote.points)
            if current != quote:
                raise ValueError("Your exchange has changed. Review a new preview before confirming.")
            await user.read_points()
            db = self.db(guild_id)
            await self.ensure_wallet(member, db)
            if not await db.exchange(member.id, quote.source, quote.points, quote.units, quote.rate, quote.exchange_id):
                raise ValueError("Your exchange has changed. Review a new preview before confirming.")
            await user.refresh_progress()
        return f"Exchanged {quote.points:,} {quote.source} points for **{quote.currency}**."

    async def buy(self, member, item):
        guild_id = member.guild.id
        db = self.db(guild_id)
        await self.ensure_wallet(member, db)
        try:
            bought = await db.purchase(member.id, item["item_id"], item["price"], item["role_id"])
        except UniqueViolation:
            bought = False
        if not bought:
            raise ValueError("You already own this item, the listing changed, or you don’t have enough currency.")
        title = discord.utils.escape_markdown(item["title"])
        if item["role_id"] is not None and not await self.deliver_role(member, item["item_id"]):
            return f"Added **{title}** to your collection. You can retry the role grant from your collection."
        return f"Added **{title}** to your collection."

    async def deliver_role(self, member, item_id):
        db = self.db(member.guild.id)
        role_id = await db.purchased_role(member.id, item_id)
        if role_id is None:
            return True
        role = member.guild.get_role(role_id)
        if role is None:
            return False
        if role not in member.roles:
            try:
                await member.add_roles(role)
            except discord.HTTPException:
                logger.warning(f"Could not grant purchased role {role_id} in guild {member.guild.id}")
                return False
        await db.complete_role(member.id, item_id)
        return True


async def setup(bot):
    await bot.add_cog(Currency(bot))
