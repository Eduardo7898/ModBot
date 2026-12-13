"""Modais e sub-views de configuração do Recrutamento Staff no /management."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from modbot.cogs.staff import (
    DEFAULT_STAFF_PANEL_TEXT,
    get_staff_panel_color,
    get_staff_panel_text,
    get_staff_questions,
    parse_staff_color,
    reset_staff_questions,
    save_staff_questions,
    set_staff_panel_visual,
)
from modbot.database.models import get_guild_config, update_guild_config

if TYPE_CHECKING:
    from .management import ManagementPanelView


class StaffPanelVisualModal(
    discord.ui.Modal, title="Editar Texto e Cor do Painel Staff"
):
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
        max_length=1500,
    )

    def __init__(self, parent_view: ManagementPanelView, guild_id: int) -> None:
        super().__init__()
        self.parent_view = parent_view
        self.color_input.default = f"#{get_staff_panel_color(guild_id):06X}"
        text = get_staff_panel_text(guild_id)
        self.text_input.default = text if text.strip() else DEFAULT_STAFF_PANEL_TEXT

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        parsed_color = parse_staff_color(self.color_input.value)
        if parsed_color is None:
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um código hexadecimal como `#F1C40F` ou `F1C40F`.",
                ephemeral=True,
            )
        set_staff_panel_visual(
            interaction.guild.id, parsed_color, self.text_input.value
        )
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "staff")


class StaffQuestionsModal(
    discord.ui.Modal, title="Editar Perguntas do Recrutamento Staff"
):
    questions_input = discord.ui.TextInput(
        label="Perguntas (1 por linha, máx. 25)",
        placeholder="Digite cada pergunta em uma linha...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=3500,
    )

    def __init__(self, manager_view: StaffQuestionsView, guild_id: int) -> None:
        super().__init__()
        self.manager_view = manager_view
        self.questions_input.default = "\n".join(get_staff_questions(guild_id))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        lines = [
            line.strip()
            for line in self.questions_input.value.splitlines()
            if line.strip()
        ]
        if not lines:
            return await interaction.response.send_message(
                "⚠️ Informe pelo menos uma pergunta.",
                ephemeral=True,
            )
        save_staff_questions(interaction.guild.id, lines)
        await interaction.response.edit_message(
            embed=await self.manager_view.build_embed(interaction.guild),
            view=self.manager_view,
        )


class StaffQuestionsView(discord.ui.View):
    """Tela exclusiva de Perguntas e seleção do Cargo dos Avaliadores."""

    def __init__(self, parent_view: ManagementPanelView) -> None:
        super().__init__(timeout=300)
        self.parent_view = parent_view
        role_select = discord.ui.RoleSelect(
            placeholder="Selecione o Cargo dos Avaliadores (mencionado na ficha)...",
            min_values=1,
            max_values=1,
            row=0,
        )
        role_select.callback = self.on_evaluator_role_select
        self.add_item(role_select)

    @staticmethod
    async def build_embed(guild: discord.Guild) -> discord.Embed:
        config = await get_guild_config(guild.id)
        role_id = getattr(config, "staff_team_role_id", None) if config else None
        role_text = f"<@&{role_id}>" if role_id else "`Não definido`"
        questions = get_staff_questions(guild.id)
        preview = "\n".join(
            f"`{idx:02d}.` {q[:120]}" for idx, q in enumerate(questions[:15], start=1)
        )
        if len(questions) > 15:
            preview += f"\n*...e mais {len(questions) - 15} pergunta(s).*"

        embed = discord.Embed(
            title=f"❓ Perguntas e Avaliadores | {guild.name}",
            description=(
                f"👀 **Cargo dos Avaliadores:** {role_text}\n"
                f"📋 **Total de Perguntas:** `{len(questions)}`\n\n"
                f"{preview}"
            ),
            color=get_staff_panel_color(guild.id),
        )
        embed.set_footer(text="Edite perguntas, resete ou defina os avaliadores.")
        return embed

    async def on_evaluator_role_select(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        guild = interaction.guild
        if not guild:
            return
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        await update_guild_config(guild.id, staff_team_role_id=role_id)
        await interaction.response.edit_message(
            embed=await self.build_embed(guild), view=self
        )

    @discord.ui.button(
        label="Editar Perguntas", style=discord.ButtonStyle.primary, emoji="✏️", row=1
    )
    async def edit_questions(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if interaction.guild:
            await interaction.response.send_modal(
                StaffQuestionsModal(self, interaction.guild.id)
            )

    @discord.ui.button(
        label="Resetar ao Padrão", style=discord.ButtonStyle.danger, emoji="🔄", row=1
    )
    async def reset_questions(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if interaction.guild:
            reset_staff_questions(interaction.guild.id)
            await interaction.response.edit_message(
                embed=await self.build_embed(interaction.guild), view=self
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
        await self.parent_view._refresh_category(interaction, "staff")


async def setup(_bot: object) -> None:
    """Módulo auxiliar sem cog próprio."""
