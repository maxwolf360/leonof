import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from psycopg import sql
from psycopg.types.json import Jsonb

from leonof.activity_log import LOG_FEATURES, log_channel, log_ping_role
from leonof.battles import MAX_BATTLE_DAYS, battle_channel, battle_collection_keys, battle_collections
from leonof.cogs.moderation import (
    ACTIONS, MAX_LIMIT, MAX_REACTION_WINDOW_MINUTES, MAX_TIMEOUT_MINUTES, MAX_WINDOW_SECONDS,
    MODERATION_LIST_LIMIT, moderation_list_fits, parse_link_rules,
)
from leonof.cogs.welcome import WELCOME_MESSAGE_LIMIT
from leonof.collectibles import MAX_GLOSS_INTENSITY, MAX_ROTATION_DEGREES, MAX_TILT_DEGREES, supports_badge_emoji
from leonof.currency_db import DbCurrency, MAX_CURRENCY_BALANCE
from leonof.emojis import parse_unicode_emoji
from leonof.messages import ACTIVITY_CHANNEL_TYPES
from leonof.paid_prompts import prompt_channel
from leonof.scheduled_messages import delivery_channel
from leonof.showcase import MAX_REMINDER_HOURS, showcase_reminder_channels, voting_emoji_key


MAX_SETTINGS_BYTES = 1024 * 1024
DASHBOARD_HELP_LIMIT = 3900
SETTINGS_VERSION = 1
MODERATION_LIST_LABELS = {
    "link_domains": "Link policy domains",
    "link_patterns": "Link policy regular expressions",
    "content_terms": "Content blocklist terms",
}
LINK_MEDIA_SETTINGS = {"allow_discord_media_links", "allow_common_media_links"}
MODERATION_RULE_GROUPS = {
    "link policy": {"link_mode", "link_domains", "link_patterns"} | LINK_MEDIA_SETTINGS,
    "content blocklist": {"content_terms", "content_action", "content_timeout_minutes"},
}
FEATURES = {
    "moderation": "Moderation", "welcome": "Welcome messages", "reputation": "Points",
    "reaction_roles": "Reaction roles", "currency": "Currency and shop", "showcase": "Showcase",
    "activity_log": "Leonof activity log", "scheduled_messages": "Scheduled messages", "battles": "Collectible battles",
    "paid_prompts": "Paid prompts", "dashboard_help": "Dashboard help",
}


def number(minimum=0, maximum=2**31 - 1):
    def validate(value):
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f"Use a whole number from {minimum:,} to {maximum:,}.")
        return value

    return validate


def one_of(*choices):
    def validate(value):
        if value not in choices:
            raise ValueError(f"Choose one of {', '.join(choices)}.")
        return value

    return validate


def boolean(value):
    if type(value) is not bool:
        raise ValueError("Use true or false.")
    return value


def gloss_intensity(value):
    if type(value) is bool:  # Older exports used an on/off switch.
        return MAX_GLOSS_INTENSITY if value else 0
    return number(0, MAX_GLOSS_INTENSITY)(value)


def text(maximum, *, multiline=False, minimum=1):
    def validate(value):
        if not isinstance(value, str) or not minimum <= len(value) <= maximum or "\0" in value:
            raise ValueError(f"Use text from {minimum} to {maximum} characters long.")
        value.encode("utf-8")
        if not multiline and ("\n" in value or "\r" in value):
            raise ValueError("Use a single line of text.")
        return value

    return validate


def nullable(validate):
    return lambda value: None if value is None else validate(value)


def dashboard_help_body(value):
    if isinstance(value, str):
        value = value.strip()
    body = text(DASHBOARD_HELP_LIMIT, multiline=True)(value)
    if len(body.encode("utf-16-le")) // 2 > DASHBOARD_HELP_LIMIT:
        raise ValueError(f"Use at most {DASHBOARD_HELP_LIMIT:,} characters for dashboard help.")
    return body


def array(validate, *, maximum=None):
    def validate_array(value):
        if not isinstance(value, list) or (maximum is not None and len(value) > maximum):
            limit = f" with up to {maximum} entries" if maximum is not None else ""
            raise ValueError(f"Use a JSON array{limit}.")
        return [validate(item) for item in value]

    return validate_array


def snowflake(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Use a Discord ID as a string or whole number.")
    return value


def time_zone(value):
    value = text(100)(value)
    try:
        return ZoneInfo(value).key
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Use a time zone like America/New_York or UTC.") from None


def time_of_day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{2}:[0-9]{2}(?::[0-9]{2})?", value):
        try:
            return time.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("Use a 24-hour time such as 00:00.")


def battle_start_days(value):
    days = array(number(1, 7), maximum=7)(value)
    if not days:
        raise ValueError("Choose at least one day to start battles.")
    return sorted(set(days))


def unicode_emoji(value):
    reaction = parse_unicode_emoji(value)
    if reaction is None:
        raise ValueError("Use a Unicode emoji.")
    return reaction


def badge_emoji(value):
    return "" if value == "" else unicode_emoji(value)


def level_roles(value):
    if not isinstance(value, dict):
        raise ValueError("Use an object with role IDs as keys and levels as values.")
    return {str(snowflake(key)): number()(level) for key, level in value.items()}


def reaction_awards(value):
    if not isinstance(value, dict):
        raise ValueError("Use an object with emoji or emoji IDs as keys and points as values.")
    return {
        (str(snowflake(key)) if key.isascii() and key.isdecimal() else unicode_emoji(key)):
        number(-(2**31) + 1)(points) for key, points in value.items()
    }


def link_rules(value, *, patterns=False):
    lines = "\n".join(array(text(MODERATION_LIST_LIMIT), maximum=25)(value))
    domains, regexes = parse_link_rules("" if patterns else lines, lines if patterns else "")
    return regexes if patterns else domains


def content_terms(value):
    terms = array(text(MODERATION_LIST_LIMIT))(value)
    if not moderation_list_fits(terms):
        raise ValueError(f"Use up to {MODERATION_LIST_LIMIT:,} characters for the content blocklist.")
    return terms


def showcase_reminders(value):
    if not isinstance(value, dict) or len(value) > 26:
        raise ValueError("Use an object with up to 25 eligible channel IDs and an optional overall reminder.")
    reminders = {}
    for scope, reminder in value.items():
        required = {"hours", "role_id"}
        allowed = required | {"all_eligible"} if scope == "overall" else required
        if not isinstance(reminder, dict) or not required <= reminder.keys() <= allowed:
            raise ValueError("Each reminder needs hours and role_id. Use null for no role.")
        key = "overall" if scope == "overall" else str(snowflake(scope))
        role_id = reminder["role_id"]
        reminders[key] = {"hours": number(1, MAX_REMINDER_HOURS)(reminder["hours"]),
                          "role_id": str(snowflake(role_id)) if role_id is not None else None}
        if boolean(reminder.get("all_eligible", False)):
            reminders[key]["all_eligible"] = True
    return reminders


CHANNEL_IDS = {"channel_id", "announcements_channel_id", "verbose_messages_channel_id",
               "payday_announcements_channel_id", "shop_announcements_channel_id", "destination_id"}
CHANNEL_LISTS = {"reaction_channels", "activity_channels", "source_channels"}
JSON_FIELDS = {"roles", "levels", "reactions", "reaction_channels", "activity_channels", "reminders"}
SINGLE_IDS = CHANNEL_IDS | {"emoji_id", "ping_role_id"}
LEVEL_FIELDS = {"level_points", "curve_type", "levels", "roles", "stack"}
channel = nullable(snowflake)

RULES = {
    "moderation": {
        "enabled": boolean, "link_mode": one_of("off", "allowlist", "blocklist"),
        "link_domains": link_rules, "link_patterns": lambda value: link_rules(value, patterns=True),
        "allow_discord_media_links": boolean, "allow_common_media_links": boolean,
        "content_terms": content_terms,
        "message_window_seconds": number(1, MAX_WINDOW_SECONDS),
        "channel_window_seconds": number(1, MAX_WINDOW_SECONDS),
        "reaction_window_minutes": number(1, MAX_REACTION_WINDOW_MINUTES),
        **{f"{rule}_limit": number(0, MAX_LIMIT) for rule in ("message", "channel", "reaction")},
        **{f"{rule}_action": one_of(*ACTIONS) for rule in ("message", "channel", "reaction", "content")},
        **{f"{rule}_timeout_minutes": number(1, MAX_TIMEOUT_MINUTES) for rule in
           ("message", "channel", "reaction", "content")},
    },
    "welcome": {"enabled": boolean, "channel_id": channel, "prune": boolean,
                "message_template": nullable(text(WELCOME_MESSAGE_LIMIT, multiline=True))},
    "reputation": {
        "enabled": boolean, "announcements": boolean, "verbose_messages": boolean, "stack": boolean,
        "announcements_channel_id": channel, "verbose_messages_channel_id": channel,
        "max_message_age_minutes": number(0, 10080), "reputation_per_message_cap": number(),
        "curve_type": one_of("manual", "arcane", "disgaea", "linear", "mee6"),
        "levels": lambda value: sorted(array(number())(value)), "roles": level_roles, "reactions": reaction_awards,
        "level_points": one_of("both", "reputation", "activity"), "reaction_channels": array(snowflake),
        "activity_channels": array(snowflake), "activity_message_cooldown_seconds": number(1),
        "activity_reaction_points": number(), "activity_reaction_cap": number(),
        "activity_message_points": number(), "activity_media_points": number(),
    },
    "reaction_roles": {"enabled": boolean},
    "currency": {
        "enabled": boolean, "name": text(50), "symbol": text(12),
        "collectible_gloss": gloss_intensity, "collectible_tilt_x": number(-MAX_TILT_DEGREES, MAX_TILT_DEGREES),
        "collectible_tilt_y": number(-MAX_TILT_DEGREES, MAX_TILT_DEGREES),
        "collectible_drop_shadow": boolean,
        "collectible_rotation": number(-MAX_ROTATION_DEGREES, MAX_ROTATION_DEGREES),
        "payday_amount": number(), "payday_reset_hour": number(0, 23), "payday_time_zone": time_zone,
        "payday_activity_threshold": number(),
        "unique_badge_emoji": badge_emoji,
        "payday_announcements_channel_id": channel, "shop_announcements_channel_id": channel,
    },
    "showcase": {
        "enabled": boolean, "source_channels": array(snowflake, maximum=25), "destination_id": channel,
        "emoji_id": channel, "emoji_text": nullable(unicode_emoji), "minimum_votes": number(1), "award": number(),
        "currency_award": number(),
        "round_days": number(1, 3650), "round_weekday": nullable(number(0, 6)), "close_time": time_of_day,
        "time_zone": time_zone, "winner_per_channel": boolean, "announce_in_source": boolean,
        "reminders": showcase_reminders,
    },
    "activity_log": {
        "enabled": boolean, "channel_id": channel, "features": array(one_of(*LOG_FEATURES), maximum=len(LOG_FEATURES)),
        "ping_role_id": nullable(snowflake), "ping_features": array(one_of(*LOG_FEATURES), maximum=len(LOG_FEATURES)),
    },
    "dashboard_help": {"body": nullable(dashboard_help_body)},
    "scheduled_messages": {"enabled": boolean},
    "paid_prompts": {
        "enabled": boolean, "channel_id": channel, "cadence_weeks": number(1, 52),
        "posting_days": array(number(0, 6), maximum=7), "window_start": time_of_day, "window_end": time_of_day,
        "time_zone": time_zone, "reply_hours": number(1, 168),
    },
    "battles": {
        "enabled": boolean, "channel_id": channel, "minimum_votes": number(1), "reveal_voters": boolean,
        "ping_role_id": nullable(snowflake),
        "scheduled": boolean, "round_days": number(1, MAX_BATTLE_DAYS), "start_time": time_of_day,
        "start_days": battle_start_days,
        "collection_keys": array(text(50)),
        "winner_prize": number(0, MAX_CURRENCY_BALANCE), "member_prize_limit": number(),
        "member_prize_days": number(1, MAX_BATTLE_DAYS),
    },
}


def export_settings(snapshots):
    features = {}
    notes = []
    for feature, settings in snapshots.items():
        skipped = set()
        if feature == "moderation":
            oversized = [key for key in MODERATION_LIST_LABELS if not moderation_list_fits(settings[key])]
            if oversized:
                fields = ", ".join(MODERATION_LIST_LABELS[key] for key in oversized)
                notes.append(f"Omitted fields over the {MODERATION_LIST_LIMIT:,}-character limit. {fields}.")
                skipped.add("enabled")
                for label, group in MODERATION_RULE_GROUPS.items():
                    if group.intersection(oversized):
                        skipped.update(group)
                        notes.append(f"The export also omits the rest of the {label} and the moderation switch.")
        section = {}
        for key in RULES[feature]:
            if key in skipped:
                continue
            value = settings[key]
            if key in SINGLE_IDS and value is not None:
                value = str(value)
            elif key in CHANNEL_LISTS:
                value = [str(channel_id) for channel_id in value]
            elif isinstance(value, time):
                value = value.isoformat()
            section[key] = value
        features[feature] = section
    document = {"version": SETTINGS_VERSION, "features": features}
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode(), notes


def read_settings(data):
    if len(data) > MAX_SETTINGS_BYTES:
        raise ValueError("Upload a settings JSON file of at most 1 MiB.")
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError("Upload a valid UTF-8 JSON settings file.") from None
    if not isinstance(document, dict) or set(document) != {"version", "features"}:
        raise ValueError("Use a settings file with a version and features object. Start with Export settings.")
    if type(document["version"]) is not int or document["version"] != SETTINGS_VERSION:
        raise ValueError("This settings file version is unsupported.")
    features = document["features"]
    if not isinstance(features, dict) or not features:
        raise ValueError("Include at least one feature in the settings file.")
    if unknown := features.keys() - RULES.keys():
        raise ValueError(f"Unknown feature {ascii(min(unknown))[:100]}.")
    return features


def reference_names(guild, key, value):
    if key in CHANNEL_IDS and value is not None:
        ids = [value]
    elif key in CHANNEL_LISTS:
        ids = value
    else:
        return []
    names = []
    for channel_id in ids:
        target = guild.get_channel_or_thread(channel_id)
        if key == "activity_channels" and target is not None and target.type not in ACTIVITY_CHANNEL_TYPES:
            raise ValueError(f"Activity channel {channel_id} must be a text channel, announcement channel, or thread.")
        if target is None or (key != "activity_channels" and not isinstance(target, discord.TextChannel)):
            raise ValueError(f"Channel {channel_id} is missing or has the wrong type in this server.")
        names.append(f"#{target.name}")
    return names


@dataclass
class ImportPreview:
    changes: dict = field(default_factory=dict)
    previous: dict = field(default_factory=dict)
    references: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    def summary(self):
        lines = [f"**{FEATURES[feature]}** ({len(changes)} {'setting' if len(changes) == 1 else 'settings'} changed)"
                 for feature, changes in self.changes.items()]
        return "\n".join([*lines, *self.notes])

    def details(self):
        def display(value):
            if isinstance(value, time):
                value = value.isoformat()
            text_value = json.dumps(value, ensure_ascii=False)
            if len(text_value) > 90:
                text_value = text_value[:90] + "…"
            return discord.utils.escape_markdown(text_value)

        lines = []
        for feature in dict.fromkeys([*self.changes, *self.references]):
            lines.append(f"**{FEATURES[feature]}**")
            for key, value in self.changes.get(feature, {}).items():
                lines.append(f"{key}: {display(self.previous[feature][key])} → {display(value)}")
            for key, names in self.references.get(feature, {}).items():
                lines.append(f"{key}: {discord.utils.escape_markdown(', '.join(names))}")
        return "\n".join([*lines, *self.notes])


async def preview_settings(db, guild, snapshots, document, selected):
    preview = ImportPreview()
    for feature in selected:
        feature_name = "the showcase" if feature == "showcase" else FEATURES[feature]
        if feature not in document:
            raise ValueError(f"The file does not contain {feature_name} settings.")
        if feature not in snapshots:
            raise ValueError(f"{FEATURES[feature]} settings are unavailable in this server.")
        section = document[feature]
        old = snapshots[feature]
        if not isinstance(section, dict) or not section:
            raise ValueError(f"Include a settings object for {feature_name}.")
        if feature == "moderation":
            for label, group in MODERATION_RULE_GROUPS.items():
                # Older exports can include a complete link policy without the media checkboxes.
                required = group - LINK_MEDIA_SETTINGS
                present = required & section.keys()
                if present and present != required:
                    skipped = group | {"enabled"}
                    section = {key: value for key, value in section.items() if key not in skipped}
                    preview.notes.append(
                        f"The file contains an incomplete {label}. The destination keeps its {label} "
                        "and moderation switch. Copy the rules manually in the admin dashboard."
                    )
        changes, references = {}, {}
        for key, value in section.items():
            if feature == "currency" and key in {"points_per_currency", "collectible_diffuse_shadow"}:
                continue  # Retired settings in older exports.
            if key not in RULES[feature]:
                raise ValueError(f"Unknown setting {ascii(key)[:100]} in {feature_name}.")
            try:
                value = RULES[feature][key](value)
                names = reference_names(guild, key, value)
                if feature == "battles" and key == "collection_keys" and value:
                    collections = await battle_collections(db, guild.id)
                    value = battle_collection_keys(value, collections)
                    names = [collections[key] for key in value]
                if key == "roles":
                    for role_id in value:
                        role = guild.get_role(int(role_id))
                        if role is None or not role.is_assignable():
                            raise ValueError(f"Role {role_id} is missing or Leonof cannot assign it.")
                        if await DbCurrency(db, guild.id).role_reserved(role.id):
                            raise ValueError(f"Role {role_id} ({role.name}) is reserved for collectibles.")
                        names.append(f"@{role.name}")
                if names:
                    references[key] = names
                if value != old[key]:
                    changes[key] = value
            except ValueError as error:
                raise ValueError(f"{FEATURES[feature]} / {key}: {error}") from None

        try:
            updated = old | changes
            if feature == "activity_log":
                channel_id = updated["channel_id"]
                destination = log_channel(guild, channel_id) if channel_id is not None else None
                if section.get("ping_role_id") is not None:
                    role = log_ping_role(guild, updated["ping_role_id"], destination)
                    if role is None:
                        raise ValueError("Choose a role Leonof can mention in the log channel.")
                    references["ping_role_id"] = [f"@{role.name}"]
            if feature == "paid_prompts":
                if not updated["posting_days"] or updated["window_start"] >= updated["window_end"]:
                    raise ValueError("Choose posting days and a daily window whose end is after its start.")
                if updated["channel_id"] is not None:
                    prompt_channel(guild, updated["channel_id"])
            if feature == "battles":
                if updated["scheduled"] and updated["channel_id"] is None:
                    raise ValueError("Choose a battle channel to schedule automatic battles.")
                if updated["channel_id"] is not None:
                    battle_channel(guild, updated["channel_id"])
                if (role_id := updated["ping_role_id"]) is not None:
                    if updated["channel_id"] is None:
                        raise ValueError("Choose a battle channel before selecting a role to ping.")
                    delivery_channel(guild, updated["channel_id"], [role_id])
                    if "ping_role_id" in section:
                        references["ping_role_id"] = [f"@{guild.get_role(role_id).name}"]
            if feature == "currency" and (badge := changes.get("unique_badge_emoji")):
                if not await asyncio.to_thread(supports_badge_emoji, badge):
                    raise ValueError("unique_badge_emoji: Choose an emoji supported by the artwork font.")
            if feature == "showcase":
                if not updated["winner_per_channel"] and updated["announce_in_source"]:
                    if section.get("announce_in_source"):
                        raise ValueError("Choose one winner per channel to announce in each winning channel.")
                    changes["announce_in_source"] = updated["announce_in_source"] = False
                if updated["emoji_id"] is not None and updated["emoji_text"] is not None:
                    raise ValueError("Set either emoji_id or emoji_text and clear the other one.")
                if updated["emoji_id"] and not guild.get_emoji(updated["emoji_id"]):
                    raise ValueError(f"Voting emoji {updated['emoji_id']} is missing from this server.")
                if "reminders" in section:
                    for scope, reminder in updated["reminders"].items():
                        if scope == "overall" and updated["announce_in_source"] and updated["destination_id"] is None:
                            continue  # The overall reminder has no shared channel in this mode.
                        role_id = reminder["role_id"]
                        channel_ids = showcase_reminder_channels(
                            updated, scope, all_eligible=reminder.get("all_eligible", False),
                        )
                        for channel_id in channel_ids:
                            target = delivery_channel(guild, channel_id, [int(role_id)] if role_id else [])
                            name = f"#{target.name}"
                            if role_id:
                                name += f" (@{guild.get_role(int(role_id)).name})"
                            references.setdefault("reminders", []).append(name)
                elif "source_channels" in changes:
                    if any(str(channel_id) in old["reminders"] for channel_id in
                           set(old["source_channels"]) - set(updated["source_channels"])):
                        preview.notes.append("Removing eligible channels also removes their showcase reminders.")
                if old["starts_at"] and (
                    not updated["enabled"] or voting_emoji_key(updated) != voting_emoji_key(old)
                    or not (updated["source_channels"] and (updated["announce_in_source"] or updated["destination_id"]))
                ):
                    preview.notes.append("These showcase settings reset or end the current round.")
            if feature == "reputation" and changes.keys() & LEVEL_FIELDS:
                if changes.get("curve_type") not in (None, "manual") and "levels" not in section:
                    raise ValueError("Include levels when changing to a preset level curve.")
                preview.notes.append("Use Recalculate roles in Levels and roles to update existing members.")
        except ValueError as error:
            raise ValueError(f"{FEATURES[feature]}: {error}") from None

        if changes:
            preview.changes[feature] = changes
            preview.previous[feature] = {key: old[key] for key in changes}
        if references:
            preview.references[feature] = references
    return preview


async def apply_settings(db, guild_id, changes):
    statements, params = [], []
    for index, (feature, section) in enumerate(changes.items()):
        columns = [sql.Identifier(key) for key in section]
        statements.append(sql.SQL("{} AS (INSERT INTO {} (guild_id, {}) VALUES ({}) "
                                  "ON CONFLICT (guild_id) DO UPDATE SET {})").format(
            sql.Identifier(f"applied_{index}"), sql.Identifier(f"{feature}_settings"), sql.SQL(", ").join(columns),
            sql.SQL(", ").join(sql.Placeholder() for _ in range(len(columns) + 1)),
            sql.SQL(", ").join(sql.SQL("{} = EXCLUDED.{}").format(column, column) for column in columns),
        ))
        params.extend([guild_id, *(Jsonb(value) if key in JSON_FIELDS else value for key, value in section.items())])
    if statements:
        await db.execute(sql.SQL("WITH {} SELECT 1").format(sql.SQL(", ").join(statements)), params)
