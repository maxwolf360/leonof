import re
from urllib.parse import unquote, urlsplit

import discord
from discord import ui


ACTIVITY_CHANNEL_TYPES = [
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.public_thread,
    discord.ChannelType.private_thread,
    discord.ChannelType.news_thread,
]
LINK = re.compile(r'(?<![\w.@])(?:https?://|www\.|discord\.gg/|discord(?:app)?\.com/invite/)[^\s<>"`|]+', re.I)
DISCORD_MESSAGE_URL = re.compile(r"https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)/?")
DISCORD_ATTACHMENT_URL = re.compile(
    r"https?://(?:cdn\.discordapp\.com|media\.discordapp\.net)(/attachments/[0-9]+/[0-9]+/[^/?#\\]+)(?:[?#].*)?", re.I,
)
VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v")
MEDIA_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif") + VIDEO_EXTENSIONS
ROLE_MENTION = re.compile(r"<@&([0-9]{1,20})>")
ROLE_PING_TEXT = re.compile(
    r"```[\s\S]*?(?:```|\Z)|(?P<ticks>`{1,2})(?!`)[^\n]*?(?P=ticks)(?!`)|\\[^\n]"
    rf"|(?P<mentions>[ \t]*(?:{ROLE_MENTION.pattern}[ \t]*)+)"
)


def hyperlinks(content):
    for match in LINK.finditer(content):
        url = match.group().rstrip(".,;:!?*~")
        for opening, closing in (("(", ")"), ("[", "]")):
            excess = url.count(closing) - url.count(opening)
            if excess > 0:
                url = url[:max(len(url) - excess, len(url.rstrip(closing)))]
        yield url if url.lower().startswith(("http://", "https://")) else f"https://{url}"


def media_link_key(url):
    # Discord's refreshed URLs and media proxy can point to the same attachment.
    if url and (match := DISCORD_ATTACHMENT_URL.fullmatch(url)):
        return match[1]
    return url


def is_discord_media_link(url):
    if not (match := DISCORD_ATTACHMENT_URL.fullmatch(url)):
        return False
    filename = unquote(match[1].rsplit("/", 1)[1]).lower()
    return "/" not in filename and "\\" not in filename and filename.endswith(MEDIA_EXTENSIONS)


def embed_media_urls(message):
    if not message.embeds:
        return
    links = {media_link_key(url) for url in hyperlinks(message.content)}
    for embed in message.embeds:
        if embed.type == "gifv":
            if url := embed.video.proxy_url or embed.video.url:
                yield url
        elif embed.type == "image":
            for image in (embed.image, embed.thumbnail):
                if media_link_key(image.url) in links:
                    yield image.proxy_url or image.url
                    break
        elif embed.type == "video":
            video = embed.video
            if not video.url or media_link_key(video.url) not in links:
                continue
            content_type = (video.content_type or "").split(";", 1)[0].strip().lower()
            if content_type.startswith("video/") or (
                content_type in ("", "application/octet-stream")
                and urlsplit(video.url).path.lower().endswith(VIDEO_EXTENSIONS)
            ):
                yield video.proxy_url or video.url


def media_urls(message):
    urls = [
        attachment.url for attachment in message.attachments
        if (attachment.content_type or "").startswith(("image/", "video/"))
        or (attachment.width and attachment.height)
    ]
    urls.extend(embed_media_urls(message))
    return list(dict.fromkeys(url for url in urls if url))


def role_ping_text(body, role_ids):
    if not role_ids:
        return body
    mentions = " ".join(f"<@&{role_id}>" for role_id in dict.fromkeys(role_ids))
    body = body.rstrip()
    if not body:
        return mentions
    last_line = body.rpartition("\n")[2].lstrip()
    separator = "\n" if last_line.startswith(("# ", "## ", "### ", "-# ", ">")) or body.endswith("```") else " "
    return f"{body}{separator}{mentions}"


def extract_role_pings(body):
    role_ids = []

    def remove(match):
        if not (mentions := match["mentions"]):
            # A mention inside code or preceded by an escape is literal text.
            return match[0]
        role_ids.extend(int(role_id) for role_id in ROLE_MENTION.findall(mentions))
        before = body[match.start() - 1:match.start()]
        after = body[match.end():match.end() + 1]
        if before and before != "\n" and after and after not in "\n.,!?;:)]}":
            return " "
        return ""

    return ROLE_PING_TEXT.sub(remove, body).strip(), list(dict.fromkeys(role_ids))


def role_ping_mentions(role_ids):
    if not role_ids:
        return discord.AllowedMentions.none()
    return discord.AllowedMentions(
        roles=[discord.Object(id=role_id) for role_id in dict.fromkeys(role_ids)],
        users=False, everyone=False, replied_user=False,
    )


def message_view(text: str, *, thumbnail: str | discord.File | None = None, filename: str | None = None,
                 image: discord.File | None = None) -> ui.LayoutView:
    body = ui.TextDisplay(text)
    if thumbnail:
        body = ui.Section(body, accessory=ui.Thumbnail(thumbnail))
    container = ui.Container(body, accent_color=discord.Color.blurple())
    if filename:
        container.add_item(ui.File(f"attachment://{filename}"))
    if image is not None:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(image)))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    view.stop()
    return view


async def ephemeral(interaction, text):
    params = {"view": message_view(text), "ephemeral": True, "allowed_mentions": discord.AllowedMentions.none()}
    if interaction.response.is_done():
        await interaction.followup.send(**params)
    else:
        await interaction.response.send_message(**params)


async def message_from_link(guild, link):
    match = DISCORD_MESSAGE_URL.fullmatch(link.strip())
    if not match or int(match[1]) != guild.id:
        raise ValueError("Enter a Discord message link from this server.")
    try:
        channel_id = int(match[2])
        channel = guild.get_channel_or_thread(channel_id) or await guild.fetch_channel(channel_id)
        if isinstance(channel, discord.abc.Messageable):
            return await channel.fetch_message(int(match[3]))
    except discord.NotFound:
        pass
    raise ValueError("That message could not be found in this server.")
