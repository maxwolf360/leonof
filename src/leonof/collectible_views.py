from hashlib import sha256

import discord
from discord import ui

from leonof.collectibles import collectible_id
from leonof.messages import ephemeral, message_view


SHOP_SERIES_LABEL = "Shop this series"


class ShopBrowseButton(
    ui.DynamicItem[ui.Button], template=r"leonof:shop-(?:(?P<scope>series|collection):(?P<key>[0-9a-f]{64})|all)",
):
    def __init__(self, scope="all", key=None, *, label=None):
        self.scope = scope
        self.key = key
        label = label or "Open shop"
        custom_id = f"leonof:shop-{scope}:{key}" if key else "leonof:shop-all"
        super().__init__(ui.Button(label=label, custom_id=custom_id))

    @staticmethod
    def link_key(guild_id, collection, series=None):
        path = f"{guild_id}/{collection}"
        if series is not None:
            path += f"/{series}"
        return sha256(path.encode()).hexdigest()

    @classmethod
    def for_series(cls, guild_id, collection, series):
        return cls("series", cls.link_key(guild_id, collection, series), label=SHOP_SERIES_LABEL)

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["scope"] or "all", match["key"], label=item.label)

    async def callback(self, interaction):
        panel = interaction.client.get_cog("Panel")
        if panel is None:
            await ephemeral(interaction, "The shop is unavailable right now.")
            return
        await panel.open_panel(interaction, "shop", shop_link=(self.scope, self.key) if self.key else None)


class CollectibleArtworkButton(
    ui.DynamicItem[ui.Button],
    template=r"leonof:collectible:(?P<mode>artwork|original):(?P<guild>[0-9]{1,20}):(?P<item>[0-9]{1,19})",
):
    def __init__(self, guild_id, item_id, *, original=False):
        self.guild_id = guild_id
        self.item_id = item_id
        self.original = original
        mode = "original" if original else "artwork"
        super().__init__(ui.Button(label=f"View {mode}", custom_id=f"leonof:collectible:{mode}:{guild_id}:{item_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["guild"]), int(match["item"]), original=match["mode"] == "original")

    async def callback(self, interaction):
        panel = interaction.client.get_cog("Panel")
        if panel is None or interaction.guild_id != self.guild_id:
            await ephemeral(interaction, "This collectible is unavailable here.")
            return
        await panel.view_collectible_artwork(interaction, self.item_id, original=self.original)


def collectible_text(item, *, unique_emoji, role_id, progress=None, fields=(), notice=None):
    title = discord.utils.escape_markdown(item["title"])
    heading = [f"### {title}"]
    if label := collectible_id(item):
        heading.append(f"-# {label}")
    if item.get("unique_series"):
        heading.append(f"**{unique_emoji} Unique**" if unique_emoji else "**Unique**")

    sections = ["\n".join(heading)]
    role = f"**Included role:** <@&{role_id}>" if role_id else None
    if metadata := "\n".join(field for field in (progress, role, *fields) if field):
        sections.append(metadata)
    if notice:
        sections.append(notice)
    if description := item["description"].strip():
        sections.append(description)
    return "\n\n".join(sections)


def collectible_gallery(image, title):
    return ui.MediaGallery(discord.MediaGalleryItem(image, description=title))


def collectible_post_view(guild_id, item, text, image, *, intro=None):
    view = message_view(text if intro is None else intro)
    container = view.children[0]
    if intro is not None:
        container.add_item(ui.Separator(visible=False))
        container.add_item(ui.TextDisplay(text))
    if image is not None:
        container.add_item(collectible_gallery(image, item["title"]))
    collection = item.get("collection_key")
    if collection is None and item.get("collection_name"):
        collection = item["collection_name"].replace(" ", "").lower()
    series = item.get("series_number")
    if collection and series is not None:
        button = ShopBrowseButton.for_series(guild_id, collection, series)
    else:
        button = ShopBrowseButton()
    controls = [button]
    if item_id := item.get("item_id"):
        controls.append(CollectibleArtworkButton(guild_id, item_id))
    container.add_item(ui.ActionRow(*controls))
    return view
