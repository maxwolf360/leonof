import re

import discord
from discord import ui


LINK = re.compile(r'(?<![\w.@])(?:https?://|www\.|discord\.gg/|discord(?:app)?\.com/invite/)[^\s<>"`|]+', re.I)


def hyperlinks(content):
    for match in LINK.finditer(content):
        url = match.group().rstrip(".,;:!?*~")
        for opening, closing in (("(", ")"), ("[", "]")):
            excess = url.count(closing) - url.count(opening)
            if excess > 0:
                url = url[:max(len(url) - excess, len(url.rstrip(closing)))]
        yield url if url.lower().startswith(("http://", "https://")) else f"https://{url}"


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


async def message_from_link(guild, link):
    match = re.fullmatch(
        r"https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)/?",
        link.strip(),
    )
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
