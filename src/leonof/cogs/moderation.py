import re

from collections import deque
from datetime import timedelta
from time import monotonic
from urllib.parse import unquote, urlsplit

import discord
from discord.ext import commands, tasks

from leonof.util import logger


MAX_LIMIT = 100
MAX_WINDOW_SECONDS = 300
MAX_TIMEOUT_SECONDS = 28 * 24 * 60 * 60
LINK = re.compile(r'(?<![\w.@])(?:https?://|www\.|discord\.gg/|discord(?:app)?\.com/invite/)[^\s<>"`|]+', re.I)
DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")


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
    for index, pattern in enumerate(regex_rules, 1):
        try:
            re.compile(pattern)
        except (re.error, OverflowError, RecursionError) as error:
            raise ValueError(f"Regular expression {index} is invalid. {error}.") from None
    return domain_rules, regex_rules


def hyperlinks(content):
    for match in LINK.finditer(content):
        url = match.group().rstrip(".,;:!?*~")
        for opening, closing in (("(", ")"), ("[", "]")):
            excess = url.count(closing) - url.count(opening)
            if excess > 0:
                url = url[:max(len(url) - excess, len(url.rstrip(closing)))]
        yield url if url.lower().startswith(("http://", "https://")) else f"https://{url}"


def blocked_link(content, settings):
    allowlist = settings["link_mode"] == "allowlist"
    for url in hyperlinks(content):
        try:
            host = normalize_domain(unquote(urlsplit(url.replace("\\", "/")).hostname or ""))
        except (ValueError, UnicodeError):
            host = ""
        matches = any(host == domain or host.endswith(f".{domain}") for domain in settings["link_domains"])
        if not matches:
            matches = any(re.search(pattern, url) for pattern in settings["link_patterns"])
        if matches != allowlist:
            return True
    return False


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.recent = {}
        self.timing_out = set()
        self.rejected = set()

    async def cog_load(self):
        self.expire_history.start()

    async def cog_unload(self):
        self.expire_history.cancel()

    def settings(self, guild_id):
        extension = self.bot.guild_settings.get(guild_id, {}).get("moderation")
        return extension.settings if extension else {}

    @tasks.loop(minutes=1)
    async def expire_history(self):
        cutoff = monotonic() - MAX_WINDOW_SECONDS
        self.recent = {key: history for key, history in self.recent.items() if history[0] > cutoff}

    def spam_rule(self, key, channel_id, settings):
        message_limit, channel_limit = settings["message_limit"], settings["channel_limit"]
        if not (message_limit or channel_limit):
            return None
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
        if message_limit and len(messages) > message_limit:
            return "Message spam"
        if channel_limit and len(channels) >= channel_limit:
            return "Channel spam"
        return None

    async def moderate(self, message, *, edited=False):
        member = message.author
        if (message.guild is None or message.webhook_id is not None or message.is_system()
                or not isinstance(member, discord.Member) or member.bot or member.guild_permissions.administrator):
            return False
        settings = self.settings(message.guild.id)
        if not settings.get("enabled"):
            return False
        key = (message.guild.id, member.id)
        rule = None if edited else self.spam_rule(key, message.channel.id, settings)
        if rule is None and settings["link_mode"] != "off" and blocked_link(message.content, settings):
            rule = "Blocked link"
        if rule is None:
            return False

        message_key = (message.guild.id, message.id)
        self.rejected.add(message_key)
        try:
            await message.delete()
        except discord.NotFound:
            self.rejected.discard(message_key)
        except discord.HTTPException as error:
            logger.warning(f"Could not delete moderated message {message.id} in guild {message.guild.id}. {error}")
        else:
            self.rejected.discard(message_key)

        if key not in self.timing_out and not member.is_timed_out():
            self.timing_out.add(key)
            try:
                await member.timeout(timedelta(seconds=settings["timeout_seconds"]), reason=f"Leonof moderation. {rule}")
            except discord.HTTPException as error:
                logger.warning(f"Could not time out member {member.id} in guild {message.guild.id}. {error}")
            finally:
                self.timing_out.discard(key)
        return True

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload):
        settings = self.settings(payload.guild_id)
        if not settings.get("enabled") or settings["link_mode"] == "off" or "content" not in payload.data:
            return
        if not blocked_link(payload.data["content"], settings):
            return
        try:
            channel = self.bot.get_channel(payload.channel_id) or await self.bot.fetch_channel(payload.channel_id)
            message = await channel.fetch_message(payload.message_id)
        except discord.NotFound:
            return
        except discord.HTTPException as error:
            logger.warning(f"Could not check edited message {payload.message_id} in guild {payload.guild_id}. {error}")
            return
        await self.moderate(message, edited=True)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload):
        self.rejected.discard((payload.guild_id, payload.message_id))

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload):
        self.rejected.difference_update((payload.guild_id, message_id) for message_id in payload.message_ids)


async def setup(bot):
    await bot.add_cog(Moderation(bot))
