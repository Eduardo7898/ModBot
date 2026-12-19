from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from modbot.database.models import GuildConfig, update_guild_config
from modbot.utils.timezone import (
    DEFAULT_TIMEZONE,
    TIMEZONE_OPTIONS,
    format_now,
    validate_timezone,
)

_log = logging.getLogger(__name__)
_CUSTOM_TZ_VALUE = "custom"


def _is_admin(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and interaction.user.guild_permissions.administrator
    )


def _is_guild_configured(config: GuildConfig | None) -> bool:
    return bool(
        config is not None
        and (
            getattr(config, "setup_completed", False)
            or config.master_role_id is not None
        )
    )


def _build_summary_fields(embed: discord.Embed, config: GuildConfig) -> None:
    master_text = (
        f"<@&{config.master_role_id}>" if config.master_role_id else "`Não configurado`"
    )
    tz_name = getattr(config, "timezone", None) or DEFAULT_TIMEZONE
    local_time = format_now(tz_name, "%d/%m/%Y às %H:%M")
    embed.add_field(name="👑 Cargo Master", value=master_text, inline=True)
    embed.add_field(
        name="🕒 Fuso Horário",
        value=f"`{tz_name}`\nAgora: `{local_time}`",
        inline=True,
    )


class MasterRoleSelect(discord.ui.RoleSelect):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Selecione o Cargo Master...",
            min_values=1,
            max_values=1,
            custom_id="setup_select_master",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view: SetupWizardView = self.view  # type: ignore[assignment]
        role = self.values[0]
        view.master_role_id = role.id
        await view.advance_to_timezone(interaction)


class TimezoneSelect(discord.ui.Select):
    def __init__(self) -> None:
        options = [
            discord.SelectOption(
                label=label,
                value=iana,
                description=desc,
            )
            for iana, label, desc in TIMEZONE_OPTIONS
        ]
        options.append(
            discord.SelectOption(
                label="Outro (Fuso Horário IANA Personalizado...)",
                value=_CUSTOM_TZ_VALUE,
                description="Informar um identificador IANA manualmente",
            )
        )
        super().__init__(
            placeholder="Selecione o Fuso Horário...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="setup_select_timezone",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        view: SetupWizardView = self.view  # type: ignore[assignment]
        tz_choice = self.values[0]
        if tz_choice == _CUSTOM_TZ_VALUE:
            await interaction.response.send_modal(
                CustomTimezoneModal(view, view.timezone)
            )
            return
        await view.complete_setup(interaction, tz_choice)


class CustomTimezoneModal(discord.ui.Modal, title="Definir Fuso Horário (IANA)"):
    tz_input = discord.ui.TextInput(
        label="Identificador IANA",
        placeholder="Ex: America/Sao_Paulo, America/Fortaleza, Europe/Lisbon",
        max_length=64,
        required=True,
    )

    def __init__(self, wizard_view: SetupWizardView, current_tz: str) -> None:
        super().__init__()
        self.wizard_view = wizard_view
        self.tz_input.default = current_tz

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.wizard_view.author_id or not _is_admin(
            interaction
        ):
            await interaction.response.send_message(
                "Somente o administrador que iniciou o `/setup` "
                "pode configurar o servidor.",
                ephemeral=True,
            )
            return

        valid_tz = validate_timezone(self.tz_input.value)
        if not valid_tz:
            await interaction.response.send_message(
                f"❌ Fuso horário inválido: `{self.tz_input.value}`. "
                "Use um identificador IANA válido, como `America/Sao_Paulo` ou `UTC`.",
                ephemeral=True,
            )
            return

        await self.wizard_view.complete_setup(interaction, valid_tz)


class ReconfigureConfirmationView(discord.ui.View):
    """Solicita confirmação antes de sobrescrever uma configuração existente."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        guild_id: int,
        author_id: int,
    ) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.guild_id = guild_id
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id and _is_admin(interaction):
            return True
        await interaction.response.send_message(
            "Somente o administrador que iniciou o `/setup` pode confirmar esta ação.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(
        label="Reconfigurar Bot",
        style=discord.ButtonStyle.danger,
        custom_id="setup_confirm_reconfig",
    )
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        wizard = SetupWizardView(
            bot=self.bot,
            guild_id=self.guild_id,
            author_id=self.author_id,
        )
        self.stop()
        await interaction.response.edit_message(
            embed=wizard.build_step1_embed(interaction.guild, reconfiguring=True),
            view=wizard,
        )

    @discord.ui.button(
        label="Cancelar",
        style=discord.ButtonStyle.secondary,
        custom_id="setup_cancel_reconfig",
    )
    async def cancel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        embed = discord.Embed(
            title="⚙️ Configuração Cancelada",
            description="A configuração existente do servidor foi mantida.",
            color=discord.Color.light_grey(),
        )
        if interaction.guild:
            embed.set_footer(text=f"Servidor: {interaction.guild.name}")
        self.stop()
        await interaction.response.edit_message(embed=embed, view=None)


class SetupWizardView(discord.ui.View):
    """Assistente passo a passo para configuração inicial do servidor."""

    def __init__(
        self,
        *,
        bot: commands.Bot,
        guild_id: int,
        author_id: int,
    ) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.guild_id = guild_id
        self.author_id = author_id
        self.master_role_id: int | None = None
        self.timezone: str = DEFAULT_TIMEZONE

        self.add_item(MasterRoleSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id and _is_admin(interaction):
            return True
        await interaction.response.send_message(
            "Somente o administrador que iniciou o `/setup` "
            "pode alterar estas configurações.",
            ephemeral=True,
        )
        return False

    @staticmethod
    def build_step1_embed(
        guild: discord.Guild | None, *, reconfiguring: bool = False
    ) -> discord.Embed:
        prefix = (
            "Vamos reconfigurar o **ModBot**!"
            if reconfiguring
            else "Vamos configurar o **ModBot**!"
        )
        embed = discord.Embed(
            title="⚙️ Configuração Inicial — Passo 1 de 2",
            description=(
                f"{prefix}\n"
                "Primeiro, selecione o **Cargo Master** "
                "(o cargo que terá administração máxima do bot neste servidor)."
            ),
            color=discord.Color.blurple(),
        )
        if guild:
            embed.set_footer(text=f"Servidor: {guild.name}")
        return embed

    def build_step2_embed(self, guild: discord.Guild | None) -> discord.Embed:
        master_text = (
            f"<@&{self.master_role_id}>" if self.master_role_id else "`Não selecionado`"
        )
        embed = discord.Embed(
            title="⚙️ Configuração Inicial — Passo 2 de 2",
            description=(
                "Ótimo! Agora selecione o **Fuso Horário** do seu servidor.\n"
                "Se preferir, escolha **Outro (Fuso Horário IANA Personalizado...)** "
                "para informar um identificador manualmente."
            ),
            color=discord.Color.blurple(),
        )
        embed.add_field(name="👑 Cargo Master", value=master_text, inline=True)
        if guild:
            embed.set_footer(text=f"Servidor: {guild.name}")
        return embed

    @staticmethod
    def build_complete_embed(
        guild: discord.Guild | None, config: GuildConfig
    ) -> discord.Embed:
        embed = discord.Embed(
            title="✅ Configuração Concluída!",
            description=(
                "Seu servidor foi configurado com sucesso e todos os comandos "
                "do **ModBot** estão liberados."
            ),
            color=discord.Color.green(),
        )
        _build_summary_fields(embed, config)
        if guild:
            embed.set_footer(text=f"Servidor: {guild.name}")
        return embed

    async def advance_to_timezone(self, interaction: discord.Interaction) -> None:
        self.clear_items()
        self.add_item(TimezoneSelect())
        await interaction.response.edit_message(
            embed=self.build_step2_embed(interaction.guild),
            view=self,
        )

    async def complete_setup(
        self, interaction: discord.Interaction, tz_name: str
    ) -> None:
        valid_tz = validate_timezone(tz_name)
        if not valid_tz:
            await interaction.response.send_message(
                f"❌ Fuso horário inválido: `{tz_name}`.",
                ephemeral=True,
            )
            return

        self.timezone = valid_tz
        try:
            config = await update_guild_config(
                self.guild_id,
                master_role_id=self.master_role_id,
                timezone=self.timezone,
                setup_completed=True,
            )
            if hasattr(self.bot, "_sync_child_state"):
                await self.bot._sync_child_state(status="online")

            self.clear_items()
            await interaction.response.edit_message(
                embed=self.build_complete_embed(interaction.guild, config),
                view=self,
            )
        except Exception:
            _log.exception(
                "Erro ao salvar configuração do servidor %s via /setup.",
                self.guild_id,
            )
            error_embed = discord.Embed(
                title="❌ Erro na Configuração",
                description=(
                    "Ocorreu um erro ao salvar a configuração. "
                    "Por favor, tente novamente mais tarde."
                ),
                color=discord.Color.red(),
            )
            if interaction.response.is_done():
                await interaction.followup.send(embed=error_embed, ephemeral=True)
            else:
                await interaction.response.edit_message(embed=error_embed, view=None)
        finally:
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
            await interaction.response.send_message(
                "Use este comando em um servidor.", ephemeral=True
            )
            return
        if not _is_admin(interaction):
            await interaction.response.send_message(
                "Somente administradores podem usar o `/setup`.",
                ephemeral=True,
            )
            return

        config = await GuildConfig.get_or_none(guild_id=interaction.guild.id)
        if _is_guild_configured(config):
            assert config is not None
            embed = discord.Embed(
                title="⚙️ Servidor Já Configurado",
                description=(
                    "Este servidor já está configurado no **ModBot**.\n"
                    "Deseja reconfigurar? Isso substituirá a configuração atual."
                ),
                color=discord.Color.orange(),
            )
            _build_summary_fields(embed, config)
            embed.set_footer(text=f"Servidor: {interaction.guild.name}")
            view = ReconfigureConfirmationView(
                bot=self.bot,
                guild_id=interaction.guild.id,
                author_id=interaction.user.id,
            )
            await interaction.response.send_message(
                embed=embed, view=view, ephemeral=True
            )
            return

        wizard = SetupWizardView(
            bot=self.bot,
            guild_id=interaction.guild.id,
            author_id=interaction.user.id,
        )
        await interaction.response.send_message(
            embed=wizard.build_step1_embed(interaction.guild),
            view=wizard,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Setup(bot))
