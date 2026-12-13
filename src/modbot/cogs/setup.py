from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from modbot.database.models import GuildConfig, get_guild_config, update_guild_config
from modbot.utils.timezone import (
    DEFAULT_TIMEZONE,
    TIMEZONE_OPTIONS,
    format_now,
    validate_timezone,
)


def _is_admin(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and interaction.user.guild_permissions.administrator
    )


def _build_setup_embed(guild: discord.Guild, config: GuildConfig) -> discord.Embed:
    master_text = (
        f"<@&{config.master_role_id}>"
        if config.master_role_id
        else "`Não configurado`"
    )
    tz_name = getattr(config, "timezone", None) or DEFAULT_TIMEZONE
    local_time = format_now(tz_name, "%d/%m/%Y às %H:%M")

    embed = discord.Embed(
        title="⚙️ Configuração Inicial do Servidor",
        description=(
            "Configure abaixo o **Cargo Master** e o **Fuso Horário** do servidor.\n"
            "Apenas **Administradores** podem usar `/setup`, e você pode executá-lo "
            "novamente a qualquer momento para reconfigurar."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(name="👑 Cargo Master", value=master_text, inline=True)
    embed.add_field(
        name="🕒 Fuso Horário",
        value=f"`{tz_name}`\nAgora: `{local_time}`",
        inline=True,
    )
    embed.set_footer(text=f"Servidor: {guild.name}")
    return embed


class MasterRoleSelect(discord.ui.RoleSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Selecione o Cargo Master...",
            min_values=1,
            max_values=1,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view: SetupView = self.view  # type: ignore[assignment]
        role = self.values[0]
        config = await update_guild_config(view.guild_id, master_role_id=role.id)
        view.refresh_options(config)
        await interaction.response.edit_message(
            embed=_build_setup_embed(interaction.guild, config),  # type: ignore[arg-type]
            view=view,
        )


class TimezoneSelect(discord.ui.Select):
    def __init__(self, current_tz: str) -> None:
        options = [
            discord.SelectOption(
                label=label,
                value=iana,
                description=desc,
                default=(iana == current_tz),
            )
            for iana, label, desc in TIMEZONE_OPTIONS
        ]
        super().__init__(
            placeholder="Selecione o Fuso Horário...",
            min_values=1,
            max_values=1,
            options=options,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view: SetupView = self.view  # type: ignore[assignment]
        tz_name = self.values[0]
        config = await update_guild_config(view.guild_id, timezone=tz_name)
        view.refresh_options(config)
        await interaction.response.edit_message(
            embed=_build_setup_embed(interaction.guild, config),  # type: ignore[arg-type]
            view=view,
        )


class CustomTimezoneModal(discord.ui.Modal, title="Definir Fuso Horário (IANA)"):
    tz_input = discord.ui.TextInput(
        label="Identificador IANA",
        placeholder="Ex: America/Sao_Paulo, America/Fortaleza, Europe/Lisbon",
        max_length=64,
        required=True,
    )

    def __init__(self, view: SetupView, current_tz: str) -> None:
        super().__init__()
        self.setup_view = view
        self.tz_input.default = current_tz

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem configurar o servidor.",
                ephemeral=True,
            )
            return

        valid_tz = validate_timezone(self.tz_input.value)
        if not valid_tz:
            await interaction.response.send_message(
                f"Fuso horário inválido: `{self.tz_input.value}`. "
                "Use um identificador IANA válido, como `America/Sao_Paulo` ou `UTC`.",
                ephemeral=True,
            )
            return

        config = await update_guild_config(
            self.setup_view.guild_id, timezone=valid_tz
        )
        self.setup_view.refresh_options(config)
        await interaction.response.edit_message(
            embed=_build_setup_embed(interaction.guild, config),  # type: ignore[arg-type]
            view=self.setup_view,
        )


class SetupView(discord.ui.View):
    def __init__(self, guild_id: int, config: GuildConfig) -> None:
        super().__init__(timeout=180)
        self.guild_id = guild_id
        current_tz = getattr(config, "timezone", None) or DEFAULT_TIMEZONE

        self.role_select = MasterRoleSelect()
        self.tz_select = TimezoneSelect(current_tz)
        self.add_item(self.role_select)
        self.add_item(self.tz_select)

    def refresh_options(self, config: GuildConfig) -> None:
        current_tz = getattr(config, "timezone", None) or DEFAULT_TIMEZONE
        for opt in self.tz_select.options:
            opt.default = opt.value == current_tz

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if _is_admin(interaction):
            return True
        await interaction.response.send_message(
            "Somente administradores podem alterar as configurações do `/setup`.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(
        label="Outro fuso (IANA)",
        style=discord.ButtonStyle.secondary,
        emoji="🌐",
        row=2,
    )
    async def custom_tz_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        config = await get_guild_config(self.guild_id)
        current_tz = getattr(config, "timezone", None) or DEFAULT_TIMEZONE
        await interaction.response.send_modal(CustomTimezoneModal(self, current_tz))

    @discord.ui.button(
        label="Concluir",
        style=discord.ButtonStyle.success,
        emoji="✅",
        row=2,
    )
    async def finish_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        config = await get_guild_config(self.guild_id)
        for child in self.children:
            if isinstance(child, (discord.ui.Button, discord.ui.Select, discord.ui.RoleSelect)):
                child.disabled = True
        await interaction.response.edit_message(
            embed=_build_setup_embed(interaction.guild, config),  # type: ignore[arg-type]
            view=self,
        )
        self.stop()


class Setup(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="setup",
        description="Configuração inicial do servidor (Cargo Master e Fuso Horário).",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def setup(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use este comando em um servidor.", ephemeral=True
            )
        if not _is_admin(interaction):
            return await interaction.response.send_message(
                "Somente administradores podem usar o `/setup`.",
                ephemeral=True,
            )

        config = await get_guild_config(interaction.guild.id)
        view = SetupView(interaction.guild.id, config)
        await interaction.response.send_message(
            embed=_build_setup_embed(interaction.guild, config),
            view=view,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Setup(bot))
