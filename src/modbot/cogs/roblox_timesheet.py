"""Estrutura base do Sistema de Staff e Bate-Ponto Roblox (Container V2)."""

from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
import discord
from aiohttp import web
from discord.ext import commands, tasks

from modbot.database.models import (
    AdminAuditLog,
    GuildConfig,
    RobloxLink,
    RobloxPresenceEvent,
    StaffMember,
    WorkPause,
    WorkShift,
    get_guild_config,
    update_guild_config,
)
from modbot.utils.modules import is_module_enabled
from modbot.utils.timezone import get_guild_timezone

_log = logging.getLogger(__name__)

DEFAULT_PANEL_TITLE = "⏱️ Sistema de Bate-Ponto Staff"
DEFAULT_PANEL_DESC = (
    "Para que suas horas de expediente sejam contabilizadas automaticamente enquanto você atua "
    "no mapa oficial do Roblox, é obrigatório vincular sua conta do Roblox ao Discord."
)
DEFAULT_PANEL_INSTRUCTIONS = (
    "1️⃣ Clique no botão **🎮 Vincular Roblox** abaixo.\n"
    "2️⃣ Informe o seu **nickname exato** no Roblox.\n"
    "3️⃣ Confira os dados da conta encontrados na API do Roblox e clique em **✅ Confirmar**.\n"
    "4️⃣ Após vinculado e cadastrado na equipe Staff, sua entrada e saída no mapa registrarão "
    "o expediente automaticamente."
)
DEFAULT_PANEL_COLOR = 0x3498DB
DEFAULT_ENTRY_LOG_COLOR = 0xF1C40F
DEFAULT_EXIT_LOG_COLOR = 0xE74C3C
DEFAULT_STAFF_REG_COLOR = 0xF1C40F
DEFAULT_STAFF_REG_TEXT = (
    "Um novo funcionário concluiu a vinculação Roblox e foi registrado na equipe Staff!"
)

# Verificações pendentes de propriedade Roblox: (guild_id, discord_user_id) -> dados da conta + código
_PENDING_VERIFICATIONS: dict[tuple[int, int], dict[str, object]] = {}

# Desconexões transitórias aguardando tolerância: (guild_id, roblox_user_id, source) -> dados
_PENDING_DISCONNECTS: dict[tuple[int, int, str], dict[str, object]] = {}


def _utcnow() -> datetime:
    """Retorna o timestamp atual em UTC timezone-aware."""
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    """Normaliza qualquer datetime para UTC timezone-aware."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_roblox_place_id(raw_value: str) -> int | None:
    """Extrai o PlaceId a partir de um PlaceId numérico ou link oficial do Roblox."""
    cleaned = (raw_value or "").strip()
    if not cleaned:
        return None
    if cleaned.isdigit():
        val = int(cleaned)
        return val if val > 0 else None
    match = re.search(
        r"roblox\.com/(?:[a-z]{2}/)?games/(\d+)", cleaned, flags=re.IGNORECASE
    )
    if match:
        val = int(match.group(1))
        return val if val > 0 else None
    return None


def _get_color(config: GuildConfig, attr: str, default: int) -> int:
    val = getattr(config, attr, None)
    if isinstance(val, int) and 0 <= val <= 0xFFFFFF:
        return val
    return default


async def fetch_roblox_account(username: str) -> dict[str, object] | None:
    """Consulta a API oficial do Roblox pelo nickname exato e retorna perfil, bio e avatar."""
    cleaned = username.strip()
    if not cleaned:
        return None
    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                "https://users.roblox.com/v1/usernames/users",
                json={"usernames": [cleaned], "excludeBannedUsers": False},
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                users = data.get("data", [])
                if not users:
                    return None
                basic = users[0]
                user_id = int(basic["id"])

            description = ""
            exact_name = str(basic.get("name") or cleaned)
            display_name = str(basic.get("displayName") or exact_name)
            async with session.get(
                f"https://users.roblox.com/v1/users/{user_id}"
            ) as resp:
                if resp.status == 200:
                    detail = await resp.json()
                    description = str(detail.get("description") or "")
                    exact_name = str(detail.get("name") or exact_name)
                    display_name = str(detail.get("displayName") or display_name)

            avatar_url = ""
            thumb_url = (
                f"https://thumbnails.roblox.com/v1/users/avatar-headshot"
                f"?userIds={user_id}&size=150x150&format=Png&isCircular=false"
            )
            async with session.get(thumb_url) as resp:
                if resp.status == 200:
                    t_data = await resp.json()
                    items = t_data.get("data", [])
                    if items and items[0].get("imageUrl"):
                        avatar_url = str(items[0]["imageUrl"])

            return {
                "id": user_id,
                "name": exact_name,
                "displayName": display_name,
                "description": description,
                "avatarUrl": avatar_url,
            }
    except Exception as exc:
        _log.warning(
            "Erro ao consultar API oficial do Roblox para '%s': %s", username, exc
        )
        return None


def validate_bot_role_hierarchy(
    guild: discord.Guild, role: discord.Role
) -> tuple[bool, str | None]:
    """Valida se o bot possui permissão e hierarquia para gerenciar o cargo."""
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        return (
            False,
            "O bot não possui permissão de **Gerenciar Cargos** (`manage_roles`).",
        )
    if role.is_default() or role.managed:
        return (
            False,
            f"O cargo {role.mention} é gerenciado pelo sistema/integração e não pode ser atribuído.",
        )
    if me.top_role <= role:
        return (
            False,
            f"Hierarquia insuficiente: o cargo {role.mention} está acima ou no mesmo nível do maior cargo do bot.",
        )
    return True, None


async def assign_staff_role_if_eligible(
    guild: discord.Guild,
    member: discord.Member,
    *,
    actor_id: int,
) -> tuple[bool, str | None]:
    """Atribui o cargo configurado somente quando vinculação e cadastro Staff estiverem concluídos."""
    config = await get_guild_config(guild.id)
    role_id = getattr(config, "staff_assigned_role_id", None)
    if not role_id:
        return True, None

    role = guild.get_role(role_id)
    if role is None:
        msg = f"Cargo configurado (`{role_id}`) não encontrado no servidor."
        await AdminAuditLog.create(
            guild_id=guild.id,
            actor_id=actor_id,
            action="staff_role_assign_error",
            details=f"Falha ao atribuir cargo para <@{member.id}>: {msg}",
        )
        return False, msg

    ok_perm, perm_err = validate_bot_role_hierarchy(guild, role)
    if not ok_perm:
        await AdminAuditLog.create(
            guild_id=guild.id,
            actor_id=actor_id,
            action="staff_role_assign_error",
            details=f"Falha ao atribuir cargo para <@{member.id}>: {perm_err}",
        )
        return False, perm_err

    if role in member.roles:
        await AdminAuditLog.create(
            guild_id=guild.id,
            actor_id=actor_id,
            action="staff_role_already_assigned",
            details=f"<@{member.id}> já possuía o cargo <@&{role.id}> (atribuição duplicada evitada).",
        )
        return True, f"Membro já possuía o cargo {role.mention}."

    try:
        await member.add_roles(
            role, reason="Cadastro e vinculação Roblox concluídos no Sistema de Staff"
        )
        await AdminAuditLog.create(
            guild_id=guild.id,
            actor_id=actor_id,
            action="staff_role_assigned",
            details=f"Cargo <@&{role.id}> atribuído automaticamente para <@{member.id}>.",
        )
        return True, f"Cargo {role.mention} atribuído automaticamente!"
    except (discord.Forbidden, discord.HTTPException) as exc:
        err = f"Erro do Discord ao atribuir cargo <@&{role.id}>: {exc}"
        await AdminAuditLog.create(
            guild_id=guild.id,
            actor_id=actor_id,
            action="staff_role_assign_error",
            details=f"Falha ao atribuir cargo para <@{member.id}>: {err}",
        )
        return False, err


class VincularRobloxButton(discord.ui.Button["RobloxTimesheetLayout"]):
    """Botão persistente para iniciar a vinculação da conta Roblox."""

    def __init__(self) -> None:
        super().__init__(
            label="Vincular Roblox",
            style=discord.ButtonStyle.primary,
            emoji="🎮",
            custom_id="modbot:roblox_ts:link_roblox",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "⚠️ Este painel só pode ser usado dentro de um servidor.",
                ephemeral=True,
            )
            return
        if not await is_module_enabled(interaction.guild.id, "presence"):
            await interaction.response.send_message(
                "⚠️ O módulo **Presença** está desativado neste servidor.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(RobloxLinkModal())


class RobloxTimesheetLayout(discord.ui.LayoutView):
    """Painel Principal de Bate-Ponto Staff em Container V2 (Components V2)."""

    def __init__(
        self,
        guild_name: str = "Servidor",
        title: str = DEFAULT_PANEL_TITLE,
        description: str = DEFAULT_PANEL_DESC,
        instructions: str = DEFAULT_PANEL_INSTRUCTIONS,
        accent_color: int = DEFAULT_PANEL_COLOR,
    ) -> None:
        super().__init__(timeout=None)
        body = (
            f"# {title}\n\n"
            f"{description}\n\n"
            f"**📋 Instruções**\n"
            f"{instructions}\n\n"
            f"-# Sistema de Staff • {guild_name}"
        )
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(body),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.ActionRow(VincularRobloxButton()),
                accent_color=accent_color,
            )
        )

    @classmethod
    def for_guild(
        cls, guild: discord.Guild, config: GuildConfig
    ) -> "RobloxTimesheetLayout":
        title = (
            getattr(config, "timesheet_panel_title", None) or ""
        ).strip() or DEFAULT_PANEL_TITLE
        desc = (
            getattr(config, "timesheet_panel_desc", None) or ""
        ).strip() or DEFAULT_PANEL_DESC
        instructions = (
            getattr(config, "timesheet_panel_instructions", None) or ""
        ).strip() or DEFAULT_PANEL_INSTRUCTIONS
        color = _get_color(config, "timesheet_panel_color", DEFAULT_PANEL_COLOR)
        return cls(
            guild_name=guild.name,
            title=title,
            description=desc,
            instructions=instructions,
            accent_color=color,
        )


async def publish_or_update_panel(
    guild: discord.Guild,
    config: GuildConfig,
    *,
    fallback_channel: discord.abc.Messageable | None = None,
) -> tuple[bool, str]:
    """Publica o painel em Container V2 ou atualiza a mensagem já publicada."""
    ch_id = getattr(config, "timesheet_panel_channel_id", None)
    channel = guild.get_channel(ch_id) if ch_id else fallback_channel
    if not isinstance(channel, discord.TextChannel):
        return (
            False,
            "Configure um **Canal do Painel de Bate-Ponto** válido antes de publicar.",
        )

    view = RobloxTimesheetLayout.for_guild(guild, config)
    msg_id = getattr(config, "timesheet_panel_message_id", None)

    if msg_id:
        try:
            existing_msg = await channel.fetch_message(msg_id)
            await existing_msg.edit(content=None, embeds=[], view=view)
            return True, f"Painel Container V2 atualizado em {channel.mention}!"
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    sent = await channel.send(view=view)
    await update_guild_config(
        guild.id,
        timesheet_panel_channel_id=channel.id,
        timesheet_panel_message_id=sent.id,
    )
    return True, f"Painel Container V2 publicado em {channel.mention}!"


def _format_duration(seconds: int) -> str:
    secs = max(0, int(seconds))
    hours, rem = divmod(secs, 3600)
    minutes, secs_rem = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    if minutes > 0:
        return f"{minutes}m {secs_rem:02d}s"
    return f"{secs_rem}s"


async def build_roblox_shift_embed(
    guild: discord.Guild,
    config: GuildConfig,
    shift: WorkShift,
) -> discord.Embed:
    """Constrói o embed unificado de entrada/pausas/saída de expediente no Roblox (UTC)."""
    in_utc = _ensure_utc(shift.clock_in_at)
    in_str = in_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    is_closed = shift.status == "closed" and shift.clock_out_at is not None
    color = (
        _get_color(config, "roblox_exit_color", DEFAULT_EXIT_LOG_COLOR)
        if is_closed
        else _get_color(config, "roblox_entry_color", DEFAULT_ENTRY_LOG_COLOR)
    )
    map_name = (
        shift.map_name or getattr(config, "roblox_map_name", None) or "Mapa Oficial"
    )
    rblx_label = (
        f"`{shift.roblox_username}`" if shift.roblox_username else "Não vinculado"
    )
    title = "📁 Bate-Ponto Roblox"
    ts_utc = (
        _ensure_utc(shift.clock_out_at)
        if (is_closed and shift.clock_out_at)
        else in_utc
    )

    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=ts_utc,
    )
    embed.add_field(
        name="👤 Usuário",
        value=f"<@{shift.discord_user_id}> ({rblx_label})",
        inline=False,
    )
    embed.add_field(name="🗺️ Mapa", value=map_name, inline=True)
    embed.add_field(
        name="🆔 UserId", value=f"`{shift.roblox_user_id or '—'}`", inline=True
    )
    if getattr(shift, "last_place_id", None):
        embed.add_field(
            name="🌐 PlaceId", value=f"`{shift.last_place_id}`", inline=True
        )
    embed.add_field(name="🟢 Entrada (UTC)", value=f"`{in_str}`", inline=True)

    pauses = await WorkPause.filter(shift=shift).order_by("pause_start_at").all()
    if pauses:
        pause_lines: list[str] = []
        for idx, p in enumerate(pauses[-6:], start=max(1, len(pauses) - 5)):
            p_kind = "Manual" if p.pause_type == "manual" else "Automática"
            p_start = _ensure_utc(p.pause_start_at).strftime("%H:%M:%S")
            if p.pause_end_at:
                p_end = _ensure_utc(p.pause_end_at).strftime("%H:%M:%S")
                pause_lines.append(
                    f"#{idx} [{p_kind}] `{p_start}` → `{p_end}` (`{_format_duration(p.duration_seconds)}`)"
                )
            else:
                pause_lines.append(f"#{idx} [{p_kind}] `{p_start}` → *em andamento*")
        pause_lines.append(
            f"**Total descontado:** `{_format_duration(int(shift.total_paused_seconds or 0))}`"
        )
        embed.add_field(
            name="⏸️ Histórico de Pausas (UTC)",
            value="\n".join(pause_lines)[:1024],
            inline=False,
        )

    if is_closed and shift.clock_out_at is not None:
        out_str = _ensure_utc(shift.clock_out_at).strftime("%Y-%m-%d %H:%M:%S UTC")
        embed.add_field(name="🔴 Saída (UTC)", value=f"`{out_str}`", inline=True)
        embed.add_field(
            name="⏱️ Tempo líquido trabalhado",
            value=f"**{_format_duration(shift.effective_worked_seconds)}**",
            inline=True,
        )
        embed.add_field(name="📍 Status", value="🔴 Encerrado", inline=True)
    else:
        pending_disc = _PENDING_DISCONNECTS.get(
            (shift.guild_id, int(shift.roblox_user_id or 0), shift.source)
        )
        if shift.status == "paused" and pending_disc is not None:
            deadline = _ensure_utc(pending_disc["deadline"])  # type: ignore[arg-type]
            rem = max(0, int((deadline - _utcnow()).total_seconds()))
            tol_secs = int(getattr(config, "roblox_tolerance_seconds", 120) or 120)
            if 0 < rem <= 300:
                status_text = f"⚠️ Saiu do mapa — fechamento automático em `{_format_duration(rem)}`!"
            else:
                status_text = (
                    f"🟡 Saiu do mapa (Pausa automática • tolerância `{tol_secs}s`)"
                )
        elif shift.status == "paused":
            status_text = "🟡 Em pausa"
        else:
            status_text = "🟢 Dentro do mapa"
        embed.add_field(name="📍 Status", value=status_text, inline=True)

    embed.set_footer(
        text=f"Sistema de Staff • {guild.name}",
        icon_url=guild.icon.url if guild.icon else None,
    )
    return embed


async def send_or_update_shift_log(
    guild: discord.Guild,
    config: GuildConfig,
    shift: WorkShift,
) -> bool:
    """Envia o embed na entrada ou edita a mesma mensagem in-place ao longo do expediente."""
    ch_id = shift.log_channel_id or getattr(config, "roblox_entry_log_channel_id", None)
    if not ch_id:
        return False
    channel = guild.get_channel(ch_id)
    if not isinstance(channel, discord.TextChannel):
        return False

    embed = await build_roblox_shift_embed(guild, config, shift)
    if shift.log_message_id:
        try:
            msg = await channel.fetch_message(shift.log_message_id)
            await msg.edit(embed=embed)
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    sent = await channel.send(
        embed=embed,
        allowed_mentions=discord.AllowedMentions(
            users=False, roles=False, everyone=False
        ),
    )
    shift.log_channel_id = channel.id
    shift.log_message_id = sent.id
    await shift.save(update_fields=["log_channel_id", "log_message_id"])
    return True


async def process_roblox_presence_event(
    guild: discord.Guild,
    *,
    roblox_user_id: int,
    action: str,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
    map_name: str | None = None,
    place_id: int | None = None,
    source: str = "roblox",
    pause_type: str = "manual",
    error_type: str | None = None,
    auto_pause_start: datetime | None = None,
) -> tuple[bool, str, WorkShift | None]:
    """Processa evento de presença Roblox (join/pause/resume/leave) com isolamento por guilda e escopo."""
    normalized_action = action.strip().lower()
    if normalized_action not in ("join", "leave", "pause", "resume"):
        return False, f"Ação inválida: `{action}`.", None

    normalized_pause_type = "auto" if pause_type == "auto" else "manual"
    now = _ensure_utc(occurred_at) if occurred_at is not None else _utcnow()
    ev_id = (event_id or f"{source}-{secrets.token_hex(8)}")[:128]

    existing_ev = await RobloxPresenceEvent.get_or_none(
        guild_id=guild.id, event_id=ev_id
    )
    if existing_ev is not None:
        return False, "Evento duplicado (já processado anteriormente).", None

    config = await get_guild_config(guild.id)
    resolved_place_id = place_id or getattr(config, "roblox_place_id", None)

    ev = await RobloxPresenceEvent.create(
        guild_id=guild.id,
        event_id=ev_id,
        roblox_user_id=roblox_user_id,
        action=normalized_action,
        place_id=resolved_place_id,
        occurred_at=now,
        processed=False,
        error_type=error_type,
    )

    link = await RobloxLink.get_or_none(
        guild_id=guild.id,
        roblox_user_id=roblox_user_id,
        verified=True,
    )
    if link is None:
        ev.error_message = "Conta Roblox não vinculada"
        await ev.save(update_fields=["error_message"])
        return (
            False,
            f"Nenhuma conta Discord vinculada ao `roblox_id` `{roblox_user_id}`.",
            None,
        )

    staff = await StaffMember.get_or_none(
        guild_id=guild.id,
        discord_user_id=link.discord_user_id,
        active=True,
    )
    if staff is None:
        ev.error_message = "Usuário não cadastrado como Staff ativo"
        await ev.save(update_fields=["error_message"])
        return (
            False,
            f"<@{link.discord_user_id}> não está cadastrado como Staff ativo.",
            None,
        )

    # Isolamento estrito de escopo: "test" nunca altera/fecha plantões reais ("roblox") e vice-versa.
    active_shift = (
        await WorkShift.filter(
            guild_id=guild.id,
            discord_user_id=link.discord_user_id,
            source=source,
            status__in=["open", "paused"],
        )
        .order_by("-clock_in_at")
        .first()
    )

    if normalized_action == "join":
        if active_shift is not None:
            if active_shift.status == "paused":
                open_pause = (
                    await WorkPause.filter(
                        shift=active_shift, pause_end_at__isnull=True
                    )
                    .order_by("-pause_start_at")
                    .first()
                )
                if open_pause is not None and open_pause.pause_type == "manual":
                    ev.processed = True
                    await ev.save(update_fields=["processed"])
                    return (
                        True,
                        f"🛡️ Retorno ao mapa registrado; pausa manual ativa preservada para <@{link.discord_user_id}>.",
                        active_shift,
                    )
                if open_pause is not None and open_pause.pause_type == "auto":
                    dur = max(
                        0,
                        int(
                            (
                                now - _ensure_utc(open_pause.pause_start_at)
                            ).total_seconds()
                        ),
                    )
                    open_pause.pause_end_at = now
                    open_pause.duration_seconds = dur
                    await open_pause.save(
                        update_fields=["pause_end_at", "duration_seconds"]
                    )
                    active_shift.total_paused_seconds = (
                        int(active_shift.total_paused_seconds or 0) + dur
                    )

                active_shift.status = "open"
                if resolved_place_id:
                    active_shift.last_place_id = resolved_place_id
                await active_shift.save(
                    update_fields=["status", "total_paused_seconds", "last_place_id"]
                )
                await send_or_update_shift_log(guild, config, active_shift)
                ev.processed = True
                await ev.save(update_fields=["processed"])
                return (
                    True,
                    f"▶️ Retorno dentro da tolerância: plantão retomado para <@{link.discord_user_id}> (`{link.roblox_username}`).",
                    active_shift,
                )

            ev.processed = True
            await ev.save(update_fields=["processed"])
            return (
                False,
                f"Já existe um turno `{active_shift.status}` (`{source}`) para <@{link.discord_user_id}> (`{link.roblox_username}`).",
                active_shift,
            )

        resolved_map = (
            map_name or getattr(config, "roblox_map_name", None) or "Mapa Oficial"
        ).strip()
        shift = await WorkShift.create(
            guild_id=guild.id,
            discord_user_id=link.discord_user_id,
            roblox_user_id=link.roblox_user_id,
            roblox_username=link.roblox_username,
            map_name=resolved_map,
            clock_in_at=now,
            status="open",
            source=source,
            last_place_id=resolved_place_id,
        )
        log_sent = await send_or_update_shift_log(guild, config, shift)
        ev.processed = True
        await ev.save(update_fields=["processed"])
        note = (
            ""
            if log_sent
            else " *(Canal de Logs de Bate-Ponto Roblox não configurado)*"
        )
        return (
            True,
            f"🟢 Entrada ({source}) registrada para <@{link.discord_user_id}> (`{link.roblox_username}`, ID `{link.roblox_user_id}`).{note}",
            shift,
        )

    if normalized_action == "pause":
        if active_shift is None:
            ev.error_message = "Nenhum turno aberto para pausar"
            await ev.save(update_fields=["error_message"])
            return False, f"Nenhum turno aberto (`{source}`) para pausar.", None

        open_pause = (
            await WorkPause.filter(shift=active_shift, pause_end_at__isnull=True)
            .order_by("-pause_start_at")
            .first()
        )
        if active_shift.status == "paused" or open_pause is not None:
            if (
                open_pause is not None
                and open_pause.pause_type == "manual"
                and normalized_pause_type == "auto"
            ):
                ev.error_message = (
                    "Pausa manual ativa preservada (pausa automática ignorada)"
                )
                await ev.save(update_fields=["error_message"])
                return (
                    False,
                    "🛡️ Pausa manual ativa: pausa automática ignorada para não sobrescrever.",
                    active_shift,
                )
            ev.processed = True
            await ev.save(update_fields=["processed"])
            return False, "O turno atual já está em pausa.", active_shift

        await WorkPause.create(
            shift=active_shift,
            pause_start_at=now,
            pause_type=normalized_pause_type,
        )
        active_shift.status = "paused"
        if resolved_place_id:
            active_shift.last_place_id = resolved_place_id
        await active_shift.save(update_fields=["status", "last_place_id"])
        await send_or_update_shift_log(guild, config, active_shift)
        ev.processed = True
        await ev.save(update_fields=["processed"])
        return (
            True,
            f"🟡 Pausa ({normalized_pause_type}) iniciada para <@{link.discord_user_id}> (`{link.roblox_username}`).",
            active_shift,
        )

    if normalized_action == "resume":
        if active_shift is None:
            ev.error_message = "Nenhum turno ativo para retomar"
            await ev.save(update_fields=["error_message"])
            return False, f"Nenhum turno ativo (`{source}`) para retomar.", None
        if active_shift.status != "paused":
            ev.processed = True
            await ev.save(update_fields=["processed"])
            return False, "O turno atual não está em pausa.", active_shift

        open_pause = (
            await WorkPause.filter(shift=active_shift, pause_end_at__isnull=True)
            .order_by("-pause_start_at")
            .first()
        )
        if open_pause is not None:
            if open_pause.pause_type == "manual" and normalized_pause_type == "auto":
                ev.error_message = (
                    "Pausa manual ativa preservada (retorno automático bloqueado)"
                )
                await ev.save(update_fields=["error_message"])
                return (
                    False,
                    "🛡️ Pausa manual ativa: retorno automático bloqueado para não sobrescrever pausa manual.",
                    active_shift,
                )
            dur = max(
                0, int((now - _ensure_utc(open_pause.pause_start_at)).total_seconds())
            )
            open_pause.pause_end_at = now
            open_pause.duration_seconds = dur
            await open_pause.save(update_fields=["pause_end_at", "duration_seconds"])
            active_shift.total_paused_seconds = (
                int(active_shift.total_paused_seconds or 0) + dur
            )

        active_shift.status = "open"
        if resolved_place_id:
            active_shift.last_place_id = resolved_place_id
        await active_shift.save(
            update_fields=["status", "total_paused_seconds", "last_place_id"]
        )
        await send_or_update_shift_log(guild, config, active_shift)
        ev.processed = True
        await ev.save(update_fields=["processed"])
        return (
            True,
            f"▶️ Turno retomado para <@{link.discord_user_id}> (`{link.roblox_username}`).",
            active_shift,
        )

    # action == "leave"
    if error_type in ("network_error", "api_error", "timeout"):
        ev.error_type = error_type
        ev.error_message = (
            f"Falha transitória ({error_type}) — não tratada como saída do mapa"
        )
        await ev.save(update_fields=["error_type", "error_message"])
        return (
            False,
            f"⚠️ Evento marcado como `{error_type}`: plantão preservado (nunca tratado como saída do mapa).",
            active_shift,
        )

    if active_shift is None:
        ev.error_message = "Nenhum turno aberto para encerrar"
        await ev.save(update_fields=["error_message"])
        return False, f"Nenhum turno aberto (`{source}`) para encerrar.", None

    close_at = _ensure_utc(auto_pause_start) if auto_pause_start is not None else now
    open_pauses = await WorkPause.filter(
        shift=active_shift, pause_end_at__isnull=True
    ).all()
    extra_paused = 0
    for pause in open_pauses:
        p_start = _ensure_utc(pause.pause_start_at)
        if auto_pause_start is not None and pause.pause_type == "auto":
            # Ao esgotar tolerância, encerra no horário de pausa_automatica_inicio sem contar pós-saída.
            pause.pause_end_at = close_at
            pause.duration_seconds = 0
            await pause.save(update_fields=["pause_end_at", "duration_seconds"])
        else:
            dur = max(0, int((close_at - p_start).total_seconds()))
            pause.pause_end_at = close_at
            pause.duration_seconds = dur
            await pause.save(update_fields=["pause_end_at", "duration_seconds"])
            extra_paused += dur

    total_paused = int(active_shift.total_paused_seconds or 0) + extra_paused
    total_connected = max(
        0, int((close_at - _ensure_utc(active_shift.clock_in_at)).total_seconds())
    )
    effective_worked = max(0, total_connected - total_paused)

    active_shift.clock_out_at = close_at
    active_shift.total_connected_seconds = total_connected
    active_shift.total_paused_seconds = total_paused
    active_shift.effective_worked_seconds = effective_worked
    active_shift.status = "closed"
    if resolved_place_id:
        active_shift.last_place_id = resolved_place_id
    await active_shift.save(
        update_fields=[
            "clock_out_at",
            "total_connected_seconds",
            "total_paused_seconds",
            "effective_worked_seconds",
            "status",
            "last_place_id",
        ]
    )
    await send_or_update_shift_log(guild, config, active_shift)
    ev.error_type = error_type or "real_leave"
    ev.processed = True
    await ev.save(update_fields=["error_type", "processed"])
    return (
        True,
        f"🔴 Saída ({source}) registrada para <@{link.discord_user_id}> (`{link.roblox_username}`). "
        f"Tempo efetivo: **{_format_duration(effective_worked)}**.",
        active_shift,
    )


async def send_staff_registration_log(
    guild: discord.Guild,
    config: GuildConfig,
    *,
    member: discord.Member,
    roblox_username: str,
    roblox_user_id: int,
    team_or_role: str,
    avatar_url: str | None = None,
) -> bool:
    """Envia o embed 📁 Novo Staff Registrado no canal configurado."""
    ch_id = getattr(config, "staff_reg_channel_id", None)
    if not ch_id:
        return False
    channel = guild.get_channel(ch_id)
    if not isinstance(channel, discord.TextChannel):
        return False

    tz = await get_guild_timezone(guild.id)
    now = discord.utils.utcnow()
    reg_str = now.astimezone(tz).strftime("%d/%m/%Y %H:%M:%S")
    color = _get_color(config, "staff_reg_color", DEFAULT_STAFF_REG_COLOR)
    custom_text = (
        getattr(config, "staff_reg_text", None) or ""
    ).strip() or DEFAULT_STAFF_REG_TEXT

    embed = discord.Embed(
        title="📁 Novo Staff Registrado",
        description=custom_text,
        color=color,
        timestamp=now,
    )
    if avatar_url:
        embed.set_thumbnail(url=avatar_url)
    else:
        embed.set_thumbnail(url=member.display_avatar.url)

    embed.add_field(name="👤 Funcionário", value=member.mention, inline=True)
    embed.add_field(name="🎮 Roblox", value=f"`{roblox_username}`", inline=True)
    embed.add_field(name="🆔 UserId", value=f"`{roblox_user_id}`", inline=True)
    embed.add_field(name="🎭 Equipe", value=team_or_role, inline=True)
    embed.add_field(name="🕒 Data do registro", value=f"`{reg_str}`", inline=True)
    embed.set_footer(
        text=f"Sistema de Staff • {guild.name}",
        icon_url=guild.icon.url if guild.icon else None,
    )

    try:
        await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions(
                users=True, roles=False, everyone=False
            ),
        )
        return True
    except discord.HTTPException as exc:
        _log.warning(
            "Falha ao enviar 📁 Novo Staff Registrado na guilda %s: %s", guild.id, exc
        )
        return False


class RobloxConfirmView(discord.ui.View):
    """Confirmação de propriedade da conta Roblox antes de salvar no banco."""

    def __init__(self, guild_id: int, discord_user_id: int) -> None:
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.discord_user_id = discord_user_id

    @discord.ui.button(label="Confirmar", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ Esta confirmação pertence a outro usuário.", ephemeral=True
            )
            return

        pending = _PENDING_VERIFICATIONS.get((self.guild_id, self.discord_user_id))
        if not pending:
            await interaction.response.edit_message(
                content="⚠️ Solicitação expirada. Clique novamente em **🎮 Vincular Roblox**.",
                embed=None,
                view=None,
            )
            return

        roblox_id = int(pending["id"])  # type: ignore[arg-type]
        roblox_name = str(pending["name"])

        account = await fetch_roblox_account(roblox_name)
        if not account:
            await interaction.response.send_message(
                "⚠️ Não foi possível consultar a API oficial do Roblox agora. Tente novamente.",
                ephemeral=True,
            )
            return

        dup = await RobloxLink.get_or_none(
            guild_id=self.guild_id, roblox_user_id=roblox_id
        )
        if dup and dup.discord_user_id != self.discord_user_id:
            await interaction.response.edit_message(
                content="⛔ Esta conta Roblox já está vinculada a outro funcionário neste servidor.",
                embed=None,
                view=None,
            )
            return

        link, _ = await RobloxLink.update_or_create(
            guild_id=self.guild_id,
            discord_user_id=self.discord_user_id,
            defaults={
                "roblox_user_id": roblox_id,
                "roblox_username": str(account["name"]),
                "roblox_display_name": str(account["displayName"]),
                "verified": True,
            },
        )
        _PENDING_VERIFICATIONS.pop((self.guild_id, self.discord_user_id), None)

        role_msg = ""
        if interaction.guild and isinstance(interaction.user, discord.Member):
            cfg = await get_guild_config(self.guild_id)
            assigned_role_id = getattr(cfg, "staff_assigned_role_id", None)
            role_obj = (
                interaction.guild.get_role(assigned_role_id)
                if assigned_role_id
                else None
            )
            team_label = role_obj.name if role_obj else "Staff"
            staff, created = await StaffMember.get_or_create(
                guild_id=self.guild_id,
                discord_user_id=self.discord_user_id,
                defaults={
                    "team_or_role": team_label,
                    "registered_by_id": self.discord_user_id,
                    "active": True,
                },
            )
            if not created and not staff.active:
                staff.active = True
                staff.team_or_role = team_label
                await staff.save(update_fields=["active", "team_or_role"])

            await AdminAuditLog.create(
                guild_id=self.guild_id,
                actor_id=self.discord_user_id,
                action="staff_register_via_roblox",
                details=f"Funcionário <@{self.discord_user_id}> cadastrado via vinculação Roblox ({link.roblox_username}).",
            )
            _, role_note = await assign_staff_role_if_eligible(
                interaction.guild,
                interaction.user,
                actor_id=self.discord_user_id,
            )
            if role_note:
                role_msg = f"\n🎭 {role_note}"

            await send_staff_registration_log(
                interaction.guild,
                cfg,
                member=interaction.user,
                roblox_username=link.roblox_username,
                roblox_user_id=link.roblox_user_id,
                team_or_role=role_obj.mention if role_obj else team_label,
                avatar_url=str(account.get("avatarUrl") or "") or None,
            )

        await interaction.response.edit_message(
            content=(
                f"✅ **Conta Roblox vinculada com sucesso!**\n"
                f"🎮 Usuário: `{link.roblox_username}` (`ID: {link.roblox_user_id}`){role_msg}"
            ),
            embed=None,
            view=None,
        )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger, emoji="❌")
    async def cancel(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ Esta confirmação pertence a outro usuário.", ephemeral=True
            )
            return
        _PENDING_VERIFICATIONS.pop((self.guild_id, self.discord_user_id), None)
        await interaction.response.edit_message(
            content="❌ Vinculação Roblox cancelada.",
            embed=None,
            view=None,
        )


class RobloxLinkModal(discord.ui.Modal, title="Vincular Conta Roblox"):
    """Solicita o nickname exato do Roblox para consulta e verificação."""

    nickname_input = discord.ui.TextInput(
        label="Nickname exato no Roblox",
        placeholder="Ex: Builderman",
        required=True,
        max_length=32,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)

        nick = self.nickname_input.value.strip()
        account = await fetch_roblox_account(nick)
        if not account:
            await interaction.followup.send(
                f"❌ Conta Roblox `{nick}` não encontrada na API oficial. Verifique o nickname exato.",
                ephemeral=True,
            )
            return

        roblox_id = int(account["id"])  # type: ignore[arg-type]
        dup = await RobloxLink.get_or_none(
            guild_id=interaction.guild.id, roblox_user_id=roblox_id
        )
        if dup and dup.discord_user_id != interaction.user.id:
            await interaction.followup.send(
                "⛔ Esta conta Roblox já está associada a outro funcionário neste servidor.",
                ephemeral=True,
            )
            return

        _PENDING_VERIFICATIONS[(interaction.guild.id, interaction.user.id)] = {
            "id": roblox_id,
            "name": account["name"],
            "displayName": account["displayName"],
        }

        embed = discord.Embed(
            title="🎮 Esta conta Roblox pertence a você?",
            description=(
                "Confira os dados encontrados na API oficial do Roblox.\n\n"
                "Clique em **✅ Confirmar** abaixo para concluir a vinculação (ou **❌ Cancelar** se não for sua conta)."
            ),
            color=DEFAULT_PANEL_COLOR,
        )
        embed.add_field(
            name="Nome de usuário", value=f"`{account['name']}`", inline=True
        )
        embed.add_field(
            name="Display Name", value=f"`{account['displayName']}`", inline=True
        )
        embed.add_field(name="UserId", value=f"`{roblox_id}`", inline=True)
        if account.get("avatarUrl"):
            embed.set_thumbnail(url=str(account["avatarUrl"]))
        embed.set_footer(
            text=f"Sistema de Staff • {interaction.guild.name}",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else None,
        )

        await interaction.followup.send(
            embed=embed,
            view=RobloxConfirmView(interaction.guild.id, interaction.user.id),
            ephemeral=True,
        )


class RobloxTimesheet(commands.Cog):
    """Cog do Sistema de Staff e Bate-Ponto Roblox (Container V2 + Automação Produção)."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.webhook_runner: web.AppRunner | None = None
        self.webhook_site: web.TCPSite | None = None
        self.webhook_host: str = os.getenv("ROBLOX_WEBHOOK_HOST", "127.0.0.1")
        self.webhook_port: int = int(os.getenv("ROBLOX_WEBHOOK_PORT", "8765"))
        self.webhook_active: bool = False

    async def cog_load(self) -> None:
        self.bot.add_view(RobloxTimesheetLayout())
        if not self._tolerance_loop.is_running():
            self._tolerance_loop.start()
        if getattr(self.bot, "is_primary", True):
            await self._start_webhook_server()

    async def cog_unload(self) -> None:
        if self._tolerance_loop.is_running():
            self._tolerance_loop.cancel()
        if self.webhook_runner is not None:
            try:
                await self.webhook_runner.cleanup()
            except Exception as exc:
                _log.warning("Erro ao encerrar servidor webhook Roblox: %s", exc)
            self.webhook_runner = None
            self.webhook_site = None
            self.webhook_active = False

    async def _start_webhook_server(self) -> None:
        if self.webhook_runner is not None:
            return
        app = web.Application()
        app.router.add_get("/health", self._handle_health)
        app.router.add_post("/roblox/presence", self._handle_presence_webhook)
        app.router.add_post(
            "/roblox/staff-registration", self._handle_staff_reg_webhook
        )
        app.router.add_post("/roblox/send-lua-script", self._handle_send_lua_script)
        runner = web.AppRunner(app, access_log=None)
        try:
            await runner.setup()
            site = web.TCPSite(runner, self.webhook_host, self.webhook_port)
            await site.start()
            self.webhook_runner = runner
            self.webhook_site = site
            self.webhook_active = True
            _log.info(
                "Webhook de presença Roblox ativo em http://%s:%s/roblox/presence",
                self.webhook_host,
                self.webhook_port,
            )
        except OSError as exc:
            _log.warning(
                "Não foi possível iniciar webhook Roblox na porta %s: %s",
                self.webhook_port,
                exc,
            )
            await runner.cleanup()

    async def _handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "service": "modbot-roblox-presence"})

    async def _handle_staff_reg_webhook(self, request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except Exception:
            return web.json_response(
                {"ok": False, "error": "JSON inválido"}, status=400
            )

        try:
            guild_id = int(payload["guild_id"])
            discord_user_id = int(payload["discord_user_id"])
        except (KeyError, TypeError, ValueError):
            return web.json_response(
                {
                    "ok": False,
                    "error": "Campos obrigatórios: guild_id e discord_user_id",
                },
                status=400,
            )

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return web.json_response(
                {"ok": False, "error": "Guilda não encontrada"}, status=404
            )

        config = await get_guild_config(guild_id)
        expected_secret = (getattr(config, "roblox_api_secret", None) or "").strip()
        provided_secret = request.headers.get("X-ModBot-Secret", "").strip()
        if (
            not expected_secret
            or not provided_secret
            or not hmac.compare_digest(provided_secret, expected_secret)
        ):
            return web.json_response(
                {"ok": False, "error": "Segredo inválido"}, status=401
            )

        member = guild.get_member(discord_user_id)
        if member is None:
            try:
                member = await guild.fetch_member(discord_user_id)
            except discord.HTTPException:
                return web.json_response(
                    {"ok": False, "error": "Membro não encontrado na guilda"},
                    status=404,
                )

        link = await RobloxLink.get_or_none(
            guild_id=guild_id, discord_user_id=discord_user_id, verified=True
        )
        if link is None:
            return web.json_response(
                {"ok": False, "error": "Conta Roblox não vinculada"}, status=404
            )

        staff = await StaffMember.get_or_none(
            guild_id=guild_id, discord_user_id=discord_user_id, active=True
        )
        assigned_role_id = getattr(config, "staff_assigned_role_id", None)
        role_obj = guild.get_role(assigned_role_id) if assigned_role_id else None
        team_label = (
            role_obj.mention if role_obj else (staff.team_or_role if staff else "Staff")
        )
        account = await fetch_roblox_account(link.roblox_username)
        avatar_url = str(account.get("avatarUrl") or "") or None if account else None

        sent = await send_staff_registration_log(
            guild,
            config,
            member=member,
            roblox_username=link.roblox_username,
            roblox_user_id=link.roblox_user_id,
            team_or_role=team_label,
            avatar_url=avatar_url,
        )
        return web.json_response(
            {"ok": sent, "channel_id": getattr(config, "staff_reg_channel_id", None)}
        )

    async def _handle_send_lua_script(self, request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except Exception:
            return web.json_response(
                {"ok": False, "error": "JSON inválido"}, status=400
            )

        try:
            guild_id = int(payload["guild_id"])
        except (KeyError, TypeError, ValueError):
            return web.json_response(
                {"ok": False, "error": "guild_id obrigatório"}, status=400
            )

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return web.json_response(
                {"ok": False, "error": "Guilda não encontrada"}, status=404
            )

        config = await get_guild_config(guild_id)
        expected_secret = (getattr(config, "roblox_api_secret", None) or "").strip()
        provided_secret = (
            request.headers.get("roblox_api_secret", "").strip()
            or request.headers.get("X-ModBot-Secret", "").strip()
        )
        if (
            not expected_secret
            or not provided_secret
            or not hmac.compare_digest(provided_secret, expected_secret)
        ):
            return web.json_response(
                {"ok": False, "error": "Segredo inválido"}, status=401
            )

        allowed_channel_ids = {
            cid
            for cid in (
                getattr(config, "roblox_entry_log_channel_id", None),
                getattr(config, "timesheet_admin_log_channel_id", None),
                getattr(config, "staff_log_channel_id", None),
                getattr(config, "staff_reg_channel_id", None),
            )
            if cid
        }
        requested_ch = payload.get("channel_id")
        try:
            ch_id = int(
                requested_ch or getattr(config, "roblox_entry_log_channel_id", 0) or 0
            )
        except (TypeError, ValueError):
            return web.json_response(
                {"ok": False, "error": "channel_id inválido"}, status=400
            )
        if not ch_id or ch_id not in allowed_channel_ids:
            return web.json_response(
                {"ok": False, "error": "Canal não autorizado para envio do script"},
                status=403,
            )
        channel = guild.get_channel(ch_id)
        if not isinstance(channel, discord.TextChannel):
            return web.json_response(
                {"ok": False, "error": "Canal inválido"}, status=404
            )

        script_path = (
            Path(__file__).resolve().parents[3]
            / "roblox"
            / "ModBotTimesheet.server.lua"
        )
        if not script_path.exists():
            return web.json_response(
                {"ok": False, "error": "Arquivo Lua não encontrado"}, status=404
            )

        await channel.send(
            content=(
                "📜 **Script Luau de Produção (`ServerScriptService`)**\n"
                "Coloque este arquivo dentro de `ServerScriptService` na sua Place do Roblox "
                "e ative `Allow HTTP Requests` em `Game Settings → Security`."
            ),
            file=discord.File(str(script_path), filename="ModBotTimesheet.server.lua"),
        )
        return web.json_response({"ok": True, "channel_id": channel.id})

    @staticmethod
    def _normalize_webhook_action(raw_action: str) -> str | None:
        mapping = {
            "player_join": "join",
            "join": "join",
            "player_leave": "leave",
            "leave": "leave",
            "server_close": "leave",
            "pause_start": "pause",
            "pause": "pause",
            "pause_end": "resume",
            "resume": "resume",
            "heartbeat": "heartbeat",
        }
        return mapping.get(raw_action.strip().lower())

    @staticmethod
    def _parse_utc_iso(raw_dt: object) -> datetime | None:
        if not raw_dt:
            return None
        try:
            text = str(raw_dt).strip().replace("Z", "+00:00")
            return _ensure_utc(datetime.fromisoformat(text))
        except Exception:
            return None

    async def _handle_presence_webhook(self, request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except Exception:
            return web.json_response(
                {"ok": False, "error": "JSON inválido"}, status=400
            )

        if not isinstance(payload, dict):
            return web.json_response(
                {"ok": False, "error": "Payload deve ser objeto JSON"}, status=400
            )

        auth_header = request.headers.get("Authorization", "")
        bearer = (
            auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        )
        provided_secret = (
            request.headers.get("roblox_api_secret", "").strip()
            or request.headers.get("X-ModBot-Secret", "").strip()
            or bearer
        )
        raw_place = (
            request.headers.get("roblox_place_id")
            or request.headers.get("X-Roblox-Place-Id")
            or payload.get("place_id")
        )
        place_id: int | None = None
        if raw_place is not None:
            try:
                place_id = int(str(raw_place).strip())
            except (TypeError, ValueError):
                return web.json_response(
                    {"ok": False, "error": "place_id inválido"}, status=400
                )

        guild_id: int | None = None
        if payload.get("guild_id") is not None:
            try:
                guild_id = int(payload["guild_id"])
            except (TypeError, ValueError):
                return web.json_response(
                    {"ok": False, "error": "guild_id inválido"}, status=400
                )
        elif place_id and provided_secret:
            # Resolve guild_id automaticamente pelo roblox_place_id + roblox_api_secret (sem IDs do Discord no Lua).
            candidates = await GuildConfig.filter(roblox_place_id=place_id).all()
            for cand in candidates:
                sec = (getattr(cand, "roblox_api_secret", None) or "").strip()
                if sec and hmac.compare_digest(provided_secret, sec):
                    guild_id = cand.guild_id
                    break

        if not guild_id:
            return web.json_response(
                {"ok": False, "error": "Guilda não identificada"}, status=404
            )

        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return web.json_response(
                {"ok": False, "error": "Guilda não encontrada"}, status=404
            )

        if not await is_module_enabled(guild_id, "presence"):
            return web.json_response(
                {"ok": False, "error": "Módulo Presença desativado"}, status=403
            )

        config = await get_guild_config(guild_id)
        expected_secret = (getattr(config, "roblox_api_secret", None) or "").strip()
        if (
            not expected_secret
            or not provided_secret
            or not hmac.compare_digest(provided_secret, expected_secret)
        ):
            return web.json_response(
                {"ok": False, "error": "Segredo inválido"}, status=401
            )

        monitored_place = getattr(config, "roblox_place_id", None)
        if not monitored_place:
            return web.json_response(
                {"ok": False, "error": "roblox_place_id não configurado na guilda"},
                status=403,
            )
        if not place_id or place_id != monitored_place:
            return web.json_response(
                {
                    "ok": False,
                    "error": f"PlaceId {place_id} não corresponde ao monitorado ({monitored_place})",
                },
                status=403,
            )

        raw_events = payload.get("events")
        events_list: list[dict[str, object]]
        if isinstance(raw_events, list):
            events_list = [e for e in raw_events if isinstance(e, dict)]
        else:
            events_list = [payload]

        results: list[dict[str, object]] = []
        any_ok = False
        source = "roblox"

        for ev_item in events_list:
            try:
                roblox_user_id = int(
                    ev_item.get("roblox_user_id") or ev_item.get("user_id")
                )  # type: ignore[arg-type]
            except (TypeError, ValueError):
                results.append(
                    {"ok": False, "error": "user_id/roblox_user_id obrigatório"}
                )
                continue

            action = self._normalize_webhook_action(str(ev_item.get("action") or ""))
            if not action:
                results.append(
                    {"ok": False, "error": f"Ação inválida: {ev_item.get('action')}"}
                )
                continue

            pending_key = (guild_id, roblox_user_id, source)
            if action == "heartbeat":
                _PENDING_DISCONNECTS.pop(pending_key, None)
                any_ok = True
                results.append(
                    {
                        "ok": True,
                        "user_id": roblox_user_id,
                        "message": "Heartbeat recebido",
                    }
                )
                continue

            error_type = str(ev_item.get("error_type") or "").strip() or None
            pause_type = str(ev_item.get("pause_type") or "auto").strip().lower()
            event_id = str(ev_item.get("event_id") or "").strip() or None
            map_name = (
                str(ev_item.get("map_name") or payload.get("map_name") or "").strip()
                or None
            )
            occurred_at = self._parse_utc_iso(ev_item.get("occurred_at"))

            if action == "join":
                _PENDING_DISCONNECTS.pop(pending_key, None)

            if (
                action == "leave"
                and error_type not in ("network_error", "api_error", "timeout")
                and not bool(ev_item.get("immediate"))
            ):
                pausa_inicio = occurred_at or _utcnow()
                tol_secs = int(getattr(config, "roblox_tolerance_seconds", 120) or 120)
                _PENDING_DISCONNECTS[pending_key] = {
                    "deadline": pausa_inicio + timedelta(seconds=tol_secs),
                    "auto_pause_start": pausa_inicio,
                    "place_id": place_id,
                    "map_name": map_name,
                    "warned_5m": False,
                }
                ok, msg, shift = await process_roblox_presence_event(
                    guild,
                    roblox_user_id=roblox_user_id,
                    action="pause",
                    event_id=event_id,
                    occurred_at=pausa_inicio,
                    map_name=map_name,
                    place_id=place_id,
                    source=source,
                    pause_type="auto",
                )
                if not ok and shift is None:
                    _PENDING_DISCONNECTS.pop(pending_key, None)
                if ok or shift is not None:
                    any_ok = True
                results.append(
                    {
                        "ok": ok,
                        "user_id": roblox_user_id,
                        "tolerance_seconds": tol_secs,
                        "message": msg,
                        "shift_id": shift.id if shift else None,
                    }
                )
                continue

            ok, msg, shift = await process_roblox_presence_event(
                guild,
                roblox_user_id=roblox_user_id,
                action=action,
                event_id=event_id,
                occurred_at=occurred_at,
                map_name=map_name,
                place_id=place_id,
                source=source,
                pause_type=pause_type,
                error_type=error_type,
            )
            if ok:
                any_ok = True
            results.append(
                {
                    "ok": ok,
                    "user_id": roblox_user_id,
                    "message": msg,
                    "shift_id": shift.id if shift else None,
                }
            )

        if len(results) == 1 and not isinstance(raw_events, list):
            single = results[0]
            return web.json_response(
                single,
                status=200 if single.get("ok") or single.get("shift_id") else 409,
            )
        return web.json_response(
            {"ok": any_ok, "results": results}, status=200 if any_ok else 409
        )

    @tasks.loop(seconds=15)
    async def _tolerance_loop(self) -> None:
        now = _utcnow()
        for key, data in list(_PENDING_DISCONNECTS.items()):
            guild_id, roblox_user_id, source = key
            deadline = _ensure_utc(data["deadline"])  # type: ignore[arg-type]
            rem_secs = int((deadline - now).total_seconds())

            if 0 < rem_secs <= 300 and not data.get("warned_5m"):
                data["warned_5m"] = True
                guild = self.bot.get_guild(guild_id)
                if guild is not None:
                    try:
                        cfg = await get_guild_config(guild_id)
                        shift = (
                            await WorkShift.filter(
                                guild_id=guild_id,
                                roblox_user_id=roblox_user_id,
                                source=source,
                                status="paused",
                            )
                            .order_by("-clock_in_at")
                            .first()
                        )
                        if shift is not None:
                            await send_or_update_shift_log(guild, cfg, shift)
                    except Exception as exc:
                        _log.warning(
                            "Erro ao enviar aviso prévio de 5m (%s): %s", key, exc
                        )
                continue

            if deadline <= now:
                _PENDING_DISCONNECTS.pop(key, None)
                guild = self.bot.get_guild(guild_id)
                if guild is None:
                    continue
                try:
                    await process_roblox_presence_event(
                        guild,
                        roblox_user_id=roblox_user_id,
                        action="leave",
                        map_name=data.get("map_name"),  # type: ignore[arg-type]
                        place_id=data.get("place_id"),  # type: ignore[arg-type]
                        source=source,
                        error_type="tolerance_timeout",
                        auto_pause_start=data.get("auto_pause_start"),  # type: ignore[arg-type]
                    )
                except Exception as exc:
                    _log.warning(
                        "Erro ao encerrar turno por tolerância (%s): %s", key, exc
                    )

    @_tolerance_loop.before_loop
    async def _before_tolerance_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RobloxTimesheet(bot))
