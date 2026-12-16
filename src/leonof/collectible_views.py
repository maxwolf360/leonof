from hashlib import sha256

import discord
from discord import ui

from leonof.collectibles import collectible_id
from leonof.messages import ephemeral, message_view


class ShopBrowseButton(
    ui.DynamicItem[ui.Button], template=r"leonof:shop-(?:(?P<scope>series|collection):(?P<key>[0-9a-f]{64})|all)",
):
    def __init__(self, scope="all", key=None, *, label=None):
        self.scope = scope
        self.key = key
        label = label or ("Browse shop" if scope == "all" else f"View {scope} in shop")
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
        return cls("series", cls.link_key(guild_id, collection, series), label="Browse series")

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["scope"] or "all", match["key"], label=item.label)

    async def callback(self, interaction):
        panel = interaction.client.get_cog("Panel")
        if panel is None:
            await ephemeral(interaction, "The shop is unavailable right now.")
            return
        await panel.open_panel(interaction, "shop", shop_link=(self.scope, self.key) if self.key else None)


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


def collectible_post_view(guild_id, item, text, image):
    view = message_view(text, image=image)
    actions = ui.ActionRow()
    collection = item.get("collection_key")
    if collection is None and item.get("collection_name"):
        collection = item["collection_name"].replace(" ", "").lower()
    if collection:
        actions.add_item(ShopBrowseButton("collection", ShopBrowseButton.link_key(guild_id, collection)))
        if item["series_number"] is not None:
            actions.add_item(ShopBrowseButton.for_series(guild_id, collection, item["series_number"]))
    else:
        actions.add_item(ShopBrowseButton())
    view.children[0].add_item(actions)
    return view
