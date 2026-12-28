from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import discord
from aiohttp import ClientError
from discord import app_commands
from discord.ext import commands, tasks
from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from leonof.activity_log import log_activity
from leonof.collectible_media import COLLECTIBLE_UPLOAD_BUDGET, collectible_owner, load_collectible_image
from leonof.collectible_views import ShopBrowseButton
from leonof.collectibles import DEFAULT_UNIQUE_BADGE_EMOJI
from leonof.currency_db import DbCurrency, MAX_CURRENCY_BALANCE
from leonof.db import DbParticipation
from leonof.messages import ephemeral, message_view, role_ping_text
from leonof.scheduled_messages import parse_schedule_time
from leonof.util import LeonofGuildMember, logger


CURRENCY_PAUSED = "Your currency participation is off. Open Participation settings in `/dashboard` to turn it back on."


def amount_label(amount, settings):
    return f"{amount:,} {discord.utils.escape_markdown(settings['symbol'])}"


def payday_breakdown(amount, activity_bonus, settings, *, timed_bonuses=()):
    base_pay = amount_label(amount - activity_bonus, settings)
    bonus = amount_label(activity_bonus, settings)
    text = f"**Base pay:** {base_pay}\n**Activity bonus:** {bonus}"
    if timed_bonuses:
        timed_total = amount_label(sum(payment["amount"] for payment in timed_bonuses), settings)
        lines = [f"**Timed bonuses:** {timed_total}"]
        for payment in timed_bonuses[:10]:
            name = discord.utils.escape_markdown(payment["title"])
            lines.append(f"- {name}: {amount_label(payment['amount'], settings)}")
        if len(timed_bonuses) > 10:
            lines.append(f"- Plus {len(timed_bonuses) - 10} more in wallet history")
        text += "\n\n" + "\n".join(lines)
    return text


def payday_window(reset_hour, time_zone, now):
    zone = ZoneInfo(time_zone)
    today = datetime.combine(now.astimezone(zone).date(), time(reset_hour), tzinfo=zone)
    reset = today.astimezone(UTC)
    if now < reset:
        return (today - timedelta(days=1)).astimezone(UTC), reset
    return reset, (today + timedelta(days=1)).astimezone(UTC)


TIMED_BONUS_TITLE_LIMIT = 100
TIMED_BONUS_DESCRIPTION_LIMIT = 2000


def timed_bonus_time(value):
    local_time, zone_name = parse_schedule_time(value)
    zoned = local_time.replace(tzinfo=ZoneInfo(zone_name))
    if zoned.utcoffset() != zoned.replace(fold=1).utcoffset():
        raise ValueError("That local time falls in a clock change. Enter the time in UTC.")
    try:
        return zoned.astimezone(UTC)
    except OverflowError:
        raise ValueError("Enter a date that can be converted to UTC.") from None


def timed_bonus_status(bonus, now):
    if bonus["cancelled"]:
        return "Cancelled"
    if now < bonus["starts_at"]:
        return "Upcoming"
    if now >= bonus["ends_at"]:
        return "Ended"
    return "Open"


def timed_bonus_text(bonus, settings, *, role_ids=()):
    title = discord.utils.escape_markdown(bonus["title"])
    description = role_ping_text(bonus["description"], role_ids)
    return (
        f"### {title}\n{description}\n\n"
        f"**Payout:** {amount_label(bonus['amount'], settings)}\n"
        f"**Opens:** {discord.utils.format_dt(bonus['starts_at'], 'f')}\n"
        f"**Closes:** {discord.utils.format_dt(bonus['ends_at'], 'f')}"
    )


class TimedBonusButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"leonof:timed-bonus:(?P<guild>[0-9]{1,20}):(?P<bonus>[0-9]{1,19}|all)",
):
    def __init__(self, guild_id, bonus_id=None):
        self.guild_id = guild_id
        self.bonus_id = bonus_id
        suffix = "all" if bonus_id is None else str(bonus_id)
        super().__init__(discord.ui.Button(
            label="Timed bonuses" if bonus_id is None else "View bonus",
            style=discord.ButtonStyle.primary if bonus_id is not None else discord.ButtonStyle.secondary,
            custom_id=f"leonof:timed-bonus:{guild_id}:{suffix}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["guild"]), None if match["bonus"] == "all" else int(match["bonus"]))

    async def callback(self, interaction):
        panel = interaction.client.get_cog("Panel")
        if panel is None or interaction.guild_id != self.guild_id or not isinstance(interaction.user, discord.Member):
            await ephemeral(interaction, "Timed bonuses are unavailable here.")
            return
        await panel.open_panel(interaction, "timed_bonuses", bonus_id=self.bonus_id)


@dataclass(frozen=True)
class Purchase:
    item_id: int
    title: str
    price: int
    role_id: int | None
    balance: int
    completion_bonus: int = 0


@dataclass(frozen=True)
class PurchaseReceipt:
    item_id: int
    message: str


@dataclass(frozen=True)
class Gift:
    item_id: int
    transaction_id: int | None
    title: str
    recipient_id: int
    paid_prompt_id: int | None = None


@dataclass(frozen=True)
class CurrencyGift:
    recipient_id: int
    amount: int
    balance: int
    gift_id: UUID = field(default_factory=uuid4)


class Currency(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.add_dynamic_items(TimedBonusButton)
        self.retry_collectible_roles.start()

    async def cog_unload(self):
        self.bot.remove_dynamic_items(TimedBonusButton)
        self.retry_collectible_roles.cancel()

    @tasks.loop(seconds=30)
    async def retry_collectible_roles(self):
        try:
            cur = await self.bot.db.execute("SELECT guild_id, member_id, role_id FROM shop_role_updates")
            panel = self.bot.get_cog("Panel")
            for guild_id, member_id, role_id in await cur.fetchall():
                guild = self.bot.get_guild(guild_id)
                if guild is None or guild.unavailable:
                    continue
                if panel:
                    async with panel.guild_locks[guild_id]:
                        await self.reconcile_role(guild, member_id, role_id)
                else:
                    await self.reconcile_role(guild, member_id, role_id)
        except Error:
            logger.exception("Could not retry collectible roles")

    @retry_collectible_roles.before_loop
    async def wait_for_discord(self):
        await self.bot.wait_until_ready()

    def settings(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get("currency")
        return extension.settings if extension else {}

    def db(self, guild_id):
        return DbCurrency(self.bot.db, guild_id)

    async def require_participation(self, guild_id, member_id, *, other=False):
        if (await DbParticipation(self.bot.db, guild_id).get(member_id))["currency_paused"]:
            raise ValueError("That member is unavailable for currency transactions." if other else CURRENCY_PAUSED)

    async def ensure_wallet(self, member, db):
        await LeonofGuildMember(self.bot.db, member, member.guild).async_init()
        await db.create_wallet(member.id)

    async def announce_activity(
        self, member, amount, *, purchase=None, activity_bonus=0, series_bonus=None,
        timed_bonus_title=None, timed_bonuses=(), timed_bonus_granted=False,
    ):
        guild = member.guild
        settings = self.settings(guild.id)
        field = "payday_announcements_channel_id" if purchase is None else "shop_announcements_channel_id"
        channel_id = settings.get(field)
        if channel_id is None:
            return

        try:
            channel = guild.get_channel(channel_id) or await guild.fetch_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                raise ValueError("Choose a text or announcement channel.")
            value = amount_label(amount, settings)
            thumbnail = None
            browse = None
            if purchase is None:
                if timed_bonus_title is None:
                    text = (f"💰 {member.mention} collected their payday of **{value}**!\n\n"
                            f"{payday_breakdown(amount, activity_bonus, settings, timed_bonuses=timed_bonuses)}")
                else:
                    name = discord.utils.escape_markdown(timed_bonus_title)
                    if timed_bonus_granted:
                        text = f"💰 {member.mention} received **{value}** from **{name}**!"
                    else:
                        text = f"💰 {member.mention} claimed **{name}** for **{value}**!"
            else:
                items = await self.db(guild.id).items(member.id, owned_only=True, item_id=purchase.item_id)
                item = items[0] if items else {}
                title = discord.utils.escape_markdown(purchase.title)
                text = f"💸 {member.mention} bought **{title}** for {value}!"
                if series_bonus:
                    name, series, bonus = series_bonus
                    name = discord.utils.escape_markdown(name)
                    text += (f"\n\n{member.mention} completed **{name}**, series **{series}**."
                             f"\n**Completion bonus:** {amount_label(bonus, settings)}")
                if (collection := item.get("collection_key")) and item["series_number"] is not None:

                    browse = ShopBrowseButton.for_series(guild.id, collection, item["series_number"])
                if item and guild.me and channel.permissions_for(guild.me).attach_files:
                    try:
                        image = await load_collectible_image(
                            self.bot.media_dir, guild.id, item, collectible_owner(member), unique=item["unique_series"],
                            unique_emoji=settings.get("unique_badge_emoji", DEFAULT_UNIQUE_BADGE_EMOJI),
                            budget=min(guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET),
                        )
                        if isinstance(image, discord.File):
                            thumbnail = image
                    except Exception:
                        logger.exception(f"Could not render purchase artwork for item {purchase.item_id} in guild {guild.id}")
            view = message_view(text, thumbnail=thumbnail)
            if browse is not None:
                view.children[0].add_item(discord.ui.ActionRow(browse))
            await channel.send(view=view, file=thumbnail, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            logger.exception(f"Could not post a currency announcement to channel {channel_id} in guild {guild.id}")

    async def adjust_balance(self, guild, member_id, amount, adjustment_id, *, actor):
        settings = self.settings(guild.id)
        if not settings.get("enabled"):
            raise ValueError("Enable currency to adjust member wallets.")
        try:
            member = await guild.fetch_member(member_id)
        except discord.NotFound:
            raise ValueError("That member is no longer in this server.") from None

        db = self.db(guild.id)
        await self.ensure_wallet(member, db)
        try:
            balance = await db.adjust_balance(member.id, amount, adjustment_id)
        except UniqueViolation as error:
            if error.diag.constraint_name != "currency_transactions_adjustment_id":
                raise
            return "This adjustment was already applied."
        if balance is None:
            await self.require_participation(guild.id, member.id, other=True)
            current = (await db.wallet(member.id))["balance"]
            if current + amount < 0:
                raise ValueError("That member doesn’t have enough currency to remove that amount.")
            if current + amount > MAX_CURRENCY_BALANCE:
                raise ValueError("Adding that amount would exceed the wallet balance limit.")
            raise ValueError("The wallet was not adjusted. Check whether currency is enabled and try again.")

        value = amount_label(abs(amount), settings)
        change = f"Added **{value}** to {member.mention}’s wallet." if amount > 0 else (
            f"Removed **{value}** from {member.mention}’s wallet."
        )
        await log_activity(self.bot, guild, "currency",
                           f"{actor.mention} adjusted {member.mention}’s balance by {amount:+,} "
                           f"{discord.utils.escape_markdown(settings['symbol'])}. "
                           f"New balance: {amount_label(balance, settings)}.")
        return f"{change}\n**New balance:** {amount_label(balance, settings)}"

    async def claim_payday(self, member):
        settings = self.settings(member.guild.id)
        if not settings.get("enabled") or not settings["payday_amount"]:
            return "Payday is disabled in this server."
        db = self.db(member.guild.id)
        await self.ensure_wallet(member, db)
        hour, zone = settings["payday_reset_hour"], settings["payday_time_zone"]
        starts_at, ends_at = payday_window(hour, zone, discord.utils.utcnow())
        previous_start, _ = payday_window(hour, zone, starts_at - timedelta(microseconds=1))
        payment = await db.payday(member.id, hour, zone, previous_start, starts_at, ends_at)
        if payment is not None:
            amount, bonus, balance, timed_bonuses = payment
            timed_amount = sum(payment["amount"] for payment in timed_bonuses)
            activity = f"{member.mention} claimed payday of {amount_label(amount, settings)}."
            if timed_bonuses:
                activity += f" Timed bonuses paid {amount_label(timed_amount, settings)}."
            await log_activity(self.bot, member.guild, "currency", activity)
            await self.announce_activity(member, amount, activity_bonus=bonus, timed_bonuses=timed_bonuses)
            result = f"💰 Payday claimed. Your wallet received **{amount_label(amount + timed_amount, settings)}**."
            breakdown = payday_breakdown(amount, bonus, settings, timed_bonuses=timed_bonuses)
            return (f"{result}\n\n{breakdown}"
                    f"\n\n**Wallet balance:** {amount_label(balance, settings)}")
        if (await DbParticipation(self.bot.db, member.guild.id).get(member.id))["currency_paused"]:
            return CURRENCY_PAUSED
        wallet = await db.wallet(member.id)
        settings = self.settings(member.guild.id)
        if not settings.get("enabled") or not settings["payday_amount"]:
            return "Payday is disabled in this server."
        starts_at, ends_at = payday_window(settings["payday_reset_hour"], settings["payday_time_zone"], discord.utils.utcnow())
        if wallet["last_payday"] is not None and wallet["last_payday"] >= starts_at:
            return (f"💰 You can claim your next payday {discord.utils.format_dt(ends_at, 'R')}.\n\n"
                    f"**Wallet balance:** {amount_label(wallet['balance'], settings)}")
        return "Payday availability changed. Check your wallet and try again."

    @app_commands.command(name="payday", description="Claim your server's currency allowance")
    @app_commands.guild_only()
    async def payday(self, interaction: discord.Interaction):
        await self.respond_to_payday(interaction)

    async def respond_to_payday(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.claim_payday(interaction.user)
        view = message_view(result)
        if interaction.guild_id is not None and self.settings(interaction.guild_id).get("enabled"):
            view.children[0].add_item(discord.ui.ActionRow(TimedBonusButton(interaction.guild_id)))
        await interaction.edit_original_response(view=view, allowed_mentions=discord.AllowedMentions.none())

    async def claim_timed_bonus(self, member, bonus_id):
        try:
            return await self._pay_timed_bonus(member, bonus_id)
        except ValueError as error:
            return str(error)

    async def grant_timed_bonus(self, guild, bonus_id, member_id, amount, *, actor):
        try:
            member = await guild.fetch_member(member_id)
        except discord.NotFound:
            raise ValueError("That member is no longer in this server.") from None
        return await self._pay_timed_bonus(member, bonus_id, actor=actor, grant_amount=amount)

    async def _pay_timed_bonus(self, member, bonus_id, *, actor=None, grant_amount=None):
        if not isinstance(member, discord.Member) or member.bot:
            raise ValueError("Only members of this server can claim timed bonuses.")
        guild = member.guild
        settings = self.settings(guild.id)
        if not settings.get("enabled"):
            raise ValueError("Currency is disabled in this server.")

        db = self.db(guild.id)
        await self.ensure_wallet(member, db)
        payment = await db.claim_timed_bonus(bonus_id, member.id, grant_amount=grant_amount)
        if payment is not None:
            amount, balance, bonus_title = payment
            name = discord.utils.escape_markdown(bonus_title)
            value = amount_label(amount, settings)
            if actor is None:
                activity = f"{member.mention} claimed {name} for {value}."
                receipt = f"Claimed **{name}** for **{value}**."
            else:
                activity = f"{actor.mention} granted {name} ({value}) to {member.mention}."
                receipt = f"Granted **{value}** to {member.mention} for **{name}**."
            await log_activity(self.bot, guild, "currency", activity)
            await self.announce_activity(
                member, amount, timed_bonus_title=bonus_title, timed_bonus_granted=actor is not None,
            )
            return f"{receipt}\n**Wallet balance:** {amount_label(balance, settings)}"

        await self.require_participation(guild.id, member.id, other=actor is not None)
        bonus = await db.timed_bonus(bonus_id, member.id)
        if bonus is None:
            raise ValueError("This bonus is unavailable.")
        if bonus["claimed"]:
            raise ValueError("You’ve already claimed this bonus." if actor is None
                             else "That member has already received this bonus.")
        state = timed_bonus_status(bonus, discord.utils.utcnow())
        if state == "Cancelled":
            raise ValueError("This bonus was cancelled.")
        if grant_amount is None:
            if state == "Upcoming":
                raise ValueError(f"This bonus opens {discord.utils.format_dt(bonus['starts_at'], 'R')}.")
            if state == "Ended":
                raise ValueError("This bonus has ended.")
        elif bonus["amount"] != grant_amount:
            raise ValueError("The payout changed. Select the member again to review the new amount.")
        wallet = await db.wallet(member.id)
        if wallet["balance"] > MAX_CURRENCY_BALANCE - bonus["amount"]:
            owner = "your" if actor is None else "the member’s"
            raise ValueError(f"This payout would exceed {owner} wallet balance limit.")
        raise ValueError("The bonus could not be paid. Check its current availability and try again.")

    async def revert_claim(self, guild, member_id, claim_id, *, actor, bonus_id=None):
        try:
            member = await guild.fetch_member(member_id)
        except discord.NotFound:
            raise ValueError("That member is no longer in this server.") from None

        db = self.db(guild.id)
        result = (await db.revert_payday(member_id, claim_id) if bonus_id is None
                  else await db.revert_timed_bonus(bonus_id, member_id, claim_id))
        if result is None:
            raise ValueError("That claim has changed. Choose the member again to review their latest claim.")
        amount, balance, payout_title = result
        if balance is None:
            raise ValueError("That member’s wallet does not have enough currency to return the original payout.")

        settings = self.settings(guild.id)
        name = discord.utils.escape_markdown(payout_title)
        value = amount_label(amount, settings)
        await log_activity(self.bot, guild, "currency",
                           f"{actor.mention} reverted {member.mention}’s claim for {name} and recovered {value}.")
        return (f"Reverted {member.mention}’s claim for **{name}** and removed **{value}**.\n"
                f"**Wallet balance:** {amount_label(balance, settings)}")

    async def purchase_quote(self, member, item_id):
        guild_id = member.guild.id
        if not self.settings(guild_id).get("enabled"):
            raise ValueError("The shop is disabled in this server.")
        await self.require_participation(guild_id, member.id)
        db = self.db(guild_id)
        items = await db.items(member.id, item_id=item_id)
        if not items or not items[0]["listed"]:
            raise ValueError("This collectible is no longer listed.")
        item = items[0]
        if item["owned"]:
            raise ValueError("You already own this collectible.")
        if item["sold"]:
            raise ValueError("This unique collectible already has an owner.")
        balance = (await db.wallet(member.id))["balance"]
        if balance < item["price"]:
            raise ValueError("You don’t have enough currency for this collectible.")
        completion_bonus = 0
        if item["collection_key"] and not item["unique_series"]:
            _, owned, total, _, bonus, paid = await db.series_progress(
                member.id, item["collection_key"], item["series_number"],
            )
            if not paid and owned + 1 == total and balance - item["price"] + bonus <= MAX_CURRENCY_BALANCE:
                completion_bonus = bonus
        return Purchase(item_id, item["title"], item["price"], item["role_id"], balance, completion_bonus)

    async def confirm_purchase(self, member, quote):
        guild_id = member.guild.id
        db = self.db(guild_id)
        await self.ensure_wallet(member, db)
        try:
            receipt = await db.purchase(
                member.id, quote.item_id, quote.price, quote.role_id, quote.balance, quote.title,
            )
        except UniqueViolation:
            receipt = None
        except ForeignKeyViolation as error:
            if error.diag.constraint_name not in {
                "currency_transactions_guild_id_item_id_fkey", "shop_purchases_guild_id_item_id_fkey",
            }:
                raise
            receipt = None
        if receipt is None:
            await self.require_participation(guild_id, member.id)
            raise ValueError("Your wallet or the listing changed. Review a new purchase preview before confirming.")
        transaction_id, joined_battles = receipt
        title = discord.utils.escape_markdown(quote.title)
        settings = self.settings(guild_id)
        value = amount_label(quote.price, settings)
        series_bonus = await db.series_bonus_for_purchase(member.id, transaction_id)
        await log_activity(self.bot, member.guild, "collectibles", f"{member.mention} bought {title} for {value}.")
        await self.announce_activity(member, quote.price, purchase=quote, series_bonus=series_bonus)
        status = f"Added **{title}** to your collection."
        if joined_battles:
            status += "\n\nYou’re opted in to collectible battles. You can leave from **My collection**."
        if series_bonus:
            name, series, bonus = series_bonus
            value = amount_label(bonus, settings)
            status += (f"\n\nYou completed **{discord.utils.escape_markdown(name)}**, series **{series}**."
                       f"\n**Completion bonus:** {value}")
            await log_activity(self.bot, member.guild, "collectibles",
                               f"{member.mention} earned {value} for completing {name}, series {series}.")
        if quote.role_id is not None and not await self.deliver_role(member, quote.item_id):
            status += "\n\nYou can retry the role grant from your collection."
        return PurchaseReceipt(quote.item_id, status)

    async def deliver_role(self, member, item_id):
        db = self.db(member.guild.id)
        role_id = await db.purchased_role(member.id, item_id)
        if role_id is None:
            return True
        return await self.reconcile_role(member.guild, member.id, role_id, member=member)

    async def reconcile_role(self, guild, member_id, role_id, *, member=None):
        if role_id is None:
            return True
        db = self.db(guild.id)
        role = guild.get_role(role_id)
        if role and await db.role_used_elsewhere(role_id):
            return False
        try:
            if role:
                member = member or guild.get_member(member_id) or await guild.fetch_member(member_id)
                had_role = role in member.roles
                if await db.owns_role(member_id, role_id):
                    await member.add_roles(role)
                    if not had_role:
                        await log_activity(self.bot, guild, "collectibles", f"Granted {role.mention} to {member.mention}.")
                else:
                    await member.remove_roles(role)
                    if had_role:
                        await log_activity(self.bot, guild, "collectibles", f"Removed {role.mention} from {member.mention}.")
        except discord.NotFound:
            pass  # A member or role that left the server has no role to reconcile.
        except (discord.HTTPException, ClientError, TimeoutError):
            logger.warning(f"Could not reconcile collectible role {role_id} for member {member_id} in guild {guild.id}")
            return False
        await db.complete_role(member_id, role_id)
        return True

    async def gift_recipient(self, member, recipient_id):
        try:
            recipient = await member.guild.fetch_member(recipient_id)
        except discord.NotFound:
            raise ValueError("Choose a member of this server.") from None
        if recipient.id == member.id or recipient.bot or recipient.system:
            raise ValueError("Choose another member to receive the gift.")
        return recipient

    async def currency_gift_quote(self, member, recipient_id, amount):
        guild_id = member.guild.id
        if not self.settings(guild_id).get("enabled"):
            raise ValueError("Currency is disabled in this server.")
        recipient = await self.gift_recipient(member, recipient_id)
        await self.require_participation(guild_id, member.id)
        await self.require_participation(guild_id, recipient.id, other=True)
        balance = (await self.db(guild_id).wallet(member.id))["balance"]
        if amount > balance:
            raise ValueError("You don’t have enough currency for this gift.")
        return CurrencyGift(recipient.id, amount, balance)

    async def confirm_currency_gift(self, member, quote):
        guild_id = member.guild.id
        settings = self.settings(guild_id)
        if not settings.get("enabled"):
            raise ValueError("Currency is disabled in this server.")
        recipient = await self.gift_recipient(member, quote.recipient_id)
        db = self.db(guild_id)
        await self.ensure_wallet(recipient, db)
        try:
            sent = await db.gift(member.id, recipient.id, quote.amount, quote.balance, quote.gift_id)
        except UniqueViolation as error:
            if error.diag.constraint_name != "currency_transactions_gift_direction":
                raise
            return "This gift was already sent."
        if not sent:
            await self.require_participation(guild_id, member.id)
            await self.require_participation(guild_id, recipient.id, other=True)
            raise ValueError("The gift could not be sent. Check the wallet and review a new preview before confirming.")
        await log_activity(self.bot, member.guild, "currency",
                           f"{member.mention} gave {amount_label(quote.amount, settings)} to {recipient.mention}.")
        return f"Gifted **{amount_label(quote.amount, settings)}** to {recipient.mention}."

    async def gift_quote(self, member, item_id, recipient_id):
        if not self.settings(member.guild.id).get("enabled"):
            raise ValueError("Currency and shop are disabled in this server.")
        recipient = await self.gift_recipient(member, recipient_id)
        await self.require_participation(member.guild.id, member.id)
        await self.require_participation(member.guild.id, recipient.id, other=True)
        purchases = await self.db(member.guild.id).removable_collectibles(member.id)
        for purchase in purchases:
            if purchase["item_id"] == item_id and purchase["unique_copy"]:
                return Gift(item_id, purchase["transaction_id"], purchase["title"],
                            recipient.id, purchase["paid_prompt_id"])
        raise ValueError("Choose a unique collectible you still own.")

    async def confirm_gift(self, member, quote):
        if not self.settings(member.guild.id).get("enabled"):
            raise ValueError("Currency and shop are disabled in this server.")
        recipient = await self.gift_recipient(member, quote.recipient_id)
        db = self.db(member.guild.id)
        await self.ensure_wallet(recipient, db)
        moved = await db.gift_purchase(
            member.id, recipient.id, quote.item_id, quote.transaction_id, paid_prompt_id=quote.paid_prompt_id,
        )
        if moved is None:
            await self.require_participation(member.guild.id, member.id)
            await self.require_participation(member.guild.id, recipient.id, other=True)
            raise ValueError("This collectible changed. Open your collection and review the gift again.")
        (role_id,) = moved
        title = discord.utils.escape_markdown(quote.title)
        await log_activity(self.bot, member.guild, "collectibles", f"{member.mention} gave {title} to {recipient.mention}.")
        sender_done = await self.reconcile_role(member.guild, member.id, role_id, member=member)
        recipient_done = await self.reconcile_role(member.guild, recipient.id, role_id, member=recipient)
        status = f"Gifted **{title}** to {recipient.mention}."
        if not (sender_done and recipient_done):
            status += " Leonof will retry the Discord role changes."
        return status


async def setup(bot):
    await bot.add_cog(Currency(bot))
