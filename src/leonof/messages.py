import discord
from discord import ui


def message_view(text: str, *, thumbnail: str | None = None, filename: str | None = None) -> ui.LayoutView:
    body = ui.TextDisplay(text)
    if thumbnail:
        body = ui.Section(body, accessory=ui.Thumbnail(thumbnail))
    container = ui.Container(body, accent_color=discord.Color.blurple())
    if filename:
        container.add_item(ui.File(f"attachment://{filename}"))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    view.stop()
    return view
