from discord import ui

from leonof.messages import message_view


class MilestoneButton(
    ui.DynamicItem[ui.Button],
    template=r"leonof:milestone:(?P<guild>\d{1,20}):(?P<owner>\d{1,20}):(?P<kind>level|showcase):(?P<value>\d{1,20})",
):
    def __init__(self, guild_id, owner_id, kind, value):
        self.guild_id = guild_id
        self.owner_id = owner_id
        self.kind = kind
        self.value = value
        super().__init__(ui.Button(label="Share milestone",
                                   custom_id=f"leonof:milestone:{guild_id}:{owner_id}:{kind}:{value}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(int(match["guild"]), int(match["owner"]), match["kind"], int(match["value"]))

    async def callback(self, interaction):
        if interaction.guild_id != self.guild_id or interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                view=message_view("Only the member who earned this milestone can share it."), ephemeral=True,
            )
            return
        if panel := interaction.client.get_cog("Panel"):
            await panel.open_panel(interaction, "milestone", from_dashboard_post=True,
                                   milestone=(self.kind, self.value))
        else:
            await interaction.response.send_message(
                view=message_view("Milestone sharing is unavailable."), ephemeral=True,
            )
