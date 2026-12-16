import asyncio
import json
import re
import sys

from collections import deque
from contextlib import contextmanager
from datetime import timedelta
from time import monotonic
from urllib.parse import unquote, urlsplit

import discord
from discord.ext import commands, tasks

from leonof.activity_log import log_activity
from leonof.emojis import unicode_reaction_key
from leonof.messages import DISCORD_MESSAGE_URL, hyperlinks
from leonof.util import logger


MAX_LIMIT = 100
MAX_WINDOW_SECONDS = 300
MAX_REACTION_WINDOW_MINUTES = 60
MAX_TIMEOUT_MINUTES = 28 * 24 * 60
ACTIONS = {"block": "Remove only", "kick": "Kick", "timeout": "Timeout"}
ACTION_PRIORITY = {"block": 0, "timeout": 1, "kick": 2}
DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
MODERATION_LIST_LIMIT = 2000
REGEX_TIMEOUT = 0.5
REGEX_WORKERS = asyncio.Semaphore(4)
DELETED_REJECTION_SECONDS = 60
REGEX_MATCH = """
import json
import re
import sys

urls, patterns, require_all = json.load(sys.stdin)
patterns = [re.compile(pattern) for pattern in patterns]
matches = (any(pattern.search(url) for pattern in patterns) for url in urls)
sys.exit(0 if (all(matches) if require_all else any(matches)) else 1)
"""


def moderation_list_fits(values):
    return len("\n".join(values).encode("utf-16-le")) <= 2 * MODERATION_LIST_LIMIT


def normalize_domain(value):
    return value.rstrip(".").encode("idna").decode("ascii").lower().rstrip(".")


def parse_link_rules(domains, patterns):
    domain_rules = []
    for line in domains.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            domain = normalize_domain(line)
        except UnicodeError:
            domain = ""
        if not DOMAIN.fullmatch(domain):
            raise ValueError("Enter one domain per line, such as example.com.")
        domain_rules.append(domain)

    regex_rules = [line.strip() for line in patterns.splitlines() if line.strip()]
    if len(domain_rules) > 25 or len(regex_rules) > 25:
        raise ValueError("Use up to 25 domain rules and 25 regular expressions.")
    if not moderation_list_fits(domain_rules) or not moderation_list_fits(regex_rules):
        raise ValueError(f"Use up to {MODERATION_LIST_LIMIT:,} characters each for domains and regular expressions.")
    for index, pattern in enumerate(regex_rules, 1):
        try:
            re.compile(pattern)
        except (re.error, OverflowError, RecursionError) as error:
            raise ValueError(f"Regular expression {index} is invalid. {error}.") from None
    return domain_rules, regex_rules


async def regex_matches(urls, patterns, *, require_all, guild_id):
    # A separate process can be killed even while Python's regex engine is matching.
    try:
        async with asyncio.timeout(REGEX_TIMEOUT):
            async with REGEX_WORKERS:
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-I", "-c", REGEX_MATCH, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await process.communicate(json.dumps((urls, patterns, require_all)).encode())
                finally:
                    if process.returncode is None:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                        await process.wait()
                if process.returncode in (0, 1):
                    return process.returncode == 0
    except (OSError, TimeoutError):
        pass
    logger.warning(f"Moderation regex check failed or exceeded its time limit in guild {guild_id}.")
    return False


async def blocked_link(content, settings, guild_id):
    allowlist = settings["link_mode"] == "allowlist"
    unmatched = []
    for url in hyperlinks(content):
        if (message := DISCORD_MESSAGE_URL.fullmatch(url)) and message[1] == str(guild_id):
            continue
        try:
            host = normalize_domain(unquote(urlsplit(url.replace("\\", "/")).hostname or ""))
        except (ValueError, UnicodeError):
            host = ""
        matches = any(host == domain or host.endswith(f".{domain}") for domain in settings["link_domains"])
        if matches and not allowlist:
            return True
        if not matches:
            unmatched.append(url)
    if not unmatched:
        return False
    patterns = settings["link_patterns"]
    matched = bool(patterns) and await regex_matches(unmatched, patterns, require_all=allowlist, guild_id=guild_id)
    return matched != allowlist


async def content_rules(content, settings, guild_id):
    folded = content.casefold()
    rules = []
    if any(term.casefold() in folded for term in settings["content_terms"]):
        rules.append(("content", "Blocked content"))
    if settings["link_mode"] != "off" and await blocked_link(content, settings, guild_id):
        rules.append(("link", "Blocked link"))
    return rules


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.recent = {}
        self.recent_reactions = {}
        self.enforcing = set()
        self.message_checks = {}
        self.rejected = {}
        self.rejected_reactions = {}

    async def cog_load(self):
        self.expire_history.start()

    async def cog_unload(self):
        self.expire_history.cancel()

    def settings(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get("moderation")
        return extension.settings if extension else {}

    @tasks.loop(minutes=1)
    async def expire_history(self):
        now = monotonic()
        self.recent = {key: history for key, history in self.recent.items() if history[0] > now - MAX_WINDOW_SECONDS}
        self.recent_reactions = {key: times for key, times in self.recent_reactions.items()
                                 if times[-1] > now - MAX_REACTION_WINDOW_MINUTES * 60}
        self.rejected = {key: deleted_at for key, deleted_at in self.rejected.items()
                         if deleted_at is None or deleted_at > now - DELETED_REJECTION_SECONDS}

    def spam_rules(self, key, channel_id, settings):
        message_limit, channel_limit = settings["message_limit"], settings["channel_limit"]
        if not (message_limit or channel_limit):
            return []
        now = monotonic()
        _, messages, channels = self.recent.get(key) or (0, deque(maxlen=MAX_LIMIT + 1), {})
        self.recent[key] = (now, messages, channels)
        if message_limit:
            cutoff = now - settings["message_window_seconds"]
            while messages and messages[0] <= cutoff:
                messages.popleft()
            messages.append(now)
        if channel_limit:
            cutoff = now - settings["channel_window_seconds"]
            while channels and next(iter(channels.values())) <= cutoff:
                del channels[next(iter(channels))]
            channels.pop(channel_id, None)
            channels[channel_id] = now
            if len(channels) > MAX_LIMIT:
                del channels[next(iter(channels))]
        rules = []
        if message_limit and len(messages) > message_limit:
            rules.append(("message", "Message spam"))
        if channel_limit and len(channels) >= channel_limit:
            rules.append(("channel", "Channel spam"))
        return rules

    def action(self, settings, prefix, reason):
        if prefix == "link":
            return "block", 0, reason
        action = settings[f"{prefix}_action"]
        return action, settings[f"{prefix}_timeout_minutes"] if action == "timeout" else 0, reason

    async def enforce(self, member, channel_id, action, minutes, rule, remove, *, item):
        guild = member.guild
        status = []
        removed = True
        try:
            await remove()
            status.append(f"Removed {item}.")
        except discord.NotFound:
            status.append(f"The {item} was already gone.")
        except discord.HTTPException as error:
            removed = False
            status.append(f"Could not remove {item}.")
            logger.warning(f"Could not remove moderated {item} in guild {guild.id}, channel {channel_id}. {error}")

        key = (guild.id, member.id, action)
        if action != "block" and key not in self.enforcing:
            self.enforcing.add(key)
            reason = f"Leonof moderation. {rule}"
            try:
                if action == "kick":
                    await member.kick(reason=reason)
                    status.append("Kicked member.")
                elif member.is_timed_out():
                    status.append("Member was already timed out.")
                else:
                    await member.timeout(timedelta(minutes=minutes), reason=reason)
                    status.append(f"Timed out member for {minutes:,} min.")
            except discord.HTTPException as error:
                status.append(f"Could not {action} member.")
                logger.warning(f"Could not {action} member {member.id} in guild {guild.id}. {error}")
            finally:
                self.enforcing.discard(key)
        await log_activity(self.bot, guild, "moderation",
                           f"{member.mention} in <#{channel_id}> · {rule} · {' '.join(status)}")
        return removed

    async def pre_ban(self, guild, moderator, user_id, reason):
        if user_id in (guild.owner_id, moderator.id, self.bot.user.id):
            raise ValueError("Choose a different Discord user ID.")
        target = guild.get_member(user_id)
        if target is None:
            try:
                target = await guild.fetch_member(user_id)
            except discord.NotFound:
                pass
        if target is not None and moderator.id != guild.owner_id and target.top_role >= moderator.top_role:
            raise ValueError("You can only ban members below your highest role.")
        audit_reason = f"Requested by {moderator.id}. {reason or 'Pre-ban by Discord user ID.'}"
        try:
            await guild.ban(discord.Object(id=user_id), delete_message_seconds=0, reason=audit_reason)
        except discord.NotFound:
            raise ValueError("Discord could not find that user ID.") from None
        detail = f" · {discord.utils.escape_markdown(reason)}" if reason else ""
        await log_activity(self.bot, guild, "moderation",
                           f"{moderator.mention} banned user `{user_id}` by ID{detail}")

    def message_settings(self, message):
        member = message.author
        if (message.guild is None or message.webhook_id is not None or message.is_system()
                or not isinstance(member, discord.Member) or member.bot or member.guild_permissions.administrator):
            return {}
        return self.settings(message.guild.id)

    @contextmanager
    def checking_message(self, key):
        checks = self.message_checks.setdefault(key, set())
        done = asyncio.Event()
        checks.add(done)
        try:
            yield
        finally:
            checks.remove(done)
            if not checks:
                del self.message_checks[key]
            done.set()

    async def message_rejected(self, guild_id, message_id):
        key = (guild_id, message_id)
        while key not in self.rejected and (checks := self.message_checks.get(key)):
            await asyncio.gather(*(done.wait() for done in checks))
        return key in self.rejected

    async def blocks_message(self, message, *, check_content=False):
        guild_id = message.guild.id
        if await self.message_rejected(guild_id, message.id):
            return True
        if check_content:
            settings = self.message_settings(message)
            if settings.get("enabled"):
                return (bool(await content_rules(message.content, settings, guild_id))
                        or await self.message_rejected(guild_id, message.id))
        return False

    async def moderate(self, message):
        settings = self.message_settings(message)
        if not settings.get("enabled"):
            return False
        guild_id = message.guild.id
        message_key = (guild_id, message.id)
        with self.checking_message(message_key):
            rules = self.spam_rules((guild_id, message.author.id), message.channel.id, settings)
            rules.extend(await content_rules(message.content, settings, guild_id))
            if not rules:
                return False
            self.rejected[message_key] = None
        await self.enforce_message(message, settings, rules)
        return True

    async def enforce_message(self, message, settings, rules):
        action, minutes, rule = max((self.action(settings, prefix, reason) for prefix, reason in rules),
                                    key=lambda action: (ACTION_PRIORITY[action[0]], action[1]))
        removed = await self.enforce(message.author, message.channel.id, action, minutes, rule,
                                     message.delete, item="message")
        if removed:
            # Other handlers can still hold a copy of the deleted message.
            self.rejected[message.guild.id, message.id] = monotonic()

    def reaction_key(self, user_id, emoji, kind):
        return user_id, getattr(emoji, "id", None) or unicode_reaction_key(str(emoji)), kind

    def reaction_rejected(self, guild_id, message_id, user_id, emoji, kind):
        return self.reaction_key(user_id, emoji, kind) in self.rejected_reactions.get((guild_id, message_id), ())

    def forget_rejected_reaction(self, payload):
        message_key = (payload.guild_id, payload.message_id)
        reactions = self.rejected_reactions.get(message_key)
        key = self.reaction_key(payload.user_id, payload.emoji, payload.type)
        if reactions is None or key not in reactions:
            return False
        reactions.remove(key)
        if not reactions:
            del self.rejected_reactions[message_key]
        return True

    async def moderate_reaction(self, payload):
        member = payload.member
        if payload.guild_id is None or member is None or member.bot or member.guild_permissions.administrator:
            return False
        settings = self.settings(payload.guild_id)
        limit = settings.get("reaction_limit", 0)
        if not settings.get("enabled") or not limit:
            return False
        key = (payload.guild_id, payload.user_id)
        times = self.recent_reactions.setdefault(key, deque(maxlen=MAX_LIMIT + 1))
        now = monotonic()
        cutoff = now - settings["reaction_window_minutes"] * 60
        while times and times[0] <= cutoff:
            times.popleft()
        times.append(now)
        if len(times) <= limit:
            return False

        message_key = (payload.guild_id, payload.message_id)
        self.rejected_reactions.setdefault(message_key, set()).add(self.reaction_key(payload.user_id, payload.emoji, payload.type))
        channel = self.bot.get_partial_messageable(payload.channel_id, guild_id=payload.guild_id)
        message = channel.get_partial_message(payload.message_id)
        action, minutes, rule = self.action(settings, "reaction", "Reaction spam")
        await self.enforce(member, payload.channel_id, action, minutes, rule,
                           lambda: message.remove_reaction(payload.emoji, member), item="reaction")
        return True

    async def moderate_edit(self, payload):
        settings = self.settings(payload.guild_id)
        if not settings.get("enabled") or "content" not in payload.data:
            return False
        key = (payload.guild_id, payload.message_id)
        with self.checking_message(key):
            content = payload.data["content"]
            rules = await content_rules(content, settings, payload.guild_id)
            if not rules:
                return False
            try:
                channel = self.bot.get_channel(payload.channel_id) or await self.bot.fetch_channel(payload.channel_id)
                message = await channel.fetch_message(payload.message_id)
            except discord.NotFound:
                self.rejected[key] = monotonic()
                return True
            except discord.HTTPException as error:
                logger.warning(f"Could not check edited message {payload.message_id} in guild {payload.guild_id}. "
                               f"{error}")
                return True
            current_settings = self.message_settings(message)
            if not current_settings.get("enabled"):
                return False
            if message.content != content or current_settings is not settings:
                rules = await content_rules(message.content, current_settings, payload.guild_id)
            if not rules:
                return False
            self.rejected[key] = None
        await self.enforce_message(message, current_settings, rules)
        return True

    def forget_deleted_message(self, key):
        if key in self.rejected:
            self.rejected[key] = monotonic()
        self.rejected_reactions.pop(key, None)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        self.forget_deleted_message((payload.guild_id, payload.message_id))

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload):
        for message_id in payload.message_ids:
            self.forget_deleted_message((payload.guild_id, message_id))


async def setup(bot):
    await bot.add_cog(Moderation(bot))
