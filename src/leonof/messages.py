import discord
from discord import ui


def message_view(text: str, *, thumbnail: str | None = None, filename: str | None = None,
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
