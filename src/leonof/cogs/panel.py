import asyncio
import bisect
import io
import re

from calendar import day_name
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from aiohttp import ClientError
from discord import app_commands, ui
from discord.ext import commands
from psycopg import Error
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from leonof.activity_log import LOG_FEATURES, log_activity, log_channel, log_ping_role
from leonof.battles import (
    BATTLE_COLLECTIONS_LIMIT, MAX_BATTLE_DAYS, BattleVoteButton, Battles,
    battle_channel, battle_collection_keys, battle_collections, battle_item, battle_schedule_changes,
)
from leonof.cogs.currency import (
    CURRENCY_PAUSED, TIMED_BONUS_DESCRIPTION_LIMIT, TIMED_BONUS_TITLE_LIMIT, CurrencyGift, Gift, Purchase,
    PurchaseReceipt, TimedBonusButton, amount_label, payday_window, timed_bonus_status, timed_bonus_text,
    timed_bonus_time,
)
from leonof.cogs.moderation import (
    ACTIONS, MAX_LIMIT, MAX_REACTION_WINDOW_MINUTES, MAX_TIMEOUT_MINUTES, MAX_WINDOW_SECONDS,
    MODERATION_LIST_LIMIT, WARNING_NOTE_LIMIT, moderation_list_fits, parse_link_rules,
)
from leonof.cogs.reputation import level_points
from leonof.cogs.welcome import DEFAULT_WELCOME_MESSAGE, WELCOME_MESSAGE_LIMIT, welcome_text
from leonof.collectible_import import MAX_IMPORT_BYTES, read_collectible_zip
from leonof.collectible_media import (
    COLLECTIBLE_UPLOAD_BUDGET, IMAGE_EXTENSIONS, collectible_original, collectible_owner,
    load_collectible_image, load_series_preview,
    load_shop_series_preview, save_collectible_media,
)
from leonof.collectible_views import (
    SHOP_SERIES_LABEL, CollectibleArtworkButton, ShopBrowseButton, collectible_post_view, collectible_text,
)
from leonof.collectibles import (
    DEFAULT_UNIQUE_BADGE_EMOJI, HORIZONTAL_ALIGNMENT, MAX_GLOSS_INTENSITY, MAX_ROTATION_DEGREES, MAX_TILT_DEGREES,
    SERIES_FAN_LIMIT, SERIES_PREVIEW_LIMIT, VERTICAL_ALIGNMENT, collectible_id, supports_badge_emoji,
)
from leonof.currency_db import DbCurrency, MAX_CURRENCY_BALANCE, PAYDAY_ACTIVITY_BONUS
from leonof.db import DbDashboardHelp, DbParticipation, DbReactionRolesGroups, DbReputationPoints
from leonof.media import delete_media, save_media
from leonof.emojis import matching_emoji, parse_unicode_emoji
from leonof.messages import (
    ACTIVITY_CHANNEL_TYPES, ephemeral, extract_role_pings, media_urls, message_from_link, message_view,
    role_ping_mentions, role_ping_text,
)
from leonof.milestones import MilestoneButton, level_notice
from leonof.paid_prompts import (
    PROMPT_REQUIREMENTS, PROMPT_TITLE_LIMIT, PaidPrompts, prompt_channel, prompt_details, prompt_post,
)
from leonof.scheduled_messages import (
    FREQUENCIES, SKIPPED_WHILE_DISABLED, ScheduledMessages, delivery_channel, next_send, parse_schedule_time,
    scheduled_enabled_settings,
)
from leonof.settings_transfer import (
    DASHBOARD_HELP_LIMIT,
    FEATURES as TRANSFER_FEATURES,
    MAX_SETTINGS_BYTES,
    apply_settings,
    dashboard_help_body,
    export_settings,
    preview_settings,
    read_settings,
    time_of_day,
)
from leonof.showcase import (
    MAX_REMINDER_HOURS, Showcase, showcase_rewards, showcase_rules_view, showcase_schedule_label, voting_emoji_key,
    winner_view,
)
from leonof.util import logger


PAGES = {
    "home": "Dashboard",
    "participation": "Participation settings",
    "help": "Help! What is all this?",
    "dashboard_help": "Dashboard help",
    "points": "Member points",
    "leaderboard": "Leaderboard",
    "rules": "Point rules",
    "wallet": "My wallet",
    "timed_bonuses": "Timed bonuses",
    "shop": "Shop",
    "collection": "My collection",
    "battle_cards": "Battle cards",
    "battle_results": "Battle results",
    "milestone": "Milestone",
    "status": "Ping bot",
    "settings": "Admin dashboard",
    "features": "Feature switches",
    "welcome": "Welcome messages",
    "points_settings": "Points",
    "reputation": "Reputation reactions",
    "point_rules_preview": "Point rules",
    "activity": "Activity awards",
    "leveling": "Levels and roles",
    "announcements": "Reputation announcements",
    "point_tools": "Member point adjustments",
    "reaction_roles": "Reaction roles",
    "reaction_groups": "Reaction role groups",
    "reaction_group_create": "Create reaction role group",
    "reaction_posts": "Reaction role posts",
    "reaction_post_edit": "Edit reaction role post",
    "currency_settings": "Currency and shop",
    "currency": "Currency settings",
    "payday_revert": "Revert payday",
    "manage_bonuses": "Timed bonuses",
    "wallet_tools": "Adjust currency",
    "manage_shop": "Manage shop",
    "manage_collections": "Manage collections",
    "battles": "Collectible battles",
    "scheduled_messages": "Scheduled messages",
    "scheduled_message": "Scheduled message",
    "paid_prompts": "Paid prompts",
    "paid_prompt": "Manage prompt",
    "prompts": "Paid prompts",
    "showcase": "Showcase",
    "showcase_reminders": "Showcase reminders",
    "moderation": "Moderation",
    "activity_log": "Leonof activity log",
}
SETTINGS_PARENTS = {
    "status": "settings",
    "dashboard_help": "settings",
    "features": "settings",
    "welcome": "settings",
    "points_settings": "settings",
    "reputation": "points_settings",
    "point_rules_preview": "reputation",
    "activity": "points_settings",
    "leveling": "points_settings",
    "announcements": "points_settings",
    "point_tools": "points_settings",
    "reaction_roles": "settings",
    "reaction_groups": "reaction_roles",
    "reaction_group_create": "reaction_groups",
    "reaction_posts": "reaction_roles",
    "reaction_post_edit": "reaction_posts",
    "currency_settings": "settings",
    "currency": "currency_settings",
    "payday_revert": "currency_settings",
    "manage_bonuses": "currency_settings",
    "wallet_tools": "currency_settings",
    "manage_shop": "currency_settings",
    "manage_collections": "currency_settings",
    "battles": "currency_settings",
    "scheduled_messages": "settings",
    "scheduled_message": "scheduled_messages",
    "paid_prompts": "settings",
    "paid_prompt": "paid_prompts",
    "showcase": "settings",
    "showcase_reminders": "showcase",
    "moderation": "settings",
    "activity_log": "settings",
}
ADMIN_PAGES = SETTINGS_PARENTS.keys() | {"settings"}
MEMBER_FEATURES = {
    "points": "reputation", "leaderboard": "reputation", "rules": "reputation",
    "wallet": "currency", "shop": "currency", "collection": "currency", "battle_cards": "currency",
    "battle_results": "currency",
    "prompts": "currency", "timed_bonuses": "currency",
}
PRIMARY_DASHBOARD_BUTTONS = {"payday": discord.ButtonStyle.primary, "shop": discord.ButtonStyle.primary}
MILESTONE_FEATURES = {"level": "reputation", "level_notice": "reputation", "series": "currency"}
FEATURES = {
    "moderation": ("moderation", "Set spam limits, filter links and content, and manage moderation actions."),
    "welcome": ("welcome", "Greet new members and remove their welcome messages when they leave."),
    "reputation": ("points_settings", "Set up reputation and activity awards, levels, and announcements."),
    "reaction_roles": ("reaction_roles", "Publish posts and let members pick roles by reacting."),
    "currency": ("currency_settings", "Configure payday and manage member wallets and collectibles."),
    "scheduled_messages": ("scheduled_messages", "Send one-time or recurring reminders."),
    "paid_prompts": ("paid_prompts", "Schedule prompts that reward replies with currency or collectibles."),
    "showcase": ("showcase", "Feature the image or video post with the most votes."),
    "panel": ("activity_log", "Record selected bot actions in a channel hidden from @everyone."),
}
TEXT_CHANNELS = [discord.ChannelType.text, discord.ChannelType.news]
MESSAGE_CHANNELS = [
    *ACTIVITY_CHANNEL_TYPES,
    discord.ChannelType.voice,
    discord.ChannelType.stage_voice,
]
NO_MENTIONS = discord.AllowedMentions.none()
PANEL_TIMEOUT = 14 * 60
PAGE_SIZE = 15
BATTLE_CARDS_PER_PAGE = 25
LEADERBOARD_SIZES = (10, 25, 50, 100)
SHOP_SERIES_PER_PAGE = 4
COLLECTIBLES_PER_PAGE = 3
# Reserve space for headings, status messages, and navigation within Discord's 4,000-character limit.
COLLECTIBLE_PAGE_TEXT_BUDGET = 3600
COLLECTIBLE_ARTWORK_NOTICE = "\nArtwork unavailable. Use **Edit artwork** to upload an image."
NO_DASHBOARD_FEATURES = "This server has no dashboard features enabled."
CURVES = {
    "arcane": lambda level: 100 * level + 75,
    "disgaea": lambda level: 100 + 0.04 * level**3 + 0.8 * level**2 + 2 * level + 0.5,
    "linear": lambda level: 100 + 20 * level,
    "mee6": lambda level: 5 * level**2 + 50 * level + 100,
}


def integer(value, label, *, minimum=0, maximum=2**31 - 1):
    try:
        result = int(value)
    except ValueError:
        raise ValueError(f"{label} must be a whole number.") from None
    if not minimum <= result <= maximum:
        raise ValueError(f"{label} must be between {minimum:,} and {maximum:,}.")
    return result


def unicode_emoji(value):
    reaction = parse_unicode_emoji(value)
    if reaction is None:
        raise ValueError("Enter one Unicode emoji.")
    return reaction


def reputation_emoji_key(value):
    value = value.strip()
    custom = discord.PartialEmoji.from_str(value)
    if custom.id is not None and value == str(custom):
        return str(custom.id)
    if re.fullmatch(r"[0-9]{13,20}", value):
        return str(int(value))
    if reaction := parse_unicode_emoji(value):
        return reaction
    raise ValueError("Enter a Unicode emoji, a custom emoji, or its Discord ID.")


def title(value):
    return discord.utils.escape_markdown(value)


def avatar_thumbnail(member):
    return ui.Thumbnail(member.display_avatar.url, description=f"{member.display_name}’s avatar")


def collectible_collection_name(value):
    name = " ".join(value.split())
    if not name.replace(" ", "").isalnum():
        raise ValueError("Enter a collection name using letters, digits, and spaces.")
    return name


def average_price(items):
    return sum(item["price"] for item in items) / len(items)


def series_average_price(items, settings):
    return f"**Average price:** {amount_label(int(average_price(items) + 0.5), settings)}"


def series_reward_fields(role_id, bonus, settings):
    fields = ""
    if role_id:
        fields += f"\n**Completion role:** <@&{role_id}>"
    if bonus:
        fields += f"\n**Completion bonus:** {amount_label(bonus, settings)}"
    return fields


def series_progress_fields(owned, total, role_id, bonus, paid, settings):
    available = bonus if not paid and owned < total else 0
    fields = f"**Series progress:** {owned:,}/{total:,} collected" + series_reward_fields(role_id, available, settings)
    if paid:
        fields += f"\n**Completion bonus received:** {amount_label(paid, settings)}"
    return fields


def reaction_post_text(message):
    if message.embeds:
        embed = message.embeds[0]
        return embed.title or "", embed.description or message.content, bool(embed.thumbnail.url)
    if message.components:
        items = list(ui.LayoutView.from_message(message).walk_children())
        text = next((item.content for item in items if isinstance(item, ui.TextDisplay)), "")
        heading, _, body = text.partition("\n")
        if heading.startswith("## "):
            return heading[3:], body, any(isinstance(item, ui.Thumbnail) for item in items)
        if text:
            return "", text, False
    return "", message.content, False


def channel_name(channel_id):
    return f"<#{channel_id}>" if channel_id else "No channel selected"


def channel_summary(channel_ids):
    listed = ", ".join(f"<#{channel_id}>" for channel_id in channel_ids[:PAGE_SIZE])
    if len(channel_ids) > PAGE_SIZE:
        listed += f" and {len(channel_ids) - PAGE_SIZE:,} more channels"
    return listed


def toggle_status(enabled):
    return "On" if enabled else "Off"


def text_input(default=None, *, limit=100, paragraph=False, required=True):
    return ui.TextInput(
        default=str(default) if default is not None else None,
        max_length=limit,
        style=discord.TextStyle.paragraph if paragraph else discord.TextStyle.short,
        required=required,
    )


def choices(options, current=None):
    return [discord.SelectOption(label=label, value=value, default=value == current) for value, label in options.items()]


def scheduled_status(message):
    if message["paused"]:
        return "Paused"
    if message["next_at"] is None:
        if message["last_error"] == SKIPPED_WHILE_DISABLED:
            return "Skipped"
        return "Delivery unconfirmed" if message["last_error"] else "Sent"
    return "Scheduled"


def validated_scheduled_post_text(body, role_ids):
    if not body:
        raise ValueError("Enter a message.")
    text = role_ping_text(body, role_ids)
    if len(text) > 4000:
        raise ValueError("The message and role mentions must fit within 4,000 characters.")
    return text


def member_dashboard_sections(*, points, currency, payday, prompts=False):
    sections = []
    if points:
        sections.append((
            "Points",
            "Earn reputation from reactions to your posts and activity points "
            "by posting, sharing media, or reacting in eligible channels. "
            "You can also use `/points`, `/leaderboard`, and `/pointrules`.",
            [("points", "My points"), ("leaderboard", PAGES["leaderboard"]), ("rules", PAGES["rules"])],
        ))
    if currency:
        wallet_text = "Use your wallet to check your balance, see transactions, or gift currency."
        wallet_buttons = [("wallet", PAGES["wallet"])]
        if payday:
            wallet_text = f"Claim your daily allowance. {wallet_text} You can also use `/wallet` and `/payday`."
            wallet_buttons.insert(0, ("payday", "Claim payday"))
        else:
            wallet_text += " You can also use `/wallet`."
        if prompts:
            wallet_text += " Reply to paid prompts to earn rewards."
            wallet_buttons.append(("prompts", PAGES["prompts"]))
        sections.extend([
            ("Currency", wallet_text, wallet_buttons),
            (
                "Collectibles",
                "Buy items with server currency and see what you own. You can also use `/collection` and `/shop`.",
                [("shop", PAGES["shop"]), ("collection", PAGES["collection"]),
                 ("battle_results", PAGES["battle_results"])],
            ),
        ])
    return sections


def member_dashboard_welcome(name):
    return f"Welcome to your personal dashboard for **{name}**."


def admin_dashboard_layout(container, features, button, *, refresh=False):
    publishing = ui.ActionRow(
        button("features", PAGES["features"], style=discord.ButtonStyle.primary),
        button("publish_dashboard", "Publish dashboard"), button("publish_settings", "Publish admin dashboard"),
        button("dashboard_help", PAGES["dashboard_help"]),
    )
    if refresh:
        publishing.add_item(button("refresh_dashboard", "Refresh dashboard"))
    container.add_item(publishing)
    # Share a Text Display with the first feature to fit the component limit when an icon is present.
    heading = "### Configure features\n"
    for key, (page, description) in FEATURES.items():
        if key in features:
            container.add_item(ui.Section(
                ui.TextDisplay(f"{heading}**{PAGES[page]}**\n{description}"), accessory=button(page, "Settings"),
            ))
            heading = ""
    container.add_item(ui.ActionRow(
        button("export_settings", "Export settings"), button("import_settings", "Import settings"),
        button("status", PAGES["status"]),
    ))


def published_dashboard_details(message):
    error = "Choose a published member or admin dashboard from this server."
    layout = ui.LayoutView.from_message(message)
    if len(layout.children) != 1 or not isinstance(layout.children[0], ui.Container):
        raise ValueError(error)
    content, *sections = layout.children[0].children or (None,)
    if isinstance(content, ui.Section):
        content = content.children[0] if content.children else None
    if not isinstance(content, ui.TextDisplay) or not content.content.startswith("## "):
        raise ValueError(error)

    heading, _, body = content.content.partition("\n")
    shortcuts = {item.custom_id or "" for item in layout.walk_children() if isinstance(item, ui.Button)}
    if heading.endswith((" Admin Dashboard", " Server Settings")) and any(
        shortcut.startswith("leonof:settings:") for shortcut in shortcuts
    ):
        return True, body

    # Older dashboards with all features off were published without buttons.
    empty = not shortcuts and len(sections) == 1 and isinstance(sections[0], ui.TextDisplay)
    empty = empty and sections[0].content == NO_DASHBOARD_FEATURES
    if not heading.endswith(" Dashboard") or not (empty or any(
        shortcut == "leonof:claim-payday" or shortcut.startswith("leonof:dashboard:") for shortcut in shortcuts
    )):
        raise ValueError(error)

    # Refresh the generated introduction from older dashboards and keep administrator-written text.
    name = heading.removeprefix("## ").removesuffix(" Dashboard")
    welcome = member_dashboard_welcome(name)
    older_intro = welcome
    names = [item.content.split("\n", 1)[0][4:].lower() for item in sections
             if isinstance(item, ui.TextDisplay) and item.content.startswith("### ")]
    if names:
        features = " and ".join(names) if len(names) < 3 else f"{', '.join(names[:-1])}, and {names[-1]}"
        older_intro += f" Use the buttons below to privately manage your {features}."
    default_intros = (welcome, older_intro, "Open your private dashboard anytime with `/dashboard`.")
    return False, "" if body in default_intros else body


class DashboardPost(ui.LayoutView):
    def __init__(self, panel, text="## Dashboard", *, thumbnail=None, sections=(), admin_features=None):
        super().__init__(timeout=None)
        content = ui.TextDisplay(text)
        if thumbnail:
            content = ui.Section(content, accessory=ui.Thumbnail(thumbnail, description="Server icon"))
        container = ui.Container(content, accent_color=discord.Color.blurple())
        if admin_features is not None:
            def admin_button(action, label, *, style=discord.ButtonStyle.secondary):
                async def activate(interaction):
                    await panel.open_admin_shortcut(interaction, action)

                button = ui.Button(label=label, style=style, custom_id=f"leonof:settings:{action}")
                button.callback = activate
                return button

            admin_dashboard_layout(container, admin_features, admin_button)
        else:
            def member_button(page, label):
                style = PRIMARY_DASHBOARD_BUTTONS.get(page, discord.ButtonStyle.secondary)
                if page == "payday":
                    button = ui.Button(label=label, style=style, custom_id="leonof:claim-payday")
                    button.callback = panel.claim_payday
                    return button

                async def open_page(interaction):
                    await panel.open_panel(interaction, page, from_dashboard_post=True)

                button = ui.Button(label=label, style=style, custom_id=f"leonof:dashboard:{page}")
                button.callback = open_page
                return button

            if not sections:
                container.add_item(ui.TextDisplay(NO_DASHBOARD_FEATURES))
            for heading, description, entries in sections:
                container.add_item(ui.TextDisplay(f"### {heading}\n{description}"))
                container.add_item(ui.ActionRow(*(member_button(page, label) for page, label in entries)))
            container.add_item(ui.Separator())
            container.add_item(ui.ActionRow(
                member_button("participation", PAGES["participation"]), member_button("help", PAGES["help"]),
            ))
        self.add_item(container)


class Panel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.guild_locks = defaultdict(asyncio.Lock)
        self.showcase = Showcase(bot, self.guild_locks)
        self.scheduled = ScheduledMessages(bot, self.guild_locks, self.showcase)
        self.battles = Battles(bot, self.guild_locks)
        self.prompts = PaidPrompts(bot, self.guild_locks)

    async def cog_load(self):
        sections = member_dashboard_sections(points=True, currency=True, payday=True, prompts=True)
        self.dashboard_post = DashboardPost(self, sections=sections)
        self.admin_dashboard_post = DashboardPost(self, "## Admin dashboard", admin_features=FEATURES)
        self.bot.add_view(self.dashboard_post)
        self.bot.add_view(self.admin_dashboard_post)
        self.bot.add_dynamic_items(ShopBrowseButton, CollectibleArtworkButton, MilestoneButton, BattleVoteButton)
        self.scheduled.dispatch.start()
        self.showcase.dispatch.start()
        self.battles.dispatch.start()
        self.prompts.dispatch.start()

    async def cog_unload(self):
        self.dashboard_post.stop()
        self.admin_dashboard_post.stop()
        self.bot.remove_dynamic_items(ShopBrowseButton, CollectibleArtworkButton, MilestoneButton, BattleVoteButton)
        self.scheduled.dispatch.cancel()
        self.showcase.dispatch.cancel()
        self.battles.dispatch.cancel()
        self.prompts.dispatch.cancel()

    @commands.Cog.listener()
    async def on_allowed_message(self, message):
        await self.showcase.seed(message)

    @commands.Cog.listener()
    async def on_allowed_message_embed(self, message):
        await self.showcase.seed(message, delayed=True)

    @app_commands.command(name="dashboard", description="Open your personal dashboard")
    @app_commands.guild_only()
    async def dashboard(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "home")

    @app_commands.command(name="wallet", description="Open your wallet for this server")
    @app_commands.guild_only()
    async def wallet(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "wallet")

    @app_commands.command(name="shop", description="Shop for collectibles")
    @app_commands.guild_only()
    async def shop(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "shop")

    @app_commands.command(name="collection", description="View the collectibles you own")
    @app_commands.guild_only()
    async def collection(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "collection")

    @app_commands.command(name="points", description="View your points and level")
    @app_commands.guild_only()
    async def points(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "points")

    @app_commands.command(name="leaderboard", description="View this server's points leaderboard")
    @app_commands.guild_only()
    async def leaderboard(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "leaderboard")

    @app_commands.command(name="pointrules", description="See how points and levels work in this server")
    @app_commands.guild_only()
    async def pointrules(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "rules")

    @app_commands.command(name="admin", description="Open Leonof's admin dashboard")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def admin(self, interaction: discord.Interaction):
        await self.open_panel(interaction, "settings")

    async def dashboard_sections(self, guild_id):
        settings = self.bot.guild_settings.get(guild_id, {})
        points = settings.get("reputation")
        currency = settings.get("currency")
        currency_enabled = bool(currency and currency.settings.get("enabled"))
        return member_dashboard_sections(
            points=points and points.settings.get("enabled"),
            currency=currency_enabled,
            payday=currency and currency.settings.get("payday_amount", 0) > 0,
            prompts=currency_enabled and await self.member_prompts_available(guild_id),
        )

    async def member_prompts_available(self, guild_id):
        return (await self.prompts.settings(guild_id))["enabled"]

    async def panel_available(self, interaction, *, admin):
        if admin and not interaction.permissions.administrator:
            await ephemeral(interaction, "Server administrator permission is required.")
            return False
        if interaction.guild is None or interaction.guild_id not in self.bot.guild_settings:
            await ephemeral(interaction, "Leonof is still loading settings for this server. Try again shortly.")
            return False
        return True

    async def open_admin_shortcut(self, interaction, action):
        if action in ADMIN_PAGES:
            await self.open_panel(interaction, action, from_dashboard_post=True)
        elif await self.panel_available(interaction, admin=True):
            panel = PanelView(self, interaction, "settings")
            button = panel.admin_dashboard_button(action, private_response=True)
            await button.callback(interaction)

    async def open_panel(self, interaction: discord.Interaction, page, *, from_dashboard_post=False, **state):
        if not await self.panel_available(interaction, admin=page in ADMIN_PAGES):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        session = PanelSession(from_dashboard_post=from_dashboard_post)
        await PanelView(self, interaction, page, session=session, **state).render(interaction)

    async def claim_payday(self, interaction: discord.Interaction):
        currency = self.bot.get_cog("Currency")
        if currency is None or interaction.guild_id is None:
            await ephemeral(interaction, "Payday is unavailable.")
            return
        await currency.respond_to_payday(interaction)

    async def view_collectible_artwork(self, interaction, item_id, *, original):
        if not await self.panel_available(interaction, admin=False):
            return
        if not isinstance(interaction.user, discord.Member):
            await ephemeral(interaction, "Open this collectible from within its server.")
            return
        currency = self.bot.get_cog("Currency")
        settings = currency.settings(interaction.guild_id) if currency else {}
        admin = interaction.permissions.administrator
        if not currency or not (admin or settings.get("enabled")):
            await ephemeral(interaction, "The shop is unavailable right now.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        db = currency.db(interaction.guild_id)
        items = await db.items(interaction.user.id, item_id=item_id, admin=admin)
        file = None
        if not items or (items[0]["draft"] and not admin):
            view = message_view("This collectible is no longer available to you.")
        else:
            item = items[0]
            budget = min(interaction.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET)
            if original:
                try:
                    file = await asyncio.to_thread(collectible_original, self.bot.media_dir, interaction.guild_id,
                                                   item, budget=budget)
                    view = message_view(f"### {title(item['title'])}\nOriginal artwork")
                except ValueError as error:
                    view = message_view(str(error))
                except OSError:
                    view = message_view("The original artwork is unavailable.")
            else:
                owner = collectible_owner(interaction.user) if item["owned"] else None
                unique_emoji = settings.get("unique_badge_emoji", DEFAULT_UNIQUE_BADGE_EMOJI)
                role_id = item["purchased_role_id"] if item["owned"] else item["role_id"]
                details = collectible_text(item, unique_emoji=unique_emoji, role_id=role_id)
                file = await load_collectible_image(
                    self.bot.media_dir, interaction.guild_id, item, owner, unique=item["unique_series"],
                    unique_emoji=unique_emoji, budget=budget, detail=True,
                )
                view = message_view(details if file else f"{details}\n\nThe rendered artwork is unavailable.")
            if file:
                container = view.children[0]
                if original and not file.filename.endswith(tuple(IMAGE_EXTENSIONS.values())):
                    container.add_item(ui.File(file.uri))
                else:
                    container.add_item(ui.MediaGallery(discord.MediaGalleryItem(file, description=item["title"])))
            if not original:
                button = CollectibleArtworkButton(interaction.guild_id, item_id, original=True)
                view.children[0].add_item(ui.ActionRow(button))
        try:
            await interaction.edit_original_response(view=view, attachments=[file] if file else [],
                                                     allowed_mentions=NO_MENTIONS)
        finally:
            if file:
                file.close()


class PanelForm(ui.Modal):
    def __init__(self, label, fields, submit, check, *, summary=None):
        super().__init__(title=label, timeout=300)
        self.fields = fields
        self.submit = submit
        self.check = check
        if summary:
            self.add_item(ui.TextDisplay(summary))
        for name, item in fields:
            if not isinstance(item, (ui.TextInput, ui.FileUpload, ui.Checkbox)):
                item.required = item.min_values > 0
            self.add_item(ui.Label(text=name, component=item))

    async def interaction_check(self, interaction):
        return await self.check(interaction)

    async def on_submit(self, interaction):
        values = [
            item.value if isinstance(item, (ui.TextInput, ui.Checkbox)) else item.values
            for _, item in self.fields
        ]
        await self.submit(interaction, *values)


class PanelSession:
    def __init__(self, *, from_dashboard_post=False):
        self.lock = asyncio.Lock()
        self.view_id = None
        self.from_dashboard_post = from_dashboard_post


@dataclass(frozen=True)
class ShopFilters:
    collection: str | None = None
    series_number: str | None = None
    collection_page: int = 0
    series_number_page: int = 0
    order: str = "newest"
    selected_series: tuple[str, int] | None = None
    all_items: bool = False
    series_page: int = 0


class PanelView(ui.LayoutView):
    def __init__(self, cog, interaction, page, *, index=0, member_id=None, group=None, rule="reactions", limit=10,
                 purchase=None, gift=None, collection_receipt_id=None, before=None, schedule_id=None,
                 shop_filters=None, channel_id=None, shop_link=None, collection_item_id=None, milestone=None,
                 battle_results_by_member=False, prompt_id=None, bonus_id=None, session=None):
        super().__init__(timeout=PANEL_TIMEOUT)
        self.cog = cog
        self.bot = cog.bot
        self._interaction = interaction
        self._session = session or PanelSession()
        self.guild = interaction.guild
        self.owner = interaction.user.id
        self.page = page
        self.open_command = "/admin" if page in ADMIN_PAGES else "/dashboard"
        self.index = index
        self.member_id = member_id or (self.owner if page == "points" else None)
        self.group = group
        self.rule = rule
        self.limit = limit
        self.purchase = purchase
        self.prompt_id = prompt_id
        self.bonus_id = bonus_id
        self.gift = gift
        self.collection_receipt_id = collection_receipt_id
        self.before = before
        self.schedule_id = schedule_id
        self.channel_id = channel_id
        self.shop_filters = shop_filters or ShopFilters()
        self.shop_link = shop_link
        self.collection_item_id = collection_item_id
        self.milestone = milestone
        self.battle_results_by_member = battle_results_by_member
        self.image_files = []
        self.container = ui.Container(accent_color=discord.Color.blurple())
        self.add_item(self.container)

    def extension(self, name):
        extension = self.bot.guild_settings.get(self.guild.id, {}).get(name)
        return extension if extension and extension.settings else None

    def button(self, label, callback, *, style=discord.ButtonStyle.secondary):
        item = ui.Button(label=label, style=style)
        item.callback = callback
        return item

    def select(self, item, callback):
        async def selected(interaction):
            await callback(interaction, item.values)

        item.callback = selected
        self.row(item)

    def row(self, *items):
        self.container.add_item(ui.ActionRow(*items))

    def text(self, text):
        self.container.add_item(ui.TextDisplay(text))

    def link(self, page, label=None, *, style=discord.ButtonStyle.secondary, **state):
        async def navigate(interaction):
            await self.open_page(interaction, page, **state)

        return self.button(label or PAGES[page], navigate, style=style)

    def section(self, text, accessory):
        self.container.add_item(ui.Section(ui.TextDisplay(text), accessory=accessory))

    def reputation_cog(self):
        return self.bot.get_cog("Reputation")

    def reputation_emoji_label(self, key):
        if key.isascii() and key.isdecimal():
            custom = self.bot.get_emoji(int(key))
            return str(custom) if custom else f"Custom emoji `{key}`"
        return key

    def groups(self):
        return DbReactionRolesGroups(self.bot.db, self.guild.id)

    async def allowed(self, interaction, *, admin=False):
        if interaction.guild_id != self.guild.id or interaction.user.id != self.owner:
            await ephemeral(interaction, f"Open your own panel with {self.open_command}.")
            return False
        if admin and not interaction.permissions.administrator:
            await ephemeral(interaction, "Server administrator permission is required.")
            return False
        return True

    async def interaction_check(self, interaction):
        admin = self.page in ADMIN_PAGES or (self.page == "milestone" and self.member_id is not None)
        if not await self.allowed(interaction, admin=admin):
            return False
        if reason := self.member_feature_disabled():
            await ephemeral(interaction, reason)
            return False
        # Opening a form or downloading settings doesn't refresh the panel's edit token.
        self.timeout = self.remaining_timeout()
        return True

    def member_feature_disabled(self):
        feature = MILESTONE_FEATURES.get(self.milestone[0]) if self.milestone else MEMBER_FEATURES.get(self.page)
        if feature:
            extension = self.extension(feature)
            if not (extension and extension.settings.get("enabled")):
                label = PAGES[FEATURES[feature][0]]
                return f"{label} are disabled in this server."
        return None

    def remaining_timeout(self):
        elapsed = (discord.utils.utcnow() - self._interaction.created_at).total_seconds()
        return max(0.001, PANEL_TIMEOUT - elapsed)

    async def on_timeout(self):
        async with self._session.lock:
            if self._session.view_id != self.id or self._interaction.is_expired():
                return
            try:
                text = f"This dashboard has expired. Run **{self.open_command}** or use the button to open it again."
                await self._interaction.edit_original_response(
                    view=message_view(text), attachments=[], allowed_mentions=NO_MENTIONS,
                )
            except discord.HTTPException as error:
                logger.debug(f"Could not mark the dashboard expired in guild {self.guild.id}: {error}")

    async def render(self, interaction, status=None):
        if reason := self.member_feature_disabled():
            async with self._session.lock:
                await interaction.edit_original_response(view=message_view(reason), attachments=[],
                                                         allowed_mentions=NO_MENTIONS)
                self._session.view_id = None
            return
        admin = self.page in ADMIN_PAGES
        root = "settings" if admin else "home"
        parent = SETTINGS_PARENTS.get(self.page, root)
        if self.page == "timed_bonuses":
            parent = "wallet"
        elif self.page == "battle_cards":
            parent = "collection"
        heading = PAGES[self.page]
        if self.page == "home":
            heading = f"{interaction.user.mention}'s {heading}"
        elif self.page == "points":
            heading = f"<@{self.member_id}>'s points"
        elif self.page == "reaction_groups" and self.group:
            parent = "reaction_groups"
            heading = title(self.group[:100])

        if admin and self.page != root:
            path = [PAGES[parent]]
            ancestor = parent
            while ancestor != root:
                ancestor = SETTINGS_PARENTS[ancestor]
                path.insert(0, PAGES[ancestor])
            self.text("-# " + " › ".join(path))
        if status and self.page == "manage_shop":
            self.text(f"## {heading}\n{status}")
        else:
            self.text(f"## {heading}")
        if status and self.page != "manage_shop":
            self.text(status)
        await getattr(self, f"show_{self.page}")(interaction)
        if self.page == "shop" and self.purchase is None and (
            self.shop_filters.selected_series or self.shop_filters.all_items
        ):
            parent = "shop"
        if self.page != root and (parent != root or not self._session.from_dashboard_post):
            if parent == "shop":
                filters = self.shop_filters
                if filters.selected_series and filters.collection != filters.selected_series[0]:
                    filters = replace(filters, collection=filters.selected_series[0], series_page=0)
                filters = replace(filters, selected_series=None, all_items=False)
                back_label = "Back to collection" if filters.collection else "Back to all series"
                navigation = [self.link("shop", back_label, index=filters.series_page, shop_filters=filters)]
            else:
                navigation = [self.link(parent, f"Back to {PAGES[parent].lower()}")]
            if self.page != "manage_shop":
                if parent not in (root, "shop") and not self._session.from_dashboard_post:
                    navigation.append(self.link(root))
                self.container.add_item(ui.Separator())
            self.row(*navigation)
        attachments, self.image_files = self.image_files, []
        async with self._session.lock:
            self.timeout = self.remaining_timeout()
            await interaction.edit_original_response(view=self, attachments=attachments, allowed_mentions=NO_MENTIONS)
            self._session.view_id = self.id

    async def open_page(self, interaction, page, **state):
        admin = page in ADMIN_PAGES or (page == "milestone" and state.get("member_id") is not None)
        if page not in PAGES or not await self.allowed(interaction, admin=admin):
            return
        await interaction.response.defer()
        await PanelView(self.cog, interaction, page, session=self._session, **state).render(interaction)

    async def change(self, interaction, action, *, private_response=False):
        if not await self.interaction_check(interaction):
            return
        if private_response:
            await interaction.response.defer(ephemeral=True, thinking=True)
        else:
            await interaction.response.defer()
        try:
            async with self.cog.guild_locks[self.guild.id]:
                if reason := self.member_feature_disabled():
                    raise ValueError(reason)
                status = await action()
        except ValueError as error:
            status = f"**Unable to save**\n{error}"
        except discord.HTTPException as error:
            logger.warning(f"Discord rejected a panel action in guild {self.guild.id}: {error}")
            status = "Discord could not complete the request. Check Leonof’s channel and role permissions."
        except Exception:
            logger.exception(f"Panel action failed in guild {self.guild.id}")
            status = "Leonof could not save that change."
        if private_response:
            await interaction.edit_original_response(view=message_view(status), allowed_mentions=NO_MENTIONS)
            return
        purchase = status if isinstance(status, (Purchase, PurchaseReceipt)) else None
        gift = status if isinstance(status, (Gift, CurrencyGift)) else None
        await PanelView(
            self.cog, interaction, self.page, index=self.index, member_id=self.member_id,
            group=self.group, purchase=purchase, gift=gift, before=self.before,
            schedule_id=self.schedule_id, shop_filters=self.shop_filters, channel_id=self.channel_id,
            prompt_id=self.prompt_id, bonus_id=self.bonus_id, session=self._session,
        ).render(interaction, None if purchase or gift else status)

    def form(self, label, fields, action, *, style=discord.ButtonStyle.secondary, summary=None, private_response=False):
        async def open_form(interaction):
            if not await self.interaction_check(interaction):
                return

            async def submit(event, *values):
                await self.change(event, lambda: action(event, *values), private_response=private_response)

            text = await summary() if callable(summary) else summary
            modal = PanelForm(label, deepcopy(fields), submit, self.interaction_check, summary=text)
            await interaction.response.send_modal(modal)

        return self.button(label, open_form, style=style)

    def share_button(self, heading, submit, *, attach_files=False, label="Share"):
        async def open_form(event):
            if not await self.interaction_check(event):
                return

            async def submit_form(submission, channels, body):
                await submit(submission, channels[0].id, body)

            defaults = []
            try:
                # The picker can open without a default if checking this channel takes too long.
                async with asyncio.timeout(1):
                    current = await self.share_channel(event.user, event.channel_id, attach_files=attach_files)
            except (ValueError, discord.DiscordException, TimeoutError):
                pass
            else:
                defaults.append(discord.SelectDefaultValue(id=current.id, type=discord.SelectDefaultValueType.channel))
            await event.response.send_modal(PanelForm(
                heading, [
                    ("Channel", ui.ChannelSelect(channel_types=MESSAGE_CHANNELS, default_values=defaults)),
                    ("Message (optional)", text_input(limit=2000, paragraph=True, required=False)),
                ], submit_form, self.interaction_check,
            ))

        return self.button(label, open_form)

    async def share_channel(self, member, channel_id, *, attach_files):
        if channel_id is None:
            raise ValueError("Choose a channel in this server.")
        try:
            channel = self.guild.get_channel_or_thread(channel_id) or await self.guild.fetch_channel(channel_id)
        except (discord.Forbidden, discord.NotFound, discord.InvalidData):
            raise ValueError("Choose an accessible channel in this server.") from None
        if not isinstance(channel, discord.abc.Messageable) or channel.type not in MESSAGE_CHANNELS:
            raise ValueError("Choose a channel that supports messages.")

        in_thread = isinstance(channel, discord.Thread)
        permission = "send_messages_in_threads" if in_thread else "send_messages"
        member_permissions = channel.permissions_for(member)
        if (not member_permissions.view_channel or not getattr(member_permissions, permission)
                or (in_thread and channel.locked and not member_permissions.manage_threads)):
            raise ValueError("Choose a channel where you can post.")
        if in_thread and channel.type == discord.ChannelType.private_thread and not member_permissions.manage_threads:
            try:
                await channel.fetch_member(member.id)
            except (discord.Forbidden, discord.NotFound):
                raise ValueError("Choose a private thread you’ve joined.") from None
        bot_permissions = channel.permissions_for(self.guild.me)
        if (not bot_permissions.view_channel or not getattr(bot_permissions, permission)
                or (in_thread and channel.locked and not bot_permissions.manage_threads)):
            raise ValueError("Leonof needs permission to view and send messages in the selected channel.")
        if attach_files and not bot_permissions.attach_files:
            raise ValueError("Leonof needs permission to attach files in the selected channel.")
        return channel

    async def share_to_channel(self, event, channel_id, body, prepare, *, attach_files=False, log_feature=None):
        if not await self.interaction_check(event):
            return
        await event.response.defer(ephemeral=True, thinking=True)
        try:
            channel = await self.share_channel(event.user, channel_id, attach_files=attach_files)
            subject, view, file = await prepare(body.strip())
            if reason := self.member_feature_disabled():
                if file is not None:
                    file.close()
                raise ValueError(reason)
            if file is not None and not attach_files and not channel.permissions_for(self.guild.me).attach_files:
                file.close()
                raise ValueError("Leonof needs permission to attach files in the selected channel.")
            post = await channel.send(view=view, file=file, allowed_mentions=NO_MENTIONS, nonce=event.id)
            if log_feature:
                await log_activity(
                    self.bot, self.guild, log_feature,
                    f"{event.user.mention} shared {subject} in <#{channel.id}>. [Message]({post.jump_url})",
                )
            status = f"Shared **{subject}**.\n{post.jump_url}"
        except ValueError as error:
            status = str(error)
        except Exception:
            logger.exception(f"Could not share content in guild {self.guild.id}")
            status = "Leonof could not share this post."
        await event.edit_original_response(view=message_view(status), allowed_mentions=NO_MENTIONS)

    async def save(self, extension, changes, status="Settings saved."):
        await self.extension(extension).update(changes)
        return status

    def toggle(self, extension, field, label):
        async def update(interaction):
            async def action():
                enabled = not self.extension(extension).settings[field]
                return await self.save(extension, {field: enabled}, f"{label} is {toggle_status(enabled).lower()}.")

            await self.change(interaction, action)

        enabled = self.extension(extension).settings[field]
        style = discord.ButtonStyle.success if field == "enabled" and not enabled else discord.ButtonStyle.secondary
        return self.button(f"{'Disable' if enabled else 'Enable'} {label.lower()}", update, style=style)

    async def settings_snapshot(self):
        snapshots = {}
        for feature in TRANSFER_FEATURES:
            if feature == "showcase":
                snapshots[feature] = await self.cog.showcase.settings(self.guild.id)
            elif feature == "scheduled_messages":
                snapshots[feature] = await self.cog.scheduled.settings(self.guild.id)
            elif feature == "paid_prompts":
                snapshots[feature] = await self.cog.prompts.settings(self.guild.id)
            elif feature == "battles":
                snapshots[feature] = await self.cog.battles.settings(self.guild.id)
            elif feature == "dashboard_help":
                snapshots[feature] = {"body": await DbDashboardHelp(self.bot.db, self.guild.id).read()}
            elif extension := self.extension("panel" if feature == "activity_log" else feature):
                snapshots[feature] = extension.settings
        return snapshots

    def export_button(self):
        async def send(interaction):
            if not await self.allowed(interaction, admin=True):
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            filename = "leonof-settings.json"
            data, notes = export_settings(await self.settings_snapshot())
            text = "## Settings export"
            if notes:
                text += "\n" + "\n".join(notes)
                text += ("\n\nCopy these settings manually in the destination server’s admin dashboard. "
                         "Shorten each field to fit before saving.")
            await interaction.edit_original_response(
                view=message_view(text, filename=filename),
                attachments=[discord.File(io.BytesIO(data), filename=filename)],
                allowed_mentions=NO_MENTIONS,
            )

        return self.button("Export settings", send)

    def import_button(self):
        async def open_form(interaction):
            if not await self.allowed(interaction, admin=True):
                return
            picker = ui.Select(options=choices(TRANSFER_FEATURES), min_values=0, max_values=len(TRANSFER_FEATURES))
            modal = PanelForm("Import settings", [("Settings JSON", ui.FileUpload()), ("Features to import", picker)],
                              self.review_import, self.interaction_check,
                              summary="Leave the feature selection empty to import every section in the file.")
            await interaction.response.send_modal(modal)

        return self.button("Import settings", open_form)

    async def review_import(self, interaction, files, features):
        if not await self.allowed(interaction, admin=True):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if not files or files[0].size > MAX_SETTINGS_BYTES:
                raise ValueError("Upload one settings JSON file of at most 1 MiB.")
            document = read_settings(await files[0].read())
            selected = features or list(document)
            preview, _ = await self.prepare_settings_import(document, selected)
        except ValueError as error:
            await interaction.edit_original_response(view=message_view(f"## Unable to import\n{error}"),
                                                     allowed_mentions=NO_MENTIONS)
            return
        except (discord.HTTPException, ClientError, TimeoutError):
            await interaction.edit_original_response(
                view=message_view("Could not read the settings upload. Try again."), allowed_mentions=NO_MENTIONS,
            )
            return
        if not preview.changes:
            status = "\n".join(["No settings to apply.", *preview.notes]) if preview.notes else (
                "These settings already match this server."
            )
            await interaction.edit_original_response(view=message_view(status), allowed_mentions=NO_MENTIONS)
            return
        await self.show_import_preview(interaction, document, selected, preview)

    async def prepare_settings_import(self, document, selected):
        if set(selected) - TRANSFER_FEATURES.keys():
            raise ValueError("Choose features from the list.")
        snapshots = await self.settings_snapshot()
        preview = await preview_settings(self.bot.db, self.guild, snapshots, document, selected)
        changes = preview.changes.copy()
        if "showcase" in changes:
            changes["showcase"] = await self.cog.showcase.resolve_settings_changes(
                self.guild, snapshots["showcase"], changes["showcase"],
            )
        if "scheduled_messages" in changes:
            changes["scheduled_messages"] = scheduled_enabled_settings(changes["scheduled_messages"]["enabled"])
        if "paid_prompts" in changes:
            changes["paid_prompts"] = changes["paid_prompts"] | {"next_at": None}
        if "battles" in changes:
            changes["battles"] = battle_schedule_changes(
                snapshots["battles"], changes["battles"], discord.utils.utcnow(),
            )
        return preview, changes

    async def show_import_preview(self, interaction, document, selected, preview):
        view = ui.LayoutView(timeout=PANEL_TIMEOUT)
        details = preview.details()
        files = []
        if len(details.encode("utf-16-le")) > 7_500:
            filename = "settings-preview.md"
            files.append(discord.File(io.BytesIO(details.encode()), filename=filename))
            details = preview.summary()
        container = ui.Container(ui.TextDisplay(f"## Preview settings import\n{details}"))
        if files:
            container.add_item(ui.File(f"attachment://{filename}"))

        async def confirm(event):
            if not await self.allowed(event, admin=True):
                return
            await event.response.defer()
            try:
                async with self.cog.guild_locks[self.guild.id]:
                    current, changes = await self.prepare_settings_import(document, selected)
                    if current != preview:
                        raise ValueError("Settings changed since the preview. Upload the file again to review.")
                    await apply_settings(self.bot.db, self.guild.id, changes)
                    for feature, fields in preview.changes.items():
                        if extension := self.extension("panel" if feature == "activity_log" else feature):
                            extension.settings = extension.settings | fields
                status = "Settings imported. Reopen the admin dashboard to see the changes."
            except ValueError as error:
                status = f"## Unable to import\n{error}"
            except Error:
                logger.exception(f"Could not import settings in guild {self.guild.id}")
                status = "Could not save the settings. No settings were imported."
            view.stop()
            await event.edit_original_response(view=message_view(status), attachments=[], allowed_mentions=NO_MENTIONS)

        container.add_item(ui.ActionRow(self.button("Apply settings", confirm, style=discord.ButtonStyle.primary)))
        view.add_item(container)
        await interaction.edit_original_response(view=view, attachments=files, allowed_mentions=NO_MENTIONS)

    def list_page(self, lines, *, page_size=PAGE_SIZE, **state):
        final = max(0, (len(lines) - 1) // page_size)
        index = min(self.index, final)
        start = index * page_size
        body = "\n".join(lines[start:start + page_size])
        self.text(body or "None configured.")
        if final:
            self.text(f"Page {index + 1} of {final + 1}")

            async def previous(interaction):
                await self.open_page(interaction, self.page, index=index - 1, **state)

            async def following(interaction):
                await self.open_page(interaction, self.page, index=index + 1, **state)

            back, forward = self.button("Previous", previous), self.button("Next", following)
            back.disabled = index == 0
            forward.disabled = index == final
            self.row(back, forward)
        return start

    def channel_setting(self, extension, field, label):
        async def update(interaction, channels):
            channel_id = channels[0].id if channels else None
            await self.change(interaction, lambda: self.save(extension, {field: channel_id}))

        selected = self.extension(extension).settings[field]
        channel = self.guild.get_channel(selected) if selected else None
        self.select(ui.ChannelSelect(
            placeholder=label, channel_types=TEXT_CHANNELS, min_values=0, default_values=[channel] if channel else [],
        ), update)

    def channel_list(self, field, channel_types):
        settings = self.extension("reputation").settings
        configured = settings[field]
        self.text("**Configured channels**")
        start = self.list_page([channel_name(channel_id) for channel_id in configured])

        async def update(interaction, channels, *, remove):
            async def action():
                if not remove and any(channel.type not in channel_types for channel in channels):
                    raise ValueError("Choose a supported channel type.")
                current = self.extension("reputation").settings[field]
                selected = {channel.id for channel in channels}
                edited = [channel_id for channel_id in current if channel_id not in selected] if remove else sorted(set(current) | selected)
                return await self.save("reputation", {field: Jsonb(edited)})

            await self.change(interaction, action)

        async def add(interaction, channels):
            await update(interaction, channels, remove=False)

        async def remove(interaction, channels):
            await update(interaction, channels, remove=True)

        self.select(ui.ChannelSelect(placeholder="Add channels", channel_types=channel_types, max_values=25), add)
        if configured:
            options = []
            for channel_id in configured[start:start + PAGE_SIZE]:
                channel = self.guild.get_channel_or_thread(channel_id)
                label = f"#{channel.name}" if channel else f"Deleted channel {channel_id}"
                options.append(discord.SelectOption(label=label[:100], value=str(channel_id)))

            async def remove_configured(interaction, values):
                await remove(interaction, [discord.Object(id=int(value)) for value in values])

            self.select(ui.Select(placeholder="Remove configured channels", options=options, max_values=len(options)), remove_configured)

    async def show_home(self, interaction):
        sections = await self.cog.dashboard_sections(self.guild.id)
        self.text(member_dashboard_welcome(title(self.guild.name)))
        if not sections:
            self.text(NO_DASHBOARD_FEATURES)
        for heading, description, entries in sections:
            self.text(f"### {heading}\n{description}")
            buttons = []
            for page, label in entries:
                style = PRIMARY_DASHBOARD_BUTTONS.get(page, discord.ButtonStyle.secondary)
                button = (self.button(label, self.claim_dashboard_payday, style=style)
                          if page == "payday" else self.link(page, label, style=style))
                buttons.append(button)
            self.row(*buttons)
        self.container.add_item(ui.Separator())
        self.row(self.link("participation"), self.link("help"))

    async def show_participation(self, interaction):
        db = DbParticipation(self.bot.db, self.guild.id)
        preferences = await db.get(self.owner)
        currency = not preferences["currency_paused"]
        showcase = not preferences["showcase_paused"]
        self.text(f"**Currency participation:** {'On' if currency else 'Off'}\n"
                  f"**Enter my posts in Showcase:** {'On' if showcase else 'Off'}\n\n"
                  "Turning currency off pauses claims, purchases, gifts, and prizes. "
                  "You can still view your balance, history, and collectibles.\n\n"
                  "Turning Showcase off excludes your posts from the current round and future rounds. "
                  "You can still vote for other posts and earn regular activity and reputation points.")

        async def save(event, accept_currency, enter_showcase):
            if not isinstance(event.user, discord.Member) or event.user.bot or event.user.system:
                raise ValueError("Participation settings are available to server members.")
            await db.save(event.user.id, currency_paused=not accept_currency, showcase_paused=not enter_showcase)
            return "Participation settings saved."

        self.row(self.form("Edit participation", [
            ("Currency participation", ui.Checkbox(default=currency)),
            ("Enter my posts in Showcase", ui.Checkbox(default=showcase)),
        ], save))

    async def show_help(self, interaction):
        custom = await DbDashboardHelp(self.bot.db, self.guild.id).read()
        if custom is not None:
            self.text(custom)
            return
        for section in await self.default_help_sections():
            self.text(section)

    async def default_help_sections(self):
        sections = []
        points = self.extension("reputation")
        points = points.settings if points and points.settings.get("enabled") else None
        currency = self.extension("currency")
        currency = currency.settings if currency and currency.settings.get("enabled") else None
        showcase = await self.cog.showcase.settings(self.guild.id)

        if currency:
            text = (f"### What’s currency for?\nKind of just for fun! Use {title(currency['name'])} to buy "
                    "collectible cards in `/shop`. Check your balance or gift currency in `/wallet`. "
                    "Open `/collection` to see your cards or gift a unique one.")
            if base := currency["payday_amount"]:
                text += "\n\nClaim payday once a day from the dashboard or with `/payday`. "
                if currency["payday_activity_threshold"]:
                    bonus = PAYDAY_ACTIVITY_BONUS
                    text += (f"You can get up to **{amount_label(base + bonus, currency)}** per payday. "
                             f"That’s {amount_label(base, currency)} in base pay plus up to "
                             f"{amount_label(bonus, currency)} based on activity points from the previous payday "
                             "window.")
                else:
                    text += f"Each payday gives you **{amount_label(base, currency)}**."
            text += "\n\nWhen a timed bonus is open, you can claim it from My wallet."
            sections.append(text)

            battles = await self.cog.battles.settings(self.guild.id)
            advice = ("### Should I save for a unique card?\nIt’s up to you. A unique card can have only one owner "
                      "in this server. With regular cards, each member can own a copy. Some cards come with a role, "
                      "and collecting every published card in a series can earn its completion rewards.")
            if battles["enabled"]:
                advice += ("\n\nIf you don’t have any cards yet, a regular card can get you into battles sooner "
                           "while you save for a unique one.")
                if battles["winner_prize"]:
                    advice += " If your card wins, you could earn some extra currency."
            sections.append(advice)

            if battles["enabled"]:
                text = "### What are collectible battles?\nWhen a matchup opens, vote for the card you like better."
                if battles["scheduled"]:
                    text += " Leonof can pick an eligible card you own for an automatic matchup."
                text += " In **My collection**, you can join or leave battles and choose which of your cards can enter."
                if prize := battles["winner_prize"]:
                    text += f" The winning card can earn its owner **{amount_label(prize, currency)}**."
                sections.append(text)

            if await self.cog.member_prompts_available(self.guild.id):
                sections.append("### Paid prompts\nOpen Paid prompts on the dashboard and reply in the prompt’s "
                                "thread. A qualifying reply can earn currency or put you in the running for a prize.")

        if points:
            sources = {
                "both": "Both count toward your level.",
                "reputation": "Reputation points count toward your level.",
                "activity": "Activity points count toward your level.",
            }
            sections.append("### What do reputation points do?\nIt’s just for fun too! Using a configured emoji on an "
                            "eligible post can give reputation points to the person who shared it. You can earn "
                            "activity points by posting, sharing media, or reacting in eligible channels. The two "
                            f"types of points are tracked separately. {sources[points['level_points']]} You can unlock "
                            "server roles at certain levels if the server has set them up. Use `/pointrules` to see "
                            "what counts.")

        if showcase["enabled"]:
            text = ("### Showcase\nShare an image or video in an eligible channel, and vote on other people’s posts "
                    "with the emoji Leonof adds.")
            text += (" Each eligible channel can have a winner." if showcase["winner_per_channel"]
                     else " The round can have one winner across all eligible channels.")
            award = showcase["currency_award"]
            bonus = amount_label(award, currency) if currency and award else None
            if rewards := showcase_rewards(showcase["award"], bonus):
                text += f" A winning post can earn its author {rewards}."
            sections.append(text)

        return sections or [NO_DASHBOARD_FEATURES]

    async def claim_dashboard_payday(self, interaction):
        if await self.interaction_check(interaction):
            await self.cog.claim_payday(interaction)

    async def published_dashboard_view(self, *, admin, body):
        name = title(self.guild.name)
        body = body.strip()
        sections = ()
        admin_features = None
        if admin:
            heading = f"{name} Admin Dashboard"
            body = body or "Administrator permission is required."
            admin_features = self.available_admin_features()
        else:
            heading = f"{name} Dashboard"
            sections = await self.cog.dashboard_sections(self.guild.id)
            body = body or member_dashboard_welcome(name)
        icon = self.guild.icon
        view = DashboardPost(self.cog, f"## {heading}\n{body}", thumbnail=icon.url if icon else None,
                             sections=sections, admin_features=admin_features)
        if view.content_length() > 4000:
            raise ValueError("The introductory text is too long for the dashboard’s current layout.")
        # The persistent view handles clicks from every dashboard post.
        view.stop()
        return view

    def dashboard_post_form(self, *, admin=False, private_response=False):
        post_type = "admin dashboard" if admin else "dashboard"

        async def publish_dashboard(event, channels, body):
            channel = delivery_channel(self.guild, channels[0].id, ())
            view = await self.published_dashboard_view(admin=admin, body=body)
            post = await channel.send(view=view, allowed_mentions=NO_MENTIONS, nonce=event.id)
            await log_activity(self.bot, self.guild, "dashboard",
                               f"{event.user.mention} published {post_type} in {channel.mention}. "
                               f"[Message]({post.jump_url})")
            return f"Published [the {post_type} post]({post.jump_url})."

        return self.form(f"Publish {post_type}", [
            ("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS)),
            ("Introductory text (optional)", text_input(limit=3600, paragraph=True, required=False)),
        ], publish_dashboard, private_response=private_response)

    def dashboard_refresh_form(self):
        async def refresh(event, link):
            try:
                post = await message_from_link(self.guild, link)
            except discord.Forbidden:
                raise ValueError("Leonof needs access to view the dashboard and read its channel history.") from None
            if post.author.id != self.bot.user.id:
                raise ValueError("Choose a dashboard published by Leonof.")
            permissions = post.channel.permissions_for(event.user)
            if not (permissions.view_channel and permissions.read_message_history):
                raise ValueError("Choose a dashboard you can read.")
            admin, body = published_dashboard_details(post)
            view = await self.published_dashboard_view(admin=admin, body=body)
            await post.edit(view=view, allowed_mentions=NO_MENTIONS)
            post_type = "admin dashboard" if admin else "member dashboard"
            await log_activity(self.bot, self.guild, "dashboard",
                               f"{event.user.mention} refreshed [the {post_type}]({post.jump_url}).")
            return f"Refreshed [the {post_type}]({post.jump_url})."

        return self.form("Refresh dashboard", [("Dashboard message link", text_input(limit=200))], refresh)

    async def feature_settings(self):
        settings = {
            "scheduled_messages": await self.cog.scheduled.settings(self.guild.id),
            "paid_prompts": await self.cog.prompts.settings(self.guild.id),
            "showcase": await self.cog.showcase.settings(self.guild.id),
        }
        for key in FEATURES:
            if key not in settings and (extension := self.extension(key)):
                settings[key] = extension.settings
        return settings

    def available_admin_features(self):
        return {"scheduled_messages", "showcase", "paid_prompts"} | {key for key in FEATURES if self.extension(key)}

    def admin_dashboard_button(
        self, action, label=None, *, style=discord.ButtonStyle.secondary, private_response=False,
    ):
        if action in ("publish_dashboard", "publish_settings"):
            return self.dashboard_post_form(admin=action == "publish_settings", private_response=private_response)
        if action == "refresh_dashboard":
            return self.dashboard_refresh_form()
        if action == "export_settings":
            return self.export_button()
        if action == "import_settings":
            return self.import_button()
        return self.link(action, label, style=style)

    async def show_settings(self, interaction):
        admin_dashboard_layout(self.container, self.available_admin_features(), self.admin_dashboard_button,
                               refresh=True)

    async def show_dashboard_help(self, interaction):
        db = DbDashboardHelp(self.bot.db, self.guild.id)
        custom = await db.read()
        if custom is None:
            initial = "\n\n".join(await self.default_help_sections())
            self.text("Help is using the default text, which follows this server’s settings.")
        else:
            initial = custom
            self.text("Help is using your custom text. Restore the default to use the text based on server settings.")

        async def set_body(body, status):
            if not await db.save(body, previous=custom):
                raise ValueError("Dashboard help changed while this page was open. Review it and try again.")
            return status

        async def edit(event, body):
            body = dashboard_help_body(body)
            if body == initial:
                return "Dashboard help is already up to date."
            return await set_body(body, "Dashboard help saved.")

        async def restore(event):
            await self.change(event, lambda: set_body(None, "Default dashboard help restored."))

        editor = self.form("Edit help text", [
            ("Help text", text_input(initial, limit=DASHBOARD_HELP_LIMIT, paragraph=True)),
        ], edit, summary="Members see this text as written when they open Help.")
        reset = self.button("Restore default", restore)
        reset.disabled = custom is None
        self.row(editor, reset)

    async def show_activity_log(self, interaction):
        extension = self.extension("panel")
        if extension is None:
            self.text("Activity log settings are still loading. Reopen the admin dashboard shortly.")
            return
        settings = extension.settings
        channel_id = settings["channel_id"]
        channel = None
        self.text(f"**Status:** {toggle_status(settings['enabled'])}\n"
                  f"**Log channel:** {channel_name(channel_id)}\n"
                  "Choose which actions to record. Use Feature switches to pause or resume the log.")
        if channel_id:
            try:
                channel = log_channel(self.guild, channel_id)
            except ValueError as error:
                self.text(str(error))

        async def set_channel(event, channels):
            async def action():
                selected = log_channel(self.guild, channels[0].id) if channels else None
                return await self.save("panel", {"channel_id": selected.id if selected else None}, "Log channel saved.")

            await self.change(event, action)

        async def set_features(event, features):
            async def action():
                if set(features) - LOG_FEATURES.keys():
                    raise ValueError("Choose features from the list.")
                return await self.save("panel", {"features": features}, "Log actions saved.")

            await self.change(event, action)

        self.select(ui.ChannelSelect(placeholder="Choose a log channel", channel_types=TEXT_CHANNELS, min_values=0,
                                     default_values=[channel] if isinstance(channel, discord.TextChannel) else []), set_channel)
        self.select(ui.Select(placeholder="Choose actions to log", min_values=0, max_values=len(LOG_FEATURES), options=[
            discord.SelectOption(label=label, value=feature, default=feature in settings["features"])
            for feature, label in LOG_FEATURES.items()
        ]), set_features)

        async def set_notifications(event, roles, features):
            if set(features) - LOG_FEATURES.keys():
                raise ValueError("Choose features from the list.")
            role_id = roles[0].id if roles else None
            current_channel_id = self.extension("panel").settings["channel_id"]
            current_channel = log_channel(self.guild, current_channel_id) if role_id and current_channel_id else None
            if role_id is not None and log_ping_role(self.guild, role_id, current_channel) is None:
                raise ValueError("Choose a role Leonof can mention in the log channel.")
            return await self.save("panel", {"ping_role_id": role_id, "ping_features": features})

        role_id = settings["ping_role_id"]
        role = self.guild.get_role(role_id) if role_id is not None else None
        role_label = "None"
        if role_id is not None:
            mentionable_role = log_ping_role(self.guild, role_id, channel)
            role_label = mentionable_role.mention if mentionable_role else "Role unavailable for mentions"
        features = ", ".join(label for feature, label in LOG_FEATURES.items() if feature in settings["ping_features"])
        self.section(
            f"**Role to notify:** {role_label}\n**Notify for these features:** {features or 'None'}",
            self.form("Edit notifications", [
                ("Role to notify", ui.RoleSelect(min_values=0, default_values=[role] if role else [])),
                ("Notify for these features", ui.Select(min_values=0, max_values=len(LOG_FEATURES), options=[
                    discord.SelectOption(label=label, value=feature, default=feature in settings["ping_features"])
                    for feature, label in LOG_FEATURES.items()
                ])),
            ], set_notifications, summary="Only entries recorded in this log can ping the selected role."),
        )

    async def show_prompts(self, interaction):
        if not await self.cog.member_prompts_available(self.guild.id):
            self.text("Paid prompts are disabled in this server.")
            return
        prompt = await self.cog.prompts.current(self.guild.id, member_view=True)
        if prompt is None:
            self.text("There’s no paid prompt open right now.")
            return
        channel = self.guild.get_channel(prompt["channel_id"])
        permissions = channel.permissions_for(interaction.user) if channel is not None else discord.Permissions.none()
        if not (permissions.view_channel and permissions.read_message_history):
            self.text("There’s no paid prompt available in your channels right now.")
            return
        settings = self.extension("currency").settings
        ends = discord.utils.format_dt(prompt["ends_at"], "F")
        heading = f"### {title(prompt['title'])}\n" if prompt["title"] else ""
        self.text(f"{heading}{prompt_details(prompt, settings)}\n\n**Replies close:** {ends}")
        if (await DbParticipation(self.bot.db, self.guild.id).get(self.owner))["currency_paused"]:
            self.text(CURRENCY_PAUSED)
        self.row(ui.Button(label="Go to thread", url=f"https://discord.com/channels/{self.guild.id}/{prompt['message_id']}"))

    async def show_paid_prompts(self, interaction):
        prompts = self.cog.prompts
        settings = await prompts.settings(self.guild.id)
        manageable = await prompts.manageable(self.guild.id)
        current = await prompts.current(self.guild.id)
        channel_id = settings["channel_id"]
        channel = self.guild.get_channel(channel_id) if channel_id else None
        days = {str(day): label for day, label in enumerate(day_name)}
        start, end = settings["window_start"], settings["window_end"]
        allowed_days = ", ".join(days[str(day)] for day in sorted(settings["posting_days"]))
        slot = settings["next_at"]
        has_queue = any(prompt["state"] == "queued" for prompt in manageable)
        next_post = discord.utils.format_dt(slot, "F") if slot and has_queue and settings["enabled"] else "Waiting"
        cadence = settings["cadence_weeks"]
        self.text(
            f"**Status:** {toggle_status(settings['enabled'])}\n**Channel:** {channel_name(channel_id)}\n"
            f"**Schedule:** Every {cadence} {'week' if cadence == 1 else 'weeks'}, {allowed_days}\n"
            f"**Posting hours:** {start:%H:%M} to {end:%H:%M} ({settings['time_zone']})\n"
            f"**Reply window:** {settings['reply_hours']} hours\n**Next post:** {next_post}"
        )
        if not prompts.currency(self.guild.id).get("enabled"):
            self.text("Enable Currency and shop to post prompts and award rewards.")

        async def save_delivery(event, channels, hours):
            target = prompt_channel(self.guild, channels[0].id) if channels else None
            await apply_settings(self.bot.db, self.guild.id, {"paid_prompts": {
                "channel_id": target.id if target else None,
                "reply_hours": integer(hours, "Reply hours", minimum=1, maximum=168),
            }})
            return "Prompt delivery settings saved."

        async def save_schedule(event, weeks, weekdays, first, last, zone):
            try:
                if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", first) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", last):
                    raise ValueError
                first, last = time.fromisoformat(first), time.fromisoformat(last)
            except ValueError:
                raise ValueError("Enter the posting hours as HH:MM in 24-hour time.") from None
            if first >= last:
                raise ValueError("The end of the posting window must be after its start.")
            try:
                zone = ZoneInfo(zone.strip()).key
            except (ValueError, ZoneInfoNotFoundError):
                raise ValueError("Use a time zone such as America/New_York or UTC.") from None
            if not weekdays or set(weekdays) - days.keys():
                raise ValueError("Choose at least one posting day.")
            await apply_settings(self.bot.db, self.guild.id, {"paid_prompts": {
                "cadence_weeks": integer(weeks, "Weeks between prompts", minimum=1, maximum=52),
                "posting_days": sorted(map(int, weekdays)), "window_start": first, "window_end": last,
                "time_zone": zone, "next_at": None,
            }})
            return "Prompt schedule saved."

        self.row(
            self.form("Edit prompt delivery", [
                ("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS, min_values=0,
                                             default_values=[channel] if channel else [])),
                ("Reply window in hours", text_input(settings["reply_hours"])),
            ], save_delivery),
            self.form("Edit prompt schedule", [
                ("Weeks between prompts", text_input(cadence)),
                ("Posting days", ui.Select(max_values=7, options=[
                    discord.SelectOption(label=label, value=day, default=int(day) in settings["posting_days"])
                    for day, label in days.items()
                ])),
                ("Start hour (HH:MM)", text_input(start.strftime("%H:%M"))),
                ("End hour (HH:MM)", text_input(end.strftime("%H:%M"))),
                ("Time zone", text_input(settings["time_zone"])),
            ], save_schedule),
            self.paid_prompt_form(),
        )
        failed = current if current and current["last_error"] else None
        if failed is None:
            failed = await prompts.pending_result(self.guild.id, failed=True)
        if failed:
            self.text(f"**Prompt {failed['prompt_id']}:** {failed['last_error']}")

            async def recover(event, *, cancel=False):
                async def action():
                    await prompts.resolve_delivery(self.guild, failed["prompt_id"], cancel=cancel)
                    return "Cleared the failed prompt." if cancel else "The prompt will retry shortly."

                await self.change(event, action)

            actions = []
            if failed["message_id"]:
                actions.append(self.button("Retry", recover))
            if failed["state"] == "posting":
                async def cancel(event):
                    await recover(event, cancel=True)

                actions.append(self.button("Clear failed prompt", cancel, style=discord.ButtonStyle.danger))
            if actions:
                self.row(*actions)
        if current and current["state"] == "open":
            url = f"https://discord.com/channels/{self.guild.id}/{current['message_id']}"
            end_label = discord.utils.format_dt(current["ends_at"], "F")
            self.section(f"**Open prompt:** Replies close {end_label}.", ui.Button(label="View thread", url=url))
            self.row(self.stop_paid_prompt_form(current["prompt_id"]),
                     self.stop_paid_prompt_form(current["prompt_id"], delete=True))
        if not has_queue:
            self.text("The prompt queue is empty.")
        if not manageable:
            return
        has_stopped = any(prompt["state"] == "cancelled" for prompt in manageable)
        self.text("### Queue and stopped prompts" if has_stopped else "### Queue")
        names = []
        for prompt in manageable:
            name = prompt["title"] or prompt["body"].splitlines()[0]
            names.append(f"Stopped - {name}" if prompt["state"] == "cancelled" else name)
        start = self.list_page([title(name[:100]) for name in names])

        async def choose(event, values):
            await self.open_page(event, "paid_prompt", prompt_id=int(values[0]))

        self.select(ui.Select(placeholder="Choose a prompt" if has_stopped else "Choose a queued prompt", options=[
            discord.SelectOption(label=name[:100], value=str(prompt["prompt_id"]))
            for name, prompt in zip(names[start:start + PAGE_SIZE], manageable[start:start + PAGE_SIZE])
        ]), choose)

    def stop_paid_prompt_form(self, prompt_id, *, delete=False):
        label, confirmation = ("Delete prompt", "DELETE") if delete else ("Stop prompt", "STOP")

        async def stop(event, value):
            if value.strip().upper() != confirmation:
                raise ValueError(f"Type {confirmation} to confirm.")
            updated = await self.cog.prompts.stop(self.guild.id, prompt_id, delete=delete)
            if delete:
                if updated:
                    return "Deleted the prompt post. No rewards will be paid."
                return "The prompt was stopped. Discord couldn’t delete the post. Retry from the stopped prompt."
            if updated:
                return "Stopped the paid prompt. No rewards will be paid."
            return "The prompt was stopped. Discord couldn’t update the original post."

        summary = "No rewards will be paid."
        if delete:
            summary += " This permanently deletes the original Discord post."
        return self.form(label, [(f"Type {confirmation} to confirm", text_input(limit=len(confirmation)))],
                         stop, summary=summary, style=discord.ButtonStyle.danger)

    def paid_prompt_form(self, prompt=None):
        values = prompt or {}
        currency = self.cog.prompts.currency(self.guild.id)
        symbol = currency.get("symbol", "$$")[:12]

        async def save(event, body, requirements, participation, prize, collectible):
            if len(requirements) != 1:
                raise ValueError("Choose a reply requirement.")
            await self.cog.prompts.save_prompt(
                self.guild.id, values.get("prompt_id"), body.strip(), requirements[0],
                integer(participation, "Participation payout"), integer(prize, "Winner bonus"), collectible,
            )
            return "Prompt updated." if prompt else "Prompt added to the queue."

        return self.form("Edit prompt" if prompt else "Add prompt", [
            ("Prompt", text_input(values.get("body"), limit=2000, paragraph=True)),
            ("Reply requirement", ui.Select(options=choices(PROMPT_REQUIREMENTS, values.get("requirement", "any")))),
            (f"Participation payout ({symbol}, 0 for none)", text_input(values.get("participation_currency", 0))),
            (f"Winner bonus ({symbol}, 0 for none)", text_input(values.get("winner_currency", 0))),
            ("Award a random collectible", ui.Checkbox(default=values.get("collectible_draw", False))),
        ], save)

    async def show_paid_prompt(self, interaction):
        prompts = self.cog.prompts
        manageable = await prompts.manageable(self.guild.id)
        prompt = next((item for item in manageable if item["prompt_id"] == self.prompt_id), None)
        if prompt is None:
            self.text("This prompt is no longer available here.")
            return
        heading = title(prompt["title"] or "Paid prompt")
        if prompt["state"] == "cancelled":
            self.text(f"### {heading}\n{prompt['body']}\n\nThis prompt was stopped. No rewards will be paid.")
            self.row(self.stop_paid_prompt_form(self.prompt_id, delete=True))
            return
        currency = prompts.currency(self.guild.id) or {"symbol": "$$"}
        self.text(f"### {heading}\n{prompt_details(prompt, currency)}")

        async def edit_title(event, value):
            await prompts.set_title(self.guild.id, self.prompt_id, value)
            return "Prompt title saved."

        async def preview(event):
            if await self.interaction_check(event):
                settings = await prompts.settings(self.guild.id)
                ends_at = discord.utils.utcnow() + timedelta(hours=settings["reply_hours"])
                await ephemeral(event, prompt_post(prompt | {"ends_at": ends_at}, currency))

        async def move(event):
            async def action():
                await prompts.move_to_front(self.guild.id, self.prompt_id)
                return "Moved this prompt to the front of the queue."

            await self.change(event, action)

        async def remove(event):
            async def action():
                await prompts.delete_queued(self.guild.id, self.prompt_id)
                return "Removed the queued prompt."

            await self.change(event, action)
        self.row(
            self.paid_prompt_form(prompt), self.form("Edit title", [
                ("Title (optional)", text_input(prompt["title"], limit=PROMPT_TITLE_LIMIT, required=False)),
            ], edit_title, summary="Leave the title blank to use Paid prompt."),
            self.button("Preview post", preview), self.button("Move to front", move),
            self.button("Remove prompt", remove, style=discord.ButtonStyle.danger),
        )

    async def show_scheduled_messages(self, interaction):
        settings = await self.cog.scheduled.settings(self.guild.id)
        if not settings["enabled"]:
            self.text("Scheduled messages are off. Turn them on in Feature switches to send posts.")
        messages = await self.cog.scheduled.list(self.guild.id)
        start = self.list_page([
            f"**{title(message['body'].splitlines()[0][:50])}** in <#{message['channel_id']}> ("
            + (discord.utils.format_dt(message["next_at"], "f") if scheduled_status(message) == "Scheduled"
               else scheduled_status(message)) + ")"
            for message in messages
        ])
        if messages:
            async def select_message(event, values):
                await self.open_page(event, "scheduled_message", schedule_id=int(values[0]))

            options = [
                discord.SelectOption(
                    label=message["body"].splitlines()[0][:75], value=str(message["schedule_id"]),
                    description=FREQUENCIES[message["frequency"]],
                )
                for message in messages[start:start + PAGE_SIZE]
            ]
            self.select(ui.Select(placeholder="Manage a scheduled message", options=options), select_message)
        self.row(self.scheduled_message_form(), self.button("Preview message", self.preview_scheduled_draft))

    async def preview_scheduled_draft(self, interaction):
        if not await self.interaction_check(interaction):
            return

        async def preview(event, body, roles):
            if not await self.allowed(event, admin=True):
                return
            try:
                text = validated_scheduled_post_text(body.strip(), [role.id for role in roles])
            except ValueError as error:
                text = str(error)
            await ephemeral(event, text)

        await interaction.response.send_modal(PanelForm(
            "Preview scheduled message", [
                ("Message", text_input(limit=4000, paragraph=True)),
                ("Roles to ping (optional)", ui.RoleSelect(min_values=0, max_values=25)),
            ], preview, self.interaction_check,
        ))

    async def show_scheduled_message(self, interaction):
        scheduled = self.cog.scheduled
        message = await scheduled.get(self.guild.id, self.schedule_id)
        if message is None:
            self.text("This scheduled message is no longer available.")
            return

        roles = " ".join(f"<@&{role_id}>" for role_id in message["role_ids"]) or "None"
        next_at = message["next_at"]
        when = discord.utils.format_dt(next_at, "f") if next_at else "—"
        send_label = "Scheduled send" if message["paused"] else "Next send"
        zone = title(message["time_zone"])
        self.text(
            f"**Channel:** <#{message['channel_id']}>\n"
            f"**Schedule:** {FREQUENCIES[message['frequency']]}\n"
            f"**Starts ({zone}):** {message['starts_at']:%Y-%m-%d %H:%M}\n"
            f"**{send_label} (your time):** {when}\n"
            f"**Status:** {scheduled_status(message)}\n"
            f"**Roles to ping:** {roles}"
        )
        if message["last_error"]:
            self.text(message["last_error"])
        body = message["body"]
        self.text("### Message\n" + (body if len(body) <= 2800 else body[:2800] + "…"))

        async def set_paused(event):
            async def action():
                paused = not message["paused"]
                await scheduled.set_paused(self.guild.id, self.schedule_id, paused)
                verb = "paused" if paused else "resumed"
                await log_activity(self.bot, self.guild, "scheduled_messages",
                                   f"{event.user.mention} {verb} schedule {self.schedule_id}.")
                return "Scheduled message paused." if paused else "Scheduled message resumed."

            await self.change(event, action)

        async def delete(event, confirmation):
            if confirmation.strip() != "DELETE":
                raise ValueError("Type DELETE to confirm.")
            await scheduled.delete(self.guild.id, self.schedule_id)
            await log_activity(self.bot, self.guild, "scheduled_messages",
                               f"{event.user.mention} deleted schedule {self.schedule_id}.")
            return "Scheduled message deleted."

        async def preview(event):
            if not await self.interaction_check(event):
                return
            await event.response.defer(ephemeral=True, thinking=True)
            current = await scheduled.get(self.guild.id, self.schedule_id)
            text = (role_ping_text(current["body"], current["role_ids"]) if current
                    else "This scheduled message is no longer available.")
            await event.edit_original_response(view=message_view(text), allowed_mentions=NO_MENTIONS)

        controls = [self.scheduled_message_form(message), self.button("Preview message", preview)]
        if message["next_at"] is not None:
            controls.append(self.button("Resume" if message["paused"] else "Pause", set_paused))
        controls.append(self.form("Delete message", [
            ("Type DELETE to confirm", text_input(limit=6)),
        ], delete, style=discord.ButtonStyle.danger))
        self.row(*controls)

    def scheduled_message_form(self, message=None):
        values = message or {}
        channel = self.guild.get_channel(values["channel_id"]) if message else None
        roles = [role for role_id in values.get("role_ids", ()) if (role := self.guild.get_role(role_id))]
        date = f"{message['starts_at']:%Y-%m-%d %H:%M} {message['time_zone']}" if message else None

        async def save(event, channels, body, picked_roles, frequency, when):
            body = body.strip()
            role_ids = [role.id for role in picked_roles]
            validated_scheduled_post_text(body, role_ids)
            starts_at, time_zone = parse_schedule_time(when)
            next_at = next_send(starts_at, time_zone, frequency[0], discord.utils.utcnow())
            if next_at is None:
                raise ValueError("Choose a future date and time for a one-time message.")
            delivery_channel(self.guild, channels[0].id, role_ids)
            await self.cog.scheduled.save(
                self.guild.id, values.get("schedule_id"), channels[0].id, body, role_ids,
                starts_at, time_zone, frequency[0], next_at,
            )
            action = f"edited schedule {message['schedule_id']}" if message else "created a schedule"
            await log_activity(self.bot, self.guild, "scheduled_messages",
                               f"{event.user.mention} {action} in <#{channels[0].id}>.")
            return "Scheduled message saved."

        return self.form("Edit message" if message else "Schedule a message", [
            ("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS, default_values=[channel] if channel else [])),
            ("Message", text_input(values.get("body"), limit=4000, paragraph=True)),
            ("Roles to ping (optional)", ui.RoleSelect(min_values=0, max_values=25, default_values=roles)),
            ("Repeat", ui.Select(options=choices(FREQUENCIES, values.get("frequency", "once")))),
            ("Date, time, and time zone", ui.TextInput(
                default=date, placeholder="YYYY-MM-DD HH:MM America/New_York (UTC if omitted)", max_length=100,
            )),
        ], save)

    async def show_features(self, interaction):
        settings = await self.feature_settings()
        for key, (page, _) in FEATURES.items():
            if key not in settings:
                continue
            feature = settings[key]
            enabled = feature["enabled"]
            label = PAGES[page]
            heading = f"**{label}**"
            if enabled and key == "showcase" and feature["starts_at"] is None:
                heading += "\nSetup required"
            if enabled and key == "panel" and not (feature["channel_id"] and feature["features"]):
                heading += "\nSetup required"

            if key in ("showcase", "scheduled_messages", "paid_prompts"):
                async def update(event, *, key=key, label=label):
                    async def action():
                        if key == "showcase":
                            enabled = not (await self.cog.showcase.settings(self.guild.id))["enabled"]
                            await self.cog.showcase.save(self.guild, {"enabled": enabled})
                        elif key == "scheduled_messages":
                            enabled = not (await self.cog.scheduled.settings(self.guild.id))["enabled"]
                            changes = scheduled_enabled_settings(enabled)
                            await apply_settings(self.bot.db, self.guild.id, {"scheduled_messages": changes})
                        else:
                            enabled = not (await self.cog.prompts.settings(self.guild.id))["enabled"]
                            await apply_settings(self.bot.db, self.guild.id, {
                                "paid_prompts": {"enabled": enabled, "next_at": None},
                            })
                        return f"{label} is {toggle_status(enabled).lower()}."

                    await self.change(event, action)

                verb = "Disable" if enabled else "Enable"
                style = discord.ButtonStyle.secondary if enabled else discord.ButtonStyle.success
                button = self.button(f"{verb} {label.lower()}", update, style=style)
            else:
                button = self.toggle(key, "enabled", label)
            self.section(heading, button)

    async def show_moderation(self, interaction):
        settings = self.extension("moderation").settings
        modes = {"off": "Off", "allowlist": "Allowlist", "blocklist": "Blocklist"}

        def action_fields(prefix):
            return [
                ("Action", ui.Select(options=choices(ACTIONS, settings[f"{prefix}_action"]))),
                ("Timeout minutes (for Timeout)", text_input(settings[f"{prefix}_timeout_minutes"], required=False)),
            ]

        def action_changes(prefix, selection, minutes):
            if len(selection) != 1 or selection[0] not in ACTIONS:
                raise ValueError("Choose a moderation action.")
            changes = {f"{prefix}_action": selection[0]}
            if selection[0] == "timeout":
                changes[f"{prefix}_timeout_minutes"] = integer(minutes, "Timeout minutes", minimum=1, maximum=MAX_TIMEOUT_MINUTES)
            return changes

        def action_label(prefix):
            action = settings[f"{prefix}_action"]
            if action == "timeout":
                minutes = settings[f"{prefix}_timeout_minutes"]
                return f"Timeout for {minutes:,} {'minute' if minutes == 1 else 'minutes'}"
            return ACTIONS[action]

        self.text(f"**Status:** {toggle_status(settings['enabled'])}")
        for prefix, label, window_field, unit, max_window in (
            ("message", "Message spam", "message_window_seconds", "seconds", MAX_WINDOW_SECONDS),
            ("channel", "Channel spam", "channel_window_seconds", "seconds", MAX_WINDOW_SECONDS),
            ("reaction", "Reaction spam", "reaction_window_minutes", "minutes", MAX_REACTION_WINDOW_MINUTES),
        ):
            limit = settings[f"{prefix}_limit"]
            count_label = "Distinct channels to trigger" if prefix == "channel" else "Maximum per member"
            counted = prefix if limit == 1 else f"{prefix}s"
            window = settings[window_field]
            duration_unit = unit.removesuffix("s") if window == 1 else unit
            frequency = "in" if prefix == "channel" else "per"
            threshold = f"{limit} {counted} {frequency} {window} {duration_unit}"
            status = f"{threshold} ({action_label(prefix)})" if limit else "Off"

            async def save_limit(event, count, window, selection, minutes, *, prefix=prefix,
                                 window_field=window_field, max_window=max_window):
                return await self.save("moderation", action_changes(prefix, selection, minutes) | {
                    f"{prefix}_limit": integer(count, "Limit", maximum=MAX_LIMIT),
                    window_field: integer(window, "Window", minimum=1, maximum=max_window),
                })

            self.section(f"**{label}:** {status}", self.form(f"Edit {label.lower()}", [
                (f"{count_label} (0 = off)", text_input(limit)),
                (f"Window in {unit}", text_input(settings[window_field])),
                *action_fields(prefix),
            ], save_limit))

        async def links(event, selection, domains, patterns, allow_discord_media, allow_common_media):
            if len(selection) != 1 or selection[0] not in modes:
                raise ValueError("Choose a link policy.")
            domains, patterns = parse_link_rules(domains, patterns)
            return await self.save("moderation", {
                "link_mode": selection[0], "link_domains": domains, "link_patterns": patterns,
                "allow_discord_media_links": allow_discord_media,
                "allow_common_media_links": allow_common_media,
            })

        self.section(f"**Link policy:** {modes[settings['link_mode']]}\n"
                     f"{len(settings['link_domains'])} domain rules and "
                     f"{len(settings['link_patterns'])} regular expressions\n"
                     "Same-server message links are exempt. Media options apply in allowlist mode.",
                     self.form("Edit link policy", [
                         ("Policy", ui.Select(options=choices(modes, settings["link_mode"]))),
                         ("Domains, one per line", text_input("\n".join(settings["link_domains"]),
                                                              limit=MODERATION_LIST_LIMIT,
                                                              paragraph=True, required=False)),
                         ("Regular expressions, one per line", text_input("\n".join(settings["link_patterns"]),
                                                                          limit=MODERATION_LIST_LIMIT,
                                                                          paragraph=True, required=False)),
                         ("Allow Discord media links", ui.Checkbox(default=settings["allow_discord_media_links"])),
                         ("Allow common GIF and image links", ui.Checkbox(
                             default=settings["allow_common_media_links"],
                         )),
                     ], links))
        async def content(event, value, selection, minutes):
            terms = list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))
            if not moderation_list_fits(terms):
                raise ValueError(f"Use up to {MODERATION_LIST_LIMIT:,} characters for the content blocklist.")
            return await self.save("moderation", {"content_terms": terms} | action_changes("content", selection, minutes))

        count = len(settings["content_terms"])
        content_status = f"{count} {'term' if count == 1 else 'terms'} ({action_label('content')})" if count else "Off"
        self.section(f"**Content blocklist:** {content_status}", self.form("Edit content blocklist", [
            ("Terms or phrases, one per line", text_input("\n".join(settings["content_terms"]),
                                                          limit=MODERATION_LIST_LIMIT, paragraph=True, required=False)),
            *action_fields("content"),
        ], content))

        async def moderate(event, members, message_id, warn, note):
            moderation = self.bot.get_cog("Moderation")
            return await moderation.moderate_member(
                event.user, members[0], event.channel_id, message_id, note, warn=warn,
            )

        self.section("**Moderate a member**\nRemove a post and its points, issue a public warning, or do both.",
                     self.form("Moderate member", [
                         ("Member", ui.UserSelect()),
                         ("Message ID or link", text_input(limit=200, required=False)),
                         ("Warn member", ui.Checkbox()),
                         ("Warning note (optional)",
                          text_input(limit=WARNING_NOTE_LIMIT, paragraph=True, required=False)),
                     ], moderate, summary="Supply a message ID or link to remove a post. "
                                         "Check Warn member to post a public warning.", private_response=True))

        async def pre_ban(event, value, reason):
            user_id = integer(value, "Discord user ID", minimum=1, maximum=2**64 - 1)
            await self.bot.get_cog("Moderation").pre_ban(self.guild, event.user, user_id, reason.strip())
            return f"Banned Discord user `{user_id}`."

        self.section("**Ban by Discord ID**\nBan a Discord user even if they haven’t joined this server.",
                     self.form("Ban by Discord ID", [
                         ("Discord user ID to ban", text_input(limit=20)),
                         ("Reason (optional)", text_input(limit=400, required=False)),
                     ], pre_ban))

    async def show_showcase(self, interaction):
        showcase = self.cog.showcase
        settings = await showcase.settings(self.guild.id)
        vote_key = voting_emoji_key(settings)
        custom_emoji = self.guild.get_emoji(settings["emoji_id"]) if settings["emoji_id"] else None
        emoji_label = custom_emoji or settings["emoji_id"] or settings["emoji_text"]
        source_ids = settings["source_channels"]
        destination_id = settings["destination_id"]
        announce_in_source = settings["announce_in_source"]
        destination = self.guild.get_channel(destination_id) if destination_id else None
        default_destination = [destination] if destination else []
        results_channel = "Each winning post’s channel" if announce_in_source else channel_name(destination_id)
        sources = ", ".join(f"<#{channel_id}>" for channel_id in source_ids) or "None selected"
        winner_options = {"overall": "One overall", "per_channel": "One per eligible channel"}
        winner_mode = "per_channel" if settings["winner_per_channel"] else "overall"
        currency = self.extension("currency")
        currency_award = showcase.currency_label(self.guild.id, settings["currency_award"])
        weekday = settings["round_weekday"]
        self.text(
            f"**Status:** {toggle_status(settings['enabled'])}\n"
            f"**Source channels:** {sources}\n"
            f"**Results channel:** {results_channel}\n"
            f"**Voting emoji:** {emoji_label or 'None selected'}\n"
            f"**Winners per round:** {winner_options[winner_mode]}\n"
            f"**Minimum votes:** {settings['minimum_votes']:,}\n"
            f"**Reputation points per winner:** {settings['award']:,}\n"
            f"**Currency per winner:** {currency_award}\n"
            f"**Round schedule:** {showcase_schedule_label(settings)}"
        )
        if settings["currency_award"] and not (currency and currency.settings["enabled"]):
            self.text("Enable Currency and shop in Feature switches to pay showcase currency awards.")
        if settings["starts_at"] is not None:
            now = discord.utils.utcnow()
            current = settings["starts_at"] <= now
            self.text(
                f"**{'Eligible posts from' if current else 'Next round opens'}:** "
                f"{discord.utils.format_dt(settings['starts_at'], 'F')}\n"
                f"**{'Current' if current else 'Next'} round closes:** {discord.utils.format_dt(settings['ends_at'], 'F')}"
            )
            if settings["enabled"] and now < settings["ends_at"] and (
                not current or await showcase.earliest_start(self.guild.id, settings, settings["ends_at"]) < settings["starts_at"]
            ):
                async def start_now(event):
                    async def action():
                        await showcase.save(self.guild, {}, start_now=True)
                        return "Showcase eligibility updated."

                    await self.change(event, action)

                label = "Include earlier posts" if current else "Start round now"
                self.row(self.button(label, start_now, style=discord.ButtonStyle.primary))
        elif settings["enabled"]:
            self.text("Choose source channels and a voting emoji to start the first round." if announce_in_source
                      else "Choose source channels, a results channel, and a voting emoji to start the first round.")
        if vote_key:
            self.text("-# Changing the voting emoji voids the current round. Only newer posts can enter with the new emoji.")
        if not settings["enabled"]:
            self.text("Set the channels and emoji, then enable the showcase in Feature switches "
                      "to start the first round.")

        async def update_channels(event, sources, destinations):
            await showcase.save(self.guild, {
                "source_channels": [channel.id for channel in sources],
                "destination_id": destinations[0].id if destinations else None,
            })
            return "Showcase channels saved."

        async def update_voting(event, vote_emoji, minimum, award, currency_award, confirmation=""):
            key = reputation_emoji_key(vote_emoji)
            changes = {"emoji_id": None, "emoji_text": key}
            if key.isascii() and key.isdecimal():
                selected = self.guild.get_emoji(int(key))
                if selected is None or not selected.is_usable():
                    raise ValueError("Choose a custom emoji from this server that Leonof can use.")
                changes = {"emoji_id": selected.id, "emoji_text": None}
            current = voting_emoji_key(await showcase.settings(self.guild.id))
            if current and current != voting_emoji_key(changes) and confirmation.strip() != "RESET":
                raise ValueError("Changing the voting emoji voids the current round. Type RESET to confirm.")
            await showcase.save(self.guild, changes | {
                "minimum_votes": integer(minimum, "Minimum votes", minimum=1),
                "award": integer(award, "Winner’s reputation points"),
                "currency_award": integer(currency_award, "Currency per winner"),
            })
            return "Showcase voting settings saved."

        async def update_schedule(event, days, closing, time_zone, weekdays):
            try:
                close_time = datetime.strptime(closing.strip(), "%H:%M").time()
            except ValueError:
                raise ValueError("Use 24-hour time in HH:MM format.") from None
            try:
                zone = ZoneInfo(time_zone.strip())
            except (ValueError, ZoneInfoNotFoundError):
                raise ValueError("Use a time zone like America/New_York, Europe/London, or UTC.") from None
            await showcase.save(self.guild, {
                "round_days": integer(days, "Days between rounds", minimum=1, maximum=3650),
                "round_weekday": None if weekdays[0] == "none" else int(weekdays[0]),
                "close_time": close_time, "time_zone": zone.key,
            })
            return "Showcase schedule saved. Changes apply starting with the next round."

        async def update_winners(event, modes, in_source=False):
            per_channel = modes[0] == "per_channel"
            await showcase.save(self.guild, {
                "winner_per_channel": per_channel,
                "announce_in_source": per_channel and in_source,
            })
            return "Showcase winner settings saved."

        async def preview_winner(event):
            if not await self.interaction_check(event):
                return
            fields = [
                ("Message link", text_input(limit=200)),
                ("Sample vote count", text_input(settings["minimum_votes"], limit=10)),
            ]
            await event.response.send_modal(PanelForm(
                "Preview winner", fields, self.preview_showcase_winner, self.interaction_check,
            ))

        channel_form = self.form("Edit channels", [
            ("Source channels", ui.ChannelSelect(channel_types=TEXT_CHANNELS, max_values=25, default_values=[
                channel for channel_id in source_ids if (channel := self.guild.get_channel(channel_id))
            ])),
            ("Results channel", ui.ChannelSelect(
                channel_types=TEXT_CHANNELS, default_values=default_destination,
                min_values=0 if announce_in_source else 1,
            )),
        ], update_channels)
        voting_fields = [
            ("Voting emoji or custom emoji ID", text_input(emoji_label)),
            ("Minimum votes", text_input(settings["minimum_votes"])),
            ("Reputation points per winner", text_input(settings["award"])),
            ("Currency per winner (0 = off)", text_input(settings["currency_award"], limit=10)),
        ]
        if vote_key:
            voting_fields.append(("Type RESET to change the emoji", text_input(limit=5, required=False)))
        weekdays = {"none": "No fixed weekday"} | {str(index): day for index, day in enumerate(day_name)}
        schedule_form = self.form("Edit schedule", [
            ("Days between rounds (1 = daily, 7 = weekly)", text_input(settings["round_days"], limit=4)),
            ("Round changeover time (HH:MM)", text_input(f"{settings['close_time']:%H:%M}", limit=5)),
            ("Time zone", text_input(settings["time_zone"])),
            ("Round day (7, 14, 21 days, etc.)", ui.Select(
                options=choices(weekdays, "none" if weekday is None else str(weekday)),
            )),
        ], update_schedule)
        winner_fields = [("Winners per round", ui.Select(options=choices(winner_options, winner_mode)))]
        if settings["winner_per_channel"]:
            winner_fields.append(("Announce in each winning channel", ui.Checkbox(default=announce_in_source)))
        winners_form = self.form("Edit winners", winner_fields, update_winners)
        self.row(channel_form, self.form("Edit voting", voting_fields, update_voting), schedule_form, winners_form,
                 self.button("Preview winner", preview_winner))
        pin_options = choices({"post": "Publish only", "pin": "Publish and pin"}, "post")
        self.row(self.form("Publish showcase rules", [
            ("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS, default_values=default_destination)),
            ("Pin the rules post", ui.Select(options=pin_options)),
        ], self.publish_showcase_rules))
        self.section("**Reminders**\nScheduled messages must be enabled to send showcase reminders.",
                     self.link("showcase_reminders", "Reminder settings"))

    async def show_showcase_reminders(self, interaction):
        showcase = self.cog.showcase
        settings = await showcase.settings(self.guild.id)
        scheduler = await self.cog.scheduled.settings(self.guild.id)
        self.text(f"**Scheduled messages:** {toggle_status(scheduler['enabled'])}\n"
                  "Enable Scheduled messages in Feature switches to send showcase reminders.")
        channel_id = settings["destination_id"]
        scope = "overall"
        if settings["winner_per_channel"]:
            channels = [self.guild.get_channel(channel_id) for channel_id in settings["source_channels"]]
            eligible = sorted((channel for channel in channels if channel is not None),
                              key=lambda channel: channel.name.casefold())
            if not eligible:
                self.text("Choose eligible channels in Showcase settings first.")
                return
            names = {str(channel.id): f"#{channel.name}" for channel in eligible}
            if str(self.channel_id) not in names:
                self.channel_id = eligible[0].id
            channel_id = self.channel_id
            scope = str(channel_id)

            async def select_channel(event, values):
                await self.open_page(event, self.page, channel_id=int(values[0]))

            picker = ui.Select(placeholder="Choose an eligible channel", options=choices(names, scope))
            self.select(picker, select_channel)
        elif channel_id is None:
            self.text("Choose a showcase results channel first.")
            return

        reminder = settings["reminders"].get(scope)
        all_eligible = bool(reminder and reminder.get("all_eligible"))
        destination = "All eligible channels" if all_eligible else f"<#{channel_id}>"
        role_id = reminder["role_id"] if reminder else None
        role = self.guild.get_role(int(role_id)) if role_id else None
        text = f"**Post in:** {destination}\n**Reminder:** {toggle_status(reminder is not None)}"
        if reminder:
            role_label = f"<@&{role_id}>" if role_id else "None"
            text += (f"\n**Hours before voting closes:** {reminder['hours']:,}"
                     f"\n**Role to ping:** {role_label}")
        self.text(text)
        self.text("-# A reminder is skipped if its send time falls before the round opens.")

        async def save(event, value, roles, destinations=()):
            hours = integer(value, "Hours before voting closes", minimum=1, maximum=MAX_REMINDER_HOURS)
            send_to_all = bool(destinations and destinations[0] == "eligible")
            role_id = roles[0].id if roles else None
            await showcase.set_reminder(self.guild, scope, hours, role_id, all_eligible=send_to_all)
            target = "all eligible channels" if send_to_all else f"<#{channel_id}>"
            await log_activity(self.bot, self.guild, "showcase",
                               f"{event.user.mention} set a reminder for {target}.")
            return "Showcase reminder saved."

        async def disable(event):
            async def action():
                await showcase.set_reminder(self.guild, scope, None)
                await log_activity(self.bot, self.guild, "showcase",
                                   f"{event.user.mention} disabled the reminder for {destination}.")
                return "Showcase reminder disabled."

            await self.change(event, action)

        fields = [
            ("Hours before voting closes", text_input(reminder["hours"] if reminder else 1, limit=5)),
            ("Role to ping (optional)", ui.RoleSelect(min_values=0, default_values=[role] if role else [])),
        ]
        if scope == "overall":
            fields.append(("Post in", ui.Select(options=choices({
                "results": "Results channel", "eligible": "All eligible channels",
            }, "eligible" if all_eligible else "results"))))
        buttons = [self.form("Edit reminder" if reminder else "Set reminder", fields, save)]
        if reminder:
            buttons.append(self.button("Disable reminder", disable))
        self.row(*buttons)

    async def publish_showcase_rules(self, event, channels, after_publish):
        channel = delivery_channel(self.guild, channels[0].id, ())
        pin = after_publish[0] == "pin"
        if pin and not channel.permissions_for(self.guild.me).pin_messages:
            raise ValueError("Leonof needs Pin Messages in the selected channel to pin the rules.")
        showcase = self.cog.showcase
        settings = await showcase.settings(self.guild.id)
        currency = self.extension("currency")
        bonus = None
        if settings["currency_award"] and currency and currency.settings["enabled"]:
            bonus = showcase.currency_label(self.guild.id, settings["currency_award"])
        view = showcase_rules_view(self.guild, settings, channel_id=channel.id, currency_bonus=bonus)
        post = await channel.send(view=view, allowed_mentions=NO_MENTIONS, nonce=event.id)
        status = f"Published the [showcase rules]({post.jump_url})."
        if pin:
            try:
                await post.pin(reason="Published showcase rules")
            except discord.HTTPException as error:
                logger.warning(f"Could not pin showcase rules in guild {self.guild.id}, channel {channel.id}: {error}")
                status += " Discord could not pin the post."
            else:
                status += " Pinned the post."
        await log_activity(self.bot, self.guild, "showcase",
                           f"{event.user.mention} published the [showcase rules]({post.jump_url}) in <#{channel.id}>.")
        return status

    async def preview_showcase_winner(self, event, link, votes):
        if not await self.allowed(event, admin=True):
            return
        await event.response.defer(ephemeral=True, thinking=True)
        try:
            count = integer(votes, "Sample vote count", minimum=1)
            message = await message_from_link(self.guild, link)
            permissions = message.channel.permissions_for(event.user)
            if not (permissions.view_channel and permissions.read_message_history):
                raise ValueError("Choose a message you can read.")
            if not (urls := media_urls(message)):
                raise ValueError("Choose a message with an image or video supported by the showcase.")
            showcase = self.cog.showcase
            settings = await showcase.settings(self.guild.id)
            currency = self.extension("currency")
            bonus = None
            if settings["currency_award"] and currency and currency.settings["enabled"]:
                bonus = showcase.currency_label(self.guild.id, settings["currency_award"])
            view = winner_view(message, settings, urls, votes=count, award=settings["award"],
                               per_channel=settings["winner_per_channel"], currency_bonus=bonus)
        except ValueError as error:
            view = message_view(str(error))
        except discord.Forbidden:
            view = message_view("Leonof needs permission to view the channel and read its message history.")
        except (discord.HTTPException, Error):
            logger.exception(f"Could not preview a showcase winner in guild {self.guild.id}")
            view = message_view("Leonof could not load the showcase preview. Try again.")
        await event.edit_original_response(view=view, allowed_mentions=NO_MENTIONS)

    async def show_points_settings(self, interaction):
        self.section("**Reputation**\nSet reaction channels, emoji awards, and the message age limit.", self.link("reputation"))
        self.section("**Activity**\nChoose channels, awards, and limits for messages, media, and reactions.", self.link("activity"))
        self.section("**Leveling**\nSet point thresholds and configure level roles.", self.link("leveling"))
        self.section("**Reputation announcements**\nChoose channels for level and role notices and reputation updates.",
                     self.link("announcements"))
        self.section("**Member adjustments**\nSet a member’s reputation or activity points.", self.link("point_tools", "Adjust points"))

    async def show_currency_settings(self, interaction):
        self.section("**Currency**\nSet the name, symbol, and payday allowance.", self.link("currency"))
        self.section("**Payday claims**\nUndo a member’s latest payday claim.", self.link("payday_revert"))
        self.section("**Timed bonuses**\nOffer a one-time payout during a claim window.", self.link("manage_bonuses"))
        self.section("**Member wallets**\nAdd or remove currency from a member’s wallet.", self.link("wallet_tools"))
        self.section("**Collectibles**\nAdd, edit, list, or unlist items in this server’s shop.", self.link("manage_shop"))
        self.section("**Member collections**\nRemove a purchased collectible and refund its original price.",
                     self.link("manage_collections"))
        self.section("**Collectible battles**\nSchedule battles, set prizes, or start a battle manually.",
                     self.link("battles"))

    async def show_battles(self, interaction):
        battles = self.cog.battles
        settings = await battles.settings(self.guild.id)
        open_round = await battles.open_round(self.guild.id)
        enabled = settings["enabled"]
        channel = self.guild.get_channel(settings["channel_id"])
        ping_role_id = settings["ping_role_id"]
        ping_role = self.guild.get_role(ping_role_id) if ping_role_id is not None else None
        ping_label = ping_role.mention if ping_role else "None" if ping_role_id is None else "Role unavailable"
        collections = await battle_collections(self.bot.db, self.guild.id) if settings["collection_keys"] else {}
        included = [collections.get(key, key) for key in settings["collection_keys"]]
        names = ", ".join(title(name) for name in included[:5])
        if len(included) > 5:
            names += f" and {len(included) - 5:,} more"
        days = settings["round_days"]
        cadence = "Daily" if days == 1 else f"Every {days:,} days"
        schedule = f"{cadence} at {settings['start_time']:%H:%M} UTC" if settings["scheduled"] else "Off"
        start_days = settings["start_days"]
        if settings["scheduled"] and len(start_days) < 7:
            schedule += "\n**Allowed start days (UTC):** " + ", ".join(day_name[day - 1] for day in start_days)
        currency = self.extension("currency")
        currency_settings = currency.settings if currency else {"symbol": "$$"}
        automatic = enabled and settings["scheduled"] and channel and currency_settings.get("enabled")
        prize = amount_label(settings["winner_prize"], currency_settings) if settings["winner_prize"] else "None"
        cap, window = settings["member_prize_limit"], settings["member_prize_days"]
        member_limit = f"{cap:,} in {window:,} days" if cap else "Off"
        self.text(f"**Status:** {toggle_status(enabled)}\n"
                  f"**Battle channel:** {channel_name(settings['channel_id'])}\n"
                  f"**Role to ping:** {ping_label}\n"
                  f"**Automatic battles:** {schedule}\n"
                  f"**Eligible collections:** {names or 'All collections and standalone items'}\n"
                  f"**Minimum votes:** {settings['minimum_votes']:,}\n"
                  f"**Reveal voters:** {'Yes' if settings['reveal_voters'] else 'No'}\n"
                  f"**Winner’s prize:** {prize}\n"
                  f"**Max payouts per member:** {member_limit}\n"
                  "**Server payout limit:** One prize per day, resetting at midnight UTC")
        if automatic and (next_at := settings["scheduled_at"]):
            self.text(f"The next battle will begin at {discord.utils.format_dt(next_at, 'f')}.")
        if open_round is not None:
            async def edit_deadline(event, value):
                local_time, zone = parse_schedule_time(value)
                deadline = local_time.replace(tzinfo=ZoneInfo(zone))
                await battles.edit_deadline(self.guild.id, open_round["battle_id"], deadline)
                label = discord.utils.format_dt(deadline, "F")
                await log_activity(self.bot, self.guild, "battles",
                                   f"{event.user.mention} set battle {open_round['battle_id']} to close at {label}.")
                return f"Voting now closes at {label}."

            deadline = open_round["ends_at"]
            deadline_form = self.form("Edit voting deadline", [
                ("Closing date and time (UTC if omitted)", text_input(f"{deadline.astimezone(UTC):%Y-%m-%d %H:%M}")),
            ], edit_deadline, summary="Use YYYY-MM-DD HH:MM. An optional time zone can follow the time.")
            self.section(f"**Voting closes:** {discord.utils.format_dt(deadline, 'F')}", deadline_form)

        async def toggle(event):
            async def save():
                current = await self.cog.battles.settings(self.guild.id)
                state = not current["enabled"]
                changes = battle_schedule_changes(current, {"enabled": state}, discord.utils.utcnow())
                await apply_settings(self.bot.db, self.guild.id, {"battles": changes})
                return f"Collectible battles are {toggle_status(state).lower()}."

            await self.change(event, save)

        async def configure(event, channels, votes, reveal, roles):
            selected = battle_channel(self.guild, channels[0].id) if channels else None
            if selected is None and (await self.cog.battles.settings(self.guild.id))["scheduled"]:
                raise ValueError("Turn off automatic battles before clearing the battle channel.")
            role_id = roles[0].id if roles else None
            if role_id is not None:
                if selected is None:
                    raise ValueError("Choose a battle channel before selecting a role to ping.")
                delivery_channel(self.guild, selected.id, [role_id])
            changes = {
                "channel_id": selected.id if selected else None,
                "minimum_votes": integer(votes, "Minimum votes", minimum=1),
                "reveal_voters": reveal[0] == "yes",
                "ping_role_id": role_id,
            }
            await apply_settings(self.bot.db, self.guild.id, {"battles": changes})
            return "Battle settings saved."

        async def configure_schedule(event, scheduled, days, start_time, weekdays):
            current = await self.cog.battles.settings(self.guild.id)
            if scheduled:
                battle_channel(self.guild, current["channel_id"])
            if not weekdays:
                raise ValueError("Choose at least one day to start battles.")
            changes = {
                "scheduled": scheduled,
                "round_days": integer(days, "Days between battles", minimum=1, maximum=MAX_BATTLE_DAYS),
                "start_time": time_of_day(start_time.strip()),
                "start_days": sorted({integer(day, "Start day", minimum=1, maximum=7) for day in weekdays}),
            }
            changes = battle_schedule_changes(current, changes, discord.utils.utcnow())
            await apply_settings(self.bot.db, self.guild.id, {"battles": changes})
            return "Battle schedule saved."

        async def configure_collections(event, names):
            available = await battle_collections(self.bot.db, self.guild.id)
            keys = battle_collection_keys(names.splitlines(), available)
            await apply_settings(self.bot.db, self.guild.id, {"battles": {"collection_keys": keys}})
            return "Eligible battle collections saved."

        async def configure_prizes(event, amount, limit, days):
            changes = {
                "winner_prize": integer(amount, "Winner’s prize", maximum=MAX_CURRENCY_BALANCE),
                "member_prize_limit": integer(limit, "Max payouts per member"),
                "member_prize_days": integer(days, "Rolling window (days)", minimum=1, maximum=MAX_BATTLE_DAYS),
            }
            await apply_settings(self.bot.db, self.guild.id, {"battles": changes})
            return "Battle prize settings saved."

        async def opt_in(event, members):
            member = members[0]
            if not isinstance(member, discord.Member) or member.guild.id != self.guild.id:
                raise ValueError("Choose a member of this server.")
            await self.cog.battles.set_opt_in(member, True, require_enabled=False)
            await log_activity(self.bot, self.guild, "battles", f"{event.user.mention} opted in {member.mention}.")
            return f"{member.mention} is opted in to collectible battles."

        async def start_next(event):
            await self.change(event, lambda: self.cog.battles.start_scheduled(self.guild, start_now=True))

        def start_form(*, is_test):
            async def start(event, first, second, first_item, second_item, duration):
                seconds = integer(duration, "Voting duration", minimum=1)
                items = await DbCurrency(self.bot.db, self.guild.id).items(admin=True, standalone_effects=True)
                selected = (battle_item(items, first_item), battle_item(items, second_item))
                return await self.cog.battles.start_manual(
                    self.guild, (first[0], second[0]), selected, seconds, is_test=is_test,
                )

            label = "Start a test battle" if is_test else "Start a paid battle"
            form = self.form(label, [
                ("First member", ui.UserSelect()),
                ("Second member", ui.UserSelect()),
                ("First collectible ID or title", text_input()),
                ("Second collectible ID or title", text_input()),
                ("Voting duration (seconds)", text_input(60, limit=10)),
            ], start)
            form.disabled = not (enabled and channel and (
                is_test or settings["winner_prize"] and currency and currency.settings.get("enabled")
            ))
            return form

        configure_form = self.form("Edit battle settings", [
            ("Battle channel", ui.ChannelSelect(
                channel_types=[discord.ChannelType.text], min_values=0, default_values=[channel] if channel else [],
            )),
            ("Minimum votes", text_input(settings["minimum_votes"], limit=10)),
            ("Reveal voters after closing", ui.Select(
                options=choices({"no": "No", "yes": "Yes"}, "yes" if settings["reveal_voters"] else "no"),
            )),
            ("Role to ping (optional)", ui.RoleSelect(min_values=0, default_values=[ping_role] if ping_role else [])),
        ], configure)
        schedule_form = self.form("Edit battle schedule", [
            ("Schedule automatic battles", ui.Checkbox(default=settings["scheduled"])),
            ("Days between battles", text_input(days, limit=4)),
            ("Start time (HH:MM UTC)", text_input(f"{settings['start_time']:%H:%M}", limit=5)),
            ("Allowed start days (UTC)", ui.Select(options=[
                discord.SelectOption(label=name, value=str(day), default=day in start_days)
                for day, name in enumerate(day_name, start=1)
            ], max_values=7)),
        ], configure_schedule, summary="Voting lasts 24 hours for each day between battles. "
                                       "Excluded days delay the next start.")
        collections_form = self.form("Edit eligible collections", [
            ("Collection names, one per line",
             text_input("\n".join(included) or None, limit=BATTLE_COLLECTIONS_LIMIT, paragraph=True, required=False)),
        ], configure_collections, summary="Leave blank to include all collections and standalone items.")
        prizes_form = self.form("Edit battle prizes", [
            (f"Winner’s prize ({currency_settings['symbol']})", text_input(settings["winner_prize"], limit=19)),
            ("Max payouts per member (0 = no member cap)", text_input(cap, limit=10)),
            ("Rolling window (days)", text_input(window, limit=4)),
        ], configure_prizes, summary="Set the prize to 0 to disable payouts.")
        opt_in_form = self.form("Opt in member", [("Member", ui.UserSelect())], opt_in)
        opt_in_form.disabled = not currency_settings.get("enabled")
        self.row(self.button("Disable battles" if enabled else "Enable battles", toggle),
                 configure_form, schedule_form, collections_form, prizes_form)
        battle_actions = [start_form(is_test=True), start_form(is_test=False), opt_in_form]
        if automatic:
            start_button = self.button("Start next battle now", start_next, style=discord.ButtonStyle.primary)
            start_button.disabled = open_round is not None
            battle_actions.insert(0, start_button)
        self.row(*battle_actions)

    async def show_wallet_tools(self, interaction):
        currency = self.bot.get_cog("Currency")
        if currency is None or not currency.settings(self.guild.id).get("enabled"):
            self.disabled(interaction, "Enable currency to adjust member wallets.")
            return

        async def select_member(interaction, members):
            member = members[0]

            async def summary():
                balance = (await currency.db(self.guild.id).wallet(member.id))["balance"]
                value = amount_label(balance, currency.settings(self.guild.id))
                return f"**Member:** {member.mention}\n**Current balance:** {value}"

            async def adjust(event, actions, value):
                amount = integer(value, "Amount", minimum=1, maximum=MAX_CURRENCY_BALANCE)
                if actions[0] == "remove":
                    amount = -amount
                return await currency.adjust_balance(self.guild, member.id, amount, event.id, actor=event.user)

            await self.form("Adjust currency", [
                ("Action", ui.Select(options=choices({"add": "Add currency", "remove": "Remove currency"}))),
                ("Amount", text_input(limit=19)),
            ], adjust, summary=summary).callback(interaction)

        self.select(ui.UserSelect(placeholder="Choose a member"), select_member)

    async def show_reaction_roles(self, interaction):
        self.section("**Groups**\nAttach groups to Discord messages and assign roles to emoji.", self.link("reaction_groups", "Manage groups"))
        self.section("**Posts**\nPublish or edit messages for reaction role groups.", self.link("reaction_posts", "Manage posts"))

    def disabled(self, interaction, message):
        self.text(message)
        if interaction.permissions.administrator:
            self.row(self.link("features", style=discord.ButtonStyle.primary))

    async def show_wallet(self, interaction):
        currency = self.bot.get_cog("Currency")
        if currency is None:
            self.text("Currency is unavailable.")
            return
        settings = currency.settings(self.guild.id)
        db = currency.db(self.guild.id)
        if self.gift:
            quote = self.gift
            self.text(
                f"### Confirm gift\n**Recipient:** <@{quote.recipient_id}>\n"
                f"**Amount:** {amount_label(quote.amount, settings)}\n"
                f"**Wallet before:** {amount_label(quote.balance, settings)}\n"
                f"**Wallet after:** {amount_label(quote.balance - quote.amount, settings)}"
            )

            async def confirm(event):
                await self.change(event, lambda: currency.confirm_currency_gift(event.user, quote))

            self.row(self.button("Confirm gift", confirm, style=discord.ButtonStyle.primary), self.link("wallet", "Cancel"))
            return

        wallet = await db.wallet(self.owner)
        self.text(f"**{title(settings['name'])} balance:** {amount_label(wallet['balance'], settings)}")
        paused = (await DbParticipation(self.bot.db, self.guild.id).get(self.owner))["currency_paused"]
        if paused:
            self.text(CURRENCY_PAUSED)

        async def wallet_summary():
            current = (await db.wallet(self.owner))["balance"]
            return f"**Your wallet balance:** {amount_label(current, currency.settings(self.guild.id))}"

        async def gift_quote(event, members, amount):
            amount = integer(amount, "Amount", minimum=1, maximum=MAX_CURRENCY_BALANCE)
            return await currency.currency_gift_quote(event.user, members[0].id, amount)

        gift = self.form("Gift currency", [
            ("Recipient", ui.UserSelect()),
            ("Amount", text_input(limit=19)),
        ], gift_quote, summary=wallet_summary)
        gift.disabled = paused or wallet["balance"] == 0
        controls = [gift]
        if settings["payday_amount"]:
            async def payday(event):
                await self.change(event, lambda: currency.claim_payday(event.user))

            claim = self.button("Claim payday", payday, style=discord.ButtonStyle.primary)
            claim.disabled = paused
            controls.append(claim)
            _, reset = payday_window(
                settings["payday_reset_hour"], settings["payday_time_zone"], discord.utils.utcnow(),
            )
            self.text(
                f"**Payday:** {amount_label(settings['payday_amount'], settings)} daily\n"
                f"**Next reset:** {discord.utils.format_dt(reset, 'f')}"
            )
            if threshold := settings["payday_activity_threshold"]:
                self.text(f"**Activity bonus:** Up to {amount_label(PAYDAY_ACTIVITY_BONUS, settings)}, "
                          "based on activity points earned between the last two payday resets. "
                          f"Full bonus at {threshold:,} activity points.")
        self.row(*controls, self.link("timed_bonuses"), self.link("participation"))

        history = await db.history(self.owner, self.before)
        self.text("**Transaction history**")
        lines = []
        for entry in history[:15]:
            kind = entry["kind"]
            if kind == "payday":
                label = "Payday"
            elif kind == "payday_reversal":
                label = "Reverted payday"
            elif kind in {"timed_bonus", "timed_bonus_reversal"}:
                label = title(entry["bonus_title"][:75])
                if kind == "timed_bonus_reversal":
                    label = f"Reverted {label}"
            elif kind == "purchase":
                label = title((entry["title"] or "Shop purchase")[:100])
                if entry["amount"] > 0:
                    label = f"Refund for {label}"
            elif kind == "gift":
                direction = "from" if entry["amount"] > 0 else "to"
                label = f"Gift {direction} <@{entry['gift_member_id']}>"
            elif kind == "adjustment":
                label = "Admin adjustment"
            elif kind == "showcase":
                label = "Showcase win"
            elif kind == "series_bonus":
                label = "Series completion bonus"
            elif kind == "prompt_participation":
                label = "Paid prompt participation"
            elif kind == "prompt_prize":
                label = "Paid prompt draw prize"
            elif kind == "battle_prize":
                label = "Collectible battle prize"
            else:
                label = f"Exchanged {entry['points_spent']:,} {kind} points"
            sign = "+" if entry["amount"] > 0 else "−"
            amount = amount_label(abs(entry["amount"]), settings)
            lines.append(f"{discord.utils.format_dt(entry['date'], 'd')}: {label} ({sign}{amount})")
        self.text("\n".join(lines) or "No transactions yet.")
        if len(history) > 15 or self.before:
            async def older(event):
                await self.open_page(event, "wallet", before=history[14]["transaction_id"])

            async def newest(event):
                await self.open_page(event, "wallet")

            buttons = [self.button("Older transactions", older)] if len(history) > 15 else []
            if self.before:
                buttons.append(self.button("Latest transactions", newest))
            self.row(*buttons)

    async def show_timed_bonuses(self, interaction):
        await self.show_bonus_page(interaction, admin=False)

    async def show_manage_bonuses(self, interaction):
        await self.show_bonus_page(interaction, admin=True)

    async def show_bonus_page(self, interaction, *, admin):
        currency = self.bot.get_cog("Currency")
        if currency is None:
            self.text("Currency is unavailable.")
            return
        db = currency.db(self.guild.id)
        now = discord.utils.utcnow()
        if self.bonus_id is None:
            if admin:
                self.row(self.timed_bonus_form(db))
            bonuses = await db.timed_bonuses(active_only=not admin)
            if not bonuses:
                self.text("No timed bonuses have been configured." if admin else "No timed bonuses are open right now.")
                return
            start = self.list_page([
                f"{title(bonus['title'])} - {timed_bonus_status(bonus, now)}" for bonus in bonuses
            ])

            async def select(event, values):
                await self.open_page(event, self.page, bonus_id=int(values[0]), index=self.index)

            self.select(ui.Select(placeholder="Choose a bonus", options=[
                discord.SelectOption(label=bonus["title"], value=str(bonus["bonus_id"]),
                                     description=timed_bonus_status(bonus, now))
                for bonus in bonuses[start:start + PAGE_SIZE]
            ]), select)
            return

        self.row(self.link(self.page, "All timed bonuses", index=self.index))
        bonus = await db.timed_bonus(self.bonus_id, None if admin else self.owner)
        if bonus is None:
            self.text("This bonus is unavailable.")
            return
        state = timed_bonus_status(bonus, now)
        settings = currency.settings(self.guild.id)
        self.text(timed_bonus_text(bonus, settings))
        self.text(f"**Status:** {'Claimed' if bonus['claimed'] else state}")

        if not admin:
            paused = (await DbParticipation(self.bot.db, self.guild.id).get(self.owner))["currency_paused"]
            if paused:
                self.text(CURRENCY_PAUSED)

            async def claim(event):
                await self.change(event, lambda: currency.claim_timed_bonus(event.user, self.bonus_id))

            button = self.button("Claim bonus", claim, style=discord.ButtonStyle.primary)
            button.disabled = paused or bonus["claimed"] or state != "Open"
            self.row(button)
            return

        self.select(ui.UserSelect(placeholder="Choose a member to revert their bonus claim"),
                    self.claim_revert_form(currency, db, bonus_id=self.bonus_id))
        if bonus["cancelled"]:
            return

        grant = ui.UserSelect(placeholder="Choose a member to grant this bonus", disabled=not settings.get("enabled"))
        self.select(grant, self.timed_bonus_grant_form(currency, db))

        async def cancel(event, confirmation):
            if confirmation.strip().casefold() != "cancel":
                raise ValueError("Type CANCEL to cancel this bonus.")
            if not await db.cancel_timed_bonus(self.bonus_id):
                raise ValueError("This bonus is no longer available to cancel.")
            return "Bonus cancelled. Members can no longer claim it."

        share = self.timed_bonus_share_form(currency, db)
        share.disabled = not settings.get("enabled") or state == "Ended"
        self.row(self.timed_bonus_form(db, bonus), share, self.form("Cancel bonus", [
            ("Type CANCEL to confirm", text_input(limit=6)),
        ], cancel, style=discord.ButtonStyle.danger))

    def timed_bonus_grant_form(self, currency, db):
        async def select(event, members):
            if not await self.interaction_check(event):
                return
            member = members[0]
            if not isinstance(member, discord.Member) or member.guild.id != self.guild.id or member.bot:
                await ephemeral(event, "Choose a member of this server who can claim bonuses.")
                return
            settings = currency.settings(self.guild.id)
            if not settings.get("enabled"):
                await ephemeral(event, "Enable currency to grant bonuses.")
                return
            bonus = await db.timed_bonus(self.bonus_id, member.id)
            if bonus is None or bonus["cancelled"]:
                await ephemeral(event, "This bonus is unavailable to grant.")
                return
            if bonus["claimed"]:
                await ephemeral(event, "That member has already received this bonus.")
                return
            amount = bonus["amount"]
            value = amount_label(amount, settings)

            async def grant(submission, confirmation):
                if confirmation.strip().casefold() != "grant":
                    raise ValueError("Type GRANT to confirm.")
                return await currency.grant_timed_bonus(
                    self.guild, self.bonus_id, member.id, amount, actor=submission.user,
                )

            summary = (f"Pay **{value}** to {member.mention} for **{title(bonus['title'])}**. "
                       "This counts as their claim.")
            form = self.form("Grant bonus", [
                ("Type GRANT to confirm", text_input(limit=5)),
            ], grant, summary=summary, style=discord.ButtonStyle.primary, private_response=True)
            await form.callback(event)

        return select

    async def show_payday_revert(self, interaction):
        currency = self.bot.get_cog("Currency")
        if currency is None:
            self.text("Currency is unavailable.")
            return
        self.text("Choose a member to review their latest payday claim and the amount to return.")
        self.select(ui.UserSelect(placeholder="Choose a member"),
                    self.claim_revert_form(currency, currency.db(self.guild.id)))

    def claim_revert_form(self, currency, db, *, bonus_id=None):
        async def select(event, members):
            if not await self.interaction_check(event):
                return
            member = members[0]
            if not isinstance(member, discord.Member) or member.guild.id != self.guild.id:
                await ephemeral(event, "Choose a member of this server.")
                return
            if bonus_id is None:
                claim = await db.payday_claim(member.id)
            else:
                claim = await db.timed_bonus(bonus_id, member.id)
            if claim is None or claim["claim_id"] is None:
                await ephemeral(event, "That member has no matching claim to revert.")
                return
            claim_id = claim["claim_id"]
            value = amount_label(claim["claimed_amount"], currency.settings(self.guild.id))

            async def revert(submission, confirmation):
                if confirmation.strip().casefold() != "revert":
                    raise ValueError("Type REVERT to confirm.")
                return await currency.revert_claim(
                    self.guild, member.id, claim_id, actor=submission.user, bonus_id=bonus_id,
                )

            summary = f"Remove **{value}** from {member.mention}’s wallet for **{title(claim['title'])}**."
            if bonus_id is None:
                summary += f"\n**Claimed:** {discord.utils.format_dt(claim['date'], 'F')}"
            else:
                summary += " They can claim again while the bonus is open."
            form = self.form("Revert payday claim" if bonus_id is None else "Revert bonus claim", [
                ("Type REVERT to confirm", text_input(limit=6)),
            ], revert, summary=summary, style=discord.ButtonStyle.danger, private_response=True)
            await form.callback(event)

        return select

    def timed_bonus_form(self, db, bonus=None):
        defaults = bonus or {}

        def time_input(key):
            value = defaults.get(key)
            return ui.TextInput(
                default=value.astimezone(UTC).strftime("%Y-%m-%d %H:%M") if value is not None else None,
                placeholder="YYYY-MM-DD HH:MM [America/New_York]", max_length=100,
            )

        async def save(event, name, description, amount, starts_at, ends_at):
            name, description = " ".join(name.split()), description.strip()
            if not name or not description:
                raise ValueError("Enter a title and description for the bonus.")
            amount = integer(amount, "Payout", minimum=1, maximum=MAX_CURRENCY_BALANCE)
            starts_at, ends_at = timed_bonus_time(starts_at), timed_bonus_time(ends_at)
            if ends_at <= starts_at or ends_at <= discord.utils.utcnow():
                raise ValueError("The closing time must be after the opening time and in the future.")
            if not await db.save_timed_bonus(self.bonus_id, name, description, amount, starts_at, ends_at):
                raise ValueError("This bonus is no longer available to edit.")
            return "Bonus saved."

        return self.form("Edit bonus" if bonus else "Create bonus", [
            ("Title", text_input(defaults.get("title"), limit=TIMED_BONUS_TITLE_LIMIT)),
            ("Description", text_input(
                defaults.get("description"), paragraph=True, limit=TIMED_BONUS_DESCRIPTION_LIMIT,
            )),
            ("Payout per member", text_input(defaults.get("amount"), limit=19)),
            ("Opens (UTC unless you enter a zone)", time_input("starts_at")),
            ("Closes (UTC unless you enter a zone)", time_input("ends_at")),
        ], save, style=discord.ButtonStyle.primary)

    def timed_bonus_share_form(self, currency, db):
        async def share(event, channels, roles):
            settings = currency.settings(self.guild.id)
            if not settings.get("enabled"):
                raise ValueError("Enable currency before sharing a bonus.")
            bonus = await db.timed_bonus(self.bonus_id)
            if bonus is None or bonus["cancelled"] or bonus["ends_at"] <= discord.utils.utcnow():
                raise ValueError("Only upcoming or open bonuses can be shared.")
            channel = await self.share_channel(event.user, channels[0].id, attach_files=False)
            role_ids = []
            if roles:
                role = log_ping_role(self.guild, roles[0].id, channel)
                if role is None:
                    raise ValueError("Choose a role Leonof can ping in the selected channel.")
                role_ids = [role.id]
            view = message_view(timed_bonus_text(bonus, settings, role_ids=role_ids))
            view.children[0].add_item(ui.ActionRow(TimedBonusButton(self.guild.id, self.bonus_id)))
            post = await channel.send(view=view, allowed_mentions=role_ping_mentions(role_ids), nonce=event.id)
            name = title(bonus["title"])
            await log_activity(self.bot, self.guild, "currency",
                               f"{event.user.mention} shared {name} in <#{channel.id}>. [Message]({post.jump_url})")
            return f"Shared **{name}**.\n{post.jump_url}"

        return self.form("Share bonus", [
            ("Channel", ui.ChannelSelect(channel_types=MESSAGE_CHANNELS)),
            ("Role to ping (optional)", ui.RoleSelect(min_values=0)),
        ], share, private_response=True)

    async def show_currency(self, interaction):
        settings = self.bot.get_cog("Currency").settings(self.guild.id)
        badge_emoji = settings.get("unique_badge_emoji", DEFAULT_UNIQUE_BADGE_EMOJI)
        threshold = settings["payday_activity_threshold"]
        bonus = "Off"
        if threshold:
            bonus = f"{amount_label(PAYDAY_ACTIVITY_BONUS, settings)} at {threshold:,} activity points"
        self.text(
            f"**Currency:** {title(settings['name'])} ({title(settings['symbol'])})\n"
            f"**Payday allowance:** {amount_label(settings['payday_amount'], settings)}\n"
            f"**Payday activity bonus:** {bonus}\n"
            f"**Payday reset:** {settings['payday_reset_hour']:02d}:00 {title(settings['payday_time_zone'])} daily\n"
            f"**Unique badge emoji:** {badge_emoji or 'None'}"
        )

        async def edit(event, name, symbol):
            name, symbol = name.strip(), symbol.strip()
            if not name or not symbol or "\n" in name or "\n" in symbol:
                raise ValueError("Enter a currency name and symbol.")
            return await self.save("currency", {"name": name, "symbol": symbol})

        async def edit_payday(event, amount, hour, time_zone, activity_threshold):
            try:
                zone = ZoneInfo(time_zone.strip())
            except (ValueError, ZoneInfoNotFoundError):
                raise ValueError("Use a time zone like America/New_York, Europe/London, or UTC.") from None
            return await self.save("currency", {
                "payday_amount": integer(amount, "Payday allowance"),
                "payday_reset_hour": integer(hour, "Reset hour", maximum=23),
                "payday_time_zone": zone.key,
                "payday_activity_threshold": integer(activity_threshold, "Activity points for full bonus"),
            })

        async def edit_badge(event, value):
            value = unicode_emoji(value) if value.strip() else ""
            if value and not await asyncio.to_thread(supports_badge_emoji, value):
                raise ValueError("Choose an emoji supported by the artwork font.")
            return await self.save("currency", {"unique_badge_emoji": value})

        currency_form = self.form("Edit currency", [
            ("Currency name", text_input(settings["name"], limit=50)),
            ("Currency symbol", text_input(settings["symbol"], limit=12)),
        ], edit)
        payday_form = self.form("Edit payday", [
            ("Payday allowance (0 disables it)", text_input(settings["payday_amount"])),
            ("Reset hour (0–23)", text_input(settings["payday_reset_hour"], limit=2)),
            ("Time zone", ui.TextInput(
                default=settings["payday_time_zone"], placeholder="America/New_York or UTC", max_length=100,
            )),
            ("Activity points for full bonus (0 = off)", text_input(threshold, limit=10)),
        ], edit_payday)
        badge_form = self.form("Edit Unique badge", [
            ("Unicode emoji (blank to hide)", text_input(badge_emoji or None, limit=32, required=False)),
        ], edit_badge)
        self.row(currency_form, payday_form, badge_form, self.link("manage_bonuses"), self.link("payday_revert"))
        for field, label in (
            ("payday_announcements_channel_id", "Payday announcements"),
            ("shop_announcements_channel_id", "Shop announcements"),
        ):
            self.text(f"**{label}:** {channel_name(settings.get(field))}")
            self.channel_setting("currency", field, f"{label} channel")

    async def show_shop(self, interaction):
        quote = self.purchase
        if quote is None:
            await self.show_items()
            return

        currency = self.bot.get_cog("Currency")
        if isinstance(quote, PurchaseReceipt):
            self.text(quote.message)
            self.row(
                CollectibleArtworkButton(self.guild.id, quote.item_id),
                self.collectible_share_button(currency.db(self.guild.id), quote.item_id),
                self.link("collection", "View in my collection", collection_item_id=quote.item_id),
                self.link("shop", "Continue shopping", index=self.index, shop_filters=self.shop_filters),
            )
            return

        settings = currency.settings(self.guild.id)
        details = (
            f"### Confirm purchase\n\n"
            f"**Collectible:** {title(quote.title)}\n"
            f"**Price:** {amount_label(quote.price, settings)}\n"
            f"**Wallet before:** {amount_label(quote.balance, settings)}\n"
            f"**Wallet after:** {amount_label(quote.balance - quote.price + quote.completion_bonus, settings)}"
        )
        if quote.completion_bonus:
            details += f"\n**Expected completion bonus:** {amount_label(quote.completion_bonus, settings)}"
        if quote.role_id:
            details += f"\n**Included role:** <@&{quote.role_id}>"
        self.text(details)

        async def confirm(event):
            await self.change(event, lambda: currency.confirm_purchase(event.user, quote))

        self.row(
            self.button("Confirm purchase", confirm, style=discord.ButtonStyle.primary),
            self.link("shop", "Cancel", index=self.index, shop_filters=self.shop_filters),
        )

    def filter_shop_items(self, items):
        if self.page == "shop" and (series := self.shop_filters.selected_series):
            return [item for item in items if (item["collection_key"], item["series_number"]) == series]

        collections = {}
        for item in items:
            if key := item["collection_key"]:
                collections.setdefault(key, item["collection_name"])

        if self.shop_filters.collection not in collections:
            self.shop_filters = replace(self.shop_filters, collection=None, series_number=None, series_number_page=0)
        if collections:
            self.shop_filter_select(
                "collection", dict(sorted(collections.items(), key=lambda entry: entry[1].casefold())),
            )
        if self.shop_filters.collection is None:
            return items

        items = [item for item in items if item["collection_key"] == self.shop_filters.collection]
        if self.page == "shop":
            return items

        numbers = {str(number): f"Series {number}" for number in sorted({item["series_number"] for item in items})}
        if self.shop_filters.series_number not in numbers:
            self.shop_filters = replace(self.shop_filters, series_number=None)
        self.shop_filter_select("series_number", numbers)
        if self.shop_filters.series_number is not None:
            items = [item for item in items if str(item["series_number"]) == self.shop_filters.series_number]
        return items

    def shop_sort_select(self, *, series):
        price = "Average price" if series else "Price"
        labels = {
            "newest": "Newest series", "price_low": f"{price} (low to high)", "price_high": f"{price} (high to low)",
        }
        order = self.shop_filters.order

        async def change_order(event, selections):
            filters = replace(self.shop_filters, order=selections[0])
            await self.open_page(event, self.page, shop_filters=filters)

        self.select(ui.Select(placeholder=labels[order], options=choices(labels, order)), change_order)

    async def sort_shop_items(self, db, items):
        self.shop_sort_select(series=False)
        order = self.shop_filters.order
        if order != "newest":
            direction = 1 if order == "price_low" else -1
            return sorted(items, key=lambda item: (direction * item["price"], item["item_id"]))

        series_order = await db.shop_series_order() if any(item["collection_key"] for item in items) else {}

        def display_order(item):
            key = (item["collection_key"], item["series_number"])
            first = series_order.get(key, item["item_id"])
            return (-first, item["collectible_number"] or 0, item["item_id"])

        return sorted(items, key=display_order)

    async def show_shop_series(self, db, items, settings):
        filters = replace(self.shop_filters, all_items=True, series_page=self.index)
        self.row(self.link("shop", "All items", shop_filters=filters))
        grouped = defaultdict(list)
        for item in items:
            if item["collection_key"]:
                grouped[item["collection_key"], item["series_number"]].append(item)
        if not grouped:
            self.text("No series are listed.")
            return

        self.shop_sort_select(series=True)
        order = self.shop_filters.order
        if order == "newest":
            series_order = await db.shop_series_order()
            keys = sorted(grouped, key=lambda key: series_order.get(key, grouped[key][0]["item_id"]), reverse=True)
        else:
            direction = 1 if order == "price_low" else -1
            keys = sorted(grouped, key=lambda key: direction * average_price(grouped[key]))

        final = (len(keys) - 1) // SHOP_SERIES_PER_PAGE
        self.index = min(self.index, final)
        start = self.index * SHOP_SERIES_PER_PAGE
        keys = keys[start:start + SHOP_SERIES_PER_PAGE]
        progress = await db.series_progress_by_key(self.owner, keys)
        for key in keys:
            listings = grouped[key]
            item = listings[0]
            text = (f"### {title(item['collection_name'])}: Series {key[1]}\n"
                    f"**Listed collectibles:** {len(listings):,}\n{series_average_price(listings, settings)}")
            if item["unique_series"]:
                badge = f"{self.unique_badge_emoji()} Unique".lstrip()
                text += f"\n{badge}"
            elif key in progress:
                _, owned, total, role_id, bonus, paid = progress[key]
                text += f"\n{series_progress_fields(owned, total, role_id, bonus, paid, settings)}"
            preview = await load_shop_series_preview(self.bot.media_dir, self.guild.id, listings)
            if preview is None:
                self.text(text)
            else:
                self.image_files.append(preview)
                self.section(text, ui.Thumbnail(preview, description=f"{item['collection_name']} series {key[1]}"))
            filters = replace(self.shop_filters, selected_series=key, series_page=self.index)
            self.row(self.link("shop", SHOP_SERIES_LABEL, shop_filters=filters))
        self.collectible_page_controls(final)

    def shop_filter_select(self, field, values):
        page_field = f"{field}_page"
        selected = getattr(self.shop_filters, field)
        label, all_label = ("collection", "All collections") if field == "collection" else ("series", "All series")
        page_size = 22 if len(values) > 24 else 24  # Leave room for All and two page controls.
        last = (len(values) - 1) // page_size
        page = min(getattr(self.shop_filters, page_field), last)
        start = page * page_size
        options = [discord.SelectOption(label=all_label, value="*", default=selected is None)]
        options.extend(choices(dict(list(values.items())[start:start + page_size]), selected))
        if page:
            options.append(discord.SelectOption(label=f"Previous {label} options", value="-"))
        if page < last:
            options.append(discord.SelectOption(label=f"More {label} options", value="+"))

        async def select_filter(event, selections):
            value = selections[0]
            if value in ("-", "+"):
                filters = replace(self.shop_filters, **{page_field: page + (1 if value == "+" else -1)})
                await self.open_page(event, self.page, index=self.index, shop_filters=filters)
                return
            filters = replace(self.shop_filters, **{field: None if value == "*" else value})
            if field == "collection":
                filters = replace(filters, series_number=None, series_number_page=0)
            await self.open_page(event, self.page, shop_filters=filters)

        self.select(ui.Select(placeholder=values.get(selected, f"Filter by {label}"), options=options), select_filter)

    async def show_collection(self, interaction):
        quote = self.gift
        if quote is None:
            battles = self.cog.battles
            settings = await battles.settings(self.guild.id)
            joined = await battles.opted_in(self.guild.id, self.owner)
            battle_controls = settings["enabled"] or joined
            if battle_controls:
                async def participation(event):
                    await self.change(event, lambda: battles.set_opt_in(event.user, not joined))

                self.text(f"**Collectible battles**\n{'You’re opted in.' if joined else 'You’re opted out.'}")
                self.row(self.button("Leave battles" if joined else "Join battles", participation),
                         self.link("battle_cards", "Choose battle cards"))
            await self.show_items(battle_controls=battle_controls)
            return

        self.text(
            f"### Confirm gift\n**Collectible:** {title(quote.title)}\n**Recipient:** <@{quote.recipient_id}>\n"
            "Confirm to transfer this collectible to the recipient’s collection."
        )
        currency = self.bot.get_cog("Currency")

        async def confirm(event):
            await self.change(event, lambda: currency.confirm_gift(event.user, quote))

        self.row(self.button("Confirm gift", confirm, style=discord.ButtonStyle.primary),
                 self.link("collection", "Cancel", index=self.index, shop_filters=self.shop_filters))

    async def show_battle_cards(self, interaction):
        db = DbCurrency(self.bot.db, self.guild.id)
        size = BATTLE_CARDS_PER_PAGE
        rows = await db.battle_items(self.owner, limit=size + 1, offset=self.index * size)
        cards = rows[:size]
        if cards:
            self.text("Select the cards you want to be eligible for future battles. Each menu saves just the cards "
                      "on its page. Join battles from **My collection** to enter.")
            current = {str(card["item_id"]): card["battle_eligible"] for card in cards}

            async def save(event, values):
                async def action():
                    selected = set(values)
                    if not selected <= current.keys():
                        raise ValueError("Choose cards from this page.")
                    changes = {int(key): key in selected for key, eligible in current.items()
                               if (key in selected) != eligible}
                    if not changes:
                        return "Your battle card choices are up to date."
                    saved = await db.set_battle_eligibility(self.owner, changes)
                    if not saved:
                        raise ValueError("Those collectibles are no longer in your collection.")
                    if saved != len(changes):
                        return "Saved changes for the cards you still own. Your collection has changed."
                    return "Battle card choices saved."

                await self.change(event, action)

            options = [
                discord.SelectOption(label=card["title"][:100], value=str(card["item_id"]),
                                     description=(collectible_id(card) or f"Item {card['item_id']}")[:100],
                                     default=card["battle_eligible"])
                for card in cards
            ]
            self.select(ui.Select(placeholder="Choose eligible cards", options=options, min_values=0,
                                  max_values=len(options), required=False), save)
        else:
            self.text("There are no cards on this page." if self.index else "Your collection is empty.")

        if self.index or len(rows) > size:
            self.text(f"Page {self.index + 1}")
            previous = self.link(self.page, "Previous", index=max(0, self.index - 1))
            next_page = self.link(self.page, "Next", index=self.index + 1)
            previous.disabled = self.index == 0
            next_page.disabled = len(rows) <= size
            self.row(previous, next_page)

    async def show_manage_shop(self, interaction):
        await self.show_items()

    async def show_manage_collections(self, interaction):
        member_id = self.member_id
        if member_id is not None:
            currency = self.bot.get_cog("Currency")
            settings = currency.settings(self.guild.id)
            db = currency.db(self.guild.id)
            purchases = await db.removable_collectibles(member_id)
            if self.collection_receipt_id is not None or self.collection_item_id is not None:
                purchase = next((row for row in purchases if (
                    row["transaction_id"] == self.collection_receipt_id if self.collection_receipt_id is not None
                    else row["paid_prompt_id"] is not None and row["item_id"] == self.collection_item_id
                )), None)
                if purchase:
                    name = title(purchase["title"])
                    drop = purchase["paid_prompt_id"] is not None
                    details = f"### Remove collectible\n\n**Member:** <@{member_id}>\n**Collectible:** {name}"
                    if drop:
                        details += "\n**Source:** Paid prompt drop"
                    else:
                        refund_amount = amount_label(purchase["amount"], settings)
                        details += f"\n**Optional refund:** {refund_amount} to <@{purchase['buyer_id']}>"
                    if purchase["role_id"]:
                        details += (f"\n**Included role:** <@&{purchase['role_id']}>\n\n"
                                    "The member keeps it if another collectible or completed series grants it.")
                    self.text(details)

                    async def remove(event, *, refund):
                        if drop:
                            removed = await db.remove_prompt_drop(
                                member_id, purchase["item_id"], purchase["paid_prompt_id"],
                            )
                        else:
                            removed = await db.remove_purchase(
                                member_id, purchase["item_id"], purchase["transaction_id"], refund=refund,
                            )
                        if removed is None:
                            raise ValueError("This collectible changed. Review the collection before confirming again.")
                        details = f"**{name}** from <@{member_id}>’s collection"
                        if refund:
                            _, buyer_id, amount = removed
                            details += f" and refunded **{amount_label(amount, settings)}** to <@{buyer_id}>"
                        elif not drop:
                            details += " without a refund"
                        await log_activity(
                            self.bot, self.guild, "collectibles", f"{event.user.mention} removed {details}.",
                        )
                        done = await currency.reconcile_role(self.guild, member_id, removed[0])
                        status = f"Removed {details}."
                        if not done:
                            status += " Leonof will retry the Discord role change."
                        return status

                    async def remove_without_refund(event):
                        await self.change(event, lambda: remove(event, refund=False))

                    async def remove_with_refund(event):
                        await self.change(event, lambda: remove(event, refund=True))

                    label = "Remove collectible" if drop else "Remove without refund"
                    buttons = [self.button(label, remove_without_refund, style=discord.ButtonStyle.danger)]
                    if not drop:
                        buttons.append(self.button("Remove and refund", remove_with_refund,
                                                   style=discord.ButtonStyle.danger))
                    self.row(*buttons, self.link("manage_collections", "Cancel", member_id=member_id, index=self.index))
                    return
                self.text("That collectible is no longer in this collection.")

            self.text(f"**Collection:** <@{member_id}>")
            if purchases:
                descriptions = [
                    "Paid prompt drop" if row["paid_prompt_id"] is not None
                    else f"Paid {amount_label(row['amount'], settings)}"
                    for row in purchases
                ]
                lines = [f"**{title(row['title'][:60])}** ({desc})" for row, desc in zip(purchases, descriptions)]
                start = self.list_page(lines, member_id=member_id)
                options = [discord.SelectOption(
                    label=row["title"][:100], value=str(index), description=descriptions[index],
                ) for index, row in enumerate(purchases[start:start + PAGE_SIZE], start=start)]

                async def select_purchase(event, values):
                    selected = purchases[int(values[0])]
                    await self.open_page(event, "manage_collections", member_id=member_id, index=self.index,
                                         collection_receipt_id=selected["transaction_id"],
                                         collection_item_id=selected["item_id"])

                self.select(ui.Select(placeholder="Select a collectible to remove", options=options), select_purchase)
            else:
                self.text("This member has no collectibles.")

        async def select_member(event, members):
            await self.open_page(event, "manage_collections", member_id=members[0].id)

        self.select(ui.UserSelect(placeholder="Choose a member"), select_member)

    async def show_items(self, *, battle_controls=False):
        currency = self.bot.get_cog("Currency")
        if currency is None:
            self.text("The shop is unavailable right now.")
            return
        settings = currency.settings(self.guild.id)
        db = currency.db(self.guild.id)
        shop = self.page == "shop"
        admin = self.page == "manage_shop"
        collection = self.page == "collection"
        paused = not admin and (await DbParticipation(self.bot.db, self.guild.id).get(self.owner))["currency_paused"]
        if paused:
            self.text(CURRENCY_PAUSED)
        draft_note = None
        items = await db.items(None if admin else self.owner, owned_only=collection, admin=admin)
        wallet_balance = 0
        items_per_page = COLLECTIBLES_PER_PAGE
        if shop:
            items = [item for item in items if item["listed"]]
            if self.shop_link:
                scope, key = self.shop_link
                by_series = scope == "series"
                selected = next((item for item in items if item["collection_key"] and ShopBrowseButton.link_key(
                    self.guild.id, item["collection_key"], item["series_number"] if by_series else None,
                ) == key), None)
                if selected is None:
                    self.text(f"This {scope} has no items available in the shop.")
                    self.row(self.link("shop", "Open shop"))
                    return
                if by_series:
                    self.shop_filters = ShopFilters(
                        selected_series=(selected["collection_key"], selected["series_number"]),
                    )
                else:
                    self.shop_filters = ShopFilters(collection=selected["collection_key"])
            wallet_balance = (await db.wallet(self.owner))["balance"]
            self.text(f"**Wallet:** {amount_label(wallet_balance, settings)}")
            items = self.filter_shop_items(items)
            if not self.shop_filters.all_items and self.shop_filters.selected_series is None:
                await self.show_shop_series(db, items, settings)
                return
            if items:
                if self.shop_filters.selected_series:
                    items.sort(key=lambda item: item["collectible_number"])
                    name = title(items[0]["collection_name"])
                    average = series_average_price(items, settings)
                    self.text(f"### {name}: Series {items[0]['series_number']}\n{average}")
                else:
                    items = await self.sort_shop_items(db, items)
        if admin:
            items_per_page = 2
            draft_note = ui.TextDisplay("New items start as drafts. Use **Edit series** to group them, "
                                        "then **Publish series** to list them together.")
            self.container.add_item(draft_note)
            toolbar = ui.ActionRow(
                self.item_form(db), self.import_series_form(db), self.series_preview_button(db, items),
                self.collectible_effects_form(db, settings),
            )
            self.container.add_item(toolbar)
            items = self.filter_shop_items(items)
            if items and self.shop_filters.collection is not None:
                # Reserve room for filters, artwork, and the item management buttons.
                if any(not item.get("has_owner") for item in items):
                    items_per_page = 1
                toolbar.add_item(self.collectible_effects_form(db, settings, item=items[0]))
                if self.shop_filters.series_number is not None:
                    self.text(series_average_price(items, settings))
                    if not items[0]["unique_series"]:
                        items_per_page = 1
                        await self.show_series_reward_settings(db, items[0], settings)
        if collection:
            if self.collection_item_id is not None and not any(
                item["item_id"] == self.collection_item_id for item in items
            ):
                self.text("This collectible is no longer in your collection.")
            unique_count = sum(item["unique_series"] for item in items)
            if unique_count:
                label = "unique collectible" if unique_count == 1 else "unique collectibles"
                self.text(f"{self.unique_badge_emoji()} {unique_count:,} {label}".lstrip())
            items = self.filter_shop_items(items)
        series_selected = self.shop_filters.selected_series is not None or self.shop_filters.series_number is not None
        if items and not admin and series_selected:
            collection_key, series_number = items[0]["collection_key"], items[0]["series_number"]
            series_key = (collection_key, series_number)
            _, owned, total, role_id, bonus, paid = await db.series_progress(self.owner, collection_key, series_number)
            if total:
                controls = []
                if not items[0]["unique_series"]:
                    self.text(series_progress_fields(owned, total, role_id, bonus, paid, settings))
                    controls.append(self.series_progress_share_button(db, series_key))
                if collection:
                    key = ShopBrowseButton.link_key(self.guild.id, collection_key, series_number)
                    controls.append(self.link("shop", SHOP_SERIES_LABEL, shop_link=("series", key)))
                if collection and owned == total:
                    controls.append(self.link("milestone", "Share series milestone", milestone=("series", series_key)))
                    items_per_page = 2  # Leave room for the milestone and each item's gift and role controls.
                if controls:
                    self.row(*controls)
        if not items:
            self.text("Your collection is empty." if collection else "No items are available.")
            return

        if battle_controls:
            # Each item can take nine components. Leave eight for pagination and the dashboard footer.
            items_per_page = min(items_per_page, max(1, (40 - self.total_children_count - 8) // 9))
        pages = [[]]
        page_length = 0
        for item in items:
            details = self.collectible_details(item, settings, wallet_balance=wallet_balance)
            length = len(details) + (len(COLLECTIBLE_ARTWORK_NOTICE) if admin else 0)
            series_key = None
            if not admin and not series_selected and item["collection_key"] and not item["unique_series"]:
                series_key = (item["collection_key"], item["series_number"])
                length += 200  # Leave room for the counts and completion rewards.
            if pages[-1] and (
                len(pages[-1]) == items_per_page or page_length + length > COLLECTIBLE_PAGE_TEXT_BUDGET
            ):
                pages.append([])
                page_length = 0
            if item["item_id"] == self.collection_item_id:
                self.index = len(pages) - 1
            pages[-1].append((item, details, series_key))
            page_length += length

        final = len(pages) - 1
        self.index = min(self.index, final)
        page = pages[self.index]
        series_keys = {key for _, _, key in page if key is not None}
        progress_by_series = await db.series_progress_by_key(self.owner, series_keys) if series_keys else {}
        series_with_share_button = set()
        for item, details, key in page:
            share_progress = None
            if progress := progress_by_series.get(key):
                _, owned, total, role_id, bonus, paid = progress
                details = self.collectible_details(
                    item, settings, wallet_balance=wallet_balance, series_progress=(owned, total, role_id, bonus, paid),
                )
                if key not in series_with_share_button:
                    share_progress = self.series_progress_share_button(db, key)
                    series_with_share_button.add(key)
            # Collection pages use the space for gift and role controls.
            if shop:
                self.container.add_item(ui.Separator())
            await self.show_item(item, details, currency, db, wallet_balance, share_progress=share_progress,
                                 currency_paused=paused, battle_controls=battle_controls)

        self.collectible_page_controls(final, draft_note)

    def collectible_page_controls(self, final, draft_note=None):
        if not final:
            return
        page_label = f"Page {self.index + 1} of {final + 1}"
        if draft_note is not None:
            draft_note.content += f"\n-# {page_label}"
        else:
            self.container.add_item(ui.Separator())
            self.text(page_label)
        state = {"shop_filters": self.shop_filters}
        back = self.link(self.page, "Previous", index=self.index - 1, **state)
        forward = self.link(self.page, "Next", index=self.index + 1, **state)
        back.disabled = self.index == 0
        forward.disabled = self.index == final
        self.row(back, forward)

    def unique_badge_emoji(self):
        currency = self.extension("currency")
        settings = currency.settings if currency else {}
        return settings.get("unique_badge_emoji", DEFAULT_UNIQUE_BADGE_EMOJI)

    def collectible_details(self, item, settings, *, wallet_balance=None, series_progress=None, show_price=False):
        shop = self.page == "shop"
        admin = self.page == "manage_shop"
        role_id = item["purchased_role_id"] if item["owned"] else item["role_id"]
        progress = series_progress_fields(*series_progress, settings) if series_progress is not None else None
        fields = []
        if admin or show_price:
            fields.append(f"**Price:** {amount_label(item['price'], settings)}")
        if admin:
            status = "Draft" if item["draft"] else "Listed" if item["listed"] else "Unlisted"
            fields.append(f"**Status:** {status}")
        notice = None
        if shop and item["owned"]:
            notice = "*Owned*"
        elif shop and item.get("sold"):
            notice = "*Sold.* Another member owns this unique collectible, so it’s unavailable to buy."
        elif shop and wallet_balance is not None and wallet_balance < item["price"]:
            notice = f"*You need {amount_label(item['price'] - wallet_balance, settings)} more.*"
        unique_emoji = self.unique_badge_emoji() if item.get("unique_series") else ""
        return collectible_text(item, unique_emoji=unique_emoji, role_id=role_id,
                                progress=progress, fields=fields, notice=notice)

    async def show_item(self, item, details, currency, db, wallet_balance, *, share_progress=None,
                        currency_paused=False, battle_controls=False):
        shop = self.page == "shop"
        admin = self.page == "manage_shop"
        own_collection = self.page == "collection" and item["owned"]
        artwork = CollectibleArtworkButton(self.guild.id, item["item_id"])
        owner = collectible_owner(self._interaction.user) if own_collection else None
        budget = COLLECTIBLE_UPLOAD_BUDGET - sum(file.fp.getbuffer().nbytes for file in self.image_files)
        image = await self.load_collectible_image(item, owner, budget=budget, shop_preview=shop,
                                                  collection_preview=own_collection)
        if isinstance(image, discord.File):
            self.image_files.append(image)
        if image is not None:
            self.section(details, ui.Thumbnail(image, description=item["title"]))
        else:
            if admin:
                details += COLLECTIBLE_ARTWORK_NOTICE
            self.text(details)

        if admin:
            if item["draft"]:
                series = item["series_number"] is not None

                async def publish(event):
                    async def action():
                        count = await db.publish_drafts(item["item_id"], item["collection_key"], item["series_number"])
                        if not count:
                            raise ValueError("The draft changed. Review it before publishing.")
                        name = (f"{title(item['collection_name'])}, series {item['series_number']}"
                                if series else title(item["title"]))
                        await log_activity(self.bot, self.guild, "collectibles",
                                           f"{event.user.mention} published {name} ({count:,} listed).")
                        return "Series published." if series else "Item published."

                    await self.change(event, action)

                listing = self.button("Publish series" if series else "Publish item", publish, style=discord.ButtonStyle.primary)
            else:
                async def toggle_item(event):
                    async def action():
                        await db.set_listed(item["item_id"], not item["listed"])
                        verb = "unlisted" if item["listed"] else "listed"
                        await log_activity(self.bot, self.guild, "collectibles",
                                           f"{event.user.mention} {verb} {title(item['title'])}.")
                        return "Listing updated."

                    await self.change(event, action)

                listing = self.button("Unlist item" if item["listed"] else "List item", toggle_item)
            controls = [
                self.item_form(db, item), self.item_artwork_form(db, item), self.item_series_form(db, item), listing,
            ]
            if not item.get("has_owner"):
                controls.append(self.delete_item_form(db, item))
                self.row(*controls)
                self.row(artwork)
            else:
                self.row(artwork, *controls)
        elif shop and not item["owned"]:
            async def buy(event):
                await self.change(event, lambda: currency.purchase_quote(event.user, item["item_id"]))

            price = f"{item['price']:,} {currency.settings(self.guild.id)['symbol']}"
            purchase = self.button(f"Buy item ({price})", buy, style=discord.ButtonStyle.primary)
            purchase.disabled = currency_paused or item.get("sold", False) or wallet_balance < item["price"]
            controls = [purchase, artwork, self.collectible_share_button(db, item["item_id"])]
            if share_progress:
                controls.append(share_progress)
            self.row(*controls)
        else:
            controls = [artwork]
            if shop:
                controls.append(self.link("collection", "View in my collection", collection_item_id=item["item_id"]))
            if own_collection:
                controls.append(self.collectible_share_button(db, item["item_id"]))
                if item.get("unique_series") and not currency_paused:
                    async def gift(event, members):
                        return await currency.gift_quote(event.user, item["item_id"], members[0].id)

                    controls.append(self.form("Gift collectible", [("Recipient", ui.UserSelect())], gift))
            if item["role_pending"]:
                async def claim_role(event):
                    async def action():
                        if not await currency.deliver_role(event.user, item["item_id"]):
                            raise ValueError("Leonof could not grant this role. Ask a server administrator to check its permissions.")
                        return "Your purchased role was granted."

                    await self.change(event, action)

                controls.append(self.button("Claim role", claim_role))
            if share_progress:
                controls.append(share_progress)
            if own_collection and battle_controls and not item["draft"]:
                eligible = item["battle_eligible"]

                async def toggle_battle(event):
                    async def action():
                        if not await db.set_battle_eligibility(self.owner, {item["item_id"]: not eligible}):
                            raise ValueError("This collectible is no longer in your collection.")
                        return "Collectible excluded from battles." if eligible else "Collectible allowed in battles."

                    await self.change(event, action)

                controls.append(self.button("Exclude from battles" if eligible else "Allow in battles", toggle_battle))
            self.row(*controls)

    def series_progress_share_button(self, db, key):
        collection, series_number = key

        async def submit(event, channel_id, body):
            async def prepare(caption):
                member = event.user
                name, owned, total, role_id, bonus, paid = await db.series_progress(
                    member.id, collection, series_number, shareable=True,
                )
                if not total:
                    raise ValueError("This series is no longer available to share.")
                settings = self.extension("currency").settings
                text = (f"## Series progress\n"
                        f"{member.mention} is collecting **{title(name)}**, series **{series_number}**."
                        f"\n\n{series_progress_fields(owned, total, role_id, bonus, paid, settings)}")
                if caption:
                    text += f"\n\n{caption}"
                view = message_view(text, thumbnail=member.display_avatar.url)
                browse = ShopBrowseButton.for_series(self.guild.id, collection, series_number)
                view.children[0].add_item(ui.ActionRow(browse))
                return "your series progress", view, None

            await self.share_to_channel(event, channel_id, body, prepare, log_feature="collectibles")

        return self.share_button("Share series progress", submit, label="Share series progress")

    def collectible_share_button(self, db, item_id):
        async def submit(event, channel_id, body):
            await self.share_collectible(event, db, item_id, channel_id, body)

        return self.share_button("Share collectible", submit, attach_files=True)

    async def share_collectible(self, event, db, item_id, channel_id, body):
        if self.page not in ("collection", "shop"):
            return
        just_purchased = isinstance(self.purchase, PurchaseReceipt) and self.purchase.item_id == item_id
        shop = self.page == "shop" and not just_purchased

        async def prepare(caption):
            settings = {}
            if shop:
                currency = self.extension("currency")
                if not currency or not currency.settings.get("enabled"):
                    raise ValueError("The shop is disabled in this server.")
                settings = currency.settings
            items = await db.items(event.user.id, owned_only=not shop, item_id=item_id)
            if shop and (not items or not items[0]["listed"]):
                raise ValueError("This collectible is no longer listed.")
            if not items:
                raise ValueError("This collectible is no longer in your collection.")
            item = items[0]
            if shop and item["owned"]:
                raise ValueError("You own this collectible. Share it from My collection.")
            owner = None if shop else collectible_owner(event.user)
            image = await self.load_collectible_image(
                item, owner, budget=min(self.guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET),
            )
            if not isinstance(image, discord.File):
                if shop:
                    raise ValueError("Leonof could not prepare the image for this collectible.")
                raise ValueError("Leonof could not prepare a personalized image for this collectible.")
            if shop:
                details = self.collectible_details(item, settings, show_price=True)
                intro = f"{event.user.mention} shared an item from the shop. They don’t own this collectible."
                text = f"{intro}\n\n{details}"
                if caption:
                    text += f"\n\n{caption}"
                view = collectible_post_view(self.guild.id, item, text, image)
            else:
                intro = f"{event.user.mention} shared an item from their collection"
                if caption:
                    comment = discord.utils.escape_markdown(" ".join(caption.splitlines()))
                    intro += f": *{comment}*"
                else:
                    intro += "."
                details = collectible_text(
                    item, unique_emoji=self.unique_badge_emoji(), role_id=item["purchased_role_id"],
                )
                view = collectible_post_view(self.guild.id, item, details, image, intro=intro)
            return title(item["title"]), view, image

        await self.share_to_channel(event, channel_id, body, prepare, attach_files=True, log_feature="collectibles")

    async def load_collectible_image(self, item, owner=None, *, budget=COLLECTIBLE_UPLOAD_BUDGET,
                                     shop_preview=False, collection_preview=False):
        unique = item.get("unique_series", False)
        return await load_collectible_image(
            self.bot.media_dir, self.guild.id, item, owner, unique=unique,
            unique_emoji=self.unique_badge_emoji() if unique else "", budget=budget, shop_preview=shop_preview,
            collection_preview=collection_preview,
        )

    def series_preview_button(self, db, items):
        page_size = 25
        series_names = {(item["collection_key"], item["series_number"]): item["collection_name"]
                        for item in items if item["series_number"] is not None}
        series = sorted(series_names)
        labels = {str(index): f"{series_names[key]}: Series {key[1]}" for index, key in enumerate(series)}

        async def show_form(event, selected=None):
            async def submit(submission, channels, selection, layout, body, roles):
                collection, number = series[int(selection[0])]
                await self.share_series_preview(submission, db, channels[0].id, collection, number, body,
                                                layout=layout[0], role_id=roles[0].id if roles else None)

            options = {selected: labels[selected]} if selected is not None else labels
            await event.response.send_modal(PanelForm(
                "Share series preview", [
                    ("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS)),
                    ("Collection and series", ui.Select(options=choices(options, selected))),
                    ("Layout (includes drafts and unlisted items)", ui.Select(options=choices({
                        "fan": "Fanned layout", "grid": "Grid",
                    }, "fan"))),
                    ("Message (optional)", text_input(limit=3600, paragraph=True, required=False)),
                    ("Role to ping (optional)", ui.RoleSelect(min_values=0)),
                ], submit, self.interaction_check,
            ))

        async def open_form(event):
            if not await self.allowed(event, admin=True):
                return
            if len(labels) <= page_size:
                await show_form(event)
            else:
                await show_page(event, 0, first=True)

        async def show_page(event, page, *, first=False):
            if not await self.allowed(event, admin=True):
                return
            start = page * page_size
            last = (len(labels) - 1) // page_size
            page_labels = dict(list(labels.items())[start:start + page_size])
            picker = ui.Select(placeholder="Choose a series", options=choices(page_labels))

            async def select_series(selection):
                if await self.allowed(selection, admin=True):
                    await show_form(selection, picker.values[0])

            async def previous(selection):
                await show_page(selection, page - 1)

            async def following(selection):
                await show_page(selection, page + 1)

            picker.callback = select_series
            back, forward = self.button("Previous", previous), self.button("Next", following)
            back.disabled, forward.disabled = page == 0, page == last
            view = ui.LayoutView(timeout=PANEL_TIMEOUT)
            view.add_item(ui.Container(
                ui.TextDisplay(f"## Choose a series\n-# Page {page + 1} of {last + 1}"),
                ui.ActionRow(picker), ui.ActionRow(back, forward),
            ))
            if first:
                await event.response.send_message(view=view, ephemeral=True, allowed_mentions=NO_MENTIONS)
            else:
                await event.response.edit_message(view=view, allowed_mentions=NO_MENTIONS)

        button = self.button("Share series preview", open_form)
        button.disabled = not labels
        return button

    async def share_series_preview(
        self, event, db, channel_id, collection, series, body, *, layout="fan", role_id=None,
    ):
        if not await self.allowed(event, admin=True):
            return
        await event.response.defer(ephemeral=True, thinking=True)
        try:
            body, role_ids = extract_role_pings(body)
            if role_id is not None and role_id not in role_ids:
                role_ids.append(role_id)
            if len(role_ids) > 100:
                raise ValueError("Mention up to 100 roles in the preview message.")
            channel = delivery_channel(self.guild, channel_id, role_ids)
            if not channel.permissions_for(self.guild.me).attach_files:
                raise ValueError("Leonof needs permission to attach files in the selected channel.")
            collection_items = [item for item in await db.items(admin=True) if item["collection_key"] == collection]
            items = [item for item in collection_items if item["series_number"] == series]
            if not items:
                raise ValueError("No collectibles match that collection and series number.")
            items.sort(key=lambda item: item["collectible_number"])
            name = title(items[0]["collection_name"])
            limit = SERIES_FAN_LIMIT if layout == "fan" else SERIES_PREVIEW_LIMIT
            collection_count, series_count = [
                f"{count:,} item{'s' if count != 1 else ''}" for count in (len(collection_items), len(items))
            ]
            badge = self.unique_badge_emoji()
            unique_series = items[0]["unique_series"]
            unique = f"{badge} Yes".lstrip() if unique_series else "No"
            text = (f"## {name}: Series {series}\n\n"
                    f"**Collection:** {name} ({collection_count})\n"
                    f"**Series:** {series} ({series_count})\n"
                    f"**Unique:** {unique}")
            settings = self.extension("currency").settings
            text += f"\n{series_average_price(items, settings)}"
            if not unique_series:
                reward_role_id, bonus = await db.series_rewards(collection, series)
                text += series_reward_fields(reward_role_id, bonus, settings)
            if message := role_ping_text(body, role_ids):
                text += f"\n\n{message}"
            if len(text) > 4000:
                raise ValueError("Shorten the message so the series preview fits in 4,000 characters.")
            image = await load_series_preview(
                self.bot.media_dir, self.guild.id, items[:limit], unique_emoji=badge,
                budget=min(self.guild.filesize_limit, COLLECTIBLE_UPLOAD_BUDGET), layout=layout,
            )
            try:
                view = message_view(text, image=image)
                view.children[0].add_item(ui.ActionRow(ShopBrowseButton.for_series(self.guild.id, collection, series)))
                post = await channel.send(view=view, file=image, allowed_mentions=role_ping_mentions(role_ids),
                                          nonce=event.id)
            finally:
                image.close()
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} shared {name}, series {series} in <#{channel.id}>.")
            status = f"Shared the series preview.\n{post.jump_url}"
        except ValueError as error:
            status = str(error)
        except Exception:
            logger.exception(f"Could not share a series preview in guild {self.guild.id}")
            status = "Leonof could not share the series preview."
        await event.edit_original_response(view=message_view(status), allowed_mentions=NO_MENTIONS)

    async def upload_collectible_image(self, attachment):
        data = await attachment.read()
        try:
            return await asyncio.to_thread(save_collectible_media, self.bot.media_dir, self.guild.id, data)
        except OSError:
            logger.exception(f"Could not save collectible media in guild {self.guild.id}")
            raise ValueError(
                "Leonof could not save the image. Ask the host administrator to check media storage."
            ) from None

    def import_series_form(self, db):
        async def import_series(event, archives, name, series, ownership):
            name = collectible_collection_name(name)
            series = integer(series, "Series number", minimum=1)
            unique = ownership[0] == "unique"
            archive = archives[0]
            if archive.size > MAX_IMPORT_BYTES:
                raise ValueError("Split the import into ZIP files of at most 32 MiB each.")
            data = await archive.read()
            items = await asyncio.to_thread(read_collectible_zip, data, self.guild.filesize_limit)
            existing_unique, numbers = await db.import_series_state(name, series)
            if (numbers or existing_unique) and existing_unique != unique:
                raise ValueError("Choose the existing series’ ownership setting.")
            taken = {item.number for item in items}.intersection(numbers)
            if taken:
                conflicts = ", ".join(str(number) for number in sorted(taken)[:8])
                suffix = " and more" if len(taken) > 8 else ""
                raise ValueError(f"Collectible numbers already in use in this series: {conflicts}{suffix}.")

            for index, item in enumerate(items):
                try:
                    image = await asyncio.to_thread(
                        save_media, self.bot.media_dir, self.guild.id, item.artwork, item.extension,
                    )
                    if not await db.import_draft(name, series, unique, item, image):
                        raise ValueError("The series ownership setting changed.")
                except (OSError, Error, ValueError) as error:
                    logger.warning(
                        f"Collectible import stopped at item {item.number} in guild {self.guild.id}: {error}",
                    )
                    status = f"Imported {index} of {len(items)} drafts. The import stopped at item #{item.number}."
                    if isinstance(error, ValueError):
                        status += f" {error}"
                    if index:
                        await log_activity(self.bot, self.guild, "collectibles",
                                           f"{event.user.mention} imported {index:,} of {len(items):,} drafts into "
                                           f"{title(name)}, series {series}.")
                        status += f" Remove the first {index} rows from the CSV before retrying."
                    return status
            summary = "1 draft" if len(items) == 1 else f"{len(items)} drafts"
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} imported {summary} into {title(name)}, series {series}.")
            return f"Imported {summary} into **{title(name)}**, series {series}."

        return self.form("Import series", [
            ("ZIP with one CSV and artwork", ui.FileUpload()),
            ("Collection name", text_input(limit=50)),
            ("Series number", text_input(limit=10)),
            ("Series ownership", ui.Select(options=choices({
                "standard": "One copy per member", "unique": "Unique in this server",
            }, "standard"))),
        ], import_series)

    def delete_item_form(self, db, item):
        async def delete(event, confirmation):
            if confirmation.strip() != "DELETE":
                raise ValueError("Type DELETE to confirm.")
            deleted = await db.delete_unowned_item(item["item_id"])
            if deleted is None:
                raise ValueError("The item is gone or a member now owns it. Review Manage shop again.")
            name, key = deleted
            name = title(name)
            status = f"Deleted **{name}**."
            try:
                # The guild lock in change() also covers uploads and artwork edits.
                if not await db.media_in_use(key):
                    await asyncio.to_thread(delete_media, self.bot.media_dir, self.guild.id, key)
            except (Error, OSError, ValueError):
                logger.exception(f"Could not remove media for deleted item {item['item_id']} in guild {self.guild.id}")
                status += " Leonof could not remove the media file."
            await log_activity(self.bot, self.guild, "collectibles", f"{event.user.mention} deleted **{name}**.")
            return status

        confirmation = f"Permanently delete **{title(item['title'])}** from the shop."
        if item.get("series_number") is not None:
            confirmation += " Later items in this series will be renumbered."
        return self.form(
            "Delete item", [("Type DELETE to confirm", text_input(limit=6))], delete,
            style=discord.ButtonStyle.danger, summary=confirmation,
        )

    def item_form(self, db, item=None):
        values = item or {}
        role_id = values.get("role_id")
        role = self.guild.get_role(role_id) if role_id else None

        async def save(event, heading, description, price, roles=(), *, images=(), alignment=("center", "center")):
            heading, description = heading.strip(), (description or "").strip()
            if not heading:
                raise ValueError("Enter an item title.")
            if not item and not images:
                raise ValueError("Upload an image for this item.")
            price = integer(price, "Price", minimum=1)
            selected = roles[0] if roles else None
            if selected and not selected.is_assignable():
                raise ValueError("Leonof cannot assign that role. Check its permissions and role position.")
            if selected and await db.role_used_elsewhere(selected.id):
                raise ValueError("Choose a collectible-only role. This role is used by levels or reaction roles.")
            image = await self.upload_collectible_image(images[0]) if images else None
            queued = await db.save_item(
                values.get("item_id"), heading, description, image, price, selected.id if selected else None,
                alignment=alignment,
            )
            action = "edited" if item else "created a draft for"
            await log_activity(self.bot, self.guild, "collectibles", f"{event.user.mention} {action} {title(heading)}.")
            if queued:
                owners = "owner" if queued == 1 else "owners"
                return f"Item saved. Role delivery queued for {queued:,} existing {owners}."
            return "Item saved." if item else "Draft item saved. Use Edit item to attach an optional role."

        fields = [
            ("Title", text_input(values.get("title"))),
            ("Description (optional)", text_input(
                values.get("description"), limit=1000, paragraph=True, required=False,
            )),
            ("Price in currency units", text_input(values.get("price"))),
        ]
        if item:
            fields.append(("Included role (optional)", ui.RoleSelect(
                min_values=0, default_values=[role] if role else [],
            )))
            return self.form("Edit item", fields, save)

        async def add(event, heading, description, price, images, alignment):
            horizontal, vertical = alignment[0].split(":")
            return await save(event, heading, description, price, images=images, alignment=(horizontal, vertical))

        alignments = {f"{horizontal}:{vertical}": f"{vertical.title()} {horizontal}"
                      for vertical in VERTICAL_ALIGNMENT for horizontal in HORIZONTAL_ALIGNMENT}
        alignments["center:center"] = "Center"
        fields.extend([
            ("Image", ui.FileUpload()),
            ("Crop alignment", ui.Select(options=choices(alignments, "center:center"))),
        ])
        return self.form("Add item", fields, add)

    def item_artwork_form(self, db, item):
        async def save(event, horizontal, vertical, images=()):
            image = await self.upload_collectible_image(images[0]) if images else None
            await db.save_item_artwork(item["item_id"], image, horizontal[0], vertical[0])
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} updated artwork for {title(item['title'])}.")
            return "Artwork saved."

        fields = [
            ("Horizontal alignment", ui.Select(options=choices(
                {value: value.title() for value in HORIZONTAL_ALIGNMENT}, item.get("horizontal_alignment", "center"),
            ))),
            ("Vertical alignment", ui.Select(options=choices(
                {value: value.title() for value in VERTICAL_ALIGNMENT}, item.get("vertical_alignment", "center"),
            ))),
            ("Replacement image (optional)", ui.FileUpload(required=False, min_values=0)),
        ]

        async def summary():
            return "Alignment applies when the series uses the 5:7 portrait crop."

        return self.form("Edit artwork", fields, save, summary=summary)

    def collectible_effects_form(self, db, settings, *, item=None):
        label = "Collection effects" if item else "Default effects"
        defaults = {"gloss": 0, "drop_shadow": True, "tilt_x": 0, "tilt_y": 0, "rotation": 0}
        if item:
            values = {field: item.get(f"{field}_override") for field in defaults}
        else:
            values = {field: settings.get(f"collectible_{field}", default) for field, default in defaults.items()}
        toggles = {"on": "On", "off": "Off"}
        if item:
            toggles = {"default": "Use default", **toggles}

        def effect_number(value, name, minimum, maximum):
            if item and not value.strip():
                return None
            return integer(value, name, minimum=minimum, maximum=maximum)

        async def save(event, gloss, shadow, x, y, rotation):
            selected = {"default": None, "on": True, "off": False}
            effects = {
                "gloss": effect_number(gloss, "Gloss intensity", 0, MAX_GLOSS_INTENSITY),
                "drop_shadow": selected[shadow[0]],
                "tilt_x": effect_number(x, "X tilt", -MAX_TILT_DEGREES, MAX_TILT_DEGREES),
                "tilt_y": effect_number(y, "Y tilt", -MAX_TILT_DEGREES, MAX_TILT_DEGREES),
                "rotation": effect_number(rotation, "Rotation", -MAX_ROTATION_DEGREES, MAX_ROTATION_DEGREES),
            }
            if item:
                if not await db.save_collection_effects(item["collection_key"], **effects):
                    raise ValueError("That collection is no longer available.")
                scope = title(item["collection_name"])
            else:
                await self.save("currency", {f"collectible_{field}": value for field, value in effects.items()})
                scope = "the shop defaults"
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} updated artwork effects for {scope}.")
            return "Artwork effects saved."

        inherit = ", blank uses default" if item else ""
        shadow = values["drop_shadow"]
        shadow_default = "default" if shadow is None else "on" if shadow else "off"
        gloss_input = text_input(values["gloss"], limit=3, required=not item)
        rotation_input = text_input(values["rotation"], limit=4, required=not item)
        return self.form(label, [
            (f"Gloss (0–{MAX_GLOSS_INTENSITY}{inherit})", gloss_input),
            ("Drop shadow", ui.Select(options=choices(toggles, shadow_default))),
            (f"X tilt (±{MAX_TILT_DEGREES}°{inherit})", text_input(values["tilt_x"], limit=3, required=not item)),
            (f"Y tilt (±{MAX_TILT_DEGREES}°{inherit})", text_input(values["tilt_y"], limit=3, required=not item)),
            (f"Rotation (±{MAX_ROTATION_DEGREES}°{inherit})", rotation_input),
        ], save)

    async def show_series_reward_settings(self, db, item, settings):
        collection_key, series_number = item["collection_key"], item["series_number"]
        role_id, bonus = await db.series_rewards(collection_key, series_number)
        drop = await db.series_drop_enabled(collection_key, series_number)
        role = self.guild.get_role(role_id) if role_id else None
        current = role.mention if role else "None"

        async def save(event, roles):
            selected = roles[0] if roles else None
            if selected and not selected.is_assignable():
                raise ValueError("Leonof cannot assign that role. Check its permissions and role position.")
            if selected and await db.role_used_elsewhere(selected.id):
                raise ValueError("Choose a collectible-only role. This role is used by levels or reaction roles.")
            if not await db.save_series_role(collection_key, series_number, selected.id if selected else None):
                raise ValueError("Completion roles are available only for existing non-unique series.")
            name = title(item["collection_name"])
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} set the completion role for {name}, "
                               f"series {series_number}, to {selected.mention if selected else 'none'}.")
            return "Series completion role saved."

        role_form = self.form("Edit completion role", [
            ("Role (optional)", ui.RoleSelect(required=False, min_values=0, default_values=[role] if role else [])),
        ], save, summary="Members receive this role while they own every published item in this series.")

        async def save_bonus(event, value):
            amount = integer(value, "Completion bonus")
            if not await db.save_series_bonus(collection_key, series_number, amount):
                raise ValueError("Completion bonuses are available only for existing non-unique series.")
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} set the completion bonus for {title(item['collection_name'])}, "
                               f"series {series_number}, to {amount_label(amount, settings)}.")
            return "Series completion bonus saved."

        bonus_form = self.form("Edit completion bonus", [
            ("Amount (0 disables it)", text_input(bonus, limit=10)),
        ], save_bonus, summary="Members earn this bonus once by buying the last published item they need.")

        async def toggle_drop(event):
            async def action():
                enabled = not await db.series_drop_enabled(collection_key, series_number)
                if not await db.set_series_drop(collection_key, series_number, enabled):
                    raise ValueError("Drops are available only for existing non-unique series.")
                return f"Paid prompt drops are {toggle_status(enabled).lower()} for this series."

            await self.change(event, action)

        bonus_label = amount_label(bonus, settings) if bonus else "None"
        self.text(f"**Completion role:** {current}\n**Completion bonus:** {bonus_label}\n"
                  f"**Paid prompt drops:** {toggle_status(drop)}")
        self.row(role_form, bonus_form, self.button("Disable drops" if drop else "Enable drops", toggle_drop))

    def item_series_form(self, db, item):
        old_name = item.get("collection_name")

        async def save(event, name, series, number, ownership, artwork_format):
            name = name.strip()
            series, number = series.strip(), number.strip()
            if name or series or number:
                name = collectible_collection_name(name)
                series = integer(series, "Series number", minimum=1)
                number = integer(number, "Collectible number", minimum=1)
            unique = {"keep": None, "unique": True, "standard": False}[ownership[0]]
            crop = {"keep": None, "portrait": True, "original": False}[artwork_format[0]]
            if unique is not None and not name:
                raise ValueError("Set the collection and numbers before changing series ownership.")
            if crop is not None and not name:
                raise ValueError("Set the collection and numbers before changing the series artwork format.")
            try:
                saved = await db.save_item_series(
                    item["item_id"], old_name, name or None, series or None, number or None, unique, crop,
                )
            except UniqueViolation as error:
                if error.diag.constraint_name == "shop_purchases_unique_copy":
                    raise ValueError("A collectible in this series has more than one owner.") from None
                if error.diag.constraint_name != "shop_items_collectible_id":
                    raise
                raise ValueError("A collectible already uses that ID in this server.") from None
            if not saved:
                raise ValueError("This item's collection changed. Open Edit series again to see the latest values.")
            await log_activity(self.bot, self.guild, "collectibles",
                               f"{event.user.mention} updated the series for {title(item['title'])}.")
            return "Series saved."

        label = "Collection name (renames all items)" if old_name else "Collection name"
        return self.form("Edit series", [
            (label, text_input(old_name, limit=50, required=False)),
            ("Series number", text_input(item.get("series_number"), limit=10, required=False)),
            ("Collectible number", text_input(item.get("collectible_number"), limit=10, required=False)),
            ("Ownership for the entire series", ui.Select(options=choices({
                "keep": "Keep current series setting", "unique": "Unique in this server", "standard": "One copy per member",
            }, "keep"))),
            ("Artwork format for the entire series", ui.Select(options=choices({
                "keep": "Keep current series setting", "original": "Original proportions",
                "portrait": "5:7 portrait crop",
            }, "keep"))),
        ], save)

    async def show_status(self, interaction):
        self.text("Pong 🏓")

    def member_points_text(self, user):
        text = (f"**Reputation points:** {user.points_received:,}\n"
                f"**Activity points:** {user.activity_points:,}\n**Level:** {user.level}")
        if progress := user.next_level_text():
            text += f"\n\n*{progress}*"
        return text

    async def show_points(self, interaction):
        extension = self.extension("reputation")
        reputation = self.reputation_cog()
        member = await reputation.fetch_member(self.guild, self.member_id)
        if member:
            user = reputation.points_user(extension.settings, member)
            await user.async_init()
            self.section(self.member_points_text(user), avatar_thumbnail(member))
            buttons = []
            if self.member_id == self.owner:
                buttons.append(self.share_button("Share my points", self.share_points_view))
                if user.level > 0:
                    buttons.append(self.link("milestone", "Share level milestone", milestone=("level", None)))
            elif user.level > 0 and interaction.permissions.administrator:
                buttons.append(self.link("milestone", "Share level milestone",
                                         milestone=("level", None), member_id=member.id))
            if buttons:
                self.row(*buttons)
        else:
            self.text("That member is no longer in this server.")

        async def view_member(event, members):
            await self.open_page(event, "points", member_id=members[0].id)

        self.select(ui.UserSelect(placeholder="View a member"), view_member)
        if self.member_id != self.owner:
            async def my_points(event):
                await self.open_page(event, "points")

            self.row(self.button("My points", my_points))

    def leaderboard_lines(self, leaders, settings, *, plain=False):
        lines = []
        for i, row in enumerate(leaders, start=1):
            member = self.guild.get_member(row["member_id"])
            name = "Unknown member"
            if member:
                name = " ".join(member.display_name.split()) if plain else f"<@{member.id}>"
            level = bisect.bisect(settings["levels"], level_points(settings, row))
            lines.append(f"{i}. {name} - {row['points_received']:,} points - Level {level}")
        return lines

    async def show_leaderboard(self, interaction):
        extension = self.extension("reputation")
        leaders = await DbReputationPoints(self.bot.db, self.guild.id).read_top(self.limit)
        self.text("Ranked by reputation points.")
        if leaders:
            self.list_page(self.leaderboard_lines(leaders, extension.settings), page_size=25, limit=self.limit)
        else:
            self.text("No reputation points yet.")

        async def set_limit(event, values):
            await self.open_page(event, "leaderboard", limit=int(values[0]))

        sizes = {str(size): f"Top {size}" for size in LEADERBOARD_SIZES}
        self.select(ui.Select(placeholder="Choose leaderboard size", options=choices(sizes, str(self.limit))), set_limit)
        self.row(self.share_button("Share leaderboard", self.share_points_view))

    async def show_battle_results(self, interaction):
        by_member = self.battle_results_by_member
        offset = self.index * PAGE_SIZE
        rows = await self.cog.battles.rankings(
            self.guild.id, by_member=by_member, member_id=self.member_id, limit=PAGE_SIZE + 1, offset=offset,
        )
        if self.member_id is not None:
            self.text(f"Results for <@{self.member_id}>")
        lines = []
        for rank, row in enumerate(rows[:PAGE_SIZE], start=offset + 1):
            name = f"<@{row['id']}>" if by_member else f"**{title((row['title'] or 'Unknown collectible')[:100])}**"
            wins, battles = row["wins"], row["battles"]
            lines.append(f"{rank}. {name} — {wins:,} {'win' if wins == 1 else 'wins'} "
                         f"in {battles:,} {'battle' if battles == 1 else 'battles'}")
        self.text("\n".join(lines) or "No ranked battle results yet.")

        async def rank_by(event, values):
            await self.open_page(
                event, self.page, member_id=self.member_id, battle_results_by_member=values[0] == "member",
            )

        async def filter_member(event, values):
            member = values[0] if values else None
            if member is not None and (not isinstance(member, discord.Member) or member.guild.id != self.guild.id):
                await ephemeral(event, "Choose a member of this server.")
                return
            await self.open_page(event, self.page, member_id=member.id if member else None)

        modes = {"collectible": "By collectible wins", "member": "By member wins"}
        self.select(ui.Select(options=choices(modes, "member" if by_member else "collectible")), rank_by)
        defaults = ([discord.SelectDefaultValue(id=self.member_id, type=discord.SelectDefaultValueType.user)]
                    if self.member_id is not None else [])
        self.select(ui.UserSelect(placeholder="Filter by server member", min_values=0, default_values=defaults),
                    filter_member)
        actions = []
        if by_member or self.member_id != self.owner:
            actions.append(self.link(self.page, "My results", member_id=self.owner))
        if self.member_id is not None:
            actions.append(self.link(self.page, "Clear filter", battle_results_by_member=by_member))
        state = {"member_id": self.member_id, "battle_results_by_member": by_member}
        if self.index:
            actions.append(self.link(self.page, "Previous", index=self.index - 1, **state))
        if len(rows) > PAGE_SIZE:
            actions.append(self.link(self.page, "Next", index=self.index + 1, **state))
        if actions:
            self.row(*actions)

    async def share_points_view(self, event, channel_id, body):
        if self.page != "leaderboard" and (self.page != "points" or self.member_id != self.owner):
            return

        async def prepare(caption):
            extension = self.extension("reputation")
            if not extension or not extension.settings["enabled"]:
                raise ValueError("Points are disabled in this server.")
            mention = event.user.mention
            comment = f"\n\n{caption}" if caption else ""
            if self.page == "leaderboard":
                leaders = await DbReputationPoints(self.bot.db, self.guild.id).read_top(self.limit)
                header = f"## Leaderboard\n-# Shared by {mention}\n\nRanked by reputation points."
                rankings = "\n".join(self.leaderboard_lines(leaders, extension.settings)) or "No reputation points yet."
                text = f"{header}\n\n{rankings}{comment}"
                if len(text.encode("utf-16-le")) <= 8000:
                    return "the leaderboard", message_view(text), None

                filename = "leaderboard.txt"
                rows = self.leaderboard_lines(leaders, extension.settings, plain=True)
                file = discord.File(io.BytesIO(("\n".join(rows) + "\n").encode()), filename=filename)
                text = f"{header}\n\nThe full ranking of {len(leaders):,} members is attached.{comment}"
                return "the leaderboard", message_view(text, filename=filename), file

            user = self.reputation_cog().points_user(extension.settings, event.user)
            await user.async_init()
            text = f"## {mention}’s points\n{self.member_points_text(user)}{comment}"
            return "your points", message_view(text, thumbnail=event.user.display_avatar.url), None

        await self.share_to_channel(event, channel_id, body, prepare)

    async def milestone_text(self, member):
        kind, value = self.milestone
        if kind == "level_notice":
            heading, _, text = value.partition("\n")
            return heading.removeprefix("## "), text
        if kind == "level":
            progress = ""
            if value is None:
                user = self.reputation_cog().points_user(self.extension("reputation").settings, member)
                await user.async_init()
                value = user.level
                if value < 1:
                    raise ValueError("This member hasn’t reached level 1 yet.")
                progress = user.next_level_text()
            return level_notice(member.mention, value, progress=progress)
        collection, series = value
        name, owned, total, role_id, _, paid = await DbCurrency(self.bot.db, self.guild.id).series_progress(
            member.id, collection, series,
        )
        if not total or owned != total:
            raise ValueError("You need all published items in this series to share the milestone.")
        text = f"{member.mention} completed **{title(name)}**, series **{series}**.\n\n**Collectibles:** {total:,}"
        text += series_reward_fields(role_id, paid, self.extension("currency").settings)
        return "Series complete", text

    async def show_milestone(self, interaction):
        async def details(actor):
            member = actor
            if self.member_id is not None:
                member = await self.reputation_cog().fetch_member(self.guild, self.member_id)
                if member is None:
                    raise ValueError("That member is no longer in this server.")
            heading, text = await self.milestone_text(member)
            return member, heading, text

        try:
            member, heading, text = await details(interaction.user)
        except ValueError as error:
            self.text(str(error))
            return
        self.section(f"### {heading}\n{text}", avatar_thumbnail(member))

        async def submit(event, channel_id, body):
            async def prepare(caption):
                member, heading, text = await details(event.user)
                if caption:
                    text += f"\n\n{caption}"
                view = message_view(f"## {heading}\n{text}", thumbnail=member.display_avatar.url)
                kind, value = self.milestone
                if kind == "series":
                    collection, series = value
                    browse = ShopBrowseButton.for_series(self.guild.id, collection, series)
                    view.children[0].add_item(ui.ActionRow(browse))
                subject = "the level milestone" if self.member_id is not None else "your milestone"
                return subject, view, None

            await self.share_to_channel(event, channel_id, body, prepare)

        self.row(self.share_button("Share milestone", submit))

    async def show_rules(self, interaction):
        extension = self.extension("reputation")
        if not extension:
            self.text("Reputation is unavailable.")
            return
        settings = extension.settings
        help_text = [
            "Use an emoji from Reputation reactions on someone else’s post to give the author reputation points. "
            f"The post must have an attachment or embed and be no more than {settings['max_message_age_minutes']:,} min old.",
        ]
        channels = settings["reaction_channels"]
        if channels:
            help_text.append(f"Reputation reactions count in {channel_summary(channels)}.")
        else:
            help_text.append("This server has no channels configured for reputation reactions.")
        if cap := settings["reputation_per_message_cap"]:
            help_text.append(f"You can give up to {cap:,} reputation points per post across all emoji reactions.")
        if any(points < 0 for points in settings["reactions"].values()):
            help_text.append("Some emoji deduct reputation points.")
        if not settings["enabled"]:
            help_text.append("Points are disabled in this server.")
        self.text("\n\n".join(help_text))

        rules = {
            "reactions": "Reputation reactions", "activity": "Activity awards",
            "levels": "Level thresholds", "roles": "Level roles",
        }

        async def select_rule(event, values):
            await self.open_page(event, self.page, rule=values[0])

        self.select(ui.Select(placeholder="Choose point rules", options=choices(rules, self.rule)), select_rule)
        if self.rule == "activity":
            if settings["enabled"]:
                self.show_activity_rules(settings)
            return
        if self.rule == "reactions":
            lines = [f"{self.reputation_emoji_label(reaction)}: {points:,} points"
                     for reaction, points in sorted(settings["reactions"].items(), key=lambda entry: entry[1])]
        elif self.rule == "levels":
            lines = [f"Level {level}: {points:,} points" for level, points in enumerate(settings["levels"], start=1)]
        else:
            lines = [f"Level {level}: <@&{role_id}>"
                     for role_id, level in sorted(settings["roles"].items(), key=lambda entry: entry[1])]
        self.list_page(lines, rule=self.rule)

    async def show_point_rules_preview(self, interaction):
        await self.show_rules(interaction)

    def show_activity_rules(self, settings):
        channels = [
            channel_id for channel_id in settings["activity_channels"]
            if (channel := self.guild.get_channel_or_thread(channel_id)) is None
            or channel.type in ACTIVITY_CHANNEL_TYPES
        ]
        message = settings["activity_message_points"]
        media = settings["activity_media_points"]
        reaction_cap = settings["activity_reaction_cap"]
        reaction = min(settings["activity_reaction_points"], reaction_cap)
        if not channels or not (message or media or reaction):
            self.text("This server has no activity point awards configured.")
            return

        lines = [
            f"**Points per message:** {message:,}",
            f"**Extra points per image or video post:** {media:,}",
            f"**Points per reaction to someone else’s post:** {reaction:,}",
            f"Activity awards count in {channel_summary(channels)}.",
        ]
        if message or media:
            cooldown = settings["activity_message_cooldown_seconds"]
            lines.append(f"Message and media awards share a {cooldown:,}-second cooldown.")
        if reaction:
            lines.append(f"**Reaction points cap per post:** {reaction_cap:,}")
        self.text("\n".join(lines))

    async def show_welcome(self, interaction):
        extension = self.extension("welcome")
        if not extension:
            self.text("Welcome is unavailable.")
            return
        settings = extension.settings
        self.text(
            f"**Channel:** {channel_name(settings['channel_id'])}\n"
            f"**Remove messages when members leave:** {toggle_status(settings['prune'])}"
        )
        self.channel_setting("welcome", "channel_id", "Welcome channel")
        self.text("Use `{member}` to mention the new member and `{server}` for the server name. "
                  "Clear the message field to restore the default.")

        async def edit(event, text):
            template = text.strip() or None
            if len(welcome_text(template, event.user)) > WELCOME_MESSAGE_LIMIT:
                raise ValueError(f"The welcome message must fit within {WELCOME_MESSAGE_LIMIT:,} characters after substitutions.")
            return await self.save("welcome", {"message_template": template}, "Welcome message saved.")

        edit_message = self.form("Edit welcome message", [
            ("Message", text_input(settings.get("message_template") or DEFAULT_WELCOME_MESSAGE,
                                   limit=WELCOME_MESSAGE_LIMIT, paragraph=True, required=False)),
        ], edit)
        self.row(
            edit_message,
            self.toggle("welcome", "prune", "Welcome message cleanup"),
        )

    async def show_reputation(self, interaction):
        extension = self.extension("reputation")
        if not extension:
            self.text("Reputation is unavailable.")
            return
        settings = extension.settings
        self.text(f"### Eligible messages\n**Maximum message age:** {settings['max_message_age_minutes']} min")

        async def age(event, value):
            minutes = integer(value, "Maximum message age", maximum=10080)
            return await self.save("reputation", {"max_message_age_minutes": minutes})

        self.row(self.form("Set message age", [
            ("Maximum age in minutes", text_input(settings["max_message_age_minutes"]))
        ], age))
        cap = settings["reputation_per_message_cap"]
        cap_label = f"{cap:,}" if cap else "Off"

        async def set_cap(event, value):
            return await self.save("reputation", {"reputation_per_message_cap": integer(value, "Reputation cap")})

        self.section(f"**Reputation cap per giver per message:** {cap_label}",
                     self.form("Set reputation cap", [("Points per giver per message (0 = off)", text_input(cap))], set_cap))
        self.channel_list("reaction_channels", TEXT_CHANNELS)

        self.container.add_item(ui.Separator())
        self.text("### Emoji awards")
        awards = list(settings["reactions"].items())
        self.text("\n".join(
            f"{self.reputation_emoji_label(reaction)}: {points:,} points" for reaction, points in awards[:10]
        ) or "No awards configured.")

        async def set_reaction(event, value, amount):
            reaction = reputation_emoji_key(value)
            points = integer(amount, "Reputation points", minimum=-(2**31) + 1)
            reactions = dict(self.extension("reputation").settings["reactions"])
            reaction = matching_emoji(reaction, reactions) or reaction
            reactions[reaction] = points
            label = self.reputation_emoji_label(reaction)
            return await self.save("reputation", {"reactions": Jsonb(reactions)}, f"{label} is worth {points:,} reputation points.")

        async def remove_reaction(event, value):
            reactions = dict(self.extension("reputation").settings["reactions"])
            reaction = matching_emoji(reputation_emoji_key(value), reactions)
            if reaction is None:
                raise ValueError("That reaction is not configured.")
            del reactions[reaction]
            label = self.reputation_emoji_label(reaction)
            return await self.save("reputation", {"reactions": Jsonb(reactions)}, f"Removed {label} from reputation reactions.")

        buttons = [
            self.form("Set emoji points", [("Emoji or custom emoji ID", text_input()), ("Reputation points", text_input(1))], set_reaction),
            self.form("Remove emoji points", [("Emoji or custom emoji ID", text_input())], remove_reaction),
        ]
        if len(awards) > 10:
            buttons.append(self.link("point_rules_preview", "View all emoji awards"))
        self.row(*buttons)

    async def show_announcements(self, interaction):
        settings = self.extension("reputation").settings
        self.text("Announcements apply when Points is on. Earning either type of points can announce a new level "
                  "and newly earned roles. Detailed point updates cover reputation only.")
        for key, label in (
            ("announcements", "Level and role announcements"), ("verbose_messages", "Reputation point updates"),
        ):
            field = f"{key}_channel_id"
            status = toggle_status(settings[key])
            self.section(
                f"### {label}\n**Status:** {status}\n**Channel:** {channel_name(settings[field])}",
                self.toggle("reputation", key, label),
            )
            self.channel_setting("reputation", field, f"{label} channel")

    async def show_point_tools(self, interaction):
        settings = self.extension("reputation").settings
        if not settings["enabled"]:
            self.disabled(interaction, "Enable points to adjust a member’s balance.")
            return
        self.text("Set a member’s reputation or activity points. This can change their level and level roles.")
        point_types = {"reputation": "Reputation points", "activity": "Activity points"}

        async def select_member(interaction, members):
            selected = members[0]

            async def summary():
                balance = await DbReputationPoints(self.bot.db, self.guild.id).read(selected.id)
                reputation = (balance["points_received"] or 0) if balance else 0
                activity = balance["activity_points"] if balance else 0
                return (f"**Member:** {selected.mention}\n**Current reputation points:** {reputation:,}\n"
                        f"**Current activity points:** {activity:,}")

            async def edit_points(event, selected_types, value, announce_reputation):
                current = self.extension("reputation").settings
                if not current["enabled"]:
                    raise ValueError("Enable points first.")
                if len(selected_types) != 1 or selected_types[0] not in point_types:
                    raise ValueError("Choose reputation or activity points.")
                point_type = selected_types[0]
                points = integer(value, "New balance")
                member = await self.reputation_cog().fetch_member(self.guild, selected.id)
                if member is None:
                    raise ValueError("That member is no longer in this server.")
                await self.reputation_cog().points_user(current, member).set_points(
                    points, activity=point_type == "activity",
                    actor=event.user, announce_reputation=announce_reputation,
                )
                return f"Set {member.mention}’s {point_types[point_type].lower()} to {points:,}."

            await self.form("Adjust member points", [
                ("Point type", ui.Select(options=choices(point_types))),
                ("New balance", text_input()),
                ("Post reputation update", ui.Checkbox(default=True)),
            ], edit_points, summary=summary).callback(interaction)

        self.select(ui.UserSelect(placeholder="Choose a member"), select_member)

    async def show_activity(self, interaction):
        extension = self.extension("reputation")
        if not extension:
            self.text("Activity is unavailable.")
            return
        settings = extension.settings
        fields = [
            ("activity_message_points", "Points per message", 0),
            ("activity_media_points", "Extra points for image or video", 0),
            ("activity_message_cooldown_seconds", "Message cooldown in seconds", 1),
            ("activity_reaction_points", "Points per reaction added", 0),
            ("activity_reaction_cap", "Reaction points cap per message", 0),
        ]
        self.text("### Awards and limits\n" + "\n".join(f"**{label}:** {settings[key]}" for key, label, _ in fields))
        self.channel_list("activity_channels", ACTIVITY_CHANNEL_TYPES)

        async def awards(event, *values):
            changes = {
                key: integer(value, label, minimum=minimum)
                for (key, label, minimum), value in zip(fields, values)
            }
            return await self.save("reputation", changes)

        self.row(self.form("Edit activity awards", [
            (label, text_input(settings[key])) for key, label, _ in fields
        ], awards))

    async def show_leveling(self, interaction):
        extension = self.extension("reputation")
        if not extension:
            self.text("Leveling is unavailable.")
            return
        settings = extension.settings
        sources = {"both": "Reputation and activity", "reputation": "Reputation only", "activity": "Activity only"}
        curves = {"manual": "Manual", "arcane": "Arcane", "disgaea": "Disgaea", "linear": "Linear", "mee6": "MEE6"}
        self.text(
            f"### Progression\n**Points that count:** {sources[settings['level_points']]}\n"
            f"**Level curve:** {curves.get(settings['curve_type'], title(settings['curve_type']))}\n"
            f"**Configured levels:** {len(settings['levels'])}"
        )

        async def source(event, values):
            await self.change(event, lambda: self.save(
                "reputation", {"level_points": values[0]},
                "Level points updated. Recalculate roles to apply the change to existing members.",
            ))

        async def curve(event, values):
            selected = values[0]
            changes = {"curve_type": selected}
            if selected in CURVES:
                formula = CURVES[selected]
                changes["levels"] = Jsonb([int(sum(formula(x) for x in range(level))) for level in range(1, 101)])
            await self.change(event, lambda: self.save(
                "reputation", changes, "Level curve updated. Recalculate roles to apply the change to existing members.",
            ))

        self.select(ui.Select(placeholder="Points that count toward levels", options=choices(sources, settings["level_points"])), source)
        self.select(ui.Select(placeholder="Choose a level curve", options=choices(curves, settings["curve_type"])), curve)

        async def thresholds(event, value):
            if self.extension("reputation").settings["curve_type"] != "manual":
                raise ValueError("Select the Manual curve before editing thresholds.")
            levels = sorted(integer(item.strip(), "Level threshold") for item in value.split(",")) if value.strip() else []
            return await self.save("reputation", {"levels": Jsonb(levels)}, "Thresholds saved. Recalculate roles to apply them.")

        level_buttons = []
        if settings["curve_type"] == "manual":
            current = ", ".join(str(points) for points in settings["levels"])
            level_buttons.append(self.form("Edit thresholds", [
                ("Comma-separated point thresholds", text_input(current if len(current) <= 4000 else None,
                                                                 limit=4000, paragraph=True, required=False))
            ], thresholds))
        if settings["levels"]:
            level_buttons.append(self.link("rules", "View level thresholds", rule="levels"))
        if level_buttons:
            self.row(*level_buttons)

        self.container.add_item(ui.Separator())
        self.text(f"### Level roles\n**Role stacking:** {toggle_status(settings['stack'])}")
        role_buttons = [self.toggle("reputation", "stack", "Role stacking")]
        if settings["roles"]:
            role_buttons.append(self.link("rules", "View level roles", rule="roles"))
        self.row(*role_buttons)

        async def set_role(event, roles, value):
            role = roles[0]
            if not role.is_assignable():
                raise ValueError("Leonof cannot assign that role. Check its permissions and role position.")
            if await DbCurrency(self.bot.db, self.guild.id).role_reserved(role.id):
                raise ValueError("This role is reserved for collectibles.")
            level = integer(value, "Level")
            configured = {**self.extension("reputation").settings["roles"], str(role.id): level}
            return await self.save("reputation", {"roles": Jsonb(configured)}, f"Set {role.mention} at level {level}.")

        async def remove_role(event, roles):
            role = roles[0]
            configured = dict(self.extension("reputation").settings["roles"])
            if str(role.id) not in configured:
                raise ValueError("That role is not configured for a level.")
            del configured[str(role.id)]
            return await self.save("reputation", {"roles": Jsonb(configured)}, f"Removed {role.mention} from level roles.")

        async def recalculate(event):
            async def action():
                if not self.extension("reputation").settings["enabled"]:
                    raise ValueError("Enable points first.")
                updated, failed = await self.reputation_cog().recalculate_guild_roles(self.guild)
                result = f"Recalculated level roles for {updated} members."
                if failed:
                    result += f" Could not update roles for {failed} members."
                return result

            await self.change(event, action)

        self.row(
            self.form("Set level role", [("Role", ui.RoleSelect()), ("Level", text_input())], set_role),
            self.form("Remove level role", [("Role", ui.RoleSelect())], remove_role),
            self.button("Recalculate roles", recalculate, style=discord.ButtonStyle.primary),
        )

    async def show_reaction_groups(self, interaction):
        extension = self.extension("reaction_roles")
        if not extension:
            self.text("Reaction Roles is unavailable.")
            return
        if self.group:
            await self.show_reaction_group()
            return

        groups = await self.groups().read_all()
        links = []
        for group in groups:
            name = group["group_name"][:65] or "Unnamed group"
            name = re.sub(r"([\\\[\]_~|*`])", r"\\\1", name)
            links.append(f"[{name}]({self.post_link(group)})")
        start = self.list_page(links)
        listed = groups[start:start + PAGE_SIZE]
        if listed:
            options = [discord.SelectOption(label=group["group_name"][:100] or "Unnamed group", value=str(i))
                       for i, group in enumerate(listed)]

            async def manage(event, values):
                await self.open_page(event, self.page, group=listed[int(values[0])]["group_name"])

            self.select(ui.Select(placeholder="Manage a reaction role group", options=options), manage)

        self.row(self.link("reaction_group_create", "Create group"))

    async def show_reaction_group_create(self, interaction):
        await self.reaction_message_picker(self.reaction_group_form)

    def reaction_group_form(self, post):
        async def new_group(event, name, kind, remove):
            name = name.strip()
            if not name:
                raise ValueError("Enter a group name.")
            try:
                await post.channel.fetch_message(post.id)
            except discord.NotFound:
                raise ValueError("That message was deleted. Choose another message.") from None
            created = await self.groups().create(name, kind[0], remove[0] == "yes", post.id, post.channel.id)
            if not created:
                raise ValueError("A reaction role group already uses that name.")
            return f"Created **{title(name)}** for [this post]({post.jump_url})."

        return self.form("Create group", [
            ("Group name", text_input()),
            ("Roles per member", ui.Select(options=choices({"single": "One", "multi": "Multiple"}, "multi"))),
            ("Remove role when reaction is removed", ui.Select(options=choices({"yes": "Yes", "no": "No"}, "yes"))),
        ], new_group)

    async def show_reaction_posts(self, interaction):
        self.text("Publish a post or edit a post Leonof already sent. Attach reaction roles under **Manage groups**.")
        self.row(self.reaction_post_form(), self.link("reaction_post_edit", "Edit post"))

    async def show_reaction_post_edit(self, interaction):
        if not self.group:
            await self.reaction_message_picker(self.reaction_post_form, own_posts=True)
            return

        group = await self.groups().read(self.group)
        if not group:
            self.text("This group no longer exists.")
            return
        try:
            post = await message_from_link(self.guild, self.post_link(group))
        except (ValueError, discord.HTTPException):
            self.text("Leonof could not read this group’s post.")
            return
        if post.author.id != self.bot.user.id:
            self.text("Only posts authored by Leonof can be edited here.")
            return
        self.text(f"[View post]({post.jump_url})")
        self.row(self.reaction_post_form(post))

    async def reaction_message_picker(self, form_for, *, own_posts=False):
        async def select_channel(event, channels):
            await self.open_page(event, self.page, channel_id=channels[0].id)

        channel = self.guild.get_channel_or_thread(self.channel_id) if self.channel_id else None
        self.select(ui.ChannelSelect(
            placeholder="Choose a channel", channel_types=MESSAGE_CHANNELS,
            default_values=[channel] if channel else [],
        ), select_channel)
        if self.channel_id is None:
            return

        try:
            channel = channel or await self.guild.fetch_channel(self.channel_id)
            if not isinstance(channel, discord.abc.Messageable):
                self.text("Choose a channel with message history.")
                return
            before = discord.Object(id=self.before) if self.before else None
            messages = [post async for post in channel.history(limit=26, before=before)]
        except discord.HTTPException:
            self.text("Leonof could not read message history in that channel.")
            return

        posts = {str(post.id): post for post in messages[:25] if not own_posts or post.author.id == self.bot.user.id}
        options = []
        for key, post in posts.items():
            heading, body, _ = reaction_post_text(post)
            preview = " ".join((heading or body).split())
            options.append(discord.SelectOption(
                label=preview[:100] or "Message", value=key, description=f"Posted {post.created_at:%Y-%m-%d %H:%M} UTC",
            ))

        async def select_post(event, values):
            await form_for(posts[values[0]]).callback(event)

        if options:
            self.select(ui.Select(placeholder="Choose a message", options=options), select_post)
        else:
            self.text("No Leonof posts on this page." if own_posts else "No messages on this page.")
        controls = []
        if self.before:
            controls.append(self.link(self.page, "Latest messages", channel_id=self.channel_id))
        if len(messages) > 25:
            controls.append(self.link(self.page, "Older messages", channel_id=self.channel_id, before=messages[24].id))
        if controls:
            self.row(*controls)

    def reaction_post_form(self, post=None):
        heading, body, icon = reaction_post_text(post) if post else ("", "", False)
        fields = [
            ("Title", text_input(heading[:256], limit=256)),
            ("Body", text_input(body[:4000], limit=4000, paragraph=True)),
            ("Show server icon", ui.Select(options=choices({"yes": "Yes", "no": "No"}, "yes" if icon else "no"))),
        ]
        if post is None:
            async def publish(event, channels, heading, body, icon):
                target = channels[0]
                channel = self.guild.get_channel(target.id) or await self.guild.fetch_channel(target.id)
                sent = await channel.send(view=self.post_view(heading, body, icon), allowed_mentions=NO_MENTIONS)
                await log_activity(self.bot, self.guild, "reaction_roles",
                                   f"{event.user.mention} published a reaction role post in {channel.mention}. "
                                   f"[Message]({sent.jump_url})")
                return f"Published [the reaction role post]({sent.jump_url})."

            return self.form("Publish post", [("Channel", ui.ChannelSelect(channel_types=TEXT_CHANNELS)), *fields], publish)

        async def edit(event, heading, body, icon):
            await post.edit(content=None, embed=None, attachments=[], view=self.post_view(heading, body, icon),
                            allowed_mentions=NO_MENTIONS)
            await log_activity(self.bot, self.guild, "reaction_roles",
                               f"{event.user.mention} edited a reaction role post. [Message]({post.jump_url})")
            return f"Updated [the reaction role post]({post.jump_url})."

        return self.form("Edit post", fields, edit)

    def post_link(self, group):
        return f"https://discord.com/channels/{self.guild.id}/{group['channel_id']}/{group['message_id']}"

    def post_view(self, heading, body, icon):
        heading, body = heading.strip(), body.strip()
        if not heading or not body:
            raise ValueError("Enter a title and body.")
        if len(heading) + len(body) + 4 > 4000:
            raise ValueError("The title and body must fit within 4,000 characters.")
        thumbnail = str(self.guild.icon.url) if self.guild.icon and icon[0] == "yes" else None
        return message_view(f"## {heading}\n{body}", thumbnail=thumbnail)

    async def show_reaction_group(self):
        db_groups = self.groups()
        group = await db_groups.read(self.group)

        if not group:
            self.text("This group no longer exists.")
            return
        self.text(
            f"[View post]({self.post_link(group)})\n"
            f"**Roles per member:** {'One' if group['group_type'] == 'single' else 'Multiple'}\n"
            f"**Remove role when reaction is removed:** {toggle_status(group['remove_on_unreact'])}"
        )
        self.list_page([f"{reaction} grants <@&{role_id}>" for reaction, role_id in group["reactions"].items()],
                       group=self.group)

        async def get_group():
            current = await db_groups.read(self.group)
            if not current:
                raise ValueError("This group no longer exists.")
            return current

        async def set_reaction(event, value, roles):
            reaction = unicode_emoji(value)
            role = roles[0]
            if not role.is_assignable():
                raise ValueError("Leonof cannot assign that role. Check its permissions and role position.")
            if await DbCurrency(self.bot.db, self.guild.id).role_reserved(role.id):
                raise ValueError("This role is reserved for collectibles.")
            current = await get_group()
            existing = await db_groups.read_by_message_id(current["message_id"], reaction)
            if existing:
                existing_group, reaction = existing
                if existing_group["group_id"] != current["group_id"]:
                    raise ValueError("This emoji belongs to another group on the same post.")
            message = await message_from_link(self.guild, self.post_link(current))
            await message.add_reaction(reaction)
            reactions = {**current["reactions"], reaction: role.id}
            await db_groups.set_reactions(self.group, reactions)
            return f"Set {reaction} to give {role.mention}."

        async def remove_reaction(event, value):
            current = await get_group()
            reactions = dict(current["reactions"])
            reaction = matching_emoji(unicode_emoji(value), reactions)
            if reaction is None:
                raise ValueError("That emoji is not configured in this group.")
            try:
                message = await message_from_link(self.guild, self.post_link(current))
                await message.clear_reaction(reaction)
            except ValueError:
                pass  # A deleted Discord message must not prevent removing its configuration.
            del reactions[reaction]
            await db_groups.set_reactions(self.group, reactions)
            return f"Removed {reaction} from the group."

        async def remove_group(event, confirmation):
            if confirmation.strip() != "REMOVE":
                raise ValueError("Type REMOVE to confirm.")
            await get_group()
            await db_groups.remove(self.group)
            return f"Removed **{title(self.group[:100])}**."

        async def edit_options(event, kind, remove):
            await get_group()
            await db_groups.set_options(self.group, kind[0], remove[0] == "yes")
            return "Group settings saved."

        self.row(self.form("Edit group settings", [
            ("Roles per member", ui.Select(options=choices({"single": "One", "multi": "Multiple"}, group["group_type"]))),
            ("Remove role when reaction is removed", ui.Select(options=choices(
                {"yes": "Yes", "no": "No"}, "yes" if group["remove_on_unreact"] else "no"
            ))),
        ], edit_options))
        self.row(
            self.form("Set reaction role", [("Emoji", text_input()), ("Role", ui.RoleSelect())], set_reaction),
            self.form("Remove reaction role", [("Emoji", text_input())], remove_reaction),
            self.form(
                "Remove group", [("Type REMOVE to confirm", text_input())], remove_group,
                style=discord.ButtonStyle.danger,
                summary="This removes the group’s configuration. Members keep the roles they already received.",
            ),
            self.link("reaction_post_edit", "Edit group post", group=self.group),
        )


async def setup(bot):
    await bot.add_cog(Panel(bot))
