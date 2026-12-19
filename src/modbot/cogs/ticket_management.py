"""Modais e gerenciador de botões/visual de Tickets no /gerenciamento."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from modbot.cogs.tickets import (
    DEFAULT_PANEL_DESC,
    get_ticket_options,
    get_ticket_panel_color,
    get_ticket_panel_desc,
    parse_ticket_color,
    save_runtime_settings,
    save_ticket_options,
    slugify_ticket_value,
)

if TYPE_CHECKING:
    from .management import ManagementPanelView


class TicketPanelVisualModal(discord.ui.Modal, title="Editar Texto e Cor do Painel"):
    color_input = discord.ui.TextInput(
        label="Cor do Painel (HEX)",
        placeholder="Ex: #F1C40F ou F1C40F",
        required=True,
        max_length=12,
    )
    text_input = discord.ui.TextInput(
        label="Texto Central do Painel",
        placeholder="Digite o texto central do painel...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, parent_view: ManagementPanelView, guild_id: int) -> None:
        super().__init__()
        self.parent_view = parent_view
        self.color_input.default = f"#{get_ticket_panel_color(guild_id):06X}"
        desc = get_ticket_panel_desc(guild_id)
        self.text_input.default = desc if desc.strip() else DEFAULT_PANEL_DESC

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        parsed_color = parse_ticket_color(self.color_input.value)
        if parsed_color is None:
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um código hexadecimal como `#F1C40F` ou `F1C40F`.",
                ephemeral=True,
            )
        save_runtime_settings(
            interaction.guild.id,
            panel_color=parsed_color,
            panel_desc=self.text_input.value.strip(),
        )
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "tickets")


class TicketOptionModal(discord.ui.Modal):
    label_input = discord.ui.TextInput(
        label="Nome do Botão",
        placeholder="Ex: Suporte Técnico",
        required=True,
        max_length=80,
    )
    emoji_input = discord.ui.TextInput(
        label="Emoji (opcional)",
        placeholder="Ex: 🛠️",
        required=False,
        max_length=16,
    )
    desc_input = discord.ui.TextInput(
        label="Descrição do Botão (opcional)",
        placeholder="Ex: Problemas técnicos no servidor",
        required=False,
        max_length=100,
    )

    def __init__(
        self,
        manager_view: TicketOptionsManagerView,
        mode: str = "add",
        existing: dict[str, str] | None = None,
    ) -> None:
        title = (
            "Adicionar Botão de Ticket" if mode == "add" else "Editar / Renomear Botão"
        )
        super().__init__(title=title)
        self.manager_view = manager_view
        self.mode = mode
        self.existing_value = existing["value"] if existing else None
        if existing:
            self.label_input.default = existing.get("label", "")
            self.emoji_input.default = existing.get("emoji", "")
            self.desc_input.default = existing.get("description", "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        label = self.label_input.value.strip()
        emoji = self.emoji_input.value.strip()
        desc = self.desc_input.value.strip()
        if not label:
            return await interaction.response.send_message(
                "❌ O nome do botão não pode ficar vazio.", ephemeral=True
            )
        options = get_ticket_options(interaction.guild.id)
        if self.mode == "add":
            if len(options) >= 25:
                return await interaction.response.send_message(
                    "❌ Limite máximo de 25 botões atingido.", ephemeral=True
                )
            val = slugify_ticket_value(label, {o["value"] for o in options})
            options.append(
                {"value": val, "label": label, "emoji": emoji, "description": desc}
            )
            target_val = val
        else:
            target_val = self.existing_value or ""
            for opt in options:
                if opt["value"] == target_val:
                    opt["label"] = label
                    opt["emoji"] = emoji
                    opt["description"] = desc
                    break

        save_ticket_options(interaction.guild.id, options)
        refreshed = TicketOptionsManagerView(
            self.manager_view.parent_view,
            guild_id=interaction.guild.id,
            selected_value=target_val,
        )
        await interaction.response.edit_message(
            embed=await refreshed.build_embed(interaction.guild), view=refreshed
        )


class TicketOptionsManagerView(discord.ui.View):
    """Gerencia adicionar, renomear/editar e remover botões de ticket."""

    def __init__(
        self,
        parent_view: ManagementPanelView,
        guild_id: int,
        selected_value: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.parent_view = parent_view
        options = get_ticket_options(guild_id)
        values = [o["value"] for o in options]
        self.selected_value: str | None = (
            selected_value
            if selected_value in values
            else (values[0] if values else None)
        )
        if options:
            select = discord.ui.Select(
                placeholder="Selecione um botão para editar ou remover...",
                options=[
                    discord.SelectOption(
                        label=o["label"][:100],
                        value=o["value"][:100],
                        emoji=o.get("emoji") or None,
                        description=(o.get("description") or "")[:100] or None,
                        default=(o["value"] == self.selected_value),
                    )
                    for o in options[:25]
                ],
                row=0,
            )
            select.callback = self._on_select
            self.add_item(select)

    @staticmethod
    async def build_embed(guild: discord.Guild) -> discord.Embed:
        options = get_ticket_options(guild.id)
        lines = []
        for idx, opt in enumerate(options, start=1):
            emoji = f"{opt['emoji']} " if opt.get("emoji") else ""
            desc = f"\n↳ *{opt['description']}*" if opt.get("description") else ""
            lbl = f"**{idx}.** {emoji}**{opt['label']}** (`{opt['value']}`){desc}"
            lines.append(lbl)
        embed = discord.Embed(
            title=f"🔘 Botões do Painel de Tickets | {guild.name}",
            description="\n".join(lines) if lines else "*Nenhum botão configurado.*",
            color=get_ticket_panel_color(guild.id),
        )
        embed.set_footer(text="Selecione um botão para editar, renomear ou remover.")
        return embed

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild:
            return
        self.selected_value = interaction.data["values"][0]  # type: ignore[index]
        refreshed = TicketOptionsManagerView(
            self.parent_view,
            guild_id=interaction.guild.id,
            selected_value=self.selected_value,
        )
        await interaction.response.edit_message(
            embed=await refreshed.build_embed(interaction.guild), view=refreshed
        )

    @discord.ui.button(
        label="Adicionar", style=discord.ButtonStyle.success, emoji="🆕", row=1
    )
    async def add_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        await interaction.response.send_modal(TicketOptionModal(self, mode="add"))

    @discord.ui.button(
        label="Renomear / Editar", style=discord.ButtonStyle.primary, emoji="✏️", row=1
    )
    async def edit_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild or not self.selected_value:
            return await interaction.response.send_message(
                "⚠️ Selecione um botão primeiro.", ephemeral=True
            )
        options = get_ticket_options(interaction.guild.id)
        current = next((o for o in options if o["value"] == self.selected_value), None)
        if not current:
            return await interaction.response.send_message(
                "❌ Botão não encontrado.", ephemeral=True
            )
        await interaction.response.send_modal(
            TicketOptionModal(self, mode="edit", existing=current)
        )

    @discord.ui.button(
        label="Remover", style=discord.ButtonStyle.danger, emoji="🗑️", row=1
    )
    async def remove_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild or not self.selected_value:
            return await interaction.response.send_message(
                "⚠️ Selecione um botão primeiro.", ephemeral=True
            )
        options = get_ticket_options(interaction.guild.id)
        if len(options) <= 1:
            return await interaction.response.send_message(
                "⚠️ O painel precisa ter pelo menos 1 botão.", ephemeral=True
            )
        filtered = [o for o in options if o["value"] != self.selected_value]
        save_ticket_options(interaction.guild.id, filtered)
        refreshed = TicketOptionsManagerView(
            self.parent_view, guild_id=interaction.guild.id
        )
        await interaction.response.edit_message(
            embed=await refreshed.build_embed(interaction.guild), view=refreshed
        )

    @discord.ui.button(
        label="Voltar", style=discord.ButtonStyle.secondary, emoji="⬅️", row=1
    )
    async def go_back(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "tickets")


async def setup(_bot: object) -> None:
    """Módulo auxiliar sem cog próprio."""
