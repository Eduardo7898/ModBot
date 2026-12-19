from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import discord
from discord.ext import commands

from modbot.utils.modules import require_module_enabled
from modbot.utils.timezone import DEFAULT_TIMEZONE, format_now, get_guild_timezone

_log = logging.getLogger(__name__)

TEAM_SET_COLOR = 0xFEE75C
DEFAULT_TEAM_SET_TITLE = "🏷️ Set de Equipes"
DEFAULT_TEAM_SET_TEXT = (
    "Bem-vindo ao sistema de setagem!\n\n"
    "📌 **Como solicitar sua setagem:**\n"
    "1. Clique no botão **Peça Setagem** abaixo.\n"
    "2. Preencha seu **Nick** e seu **Cargo** na equipe.\n"
    "3. Selecione sua **Equipe** no menu que será exibido.\n\n"
    "⚠️ *Ao escolher uma nova equipe, o cargo da equipe anterior será substituído automaticamente.*"
)
TEAM_SET_CONFIG_FILE = (
    Path(os.getenv("MODBOT_DATA_DIR", "data")) / "team_set_runtime.json"
)


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, data: dict) -> None:
    from modbot.utils.json_store import atomic_write_json

    atomic_write_json(path, data)


def get_team_set_settings(guild_id: int) -> dict:
    raw = _load_json(TEAM_SET_CONFIG_FILE).get(str(guild_id), {})
    bucket = dict(raw) if isinstance(raw, dict) else {}
    teams = bucket.get("teams")
    bucket["teams"] = (
        [dict(t) for t in teams if isinstance(t, dict)]
        if isinstance(teams, list)
        else []
    )
    channel_id = bucket.get("panel_channel_id")
    bucket["panel_channel_id"] = (
        int(channel_id)
        if isinstance(channel_id, int)
        or (isinstance(channel_id, str) and channel_id.isdigit())
        else None
    )
    return bucket


def _save_guild_settings(guild_id: int, settings: dict) -> dict:
    data = _load_json(TEAM_SET_CONFIG_FILE)
    data[str(guild_id)] = settings
    _save_json(TEAM_SET_CONFIG_FILE, data)
    return settings


def set_team_panel_channel(guild_id: int, channel_id: int) -> dict:
    settings = get_team_set_settings(guild_id)
    settings["panel_channel_id"] = channel_id
    return _save_guild_settings(guild_id, settings)


def get_team_panel_visual(guild_id: int) -> tuple[int, str, str]:
    settings = get_team_set_settings(guild_id)
    raw_color = settings.get("panel_color")
    color = (
        raw_color
        if isinstance(raw_color, int) and 0 <= raw_color <= 0xFFFFFF
        else TEAM_SET_COLOR
    )
    title = str(settings.get("panel_title") or "").strip() or DEFAULT_TEAM_SET_TITLE
    text = str(settings.get("panel_text") or "").strip() or DEFAULT_TEAM_SET_TEXT
    return color, title, text


def set_team_panel_visual(
    guild_id: int, *, panel_color: int, panel_title: str, panel_text: str
) -> dict:
    settings = get_team_set_settings(guild_id)
    settings["panel_color"] = panel_color
    settings["panel_title"] = panel_title.strip()[:120] or DEFAULT_TEAM_SET_TITLE
    settings["panel_text"] = panel_text.strip()[:2000] or DEFAULT_TEAM_SET_TEXT
    return _save_guild_settings(guild_id, settings)


def upsert_team(
    guild_id: int, role_id: int, name: str, description: str = ""
) -> tuple[bool, dict]:
    """Cadastra ou atualiza uma equipe vinculada a um cargo. Retorna (criado, settings)."""
    settings = get_team_set_settings(guild_id)
    teams: list[dict] = settings["teams"]
    cleaned_name = name.strip()[:80]
    cleaned_desc = description.strip()[:100]

    for team in teams:
        if int(team.get("role_id", 0)) == role_id:
            team["name"] = cleaned_name
            team["description"] = cleaned_desc
            return False, _save_guild_settings(guild_id, settings)

    teams.append(
        {
            "role_id": role_id,
            "name": cleaned_name,
            "description": cleaned_desc,
        }
    )
    return True, _save_guild_settings(guild_id, settings)


def remove_team(guild_id: int, role_id: int) -> tuple[bool, dict]:
    """Remove uma equipe pelo role_id. Retorna (removido, settings)."""
    settings = get_team_set_settings(guild_id)
    teams: list[dict] = settings["teams"]
    remaining = [t for t in teams if int(t.get("role_id", 0)) != role_id]
    if len(remaining) == len(teams):
        return False, settings
    settings["teams"] = remaining
    return True, _save_guild_settings(guild_id, settings)


def prune_missing_teams(guild: discord.Guild) -> dict:
    """Remove automaticamente equipes cujo cargo foi apagado do servidor."""
    settings = get_team_set_settings(guild.id)
    teams: list[dict] = settings["teams"]
    valid = [t for t in teams if guild.get_role(int(t.get("role_id", 0))) is not None]
    if len(valid) != len(teams):
        settings["teams"] = valid
        return _save_guild_settings(guild.id, settings)
    return settings


def upsert_teams_batch(guild_id: int, roles: list[discord.Role]) -> int:
    """Cadastra ou atualiza vários cargos de uma vez usando o próprio nome do cargo."""
    settings = get_team_set_settings(guild_id)
    teams: list[dict] = settings["teams"]
    by_id = {int(t.get("role_id", 0)): t for t in teams}
    count = 0
    for role in roles:
        cleaned_name = role.name.strip()[:80]
        if role.id in by_id:
            by_id[role.id]["name"] = cleaned_name
        else:
            entry = {"role_id": role.id, "name": cleaned_name, "description": ""}
            teams.append(entry)
            by_id[role.id] = entry
        count += 1
    _save_guild_settings(guild_id, settings)
    return count


class TeamSelectView(discord.ui.View):
    def __init__(
        self, guild: discord.Guild, nick: str, role_title: str, teams: list[dict]
    ) -> None:
        super().__init__(timeout=120)
        self.nick = nick
        self.role_title = role_title
        self.teams = teams

        options: list[discord.SelectOption] = []
        for team in teams[:25]:
            role_id = int(team.get("role_id", 0))
            role = guild.get_role(role_id)
            if not role:
                continue
            label = str(team.get("name") or role.name)[:100]
            desc_base = str(team.get("description") or "").strip()
            count_text = f"{len(role.members)} membro(s)"
            description = (
                f"{desc_base} • {count_text}"[:100] if desc_base else count_text
            )
            options.append(
                discord.SelectOption(
                    label=label, value=str(role_id), description=description, emoji="🏷️"
                )
            )

        select = discord.ui.Select(
            placeholder="Selecione sua equipe...",
            min_values=1,
            max_values=1,
            options=options,
        )
        select.callback = self.on_team_select
        self.add_item(select)

    async def on_team_select(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use este painel em um servidor.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        member = interaction.user
        selected_role_id = int(interaction.data["values"][0])  # type: ignore[index]
        target_role = guild.get_role(selected_role_id)

        if target_role is None:
            return await interaction.edit_original_response(
                content="❌ O cargo desta equipe não foi encontrado no servidor.",
                view=None,
            )

        settings = get_team_set_settings(guild.id)
        registered_role_ids = {
            int(t.get("role_id", 0)) for t in settings.get("teams", [])
        }
        roles_to_remove = [
            r
            for r in member.roles
            if r.id in registered_role_ids and r.id != target_role.id
        ]

        try:
            if roles_to_remove:
                await member.remove_roles(
                    *roles_to_remove,
                    reason="Set de Equipes: Substituição automática de equipe.",
                )
            if target_role not in member.roles:
                await member.add_roles(
                    target_role,
                    reason="Set de Equipes: Setagem solicitada pelo painel.",
                )
        except (discord.Forbidden, discord.HTTPException) as exc:
            _log.warning(
                "Erro ao aplicar cargo de equipe (%s) para %s: %s",
                target_role.id,
                member.id,
                exc,
            )
            return await interaction.edit_original_response(
                content="❌ Não consegui alterar seus cargos. Verifique se o cargo do bot está acima do cargo da equipe.",
                view=None,
            )

        total_members = len(target_role.members) + (
            0 if member in target_role.members else 1
        )
        tz = await get_guild_timezone(member.guild.id)
        now_time = format_now(tz, "%H:%M")

        confirm_embed = discord.Embed(
            title="✅ Setagem Realizada • Baile da Vila",
            description=(
                f"👤 **Membro:** {member.mention}\n"
                f"📝 **Nick:** `{self.nick}`\n"
                f"💼 **Cargo:** `{self.role_title}`\n\n"
                f"🏷️ **Cargos Adicionados:** {target_role.mention}\n"
                f"👥 **Total atualizado no cargo:** `{total_members}` membro(s)"
            ),
            color=TEAM_SET_COLOR,
        )
        confirm_embed.set_footer(text=f"Sistema de Set • {now_time}")

        await interaction.edit_original_response(
            content="✅ Setagem concluída!", view=None
        )
        if interaction.channel and isinstance(
            interaction.channel, (discord.TextChannel, discord.Thread)
        ):
            try:
                await interaction.channel.send(
                    embed=confirm_embed,
                    allowed_mentions=discord.AllowedMentions(users=True, roles=False),
                    delete_after=5,
                )
            except (discord.Forbidden, discord.HTTPException):
                await interaction.followup.send(embed=confirm_embed, ephemeral=True)


class TeamSetModal(discord.ui.Modal, title="Solicitar Setagem • Baile da Vila"):
    nick_input = discord.ui.TextInput(
        label="Nick",
        placeholder="Digite seu nick...",
        max_length=64,
        required=True,
    )
    cargo_input = discord.ui.TextInput(
        label="Cargo",
        placeholder="Digite seu cargo/função na equipe...",
        max_length=64,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use este painel em um servidor.", ephemeral=True
            )

        settings = prune_missing_teams(interaction.guild)
        teams = settings.get("teams", [])
        if not teams:
            return await interaction.response.send_message(
                "⚠️ Nenhuma equipe válida está cadastrada no momento. Peça à administração para configurar em `/gerenciamento`.",
                ephemeral=True,
            )

        view = TeamSelectView(
            guild=interaction.guild,
            nick=str(self.nick_input.value).strip(),
            role_title=str(self.cargo_input.value).strip(),
            teams=teams,
        )
        await interaction.response.send_message(
            "Agora selecione a sua **equipe** no menu abaixo:",
            view=view,
            ephemeral=True,
        )


class BotaoPedirSetagem(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="Peça Setagem",
            style=discord.ButtonStyle.primary,
            emoji="🏷️",
            custom_id="team_set:request",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use este painel em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "team_set"):
            return

        settings = prune_missing_teams(interaction.guild)
        teams = settings.get("teams", [])
        if not teams:
            return await interaction.response.send_message(
                "⚠️ Nenhuma equipe foi cadastrada ainda em `/gerenciamento`.",
                ephemeral=True,
            )

        await interaction.response.send_modal(TeamSetModal())


class TeamSetPanelLayout(discord.ui.LayoutView):
    def __init__(
        self,
        tz_name: str | None = None,
        *,
        title: str = DEFAULT_TEAM_SET_TITLE,
        text: str = DEFAULT_TEAM_SET_TEXT,
        accent_color: int = TEAM_SET_COLOR,
        guild_name: str = "Servidor",
    ) -> None:
        super().__init__(timeout=None)
        now_time = format_now(tz_name or DEFAULT_TIMEZONE, "%H:%M")
        texto = f"# {title}\n\n{text}\n\n-# Sistema de Set • {guild_name} • {now_time}"
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(texto),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.ActionRow(BotaoPedirSetagem()),
                accent_color=accent_color,
            )
        )

    @classmethod
    def for_guild(
        cls, guild: discord.Guild, tz_name: str | None = None
    ) -> "TeamSetPanelLayout":
        color, title, text = get_team_panel_visual(guild.id)
        return cls(
            tz_name=tz_name,
            title=title,
            text=text,
            accent_color=color,
            guild_name=guild.name,
        )


class TeamSet(commands.Cog):
    """Cog de Set de Equipes (controlada via /gerenciamento, sem logs)."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.add_view(TeamSetPanelLayout())

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        removed, _ = remove_team(role.guild.id, role.id)
        if removed:
            _log.info(
                "Equipe vinculada ao cargo %s (%s) removida automaticamente em %s.",
                role.name,
                role.id,
                role.guild.id,
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TeamSet(bot))
