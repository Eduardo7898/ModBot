import asyncio
import logging
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from modbot.cogs.roblox_timesheet import (
    DEFAULT_PANEL_COLOR as DEFAULT_TS_PANEL_COLOR,
)
from modbot.cogs.roblox_timesheet import (
    DEFAULT_PANEL_DESC as DEFAULT_TS_PANEL_DESC,
)
from modbot.cogs.roblox_timesheet import (
    DEFAULT_PANEL_INSTRUCTIONS as DEFAULT_TS_PANEL_INSTRUCTIONS,
)
from modbot.cogs.roblox_timesheet import (
    DEFAULT_PANEL_TITLE as DEFAULT_TS_PANEL_TITLE,
)
from modbot.cogs.roblox_timesheet import (
    parse_roblox_place_id,
    publish_or_update_panel,
    validate_bot_role_hierarchy,
)
from modbot.cogs.staff import (
    DEFAULT_STAFF_PANEL_TEXT,
    get_staff_approved_role_id,
    get_staff_panel_color,
    get_staff_panel_text,
    get_staff_questions,
    set_staff_approved_role_id,
)
from modbot.cogs.staff_management import StaffPanelVisualModal, StaffQuestionsView
from modbot.cogs.team_set import (
    TeamSetPanelLayout,
    get_team_panel_visual,
    get_team_set_settings,
    prune_missing_teams,
    remove_team,
    set_team_panel_channel,
    set_team_panel_visual,
    upsert_team,
    upsert_teams_batch,
)
from modbot.cogs.ticket_management import (
    TicketOptionsManagerView,
    TicketPanelVisualModal,
)
from modbot.cogs.tickets import (
    DEFAULT_PANEL_DESC,
    PublishPanelModal,
    _parse_id,
    build_ticket_select_options,
    get_runtime_settings,
    get_ticket_options,
    get_ticket_panel_color,
    get_ticket_panel_desc,
    set_ticket_type_category,
)
from modbot.database.models import (
    PresenceMember,
    PresenceRecord,
    RobloxLink,
    StaffMember,
    get_guild_config,
    update_guild_config,
)
from modbot.utils.bot_personalization import (
    ACTIVITY_LABELS,
    STATUS_LABELS,
    get_presence_settings,
    get_system_color,
    reset_presence_settings,
    save_presence_settings,
    save_system_color,
)
from modbot.utils.modules import (
    MODULES,
    MODULES_BY_KEY,
    get_module_state_from_config,
    set_module_enabled,
)
from modbot.utils.multibot import (
    build_progress_bar,
    is_bot_owner,
    run_bot_update,
    schedule_service_restart,
)
from modbot.utils.permissions import require_master
from modbot.utils.timezone import get_guild_timezone

_log = logging.getLogger(__name__)

CHANNEL_ITEMS = [
    ("Boas-vindas", "welcome_channel_id", "👋"),
    ("Saídas", "leave_channel_id", "🚪"),
    ("Logs de Voz", "call_log_channel_id", "🔊"),
    ("Logs de Tickets", "ticket_log_channel_id", "🎫"),
]

TIMESHEET_CHANNEL_ITEMS = [
    ("Painel de Bate-Ponto", "timesheet_panel_channel_id", "🪪"),
    ("Novos Staff Registrados", "staff_reg_channel_id", "🆕"),
    ("Logs de Bate-Ponto Roblox", "roblox_entry_log_channel_id", "📁"),
]

DEFAULT_WELCOME_COLOR = 0x09FF00  # 655104
DEFAULT_WELCOME_IMAGE = (
    "https://cdn.discordapp.com/attachments/1501431133739421777/1533174772274565220/"
    "a_26f359effa1f3f0d4d3ddc17963770c5.webp?ex=6b01de46&is=6b008cc6&hm="
    "748843795af71935c8d1d944e739d8050678c23e85544b3941fc012535a6f48a&"
)
DEFAULT_LEAVE_COLOR = 0xED4245
DEFAULT_LEAVE_IMAGE = ""

_VISUAL_DEFAULTS: dict[str, tuple[str, str, int, str]] = {
    "welcome": (
        "welcome_embed_color",
        "welcome_banner_url",
        DEFAULT_WELCOME_COLOR,
        DEFAULT_WELCOME_IMAGE,
    ),
    "leave": (
        "leave_embed_color",
        "leave_banner_url",
        DEFAULT_LEAVE_COLOR,
        DEFAULT_LEAVE_IMAGE,
    ),
}

_WELCOME_VISUAL_CACHE: dict[int, dict[str, object]] = {}


def _parse_color_input(raw: str | None) -> int | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.startswith("#"):
        cleaned = cleaned[1:]
    elif cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    try:
        value = int(cleaned, 16)
    except ValueError:
        return None
    if 0 <= value <= 0xFFFFFF:
        return value
    return None


def get_visual_settings(
    guild_id: int, config: object, kind: str = "welcome"
) -> tuple[int, str]:
    """Retorna (cor, url_imagem) configurados para 'welcome' (entrada) ou 'leave' (saída)."""
    color_field, image_field, default_color, default_image = _VISUAL_DEFAULTS[kind]
    cached = _WELCOME_VISUAL_CACHE.get(guild_id, {})

    raw_color = getattr(config, color_field, None)
    if raw_color is None:
        raw_color = cached.get(color_field)
    if isinstance(raw_color, int) and 0 <= raw_color <= 0xFFFFFF:
        color = raw_color
    elif isinstance(raw_color, str):
        parsed_color = _parse_color_input(raw_color)
        color = parsed_color if parsed_color is not None else default_color
    else:
        color = default_color

    raw_image = getattr(config, image_field, None)
    if raw_image is None and image_field in cached:
        raw_image = cached.get(image_field)
    if raw_image is None:
        image_url = default_image
    else:
        image_url = str(raw_image).strip()

    return color, image_url


async def save_visual_settings(
    guild_id: int,
    kind: str = "welcome",
    *,
    color: int | None = None,
    image_url: str | None = None,
) -> None:
    """Persiste (cor, url_imagem) de forma independente para 'welcome' ou 'leave'."""
    color_field, image_field, _, _ = _VISUAL_DEFAULTS[kind]
    payload: dict[str, object] = {}
    cache_entry = dict(_WELCOME_VISUAL_CACHE.get(guild_id, {}))

    if color is not None:
        payload[color_field] = color
        cache_entry[color_field] = color
    if image_url is not None:
        cleaned_image = image_url.strip()
        payload[image_field] = cleaned_image
        cache_entry[image_field] = cleaned_image

    _WELCOME_VISUAL_CACHE[guild_id] = cache_entry

    if not payload:
        return

    try:
        await update_guild_config(guild_id, **payload)
    except Exception as exc:
        _log.warning(
            "Falha ao salvar configurações visuais (%s) da guilda %s: %s",
            kind,
            guild_id,
            exc,
        )


def get_welcome_visual_settings(guild_id: int, config: object) -> tuple[int, str]:
    return get_visual_settings(guild_id, config, "welcome")


async def save_welcome_visual_settings(
    guild_id: int,
    *,
    color: int | None = None,
    image_url: str | None = None,
) -> None:
    await save_visual_settings(guild_id, "welcome", color=color, image_url=image_url)


def format_uptime(start_time: datetime) -> str:
    total_seconds = max(
        0, int((datetime.now(timezone.utc) - start_time).total_seconds())
    )
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _fmt_id(value: object, prefix: str) -> str:
    parsed = _parse_id(value)
    return f"<{prefix}{parsed}>" if parsed else "`Não definido`"


def _fmt_toggle(enabled: bool) -> str:
    return "🟢 Ativado" if enabled else "🔴 Desativado"


def _invalidate_protection_cache(bot: commands.Bot, guild_id: int) -> None:
    cog = bot.get_cog("Moderation")
    if cog is not None and hasattr(cog, "invalidate_guild_cache"):
        cog.invalidate_guild_cache(guild_id)


def build_home_embed(
    bot: commands.Bot, guild: discord.Guild, start_time: datetime
) -> discord.Embed:
    latency_ms = round(bot.latency * 1000)
    total_users = sum(g.member_count or 0 for g in bot.guilds)

    health_cog = bot.get_cog("SystemHealth")
    report = getattr(health_cog, "latest_report", None)
    if report is not None and report.all_ok:
        status_value = (
            "🟢 Todos os sistemas operacionais estão funcionando normalmente."
        )
    elif report is not None:
        status_value = "🔴 Alerta: um ou mais serviços apresentaram falha."
    else:
        status_value = (
            "🔴 Verificação de sistema indisponível (aguardando checagem inicial)."
        )

    embed = discord.Embed(
        title=f"🛠️ Sistema Central de Controle | {guild.name}",
        description=(
            "Painel seguro de operações de administração. "
            "Use as ferramentas abaixo para monitorar métricas e gerenciar configurações globais."
        ),
        color=get_system_color(),
    )
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(
        name="📌 Status do Sistema",
        value=status_value,
        inline=False,
    )
    embed.add_field(
        name="📊 Desempenho",
        value=f"⚡ **Latência:** `{latency_ms}ms`\n⏱️ **Tempo de Atividade:** `{format_uptime(start_time)}`",
        inline=False,
    )
    embed.add_field(
        name="🌐 Alcance",
        value=f"🖥️ **Servidores:** `{len(bot.guilds)}`\n👥 **Usuários:** `{total_users}`",
        inline=False,
    )
    embed.set_footer(
        text="Acesso Restrito • Consola do Administrador",
        icon_url=guild.icon.url
        if guild.icon
        else (bot.user.display_avatar.url if bot.user else None),
    )
    return embed


async def build_category_embed(
    guild: discord.Guild,
    category: str,
    bot: commands.Bot | None = None,
    server_filter: str = "all",
) -> discord.Embed:
    config = await get_guild_config(guild.id)

    if category == "channels":
        welcome_color, welcome_image = get_visual_settings(guild.id, config, "welcome")
        leave_color, leave_image = get_visual_settings(guild.id, config, "leave")
        embed = discord.Embed(
            title=f"📺 Canais e Logs | {guild.name}",
            description=(
                "Selecione o tipo de canal e o canal de destino, "
                "ou edite independentemente o visual de Entrada e Saída."
            ),
            color=welcome_color,
        )
        embed.add_field(
            name="Canais Atuais",
            value="\n".join(
                f"{emoji} **{label}:** {_fmt_id(getattr(config, attr, None), '#')}"
                for label, attr, emoji in CHANNEL_ITEMS
            ),
            inline=False,
        )
        embed.add_field(
            name="👋 Visual de Entrada (Boas-vindas)",
            value=(
                f"🎨 **Cor:** `#{welcome_color:06X}`\n"
                f"🖼️ **Imagem:** `{welcome_image if welcome_image else 'Sem imagem'}`"
            ),
            inline=False,
        )
        embed.add_field(
            name="🚪 Visual de Saída",
            value=(
                f"🎨 **Cor:** `#{leave_color:06X}`\n"
                f"🖼️ **Imagem:** `{leave_image if leave_image else 'Sem imagem'}`"
            ),
            inline=False,
        )
    elif category == "security":
        raid_status = _fmt_toggle(
            bool(getattr(config, "raid_protection_enabled", True))
        )
        spam_status = _fmt_toggle(bool(getattr(config, "anti_spam_enabled", True)))
        punish_mode = getattr(config, "antiraid_punish_mode", "strip_roles")
        punish_str = (
            "Expulsar bot e retirar cargos"
            if punish_mode == "strip_roles"
            else "Apenas expulsar o bot"
        )
        embed = discord.Embed(
            title=f"🛡️ Segurança e Cargos | {guild.name}",
            description="Gerencie o Anti-Raid, o Anti-Spam, o canal de alertas de bot e o Cargo Master do servidor.",
            color=get_system_color(),
        )
        embed.add_field(
            name="Configurações Atuais",
            value=(
                f"**Anti-Raid:** {raid_status}\n"
                f"**Punição Anti-Raid:** `{punish_str}`\n"
                f"**Anti-Spam:** {spam_status}\n"
                f"**Canal Anti-Raid:** {_fmt_id(getattr(config, 'antiraid_channel_id', None), '#')}\n"
                f"**Cargo Master:** {_fmt_id(getattr(config, 'master_role_id', None), '@&')} *(via `/setup`)*\n"
                f"**Fuso Horário:** `{getattr(config, 'timezone', None) or 'America/Sao_Paulo'}` *(via `/setup`)*"
            ),
            inline=False,
        )
    elif category == "staff":
        roblox_status = _fmt_toggle(bool(getattr(config, "staff_roblox_enabled", True)))
        panel_color = get_staff_panel_color(guild.id)
        txt_status = (
            "Personalizado"
            if get_staff_panel_text(guild.id) != DEFAULT_STAFF_PANEL_TEXT
            else "Padrão"
        )
        q_count = len(get_staff_questions(guild.id))
        embed = discord.Embed(
            title=f"📋 Recrutamento de Staff | {guild.name}",
            description="Configure o visual do painel, perguntas (e avaliadores), cargo do aprovado, categoria, canais e validação do Roblox.",
            color=panel_color,
        )
        embed.add_field(
            name="Configurações Atuais",
            value=(
                f"👀 **Cargo dos Avaliadores:** {_fmt_id(getattr(config, 'staff_team_role_id', None), '@&')} *(em Perguntas)*\n"
                f"🎖️ **Cargo do Aprovado:** {_fmt_id(get_staff_approved_role_id(guild.id), '@&')}\n"
                f"📁 **Categoria dos Formulários:** {_fmt_id(getattr(config, 'staff_form_category_id', None), '#')}\n"
                f"📥 **Canal de Respostas:** {_fmt_id(getattr(config, 'staff_answers_channel_id', None), '#')}\n"
                f"📢 **Canal de Resultados:** {_fmt_id(getattr(config, 'staff_results_channel_id', None), '#')}\n"
                f"🎨 **Cor / Texto Painel:** `#{panel_color:06X}` • `{txt_status}`\n"
                f"❓ **Perguntas:** `{q_count}`\n"
                f"🎮 **Verificação de Conta Roblox:** {roblox_status}"
            ),
            inline=False,
        )
    elif category == "team_set":
        ts_settings = prune_missing_teams(guild)
        teams = ts_settings.get("teams", [])
        team_lines: list[str] = []
        for team in teams:
            r_id = int(team.get("role_id", 0))
            role = guild.get_role(r_id)
            t_name = team.get("name") or (role.name if role else f"ID {r_id}")
            if role:
                team_lines.append(
                    f"🏷️ **{t_name}** → {role.mention} (`{len(role.members)}` membro(s))"
                )
            else:
                team_lines.append(f"🏷️ **{t_name}** → Cargo removido (`ID {r_id}`)")

        embed = discord.Embed(
            title=f"🏷️ Set de Equipes | {guild.name}",
            description="Cadastre, edite ou remova equipes vinculadas a cargos e envie o painel de setagem no canal escolhido.",
            color=get_system_color(),
        )
        embed.add_field(
            name="Canal do Painel",
            value=f"📺 {_fmt_id(ts_settings.get('panel_channel_id'), '#')}",
            inline=False,
        )
        embed.add_field(
            name="Equipes Cadastradas",
            value="\n".join(team_lines)
            if team_lines
            else "`Nenhuma equipe cadastrada.`",
            inline=False,
        )
    elif category == "modules":
        lines = []
        active_count = 0
        for mod in MODULES:
            enabled = get_module_state_from_config(config, mod.key)
            if enabled:
                active_count += 1
            status = "🟢 **Ativo**" if enabled else "🔴 **Desativado**"
            lines.append(
                f"{mod.emoji} **{mod.name}** — {status}\n↳ *{mod.description}*"
            )
        embed = discord.Embed(
            title=f"🧩 Gerenciador de Módulos | {guild.name}",
            description=(
                f"Ative ou desative os módulos do ModBot neste servidor (**{active_count}/{len(MODULES)}** ativos).\n"
                "Selecione um módulo abaixo para alternar o estado dele."
            ),
            color=get_system_color(),
        )
        embed.add_field(
            name="Módulos Disponíveis", value="\n".join(lines), inline=False
        )
    elif category == "presence":
        presence_enabled = get_module_state_from_config(config, "presence")
        total_members = await PresenceMember.filter(guild_id=guild.id).count()
        total_records = await PresenceRecord.filter(member__guild_id=guild.id).count()
        staff_count = await StaffMember.filter(guild_id=guild.id, active=True).count()
        linked_count = await RobloxLink.filter(guild_id=guild.id, verified=True).count()
        embed = discord.Embed(
            title=f"⏰ Sistema de Presença & Bate-Ponto Roblox | {guild.name}",
            description=(
                "Configure o ponto diário (`!ponto` / `!checkin`), o cargo especial "
                "e o **Sistema de Staff e Bate-Ponto integrado ao Roblox**."
            ),
            color=get_system_color(),
        )
        embed.add_field(
            name="Configurações Atuais (Ponto)",
            value=(
                f"**Módulo de Presença:** {_fmt_toggle(presence_enabled)}\n"
                f"📍 **Canal de Ponto:** {_fmt_id(getattr(config, 'presence_channel_id', None), '#')}\n"
                f"✨ **Cargo Especial (Isento):** {_fmt_id(getattr(config, 'presence_special_role_id', None), '@&')}\n"
                f"👥 **Membros Registrados:** `{total_members}` | 📝 **Registros:** `{total_records}`"
            ),
            inline=False,
        )
        rblx_cog = bot.get_cog("RobloxTimesheet") if bot is not None else None
        webhook_on = bool(getattr(rblx_cog, "webhook_active", False))
        webhook_port = getattr(rblx_cog, "webhook_port", 8765)
        has_place = bool(getattr(config, "roblox_place_id", None))
        has_log = bool(getattr(config, "roblox_entry_log_channel_id", None))
        has_secret = bool((getattr(config, "roblox_api_secret", None) or "").strip())
        if presence_enabled and webhook_on and has_place and has_log and has_secret:
            prod_status = f"🟢 Ativa em Produção (porta `{webhook_port}`)"
        else:
            missing = []
            if not presence_enabled:
                missing.append("Módulo Presença")
            if not has_place:
                missing.append("PlaceId")
            if not has_log:
                missing.append("Canal de Logs")
            if not has_secret:
                missing.append("API Secret")
            if not webhook_on:
                missing.append("Webhook offline")
            prod_status = f"⚠️ Aguardando config: {', '.join(missing)}"

        embed.add_field(
            name="🎮 Sistema de Staff e Bate-Ponto Roblox",
            value=(
                f"🪪 **Canal do Painel:** {_fmt_id(getattr(config, 'timesheet_panel_channel_id', None), '#')}\n"
                f"📁 **Canal de Logs do Ponto:** {_fmt_id(getattr(config, 'roblox_entry_log_channel_id', None), '#')}\n"
                f"👥 **Staff Cadastrados:** `{staff_count}` | 🎮 **Contas Roblox Vinculadas:** `{linked_count}`\n"
                f"🎭 **Cargo atribuído ao registrar Staff:** {_fmt_id(getattr(config, 'staff_assigned_role_id', None), '@&')}\n"
                f"🗺️ **Mapa:** `{(getattr(config, 'roblox_map_name', None) or 'Não definido')}` (`PlaceId: {getattr(config, 'roblox_place_id', None) or '—'}`) | "
                f"⏱️ **Tolerância:** `{getattr(config, 'roblox_tolerance_seconds', 120)}s`\n"
                f"⚡ **Automação em Produção:** {prod_status}"
            ),
            inline=False,
        )
    elif category == "presence_ts_config":
        p_col = getattr(config, "timesheet_panel_color", None) or DEFAULT_TS_PANEL_COLOR
        p_title = (
            getattr(config, "timesheet_panel_title", None) or ""
        ).strip() or DEFAULT_TS_PANEL_TITLE
        place_id = getattr(config, "roblox_place_id", None)
        map_name = (
            getattr(config, "roblox_map_name", None) or ""
        ).strip() or "Não definido"
        api_secret = (getattr(config, "roblox_api_secret", None) or "").strip()
        secret_status = (
            f"`••••{api_secret[-4:]}` (Configurada)"
            if len(api_secret) >= 4
            else ("Configurada" if api_secret else "Não gerada")
        )
        channels_text = "\n".join(
            f"{emoji} **{label}:** {_fmt_id(getattr(config, attr, None), '#')}"
            for label, attr, emoji in TIMESHEET_CHANNEL_ITEMS
        )
        embed = discord.Embed(
            title=f"⚙️ Presença • Configurar Bate-Ponto Roblox | {guild.name}",
            description="Configure os 3 canais independentes (Painel, Novos Staff e Logs unificados), o cargo atribuído ao registrar Staff, a Place/API e o visual do Container V2.",
            color=get_system_color(),
        )
        embed.add_field(name="Canais Independentes", value=channels_text, inline=False)
        embed.add_field(
            name="Painel e Cargo de Registro",
            value=(
                f"📌 **Título:** `{p_title}`\n"
                f"🎨 **Cor de Destaque (Container):** `#{p_col:06X}`\n"
                f"🎭 **Cargo atribuído ao registrar Staff:** {_fmt_id(getattr(config, 'staff_assigned_role_id', None), '@&')} *(vazio = nenhum)*"
            ),
            inline=False,
        )
        embed.add_field(
            name="🌐 Integração Place / API Roblox",
            value=(
                f"🗺️ **Nome do Mapa:** `{map_name}`\n"
                f"🆔 **Mapa Monitorado (PlaceId):** `{place_id if place_id else 'Não definido'}`\n"
                f"⏱️ **Tolerância:** `{getattr(config, 'roblox_tolerance_seconds', 120)}s`\n"
                f"🔑 **API Secret:** {secret_status}"
            ),
            inline=False,
        )
    elif category == "system_logs":
        health_cog = bot.get_cog("SystemHealth") if bot is not None else None
        report = getattr(health_cog, "latest_report", None)
        history = list(getattr(health_cog, "history", []))
        progress = getattr(health_cog, "current_progress", None)
        tz = await get_guild_timezone(guild.id)

        if progress:
            status_color = discord.Color.gold()
            details_block = f"🔄 **Verificação em andamento:**\n{progress}"
        elif report is not None:
            status_color = (
                discord.Color.green() if report.all_ok else discord.Color.red()
            )
            checked_str = report.checked_at.astimezone(tz).strftime("%d/%m/%Y %H:%M:%S")
            summary_line = (
                "🟢 **Status Geral:** Todos os sistemas operacionais"
                if report.all_ok
                else "🔴 **Status Geral:** Falha detectada em um ou mais serviços"
            )
            details_block = (
                f"{summary_line}\n🕒 **Última verificação (`/setup`):** `{checked_str}`\n\n"
                + "\n".join(report.details)
            )
        else:
            status_color = discord.Color.orange()
            details_block = "⏳ Aguardando a primeira verificação do sistema pela cog `SystemHealth`."

        embed = discord.Embed(
            title=f"📜 Logs do Sistema | {guild.name}",
            description="Relatórios detalhados das verificações de banco de dados, APIs e cogs ativas.",
            color=status_color,
        )
        embed.add_field(
            name="🧪 Último Relatório Detalhado", value=details_block, inline=False
        )

        if history:
            hist_lines = []
            for item in history[:8]:
                ts = item.checked_at.astimezone(tz).strftime("%H:%M:%S")
                badge = "🟢 OK" if item.all_ok else "🔴 FALHA"
                hist_lines.append(f"`{ts}` — {badge}")
            embed.add_field(
                name="🗂️ Histórico Recente",
                value="\n".join(hist_lines),
                inline=False,
            )
        embed.set_footer(text=f"{guild.name} • Logs do Sistema")
    elif category == "personalization":
        cfg = get_presence_settings()
        act_label = ACTIVITY_LABELS.get(cfg["activity_type"], cfg["activity_type"])
        st_label = STATUS_LABELS.get(cfg["status_type"], cfg["status_type"])
        phrases_preview = "\n".join(
            f"`{i}.` {p}" for i, p in enumerate(cfg["phrases"][:6], start=1)
        )
        sys_color = get_system_color()
        embed = discord.Embed(
            title=f"🎨 Personalização | {guild.name}",
            description=(
                "Personalize a **Cor do Sistema** (aplicada aos painéis gerais sem cor própria) "
                "e as frases de **Status / Transmitindo** do bot.\n"
                "*(Set de Equipes, Staff, Tickets, Boas-vindas e Sugestões mantêm suas cores próprias.)*"
            ),
            color=sys_color,
        )
        embed.add_field(
            name="🎨 Cor do Sistema",
            value=f"`#{sys_color:06X}`",
            inline=False,
        )
        embed.add_field(
            name="🤖 Status e Atividade do Bot",
            value=(
                f"**Status:** {st_label}\n"
                f"**Atividade:** {act_label}\n"
                f"**Frases:**\n{phrases_preview}"
            ),
            inline=False,
        )
    elif category == "multibot":
        manager = getattr(bot, "multibot_manager", None) if bot is not None else None
        sys_color = get_system_color()
        primary_user = str(bot.user) if bot and bot.user else "Desconhecido"
        primary_id = bot.user.id if bot and bot.user else "—"
        primary_guilds = len(bot.guilds) if bot else 0
        embed = discord.Embed(
            title=f"🤖 Multi-Bot & Servidores | {guild.name}",
            description=(
                "Painel exclusivo do **dono do bot** na instância **Principal (Matriz)**.\n"
                "Cadastre tokens de bots secundários (com isolamento total de dados), "
                "ligue/desligue/reinicie/remova instâncias, gerencie servidores e atualize o ModBot."
            ),
            color=sys_color,
        )
        embed.add_field(
            name="👑 Bot Principal (Matriz)",
            value=(
                f"🟢 **Online** • `{primary_user}` (`{primary_id}`)\n"
                f"🌐 **Servidores:** `{primary_guilds}`"
            ),
            inline=False,
        )
        instances = manager.list_instances() if manager is not None else []
        if instances:
            inst_lines: list[str] = []
            for managed in instances[:15]:
                if manager is not None:
                    manager.sync_instance_runtime(managed)
                cfg = managed.config
                setup_badge = (
                    manager.get_instance_setup_badge(cfg.instance_id)
                    if manager is not None
                    else "⚠️ Não configurado"
                )
                if managed.status == "online":
                    badge = "🟢"
                    g_count = (
                        len(manager.get_all_servers(cfg.instance_id)) if manager else 0
                    )
                    user_txt = f"`{cfg.bot_username or 'Bot'}`"
                    detail = f"Online • {user_txt} • `{g_count}` serv. • {setup_badge}"
                elif managed.status == "starting":
                    badge = "🟡"
                    detail = f"Iniciando... • {setup_badge}"
                elif managed.status == "error":
                    badge = "❌"
                    detail = f"Erro: `{(managed.last_error or 'Desconhecido')[:45]}` • {setup_badge}"
                else:
                    badge = "🔴"
                    detail = f"Offline • {setup_badge}"
                inst_lines.append(
                    f"{badge} **{cfg.name}** (`{cfg.instance_id}`) — {detail}"
                )
            if len(instances) > 15:
                inst_lines.append(f"*...e mais `{len(instances) - 15}` instância(s).*")
            inst_block = "\n".join(inst_lines)
        else:
            inst_block = "*Nenhuma instância secundária cadastrada.*"
        embed.add_field(
            name=f"🧩 Instâncias Secundárias ({len(instances)})",
            value=inst_block,
            inline=False,
        )
        total_all_guilds = (
            len(manager.get_all_servers("all"))
            if manager is not None
            else primary_guilds
        )
        embed.add_field(
            name="🌐 Alcance Consolidado",
            value=f"Total de conexões em servidores (Matriz + Filhas): `{total_all_guilds}`",
            inline=False,
        )
    else:
        runtime = get_runtime_settings(guild.id)
        cats = runtime.get("ticket_categories", {})
        options = get_ticket_options(guild.id)
        cat_lines = [
            f"{(opt.get('emoji') or '🎫')} **{opt['label']}:** {_fmt_id(cats.get(opt['value']), '#')}"
            for opt in options
        ]
        panel_color = get_ticket_panel_color(guild.id)
        txt_status = (
            "Personalizado"
            if get_ticket_panel_desc(guild.id) != DEFAULT_PANEL_DESC
            else "Padrão"
        )
        img_status = "Configurada" if runtime.get("image_url") else "Nenhuma"
        embed = discord.Embed(
            title=f"🎫 Sistema de Tickets | {guild.name}",
            description="Gerencie categorias por botão, cargo de suporte, texto central, visual e botões do painel.",
            color=panel_color,
        )
        embed.add_field(
            name="Categorias por Botão de Ticket",
            value="\n".join(cat_lines),
            inline=False,
        )
        embed.add_field(
            name="Cargo e Visual do Painel",
            value=(
                f"🎧 **Cargo de Suporte:** {_fmt_id(getattr(config, 'ticket_support_role_id', None), '@&')}\n"
                f"🎨 **Cor / Texto Central:** `#{panel_color:06X}` • `{txt_status}`\n"
                f"🖼️ **Imagem:** `{img_status}`"
            ),
            inline=False,
        )

    embed.set_footer(text="Acesso Restrito • Consola do Administrador")
    return embed


async def build_multibot_server_embeds(
    bot: commands.Bot,
    server_filter: str = "all",
    page: int = 0,
) -> tuple[list[discord.Embed], int, int, list[object]]:
    """Constrói os embeds paginados (4 servidores por página) com ícone à direita."""
    manager = getattr(bot, "multibot_manager", None)
    sys_color = get_system_color()
    all_servers = (
        await manager.get_all_servers_with_status(server_filter)
        if manager is not None
        else []
    )
    per_page = 4
    total_pages = max(1, (len(all_servers) + per_page - 1) // per_page)
    safe_page = max(0, min(page, total_pages - 1))
    page_items = all_servers[safe_page * per_page : (safe_page + 1) * per_page]

    header = discord.Embed(
        title="🌐 Controle de Servidores | Multi-Bot",
        description=(
            f"Página **{safe_page + 1}/{total_pages}** • "
            f"Servidores encontrados: **{len(all_servers)}**"
        ),
        color=sys_color,
    )
    header.set_footer(
        text="Use os botões Sair 1–4 para remover o bot do servidor correspondente."
    )
    embeds: list[discord.Embed] = [header]

    if not page_items:
        embeds.append(
            discord.Embed(
                title="Nenhum servidor encontrado",
                description="Nenhuma instância conectada possui servidores neste filtro.",
                color=sys_color,
            )
        )
        return embeds, safe_page, total_pages, []

    for idx, srv in enumerate(page_items, start=1):
        owner_txt = (
            f"<@{srv.owner_id}> (`{srv.owner_id}`)"
            if srv.owner_id is not None
            else "Desconhecido"
        )
        if srv.joined_at:
            try:
                dt = datetime.fromisoformat(srv.joined_at)
                joined_txt = (
                    f"{dt.strftime('%d/%m/%Y %H:%M')} (<t:{int(dt.timestamp())}:R>)"
                )
            except Exception:
                joined_txt = "Desconhecida"
        else:
            joined_txt = "Desconhecida"

        status_txt = (
            "🟢 **Configurado**"
            if srv.configured
            else "⚠️ **Não configurado** (execute `/setup`)"
        )

        srv_embed = discord.Embed(
            title=f"{idx}. {srv.name}",
            description=(
                f"🆔 **ID:** `{srv.guild_id}`\n"
                f"👥 **Membros:** `{srv.member_count}`\n"
                f"👑 **Proprietário:** {owner_txt}\n"
                f"📅 **Entrada do Bot:** {joined_txt}\n"
                f"🤖 **Instância:** `{srv.instance_label}`\n"
                f"⚙️ **Status:** {status_txt}"
            ),
            color=sys_color,
        )
        if srv.icon_url:
            srv_embed.set_thumbnail(url=srv.icon_url)
        embeds.append(srv_embed)

    return embeds, safe_page, total_pages, page_items


class TeamConfigModal(discord.ui.Modal):
    def __init__(
        self,
        parent_view: "ManagementPanelView",
        role_id: int,
        current_name: str = "",
        current_desc: str = "",
        is_edit: bool = False,
    ) -> None:
        super().__init__(title="Editar Equipe" if is_edit else "Cadastrar Equipe")
        self.parent_view = parent_view
        self.role_id = role_id
        self.name_input = discord.ui.TextInput(
            label="Nome da Equipe",
            placeholder="Ex: Equipe Alfa",
            default=current_name,
            max_length=80,
            required=True,
        )
        self.desc_input = discord.ui.TextInput(
            label="Descrição no menu (opcional)",
            placeholder="Ex: Responsável por eventos e suporte",
            default=current_desc,
            max_length=100,
            required=False,
        )
        self.add_item(self.name_input)
        self.add_item(self.desc_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        await interaction.response.defer()
        upsert_team(
            interaction.guild.id,
            self.role_id,
            str(self.name_input.value),
            str(self.desc_input.value or ""),
        )
        await self.parent_view._refresh_category(interaction, "team_set")


class BatchTeamRoleView(discord.ui.View):
    """Subtela para cadastrar vários cargos como equipes de uma só vez."""

    def __init__(self, parent_view: "ManagementPanelView") -> None:
        super().__init__(timeout=180)
        self.parent_view = parent_view
        role_select = discord.ui.RoleSelect(
            placeholder="Selecione vários cargos para cadastrar como equipes...",
            min_values=1,
            max_values=25,
            row=0,
        )
        role_select.callback = self.on_batch_select
        self.add_item(role_select)

    async def on_batch_select(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild:
            return
        await interaction.response.defer()
        role_ids = [int(v) for v in interaction.data["values"]]  # type: ignore[index]
        roles = [
            r for rid in role_ids if (r := interaction.guild.get_role(rid)) is not None
        ]
        if roles:
            upsert_teams_batch(interaction.guild.id, roles)
        await self.parent_view._refresh_category(interaction, "team_set")

    @discord.ui.button(
        label="Voltar", style=discord.ButtonStyle.secondary, emoji="⬅️", row=1
    )
    async def go_back(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "personalization")


class SystemColorModal(discord.ui.Modal, title="Cor do Sistema (Painéis Gerais)"):
    color_input = discord.ui.TextInput(
        label="Cor do Sistema (HEX)",
        placeholder="Ex: #5865F2 ou 5865F2",
        required=True,
        max_length=12,
    )

    def __init__(self, parent_view: "ManagementPanelView") -> None:
        super().__init__()
        self.parent_view = parent_view
        self.color_input.default = f"#{get_system_color():06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        cleaned = str(self.color_input.value).strip().lstrip("#")
        try:
            parsed = int(cleaned, 16) if len(cleaned) == 6 else -1
        except ValueError:
            parsed = -1
        if not (0 <= parsed <= 0xFFFFFF):
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um HEX como `#5865F2`.", ephemeral=True
            )
        save_system_color(parsed)
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "personalization")


class BotPresenceModal(
    discord.ui.Modal, title="Editar Frases de Status / Transmitindo"
):
    phrases_input = discord.ui.TextInput(
        label="Frases (1 por linha)",
        placeholder="Use {membros} e {servidor} se quiser...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1500,
    )

    def __init__(self, parent_view: "ManagementPanelView") -> None:
        super().__init__()
        self.parent_view = parent_view
        cfg = get_presence_settings()
        self.phrases_input.default = "\n".join(cfg["phrases"])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        lines = [
            ln.strip()
            for ln in str(self.phrases_input.value).splitlines()
            if ln.strip()
        ]
        if not lines:
            return await interaction.response.send_message(
                "⚠️ Informe pelo menos uma frase.", ephemeral=True
            )
        save_presence_settings(phrases=lines)
        if hasattr(self.parent_view.bot, "rotate_presence"):
            await self.parent_view.bot.rotate_presence()  # type: ignore[attr-defined]
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "personalization")


class TeamSetColorModal(discord.ui.Modal, title="Editar Cor do Painel — Set Equipes"):
    color_input = discord.ui.TextInput(
        label="Cor do Painel (HEX)",
        placeholder="Ex: #FEE75C ou FEE75C",
        required=True,
        max_length=12,
    )

    def __init__(
        self,
        parent_view: "ManagementPanelView",
        guild_id: int,
        return_category: str = "team_set",
    ) -> None:
        super().__init__()
        self.parent_view = parent_view
        self.return_category = return_category
        color, _, _ = get_team_panel_visual(guild_id)
        self.color_input.default = f"#{color:06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        cleaned = str(self.color_input.value).strip().lstrip("#")
        try:
            parsed = int(cleaned, 16) if len(cleaned) == 6 else -1
        except ValueError:
            parsed = -1
        if not (0 <= parsed <= 0xFFFFFF):
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um HEX como `#FEE75C`.", ephemeral=True
            )
        _, title, text = get_team_panel_visual(interaction.guild.id)
        set_team_panel_visual(
            interaction.guild.id,
            panel_color=parsed,
            panel_title=title,
            panel_text=text,
        )
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, self.return_category)


class TeamSetVisualModal(discord.ui.Modal, title="Personalizar Painel — Set Equipes"):
    color_input = discord.ui.TextInput(
        label="Cor do Painel (HEX)",
        placeholder="Ex: #FEE75C ou FEE75C",
        required=True,
        max_length=12,
    )
    title_input = discord.ui.TextInput(
        label="Título do Painel",
        placeholder="Ex: 🏷️ Set de Equipes",
        required=True,
        max_length=120,
    )
    text_input = discord.ui.TextInput(
        label="Texto Central do Painel",
        placeholder="Digite o texto central exibido no painel...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=2000,
    )

    def __init__(self, parent_view: "ManagementPanelView", guild_id: int) -> None:
        super().__init__()
        self.parent_view = parent_view
        color, title, text = get_team_panel_visual(guild_id)
        self.color_input.default = f"#{color:06X}"
        self.title_input.default = title
        self.text_input.default = text

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        cleaned = str(self.color_input.value).strip().lstrip("#")
        try:
            parsed = int(cleaned, 16) if len(cleaned) == 6 else -1
        except ValueError:
            parsed = -1
        if not (0 <= parsed <= 0xFFFFFF):
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um HEX como `#FEE75C`.", ephemeral=True
            )
        set_team_panel_visual(
            interaction.guild.id,
            panel_color=parsed,
            panel_title=str(self.title_input.value),
            panel_text=str(self.text_input.value),
        )
        await interaction.response.defer()
        await self.parent_view._refresh_category(interaction, "personalization")


class StaffApprovedRoleView(discord.ui.View):
    def __init__(
        self, parent_view: "ManagementPanelView", panel_interaction: discord.Interaction
    ) -> None:
        super().__init__(timeout=120)
        self.parent_view = parent_view
        self.panel_interaction = panel_interaction
        role_select = discord.ui.RoleSelect(
            placeholder="Selecione o Cargo entregue ao Aprovado...",
            min_values=1,
            max_values=1,
        )
        role_select.callback = self.on_role_select
        self.add_item(role_select)

    async def on_role_select(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        guild = interaction.guild
        assert guild is not None
        set_staff_approved_role_id(guild.id, role_id)
        try:
            await self.panel_interaction.edit_original_response(
                embed=await build_category_embed(guild, "staff"),
                view=self.parent_view,
            )
        except discord.HTTPException:
            pass
        await interaction.edit_original_response(
            content=f"✅ **Cargo do Aprovado** definido para <@&{role_id}>!",
            view=None,
        )


class TimesheetPanelVisualModal(
    discord.ui.Modal, title="Personalizar Painel de Bate-Ponto"
):
    """Permite editar título, descrição, instruções e cor lateral do painel principal."""

    title_input = discord.ui.TextInput(
        label="Título do Painel",
        required=True,
        max_length=256,
    )
    desc_input = discord.ui.TextInput(
        label="Descrição do Painel",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000,
    )
    instructions_input = discord.ui.TextInput(
        label="Instruções Numeradas",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1000,
    )
    color_input = discord.ui.TextInput(
        label="Cor Lateral do Embed (HEX)",
        placeholder="Ex: #3498DB",
        required=True,
        max_length=12,
    )

    def __init__(
        self,
        parent_view: "ManagementPanelView",
        title: str,
        desc: str,
        instructions: str,
        color: int,
    ) -> None:
        super().__init__()
        self.parent_view = parent_view
        self.title_input.default = title
        self.desc_input.default = desc
        self.instructions_input.default = instructions
        self.color_input.default = f"#{color:06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild:
            return
        parsed_color = _parse_color_input(self.color_input.value)
        if parsed_color is None:
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use formato HEX como `#3498DB`.",
                ephemeral=True,
            )
        await update_guild_config(
            interaction.guild.id,
            timesheet_panel_title=self.title_input.value.strip(),
            timesheet_panel_desc=self.desc_input.value.strip(),
            timesheet_panel_instructions=self.instructions_input.value.strip(),
            timesheet_panel_color=parsed_color,
        )
        await interaction.response.edit_message(
            embed=await build_category_embed(interaction.guild, "presence_ts_config"),
            view=self.parent_view,
        )


class RobloxPontoConfigModal(
    discord.ui.Modal, title="Configurar Mapa e Tolerância (Ponto)"
):
    """Configura mapa_monitorado_id (PlaceId ou link), nome do mapa e tempo_tolerancia_segundos."""

    map_name_input = discord.ui.TextInput(
        label="Nome do Mapa",
        placeholder="Ex: Cidade Principal",
        required=False,
        max_length=128,
    )
    place_id_input = discord.ui.TextInput(
        label="Link do Mapa ou PlaceId",
        placeholder="Ex: https://www.roblox.com/games/137816842643621/... ou 137816842643621",
        required=False,
        max_length=256,
    )
    tolerance_input = discord.ui.TextInput(
        label="Tempo de Tolerância (segundos)",
        placeholder="Ex: 120",
        required=False,
        max_length=6,
    )

    def __init__(
        self,
        parent_view: "ManagementPanelView",
        map_name: str,
        place_id: int | None,
        tolerance_seconds: int,
        return_category: str = "presence_ts_config",
    ) -> None:
        super().__init__()
        self.parent_view = parent_view
        self.return_category = return_category
        self.map_name_input.default = map_name
        self.place_id_input.default = str(place_id) if place_id else ""
        self.tolerance_input.default = str(tolerance_seconds)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild:
            return

        raw_place = self.place_id_input.value.strip()
        parsed_place_id: int | None = None
        if raw_place:
            parsed_place_id = parse_roblox_place_id(raw_place)
            if parsed_place_id is None:
                await interaction.response.send_message(
                    "⚠️ `mapa_monitorado_id` inválido. Informe um `PlaceId` numérico ou link do Roblox.",
                    ephemeral=True,
                )
                return

        raw_tol = self.tolerance_input.value.strip()
        tolerance_seconds = 120
        if raw_tol:
            if not raw_tol.isdigit() or int(raw_tol) < 10:
                await interaction.response.send_message(
                    "⚠️ `tempo_tolerancia_segundos` inválido. Informe um inteiro `>= 10`.",
                    ephemeral=True,
                )
                return
            tolerance_seconds = int(raw_tol)

        raw_map = self.map_name_input.value.strip() or None
        await update_guild_config(
            interaction.guild.id,
            roblox_map_name=raw_map,
            roblox_place_id=parsed_place_id,
            roblox_tolerance_seconds=tolerance_seconds,
        )
        await interaction.response.edit_message(
            embed=await build_category_embed(
                interaction.guild,
                self.return_category,
                bot=self.parent_view.bot,
            ),
            view=self.parent_view,
        )
        await interaction.followup.send(
            f"✅ Salvo para esta guilda: `mapa_monitorado_id={parsed_place_id or '—'}`, "
            f"`tempo_tolerancia_segundos={tolerance_seconds}s`.",
            ephemeral=True,
        )


class VisualSettingsModal(discord.ui.Modal):
    """Modal para editar cor do embed e imagem de Entrada ou Saída de forma independente."""

    color_input = discord.ui.TextInput(
        label="Cor do Embed (HEX)",
        placeholder="Ex: #09FF00 ou 09FF00",
        required=True,
        max_length=12,
    )
    image_input = discord.ui.TextInput(
        label="URL da Imagem (deixe vazio para remover)",
        placeholder="https://... (ou vazio)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=500,
    )

    def __init__(
        self,
        parent_view: "ManagementPanelView",
        kind: str,
        current_color: int,
        current_image: str,
    ) -> None:
        title = (
            "Editar Visual de Entrada"
            if kind == "welcome"
            else "Editar Visual de Saída"
        )
        super().__init__(title=title)
        self.parent_view = parent_view
        self.kind = kind
        self.color_input.default = f"#{current_color:06X}"
        self.image_input.default = current_image

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_interaction(interaction):
            return
        if not interaction.guild:
            return

        parsed_color = _parse_color_input(self.color_input.value)
        if parsed_color is None:
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um valor hexadecimal como `#09FF00` ou `09FF00`.",
                ephemeral=True,
            )

        image_url = (self.image_input.value or "").strip()
        if image_url and not (
            image_url.startswith("https://") or image_url.startswith("http://")
        ):
            return await interaction.response.send_message(
                "⚠️ A URL da imagem deve começar com `https://` ou `http://` (ou ficar vazia).",
                ephemeral=True,
            )

        await save_visual_settings(
            interaction.guild.id,
            self.kind,
            color=parsed_color,
            image_url=image_url,
        )
        _invalidate_protection_cache(self.parent_view.bot, interaction.guild.id)

        await interaction.response.edit_message(
            embed=await build_category_embed(interaction.guild, "channels"),
            view=self.parent_view,
        )


class AddInstanceTokenModal(
    discord.ui.Modal, title="Cadastrar Novo Token (Bot Secundário)"
):
    name_input = discord.ui.TextInput(
        label="Nome da Instância",
        placeholder="Ex: ModBot Servidor 2",
        max_length=48,
        required=True,
    )
    token_input = discord.ui.TextInput(
        label="Token do Bot Discord",
        placeholder="Cole aqui o token do bot secundário...",
        style=discord.TextStyle.short,
        max_length=200,
        required=True,
    )
    auto_start_input = discord.ui.TextInput(
        label="Ligar imediatamente após cadastrar? (sim/não)",
        default="sim",
        max_length=10,
        required=False,
    )

    def __init__(self, parent_view: "ManagementPanelView") -> None:
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.parent_view._validate_multibot_interaction(interaction):
            return
        manager = getattr(self.parent_view.bot, "multibot_manager", None)
        if manager is None:
            await interaction.response.send_message(
                "❌ Gerenciador Multi-Bot disponível apenas na instância principal (Matriz).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        auto_raw = (self.auto_start_input.value or "sim").strip().lower()
        auto_start = auto_raw not in ("nao", "não", "n", "no", "false", "0")

        async def _progress(pct: int, text: str) -> None:
            await self.parent_view._show_progress_embed(
                interaction,
                "➕ Cadastrando Novo Token",
                pct,
                text,
            )

        ok, msg, managed = await manager.add_instance(
            self.name_input.value,
            self.token_input.value,
            auto_start=auto_start,
            on_progress=_progress,
        )
        if managed is not None:
            self.parent_view.selected_instance_id = managed.config.instance_id
        self.parent_view.set_category_view("multibot")
        await self.parent_view._refresh_category(interaction, "multibot")
        await interaction.followup.send(msg, ephemeral=True)


class ManagementPanelView(discord.ui.View):
    def __init__(
        self,
        bot: commands.Bot,
        guild: discord.Guild,
        start_time: datetime,
        *,
        allow_multibot: bool = False,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.guild = guild
        self.start_time = start_time
        self.allow_multibot = allow_multibot and bool(getattr(bot, "is_primary", False))
        self.selected_channel_key: str | None = None
        self.selected_ticket_type: str | None = None
        self.selected_team_role_id: int | None = None
        self.selected_instance_id: str | None = None
        self.server_filter: str = "all"
        self.server_page: int = 0
        self.set_home_view()

    def _add_footer_buttons(self, row: int, *, include_back: bool = True) -> None:
        if include_back:
            back_btn = discord.ui.Button(
                label="Voltar", style=discord.ButtonStyle.secondary, emoji="⬅️", row=row
            )
            back_btn.callback = self.go_home
            self.add_item(back_btn)
        close_btn = discord.ui.Button(
            label="Fechar Console",
            style=discord.ButtonStyle.secondary,
            emoji="✖️",
            row=row,
        )
        close_btn.callback = self.close_console
        self.add_item(close_btn)

    def _add_button(
        self,
        label: str,
        callback,
        *,
        row: int,
        emoji: str,
        style: discord.ButtonStyle = discord.ButtonStyle.primary,
    ) -> None:
        btn = discord.ui.Button(label=label, style=style, emoji=emoji, row=row)
        btn.callback = callback
        self.add_item(btn)

    def set_home_view(self) -> None:
        self.clear_items()
        home_options = [
            discord.SelectOption(
                label="Módulos (Ativar / Desativar)",
                value="modules",
                description="Ativar ou desativar Segurança, Presença, Tickets, Boas-vindas, etc.",
                emoji="🧩",
            ),
            discord.SelectOption(
                label="Sistema de Presença (Ponto)",
                value="presence",
                description="Configurar canal de ponto, cargo isento e sincronizar histórico",
                emoji="⏰",
            ),
            discord.SelectOption(
                label="Canais e Logs",
                value="channels",
                description="Configurar canais de boas-vindas, saídas e logs de voz",
                emoji="📺",
            ),
            discord.SelectOption(
                label="Segurança e Cargos",
                value="security",
                description="Gerenciar Anti-Raid, Anti-Spam, canal de alerta e cargo Master",
                emoji="🛡️",
            ),
            discord.SelectOption(
                label="Sistema de Tickets",
                value="tickets",
                description="Configurar categorias por tipo, cargo de suporte e painel",
                emoji="🎫",
            ),
            discord.SelectOption(
                label="Recrutamento / Staff",
                value="staff",
                description="Configurar cargo, categoria, canais de respostas/resultados e validação",
                emoji="📋",
            ),
            discord.SelectOption(
                label="Set Equipe",
                value="team_set",
                description="Cadastrar equipes, vincular cargos e enviar painel de setagem",
                emoji="🏷️",
            ),
            discord.SelectOption(
                label="Personalização",
                value="personalization",
                description="Personalizar status/Transmitindo do bot e painéis sem configurador próprio",
                emoji="🎨",
            ),
            discord.SelectOption(
                label="Logs do Sistema",
                value="system_logs",
                description="Ver relatórios detalhados de DB, APIs e cogs ativas",
                emoji="📜",
            ),
        ]
        if self.allow_multibot and getattr(self.bot, "is_primary", False):
            home_options.append(
                discord.SelectOption(
                    label="Multi-Bot & Servidores",
                    value="multibot",
                    description="Tokens secundários, ligar/desligar instâncias, servidores e atualização",
                    emoji="🤖",
                )
            )

        cat_select = discord.ui.Select(
            placeholder="Selecione uma categoria administrativa...",
            min_values=1,
            max_values=1,
            options=home_options,
            row=0,
        )
        cat_select.callback = self.on_category_select
        self.add_item(cat_select)
        self._add_footer_buttons(row=1, include_back=False)

    def set_category_view(self, category: str) -> None:
        self.clear_items()
        if category == "channels":
            ch_type = discord.ui.Select(
                placeholder="Escolha qual canal deseja configurar...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=label, value=attr, emoji=emoji)
                    for label, attr, emoji in CHANNEL_ITEMS
                ],
                row=0,
            )
            ch_target = discord.ui.ChannelSelect(
                placeholder="Selecione o canal de texto...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=1,
            )
            ch_type.callback = self.on_channel_type_select
            ch_target.callback = self.on_target_channel_select
            self.add_item(ch_type)
            self.add_item(ch_target)
            self._add_button(
                "Visual Entrada (Cor/Imagem)",
                self.open_welcome_visual_modal,
                row=2,
                emoji="🎨",
            )
            self._add_button(
                "Visual Saída (Cor/Imagem)",
                self.open_leave_visual_modal,
                row=2,
                emoji="🖼️",
            )
            self._add_footer_buttons(row=3)
        elif category == "security":
            antiraid_channel = discord.ui.ChannelSelect(
                placeholder="Selecione o canal de alertas do Anti-Raid (bots)...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=0,
            )
            antiraid_channel.callback = self.on_antiraid_channel_select

            self.add_item(antiraid_channel)
            self._add_button(
                "Alternar Anti-Raid", self.toggle_antiraid, row=1, emoji="🛡️"
            )
            self._add_button(
                "Alternar Anti-Spam", self.toggle_antispam, row=1, emoji="🚫"
            )
            self._add_button(
                "Alternar Punição Anti-Raid",
                self.toggle_antiraid_punish,
                row=1,
                emoji="⚖️",
            )
            self._add_footer_buttons(row=2)
        elif category == "staff":
            form_cat = discord.ui.ChannelSelect(
                placeholder="Selecione a categoria para os formulários...",
                channel_types=[discord.ChannelType.category],
                min_values=1,
                max_values=1,
                row=0,
            )
            answers_channel = discord.ui.ChannelSelect(
                placeholder="Selecione o Canal de Respostas...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=1,
            )
            results_channel = discord.ui.ChannelSelect(
                placeholder="Selecione o Canal de Resultados...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=2,
            )
            form_cat.callback = self.on_staff_form_category_select
            answers_channel.callback = self.on_staff_answers_channel_select
            results_channel.callback = self.on_staff_results_channel_select
            self.add_item(form_cat)
            self.add_item(answers_channel)
            self.add_item(results_channel)
            self._add_button(
                "Cargo do Aprovado",
                self.open_staff_approved_role_select,
                row=3,
                emoji="🎖️",
            )
            self._add_button(
                "Alternar Validação Roblox", self.toggle_staff_roblox, row=3, emoji="🎮"
            )
            self._add_button(
                "Texto e Cor", self.open_staff_visual_modal, row=4, emoji="🎨"
            )
            self._add_button(
                "Perguntas", self.open_staff_questions_view, row=4, emoji="❓"
            )
            self._add_footer_buttons(row=4)
        elif category == "tickets":
            ticket_type = discord.ui.Select(
                placeholder="1. Escolha o botão/tipo de ticket...",
                min_values=1,
                max_values=1,
                options=build_ticket_select_options(self.guild.id),
                row=0,
            )
            ticket_cat = discord.ui.ChannelSelect(
                placeholder="2. Selecione a categoria deste ticket...",
                channel_types=[discord.ChannelType.category],
                min_values=1,
                max_values=1,
                row=1,
            )
            support_role = discord.ui.RoleSelect(
                placeholder="Selecione o Cargo de Suporte...",
                min_values=1,
                max_values=1,
                row=2,
            )
            ticket_type.callback = self.on_ticket_type_select
            ticket_cat.callback = self.on_ticket_category_select
            support_role.callback = self.on_support_role_select
            self.add_item(ticket_type)
            self.add_item(ticket_cat)
            self.add_item(support_role)
            self._add_button(
                "Publicar Painel de Tickets",
                self.open_publish_panel_modal,
                row=3,
                emoji="📨",
                style=discord.ButtonStyle.success,
            )
            self._add_button(
                "Texto e Visual", self.open_ticket_visual_modal, row=3, emoji="🎨"
            )
            self._add_button(
                "Gerenciar Botões", self.open_ticket_options_view, row=3, emoji="🔘"
            )
            self._add_footer_buttons(row=4)
        elif category == "team_set":
            panel_channel = discord.ui.ChannelSelect(
                placeholder="Selecione o canal para enviar o painel de Set...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=0,
            )
            team_role = discord.ui.RoleSelect(
                placeholder="Selecione o cargo da equipe (para cadastrar, editar ou remover)...",
                min_values=1,
                max_values=1,
                row=1,
            )
            panel_channel.callback = self.on_team_panel_channel_select
            team_role.callback = self.on_team_role_select
            self.add_item(panel_channel)
            self.add_item(team_role)
            self._add_button(
                "Cadastrar Equipe", self.open_team_create_modal, row=2, emoji="➕"
            )
            self._add_button(
                "Cadastro em Lote", self.open_team_batch_view, row=2, emoji="📦"
            )
            self._add_button(
                "Editar Equipe", self.open_team_edit_modal, row=2, emoji="✏️"
            )
            self._add_button(
                "Remover Equipe",
                self.remove_selected_team,
                row=2,
                emoji="🗑️",
                style=discord.ButtonStyle.danger,
            )
            self._add_button(
                "Enviar Painel",
                self.send_team_panel,
                row=3,
                emoji="📨",
                style=discord.ButtonStyle.success,
            )
            self._add_footer_buttons(row=3)
        elif category == "personalization":
            act_sel = discord.ui.Select(
                placeholder="Selecione o tipo de atividade (Transmitindo, Jogando...)...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=lbl, value=key)
                    for key, lbl in ACTIVITY_LABELS.items()
                ],
                row=0,
            )
            st_sel = discord.ui.Select(
                placeholder="Selecione o status (Online, Ausente, Não Perturbe, Invisível)...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=lbl, value=key)
                    for key, lbl in STATUS_LABELS.items()
                ],
                row=1,
            )
            act_sel.callback = self.on_presence_activity_select
            st_sel.callback = self.on_presence_status_select
            self.add_item(act_sel)
            self.add_item(st_sel)
            self._add_button(
                "Cor do Sistema", self.open_system_color_modal, row=2, emoji="🎨"
            )
            self._add_button(
                "Editar Frases (Transmitindo)",
                self.open_presence_modal,
                row=2,
                emoji="✏️",
            )
            self._add_button(
                "Resetar ao Padrão",
                self.reset_presence_to_default,
                row=2,
                emoji="🔄",
                style=discord.ButtonStyle.danger,
            )
            self._add_footer_buttons(row=3)
        elif category == "modules":
            mod_select = discord.ui.Select(
                placeholder="Selecione um módulo para ativar/desativar...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(
                        label=mod.name,
                        value=mod.key,
                        description=mod.description[:100],
                        emoji=mod.emoji,
                    )
                    for mod in MODULES
                ],
                row=0,
            )
            mod_select.callback = self.on_module_toggle_select
            self.add_item(mod_select)
            self._add_button(
                "Ativar Todos",
                self.enable_all_modules,
                row=1,
                emoji="✅",
                style=discord.ButtonStyle.success,
            )
            self._add_button(
                "Desativar Todos",
                self.disable_all_modules,
                row=1,
                emoji="⛔",
                style=discord.ButtonStyle.danger,
            )
            self._add_footer_buttons(row=2)
        elif category == "presence":
            presence_channel = discord.ui.ChannelSelect(
                placeholder="Selecione o Canal de Ponto (!ponto)...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=0,
            )
            presence_role = discord.ui.RoleSelect(
                placeholder="Selecione o Cargo Especial / Isento de Ponto (opcional)...",
                min_values=1,
                max_values=1,
                row=1,
            )
            presence_channel.callback = self.on_presence_channel_select
            presence_role.callback = self.on_presence_special_role_select
            self.add_item(presence_channel)
            self.add_item(presence_role)
            self._add_button(
                "Alternar Módulo Presença",
                self.toggle_presence_module,
                row=2,
                emoji="⏰",
            )
            self._add_button(
                "Sincronizar Histórico",
                self.sync_presence_history,
                row=2,
                emoji="🔄",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Publicar / Atualizar Painel",
                self.publish_or_update_ts_panel,
                row=3,
                emoji="🪪",
                style=discord.ButtonStyle.success,
            )
            self._add_button(
                "Configurar Bate-Ponto Roblox",
                self.open_presence_ts_config,
                row=3,
                emoji="⚙️",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Mapa / Tolerância",
                self.open_roblox_ponto_config_modal,
                row=3,
                emoji="🗺️",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Script Roblox",
                self.show_roblox_webhook_snippet,
                row=3,
                emoji="📜",
                style=discord.ButtonStyle.secondary,
            )
            self._add_footer_buttons(row=4)
        elif category == "presence_ts_config":
            ts_ch_type = discord.ui.Select(
                placeholder="Escolha qual canal do Bate-Ponto deseja definir...",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label=label, value=attr, emoji=emoji)
                    for label, attr, emoji in TIMESHEET_CHANNEL_ITEMS
                ],
                row=0,
            )
            ts_ch_target = discord.ui.ChannelSelect(
                placeholder="Selecione o canal de texto para a opção acima...",
                channel_types=[discord.ChannelType.text],
                min_values=1,
                max_values=1,
                row=1,
            )
            ts_role = discord.ui.RoleSelect(
                placeholder="Cargo atribuído ao registrar Staff (opcional)...",
                min_values=1,
                max_values=1,
                row=2,
            )
            ts_ch_type.callback = self.on_ts_channel_type_select
            ts_ch_target.callback = self.on_ts_channel_target_select
            ts_role.callback = self.on_ts_role_select
            self.add_item(ts_ch_type)
            self.add_item(ts_ch_target)
            self.add_item(ts_role)
            self._add_button(
                "Editar Painel (Texto/Cor)",
                self.open_ts_panel_visual_modal,
                row=3,
                emoji="🎨",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Mapa / Tolerância",
                self.open_roblox_ponto_config_modal,
                row=3,
                emoji="🗺️",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Script/Endpoint",
                self.show_roblox_webhook_snippet,
                row=3,
                emoji="📜",
                style=discord.ButtonStyle.secondary,
            )
            self._add_button(
                "Limpar Cargo",
                self.clear_ts_role,
                row=3,
                emoji="🧹",
                style=discord.ButtonStyle.secondary,
            )
            self._add_button(
                "Voltar para Presença",
                self.back_to_presence,
                row=4,
                emoji="⬅️",
                style=discord.ButtonStyle.secondary,
            )
            close_btn = discord.ui.Button(
                label="Fechar", style=discord.ButtonStyle.danger, emoji="✖️", row=4
            )
            close_btn.callback = self.close_console
            self.add_item(close_btn)
        elif category == "system_logs":
            self._add_button(
                "Executar Verificação Agora",
                self.run_system_health_now,
                row=0,
                emoji="🔄",
                style=discord.ButtonStyle.primary,
            )
            self._add_footer_buttons(row=1, include_back=False)
        elif category == "multibot":
            if not (self.allow_multibot and getattr(self.bot, "is_primary", False)):
                self.set_home_view()
                return
            manager = getattr(self.bot, "multibot_manager", None)
            instances = manager.list_instances() if manager is not None else []
            if instances:
                inst_options = [
                    discord.SelectOption(
                        label=f"{m.config.name} ({m.config.instance_id})"[:100],
                        value=m.config.instance_id,
                        description=f"Status: {m.status} • {'Auto-boot' if m.config.enabled else 'Manual'}",
                        emoji="🟢"
                        if m.status == "online"
                        else (
                            "🟡"
                            if m.status == "starting"
                            else ("❌" if m.status == "error" else "🔴")
                        ),
                        default=(m.config.instance_id == self.selected_instance_id),
                    )
                    for m in instances[:25]
                ]
                inst_select = discord.ui.Select(
                    placeholder="Selecione uma instância secundária...",
                    min_values=1,
                    max_values=1,
                    options=inst_options,
                    row=0,
                )
            else:
                inst_select = discord.ui.Select(
                    placeholder="Nenhuma instância secundária cadastrada",
                    min_values=1,
                    max_values=1,
                    options=[
                        discord.SelectOption(
                            label="Nenhuma instância", value="__none__"
                        )
                    ],
                    disabled=True,
                    row=0,
                )
            inst_select.callback = self.on_multibot_instance_select
            self.add_item(inst_select)

            self._add_button(
                "Cadastrar Token",
                self.open_add_instance_modal,
                row=1,
                emoji="➕",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Ligar",
                self.start_selected_instance,
                row=1,
                emoji="▶️",
                style=discord.ButtonStyle.success,
            )
            self._add_button(
                "Desligar",
                self.stop_selected_instance,
                row=1,
                emoji="⏹️",
                style=discord.ButtonStyle.secondary,
            )
            self._add_button(
                "Reiniciar",
                self.restart_selected_instance,
                row=1,
                emoji="🔁",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Remover",
                self.remove_selected_instance,
                row=1,
                emoji="🗑️",
                style=discord.ButtonStyle.danger,
            )
            self._add_button(
                "Controle de Servidores",
                self.open_multibot_servers,
                row=2,
                emoji="🌐",
                style=discord.ButtonStyle.primary,
            )
            self._add_button(
                "Atualizar Bot",
                self.run_bot_update_now,
                row=2,
                emoji="🔄",
                style=discord.ButtonStyle.success,
            )
            self._add_footer_buttons(row=3)
        elif category == "multibot_servers":
            if not (self.allow_multibot and getattr(self.bot, "is_primary", False)):
                self.set_home_view()
                return
            manager = getattr(self.bot, "multibot_manager", None)
            filter_options = [
                discord.SelectOption(
                    label="Todas as Instâncias (Matriz + Filhas)",
                    value="all",
                    emoji="🌐",
                    default=(self.server_filter == "all"),
                ),
                discord.SelectOption(
                    label="Apenas Bot Principal (Matriz)",
                    value="primary",
                    emoji="👑",
                    default=(self.server_filter == "primary"),
                ),
            ]
            if manager is not None:
                for m in manager.list_instances()[:23]:
                    filter_options.append(
                        discord.SelectOption(
                            label=f"Filha: {m.config.name}"[:100],
                            value=m.config.instance_id,
                            emoji="🧩",
                            default=(self.server_filter == m.config.instance_id),
                        )
                    )
            filter_select = discord.ui.Select(
                placeholder="Filtrar servidores por instância...",
                min_values=1,
                max_values=1,
                options=filter_options,
                row=0,
            )
            filter_select.callback = self.on_server_filter_select
            self.add_item(filter_select)

            all_servers = (
                manager.get_all_servers(self.server_filter)
                if manager is not None
                else []
            )
            per_page = 4
            total_pages = max(1, (len(all_servers) + per_page - 1) // per_page)
            safe_page = max(0, min(self.server_page, total_pages - 1))
            page_items = all_servers[safe_page * per_page : (safe_page + 1) * per_page]
            self.server_page = safe_page

            # Row 1: Fileira de botões vermelhos numerados (Sair 1, Sair 2, Sair 3, Sair 4)
            leave_callbacks = [
                self.leave_server_1,
                self.leave_server_2,
                self.leave_server_3,
                self.leave_server_4,
            ]
            for slot_idx in range(4):
                btn = discord.ui.Button(
                    label=f"Sair {slot_idx + 1}",
                    style=discord.ButtonStyle.danger,
                    emoji="🚪",
                    row=1,
                    disabled=(slot_idx >= len(page_items)),
                )
                btn.callback = leave_callbacks[slot_idx]
                self.add_item(btn)

            # Row 2: Anterior, Atualizar (destaque azul/roxo), Próxima
            prev_btn = discord.ui.Button(
                label="Anterior",
                style=discord.ButtonStyle.secondary,
                emoji="⬅️",
                row=2,
                disabled=(safe_page <= 0),
            )
            prev_btn.callback = self.prev_server_page
            self.add_item(prev_btn)

            refresh_btn = discord.ui.Button(
                label="Atualizar",
                style=discord.ButtonStyle.primary,
                emoji="🔄",
                row=2,
            )
            refresh_btn.callback = self.refresh_multibot_servers
            self.add_item(refresh_btn)

            next_btn = discord.ui.Button(
                label="Próxima",
                style=discord.ButtonStyle.secondary,
                emoji="➡️",
                row=2,
                disabled=(safe_page >= total_pages - 1),
            )
            next_btn.callback = self.next_server_page
            self.add_item(next_btn)

            # Row 3: Voltar e Início
            back_btn = discord.ui.Button(
                label="Voltar",
                style=discord.ButtonStyle.secondary,
                emoji="⬅️",
                row=3,
            )
            back_btn.callback = self.back_to_multibot
            self.add_item(back_btn)

            home_btn = discord.ui.Button(
                label="Início",
                style=discord.ButtonStyle.secondary,
                emoji="🏠",
                row=3,
            )
            home_btn.callback = self.go_home_from_deferred
            self.add_item(home_btn)

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item[object],
    ) -> None:
        _log.exception(
            "Erro na interação do painel /gerenciamento (%s): %s",
            type(item).__name__,
            error,
        )
        msg = "❌ Ocorreu um erro ao processar esta ação. Tente abrir o `/gerenciamento` novamente."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def _defer_update(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer()

    async def _validate_interaction(self, interaction: discord.Interaction) -> bool:
        return bool(interaction.guild and await require_master(interaction))

    async def _validate_multibot_interaction(
        self, interaction: discord.Interaction
    ) -> bool:
        if not await self._validate_interaction(interaction):
            return False
        if not (
            self.allow_multibot
            and getattr(self.bot, "is_primary", False)
            and await is_bot_owner(self.bot, interaction.user)
        ):
            msg = "❌ Acesso restrito ao dono do bot na instância principal (Matriz)."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return False
        return True

    async def _show_progress_embed(
        self,
        interaction: discord.Interaction,
        title: str,
        percent: int,
        status_text: str,
    ) -> None:
        bar = build_progress_bar(percent)
        embed = discord.Embed(
            title=title,
            description=f"{bar}\n\n⏳ {status_text}",
            color=get_system_color(),
        )
        embed.set_footer(text="Multi-Bot & Servidores • Em andamento")
        try:
            await interaction.edit_original_response(embed=embed, view=None)
        except discord.HTTPException:
            pass

    async def _refresh_category(
        self, interaction: discord.Interaction, category: str
    ) -> None:
        if category == "multibot_servers":
            embeds, safe_page, _, _ = await build_multibot_server_embeds(
                self.bot,
                server_filter=self.server_filter,
                page=self.server_page,
            )
            self.server_page = safe_page
            if interaction.response.is_done():
                await interaction.edit_original_response(embeds=embeds, view=self)
            else:
                await interaction.response.edit_message(embeds=embeds, view=self)
            return

        embed = await build_category_embed(
            interaction.guild,  # type: ignore[arg-type]
            category,
            bot=self.bot,
            server_filter=self.server_filter,
        )
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, view=self)
        else:
            await interaction.response.edit_message(embed=embed, view=self)

    async def _save_and_refresh(
        self, interaction: discord.Interaction, category: str, **fields: object
    ) -> None:
        guild_id = interaction.guild.id  # type: ignore[union-attr]
        await update_guild_config(guild_id, **fields)
        _invalidate_protection_cache(self.bot, guild_id)
        await self._refresh_category(interaction, category)

    async def _toggle_field(
        self,
        interaction: discord.Interaction,
        attr: str,
        *,
        default: bool,
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        config = await get_guild_config(interaction.guild.id)  # type: ignore[union-attr]
        current = bool(getattr(config, attr, default))
        await self._save_and_refresh(interaction, "security", **{attr: not current})

    async def on_category_select(self, interaction: discord.Interaction) -> None:
        category = interaction.data["values"][0]  # type: ignore[index]
        if category in ("multibot", "multibot_servers"):
            await self._defer_update(interaction)
            if not await self._validate_multibot_interaction(interaction):
                return
        else:
            await self._defer_update(interaction)
            if not await self._validate_interaction(interaction):
                return
        self.set_category_view(category)
        await self._refresh_category(interaction, category)

    async def on_channel_type_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        self.selected_channel_key = interaction.data["values"][0]  # type: ignore[index]
        await interaction.response.send_message(
            "Agora escolha o **canal de texto** no menu abaixo.", ephemeral=True
        )

    async def on_target_channel_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if not self.selected_channel_key:
            return await interaction.response.send_message(
                "⚠️ Escolha primeiro o **tipo de canal** no menu acima.", ephemeral=True
            )
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        await self._save_and_refresh(
            interaction, "channels", **{self.selected_channel_key: channel_id}
        )

    async def open_welcome_visual_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        config = await get_guild_config(interaction.guild.id)  # type: ignore[union-attr]
        current_color, current_image = get_visual_settings(
            interaction.guild.id, config, "welcome"
        )  # type: ignore[union-attr]
        await interaction.response.send_modal(
            VisualSettingsModal(self, "welcome", current_color, current_image)
        )

    async def open_leave_visual_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        config = await get_guild_config(interaction.guild.id)  # type: ignore[union-attr]
        current_color, current_image = get_visual_settings(
            interaction.guild.id, config, "leave"
        )  # type: ignore[union-attr]
        await interaction.response.send_modal(
            VisualSettingsModal(self, "leave", current_color, current_image)
        )

    async def on_antiraid_channel_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        await self._save_and_refresh(
            interaction, "security", antiraid_channel_id=channel_id
        )

    async def toggle_antiraid(self, interaction: discord.Interaction) -> None:
        await self._toggle_field(interaction, "raid_protection_enabled", default=True)

    async def toggle_antispam(self, interaction: discord.Interaction) -> None:
        await self._toggle_field(interaction, "anti_spam_enabled", default=True)

    async def toggle_antiraid_punish(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        config = await get_guild_config(interaction.guild.id)  # type: ignore[union-attr]
        current = getattr(config, "antiraid_punish_mode", "strip_roles")
        new_mode = "kick_only" if current == "strip_roles" else "strip_roles"
        await self._save_and_refresh(
            interaction, "security", antiraid_punish_mode=new_mode
        )

    async def open_staff_visual_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if interaction.guild:
            await interaction.response.send_modal(
                StaffPanelVisualModal(self, interaction.guild.id)
            )

    async def open_staff_questions_view(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if interaction.guild:
            view = StaffQuestionsView(self)
            await interaction.response.edit_message(
                embed=await view.build_embed(interaction.guild),
                view=view,
            )

    async def open_staff_approved_role_select(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_message(
            "Selecione abaixo o **Cargo do Aprovado** (entregue ao candidato quando clicar em `✅ Aprovar`):",
            view=StaffApprovedRoleView(self, interaction),
            ephemeral=True,
        )

    async def _save_channel_select(
        self, interaction: discord.Interaction, category: str, field: str
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        await self._save_and_refresh(interaction, category, **{field: channel_id})

    async def on_staff_form_category_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._save_channel_select(interaction, "staff", "staff_form_category_id")

    async def on_staff_answers_channel_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._save_channel_select(
            interaction, "staff", "staff_answers_channel_id"
        )

    async def on_staff_results_channel_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._save_channel_select(
            interaction, "staff", "staff_results_channel_id"
        )

    async def toggle_staff_roblox(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        config = await get_guild_config(interaction.guild.id)  # type: ignore[union-attr]
        current = bool(getattr(config, "staff_roblox_enabled", True))
        await self._save_and_refresh(
            interaction, "staff", staff_roblox_enabled=not current
        )

    async def on_ticket_type_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        self.selected_ticket_type = interaction.data["values"][0]  # type: ignore[index]
        opt = next(
            (
                o
                for o in get_ticket_options(self.guild.id)
                if o["value"] == self.selected_ticket_type
            ),
            None,
        )
        nome = opt["label"] if opt else self.selected_ticket_type
        await interaction.response.send_message(
            f"Agora escolha a **categoria** onde os tickets de **{nome}** serão criados.",
            ephemeral=True,
        )

    async def open_ticket_visual_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(
            TicketPanelVisualModal(self, self.guild.id)
        )

    async def open_ticket_options_view(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        view = TicketOptionsManagerView(self, guild_id=self.guild.id)
        await interaction.response.edit_message(
            embed=await view.build_embed(self.guild),
            view=view,
        )

    async def on_ticket_category_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if not self.selected_ticket_type:
            return await interaction.response.send_message(
                "⚠️ Escolha primeiro o **tipo de ticket** no menu acima.", ephemeral=True
            )
        category_id = int(interaction.data["values"][0])  # type: ignore[index]
        set_ticket_type_category(
            interaction.guild.id, self.selected_ticket_type, category_id
        )  # type: ignore[union-attr]
        await self._refresh_category(interaction, "tickets")

    async def on_support_role_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        await update_guild_config(interaction.guild.id, ticket_support_role_id=role_id)  # type: ignore[union-attr]
        await self._refresh_category(interaction, "tickets")

    async def open_publish_panel_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        tickets_cog = self.bot.get_cog("Tickets")
        if tickets_cog is None or not hasattr(tickets_cog, "build_panel_embed"):
            return await interaction.response.send_message(
                "O módulo de tickets não está carregado no momento.", ephemeral=True
            )
        await interaction.response.send_modal(
            PublishPanelModal(tickets_cog, interaction.guild.id)
        )  # type: ignore[union-attr]

    async def on_team_panel_channel_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        set_team_panel_channel(interaction.guild.id, channel_id)  # type: ignore[union-attr]
        await self._refresh_category(interaction, "team_set")

    async def on_team_role_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        self.selected_team_role_id = role_id
        await interaction.response.send_message(
            f"✅ Cargo <@&{role_id}> selecionado! Agora clique em **Cadastrar Equipe**, **Editar Equipe** ou **Remover Equipe**.",
            ephemeral=True,
        )

    async def on_presence_activity_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        act = str(interaction.data["values"][0])  # type: ignore[index]
        save_presence_settings(activity_type=act)
        if hasattr(self.bot, "rotate_presence"):
            await self.bot.rotate_presence()  # type: ignore[attr-defined]
        await self._refresh_category(interaction, "personalization")

    async def on_presence_status_select(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        st = str(interaction.data["values"][0])  # type: ignore[index]
        save_presence_settings(status_type=st)
        if hasattr(self.bot, "rotate_presence"):
            await self.bot.rotate_presence()  # type: ignore[attr-defined]
        await self._refresh_category(interaction, "personalization")

    async def open_system_color_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(SystemColorModal(self))

    async def open_presence_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(BotPresenceModal(self))

    async def reset_presence_to_default(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        reset_presence_settings()
        if hasattr(self.bot, "rotate_presence"):
            await self.bot.rotate_presence()  # type: ignore[attr-defined]
        await self._refresh_category(interaction, "personalization")

    async def open_team_color_from_team_set(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(
            TeamSetColorModal(self, self.guild.id, return_category="team_set")
        )

    async def open_team_color_from_personalization(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(
            TeamSetColorModal(self, self.guild.id, return_category="personalization")
        )

    async def open_team_visual_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.send_modal(TeamSetVisualModal(self, self.guild.id))

    async def open_team_batch_view(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        embed = discord.Embed(
            title=f"📦 Cadastro em Lote | {self.guild.name}",
            description=(
                "Selecione **vários cargos** abaixo de uma vez só.\n"
                "Todos serão registrados como equipes usando o **próprio nome do cargo**."
            ),
            color=get_system_color(),
        )
        await interaction.response.edit_message(
            embed=embed, view=BatchTeamRoleView(self)
        )

    async def open_team_create_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if not self.selected_team_role_id:
            return await interaction.response.send_message(
                "⚠️ Selecione primeiro o **cargo da equipe** no menu acima.",
                ephemeral=True,
            )
        settings = get_team_set_settings(interaction.guild.id)  # type: ignore[union-attr]
        if any(
            int(t.get("role_id", 0)) == self.selected_team_role_id
            for t in settings.get("teams", [])
        ):
            return await interaction.response.send_message(
                "⚠️ Este cargo já está cadastrado como equipe. Use **Editar Equipe** ou **Remover Equipe**.",
                ephemeral=True,
            )
        await interaction.response.send_modal(
            TeamConfigModal(self, self.selected_team_role_id, is_edit=False)
        )

    async def open_team_edit_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        if not self.selected_team_role_id:
            return await interaction.response.send_message(
                "⚠️ Selecione primeiro o **cargo da equipe** no menu acima.",
                ephemeral=True,
            )
        settings = get_team_set_settings(interaction.guild.id)  # type: ignore[union-attr]
        existing = next(
            (
                t
                for t in settings.get("teams", [])
                if int(t.get("role_id", 0)) == self.selected_team_role_id
            ),
            None,
        )
        if not existing:
            return await interaction.response.send_message(
                "⚠️ Este cargo ainda não está cadastrado. Use **Cadastrar Equipe** primeiro.",
                ephemeral=True,
            )
        await interaction.response.send_modal(
            TeamConfigModal(
                self,
                self.selected_team_role_id,
                current_name=str(existing.get("name", "")),
                current_desc=str(existing.get("description", "")),
                is_edit=True,
            )
        )

    async def remove_selected_team(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        if not self.selected_team_role_id:
            return await interaction.followup.send(
                "⚠️ Selecione primeiro o **cargo da equipe** no menu acima.",
                ephemeral=True,
            )
        removed, _ = remove_team(interaction.guild.id, self.selected_team_role_id)  # type: ignore[union-attr]
        if not removed:
            return await interaction.followup.send(
                "⚠️ Este cargo não está cadastrado como equipe.", ephemeral=True
            )
        await self._refresh_category(interaction, "team_set")

    async def send_team_panel(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        settings = get_team_set_settings(guild.id)
        channel_id = settings.get("panel_channel_id")
        if not channel_id:
            return await interaction.followup.send(
                "⚠️ Selecione primeiro o **canal do painel** no menu acima.",
                ephemeral=True,
            )
        channel = guild.get_channel(int(channel_id))
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return await interaction.followup.send(
                "❌ O canal selecionado não é válido ou não foi encontrado.",
                ephemeral=True,
            )
        if not settings.get("teams"):
            return await interaction.followup.send(
                "⚠️ Cadastre pelo menos uma equipe antes de enviar o painel.",
                ephemeral=True,
            )
        try:
            tz = await get_guild_timezone(interaction.guild.id)  # type: ignore[union-attr]
            await channel.send(
                view=TeamSetPanelLayout.for_guild(
                    interaction.guild, tz_name=getattr(tz, "key", None)
                )
            )  # type: ignore[arg-type]
            await interaction.followup.send(
                f"✅ Painel de Set de Equipes enviado em {channel.mention}!",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                f"❌ Sem permissão para enviar mensagens em {channel.mention}.",
                ephemeral=True,
            )

    async def on_module_toggle_select(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        module_key = interaction.data["values"][0]  # type: ignore[index]
        config = await get_guild_config(guild.id)
        current = get_module_state_from_config(config, module_key)
        new_state = not current
        await set_module_enabled(guild.id, module_key, new_state)
        if module_key == "security":
            _invalidate_protection_cache(self.bot, guild.id)
        mod = MODULES_BY_KEY.get(module_key)
        mod_label = f"{mod.emoji} **{mod.name}**" if mod else module_key
        await self._refresh_category(interaction, "modules")
        await interaction.followup.send(
            f"{'🟢 Módulo ativado' if new_state else '🔴 Módulo desativado'}: {mod_label}",
            ephemeral=True,
        )

    async def _set_all_modules(
        self, interaction: discord.Interaction, enabled: bool
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        updates = {mod.field_name: enabled for mod in MODULES}
        await update_guild_config(guild.id, **updates)
        _invalidate_protection_cache(self.bot, guild.id)
        await self._refresh_category(interaction, "modules")
        await interaction.followup.send(
            f"{'✅ Todos os módulos foram ativados.' if enabled else '⛔ Todos os módulos foram desativados.'}",
            ephemeral=True,
        )

    async def enable_all_modules(self, interaction: discord.Interaction) -> None:
        await self._set_all_modules(interaction, True)

    async def disable_all_modules(self, interaction: discord.Interaction) -> None:
        await self._set_all_modules(interaction, False)

    async def on_presence_channel_select(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        await update_guild_config(guild.id, presence_channel_id=channel_id)
        await self._refresh_category(interaction, "presence")
        await interaction.followup.send(
            f"📍 Canal de ponto definido para <#{channel_id}>.", ephemeral=True
        )

    async def on_presence_special_role_select(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        await update_guild_config(guild.id, presence_special_role_id=role_id)
        await self._refresh_category(interaction, "presence")
        await interaction.followup.send(
            f"✨ Cargo especial (isento de ponto) definido para <@&{role_id}>.",
            ephemeral=True,
        )

    async def toggle_presence_module(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        config = await get_guild_config(guild.id)
        new_state = not get_module_state_from_config(config, "presence")
        await set_module_enabled(guild.id, "presence", new_state)
        await self._refresh_category(interaction, "presence")
        await interaction.followup.send(
            f"⏰ Sistema de Presença {'**ativado** 🟢' if new_state else '**desativado** 🔴'}.",
            ephemeral=True,
        )

    async def sync_presence_history(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        await self._defer_update(interaction)
        presence_cog = self.bot.get_cog("Presence")
        if not presence_cog or not hasattr(presence_cog, "sync_guild_history"):
            await interaction.followup.send(
                "❌ Cog de Presença não carregada.", ephemeral=True
            )
            return
        recovered = await presence_cog.sync_guild_history(guild)
        await self._refresh_category(interaction, "presence")
        await interaction.followup.send(
            f"🔄 Sincronização concluída! `{recovered}` registro(s) de ponto recuperado(s).",
            ephemeral=True,
        )

    async def publish_or_update_ts_panel(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        await self._defer_update(interaction)
        config = await get_guild_config(guild.id)
        ok, msg = await publish_or_update_panel(
            guild, config, fallback_channel=interaction.channel
        )
        await self._refresh_category(interaction, "presence")
        await interaction.followup.send(f"{'✅' if ok else '⚠️'} {msg}", ephemeral=True)

    async def open_presence_ts_config(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await self._defer_update(interaction)
        self._presence_subview = "presence_ts_config"
        self.set_category_view("presence_ts_config")
        await self._refresh_category(interaction, "presence_ts_config")

    async def back_to_presence(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await self._defer_update(interaction)
        self._presence_subview = "presence"
        self.set_category_view("presence")
        await self._refresh_category(interaction, "presence")

    async def on_ts_channel_type_select(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        selected = str(interaction.data["values"][0])  # type: ignore[index]
        self._selected_ts_channel_key = selected
        label = next(
            (lbl for lbl, attr, _ in TIMESHEET_CHANNEL_ITEMS if attr == selected),
            selected,
        )
        await interaction.followup.send(
            f"📌 Tipo selecionado: **{label}**. Agora selecione o canal de texto abaixo.",
            ephemeral=True,
        )

    async def on_ts_channel_target_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        attr = getattr(self, "_selected_ts_channel_key", None)
        if not attr:
            await interaction.followup.send(
                "⚠️ Escolha primeiro qual canal deseja configurar no menu acima.",
                ephemeral=True,
            )
            return
        channel_id = int(interaction.data["values"][0])  # type: ignore[index]
        await update_guild_config(guild.id, **{attr: channel_id})
        await self._refresh_category(interaction, "presence_ts_config")
        await interaction.followup.send(
            f"✅ Canal atualizado para <#{channel_id}>.", ephemeral=True
        )

    async def on_ts_role_select(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        role_id = int(interaction.data["values"][0])  # type: ignore[index]
        role = guild.get_role(role_id)
        if role is None:
            await interaction.followup.send(
                "⚠️ Cargo não encontrado no servidor.", ephemeral=True
            )
            return
        ok_perm, err_msg = validate_bot_role_hierarchy(guild, role)
        if not ok_perm:
            await interaction.followup.send(
                f"⛔ Não foi possível definir {role.mention}: {err_msg}", ephemeral=True
            )
            return
        await update_guild_config(guild.id, staff_assigned_role_id=role_id)
        await self._refresh_category(interaction, "presence_ts_config")
        await interaction.followup.send(
            f"🎭 **Cargo atribuído ao registrar Staff** definido para {role.mention}.",
            ephemeral=True,
        )

    async def clear_ts_role(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        await update_guild_config(guild.id, staff_assigned_role_id=None)
        await self._refresh_category(interaction, "presence_ts_config")
        await interaction.followup.send(
            "🧹 Cargo atribuído ao registrar Staff removido.", ephemeral=True
        )

    async def open_ts_panel_visual_modal(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        config = await get_guild_config(guild.id)
        title = (
            getattr(config, "timesheet_panel_title", None) or ""
        ).strip() or DEFAULT_TS_PANEL_TITLE
        desc = (
            getattr(config, "timesheet_panel_desc", None) or ""
        ).strip() or DEFAULT_TS_PANEL_DESC
        instr = (
            getattr(config, "timesheet_panel_instructions", None) or ""
        ).strip() or DEFAULT_TS_PANEL_INSTRUCTIONS
        color = getattr(config, "timesheet_panel_color", None) or DEFAULT_TS_PANEL_COLOR
        await interaction.response.send_modal(
            TimesheetPanelVisualModal(self, title, desc, instr, color)
        )

    async def open_roblox_ponto_config_modal(
        self, interaction: discord.Interaction
    ) -> None:
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        config = await get_guild_config(guild.id)
        map_name = (getattr(config, "roblox_map_name", None) or "").strip()
        place_id = getattr(config, "roblox_place_id", None)
        tol = int(getattr(config, "roblox_tolerance_seconds", 120) or 120)
        return_cat = getattr(self, "_presence_subview", "presence")
        if return_cat not in ("presence", "presence_ts_config"):
            return_cat = "presence"
        await interaction.response.send_modal(
            RobloxPontoConfigModal(
                self, map_name, place_id, tol, return_category=return_cat
            )
        )

    async def show_roblox_webhook_snippet(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        config = await get_guild_config(guild.id)
        rblx_cog = self.bot.get_cog("RobloxTimesheet")
        port = getattr(rblx_cog, "webhook_port", 8765)
        secret = (getattr(config, "roblox_api_secret", None) or "").strip()
        if not secret:
            secret = secrets.token_urlsafe(24)
            await update_guild_config(guild.id, roblox_api_secret=secret)
        place_id = getattr(config, "roblox_place_id", None) or "game.PlaceId"
        public_base = os.getenv("ROBLOX_WEBHOOK_PUBLIC_URL", "").strip().rstrip("/")
        endpoint_url = (
            f"{public_base}/roblox/presence"
            if public_base
            else f"http://SEU_IP_OU_DOMINIO:{port}/roblox/presence"
        )
        script_path = (
            Path(__file__).resolve().parents[3]
            / "roblox"
            / "ModBotTimesheet.server.lua"
        )
        file_obj = (
            discord.File(str(script_path), filename="ModBotTimesheet.server.lua")
            if script_path.exists()
            else None
        )

        kwargs: dict[str, object] = {
            "content": (
                f"📜 **Script de Produção (`ServerScriptService` — sem IDs de canais do Discord)**\n"
                f"• **Rota:** `POST {endpoint_url}`\n"
                f"• **PlaceId (`roblox_place_id`):** `{place_id}`\n"
                f"• **API Secret (`roblox_api_secret`):** ||`{secret}`||\n"
                f"• **Eventos:** `player_join`, `player_leave`, `pause_start`, `pause_end`, `server_close` (lote `BATCH_FLUSH_INTERVAL` + `BindToClose`)"
            ),
            "ephemeral": True,
        }
        if file_obj is not None:
            kwargs["file"] = file_obj
        await interaction.followup.send(**kwargs)  # type: ignore[arg-type]

    async def run_system_health_now(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None
        health_cog = self.bot.get_cog("SystemHealth")
        if health_cog is None or not hasattr(health_cog, "run_checks"):
            await interaction.followup.send(
                "❌ Cog `SystemHealth` não está carregada.", ephemeral=True
            )
            return

        async def _on_progress(progress_text: str) -> None:
            embed = discord.Embed(
                title=f"📜 Logs do Sistema | {guild.name}",
                description="Executando verificação detalhada dos serviços...",
                color=get_system_color(),
            )
            embed.add_field(
                name="🔄 Progresso da Checagem", value=progress_text, inline=False
            )
            embed.set_footer(text=f"{guild.name} • Logs do Sistema")
            try:
                await interaction.edit_original_response(embed=embed, view=self)
            except discord.HTTPException:
                pass

        await health_cog.run_checks(on_progress=_on_progress)
        await self._refresh_category(interaction, "system_logs")

    async def on_multibot_instance_select(
        self, interaction: discord.Interaction
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        value = interaction.data["values"][0]  # type: ignore[index]
        if value != "__none__":
            self.selected_instance_id = value
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")

    async def open_add_instance_modal(self, interaction: discord.Interaction) -> None:
        if not await self._validate_multibot_interaction(interaction):
            return
        await interaction.response.send_modal(AddInstanceTokenModal(self))

    async def start_selected_instance(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        if not self.selected_instance_id:
            await interaction.followup.send(
                "⚠️ Selecione uma instância no menu acima primeiro.", ephemeral=True
            )
            return
        manager = getattr(self.bot, "multibot_manager", None)
        if manager is None:
            await interaction.followup.send(
                "❌ Gerenciador Multi-Bot indisponível.", ephemeral=True
            )
            return

        async def _progress(pct: int, text: str) -> None:
            await self._show_progress_embed(
                interaction, "▶️ Ligando Instância", pct, text
            )

        _, msg = await manager.start_instance(
            self.selected_instance_id, on_progress=_progress
        )
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")
        await interaction.followup.send(msg, ephemeral=True)

    async def stop_selected_instance(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        if not self.selected_instance_id:
            await interaction.followup.send(
                "⚠️ Selecione uma instância no menu acima primeiro.", ephemeral=True
            )
            return
        manager = getattr(self.bot, "multibot_manager", None)
        if manager is None:
            await interaction.followup.send(
                "❌ Gerenciador Multi-Bot indisponível.", ephemeral=True
            )
            return

        async def _progress(pct: int, text: str) -> None:
            await self._show_progress_embed(
                interaction, "⏹️ Desligando Instância", pct, text
            )

        _, msg = await manager.stop_instance(
            self.selected_instance_id, on_progress=_progress
        )
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")
        await interaction.followup.send(msg, ephemeral=True)

    async def restart_selected_instance(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        if not self.selected_instance_id:
            await interaction.followup.send(
                "⚠️ Selecione uma instância no menu acima primeiro.", ephemeral=True
            )
            return
        manager = getattr(self.bot, "multibot_manager", None)
        if manager is None:
            await interaction.followup.send(
                "❌ Gerenciador Multi-Bot indisponível.", ephemeral=True
            )
            return

        async def _progress(pct: int, text: str) -> None:
            await self._show_progress_embed(
                interaction, "🔁 Reiniciando Instância", pct, text
            )

        _, msg = await manager.restart_instance(
            self.selected_instance_id, on_progress=_progress
        )
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")
        await interaction.followup.send(msg, ephemeral=True)

    async def remove_selected_instance(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        if not self.selected_instance_id:
            await interaction.followup.send(
                "⚠️ Selecione uma instância no menu acima primeiro.", ephemeral=True
            )
            return
        manager = getattr(self.bot, "multibot_manager", None)
        if manager is None:
            await interaction.followup.send(
                "❌ Gerenciador Multi-Bot indisponível.", ephemeral=True
            )
            return

        async def _progress(pct: int, text: str) -> None:
            await self._show_progress_embed(
                interaction, "🗑️ Removendo Instância", pct, text
            )

        _, msg = await manager.remove_instance(
            self.selected_instance_id, on_progress=_progress
        )
        self.selected_instance_id = None
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")
        await interaction.followup.send(msg, ephemeral=True)

    async def open_multibot_servers(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        self.server_page = 0
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")

    async def on_server_filter_select(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        self.server_filter = interaction.data["values"][0]  # type: ignore[index]
        self.server_page = 0
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")

    async def _leave_server_slot(
        self, interaction: discord.Interaction, slot: int
    ) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        manager = getattr(self.bot, "multibot_manager", None)
        if manager is None:
            await interaction.followup.send(
                "❌ Gerenciador Multi-Bot indisponível.", ephemeral=True
            )
            return
        _, _, _, page_items = await build_multibot_server_embeds(
            self.bot,
            server_filter=self.server_filter,
            page=self.server_page,
        )
        if slot >= len(page_items):
            await interaction.followup.send(
                "⚠️ Nenhum servidor nessa posição.", ephemeral=True
            )
            return
        target = page_items[slot]
        await self._show_progress_embed(
            interaction,
            "🚪 Removendo Bot do Servidor",
            45,
            f"Saindo de **{target.name}** (`{target.guild_id}`)...",
        )
        _, msg = await manager.leave_server(target.instance_key, target.guild_id)
        await self._show_progress_embed(
            interaction, "🚪 Removendo Bot do Servidor", 100, "Concluído!"
        )
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")
        await interaction.followup.send(msg, ephemeral=True)

    async def leave_server_1(self, interaction: discord.Interaction) -> None:
        await self._leave_server_slot(interaction, 0)

    async def leave_server_2(self, interaction: discord.Interaction) -> None:
        await self._leave_server_slot(interaction, 1)

    async def leave_server_3(self, interaction: discord.Interaction) -> None:
        await self._leave_server_slot(interaction, 2)

    async def leave_server_4(self, interaction: discord.Interaction) -> None:
        await self._leave_server_slot(interaction, 3)

    async def prev_server_page(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        self.server_page = max(0, self.server_page - 1)
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")

    async def next_server_page(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        self.server_page += 1
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")

    async def refresh_multibot_servers(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        await self._show_progress_embed(
            interaction,
            "🔄 Atualizando Lista de Servidores",
            40,
            "Coletando servidores da Matriz e instâncias filhas...",
        )
        await asyncio.sleep(0.25)
        await self._show_progress_embed(
            interaction,
            "🔄 Atualizando Lista de Servidores",
            100,
            "Lista atualizada!",
        )
        self.set_category_view("multibot_servers")
        await self._refresh_category(interaction, "multibot_servers")

    async def back_to_multibot(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        self.set_category_view("multibot")
        await self._refresh_category(interaction, "multibot")

    async def go_home_from_deferred(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_interaction(interaction):
            return
        self.selected_channel_key = None
        self.selected_ticket_type = None
        self.set_home_view()
        await interaction.edit_original_response(
            embed=build_home_embed(self.bot, interaction.guild, self.start_time),  # type: ignore[arg-type]
            view=self,
        )

    async def run_bot_update_now(self, interaction: discord.Interaction) -> None:
        await self._defer_update(interaction)
        if not await self._validate_multibot_interaction(interaction):
            return
        guild = interaction.guild
        assert guild is not None

        async def _on_progress(percent: int, status_text: str) -> None:
            bar = build_progress_bar(percent)
            embed = discord.Embed(
                title=f"🔄 Atualizando ModBot | {guild.name}",
                description=f"{bar}\n\n⏳ {status_text}",
                color=get_system_color(),
            )
            embed.set_footer(text="Multi-Bot & Servidores • Atualização do Sistema")
            try:
                await interaction.edit_original_response(embed=embed, view=None)
            except discord.HTTPException:
                pass

        ok, summary, needs_restart = await run_bot_update(_on_progress)
        final_bar = build_progress_bar(100 if ok else 0)
        final_embed = discord.Embed(
            title=f"{'✅' if ok else '❌'} Atualização do ModBot | {guild.name}",
            description=f"{final_bar}\n\n{summary}",
            color=discord.Color.green() if ok else discord.Color.red(),
        )
        if ok and needs_restart:
            restarted = schedule_service_restart(delay_seconds=1.5)
            if restarted:
                final_embed.add_field(
                    name="🔁 Reinício Automático",
                    value="O serviço `modbot.service` será reiniciado em ~1.5s com a nova versão.",
                    inline=False,
                )
        self.set_category_view("multibot")
        try:
            await interaction.edit_original_response(embed=final_embed, view=self)
        except discord.HTTPException:
            pass

    async def go_home(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        self.selected_channel_key = None
        self.selected_ticket_type = None
        self.set_home_view()
        await interaction.response.edit_message(
            embed=build_home_embed(self.bot, interaction.guild, self.start_time),  # type: ignore[arg-type]
            view=self,
        )

    async def close_console(self, interaction: discord.Interaction) -> None:
        if not await self._validate_interaction(interaction):
            return
        await interaction.response.edit_message(
            content="Console encerrado.", embed=None, view=None
        )
        self.stop()


class Management(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.start_time = datetime.now(timezone.utc)

    @app_commands.command(
        name="gerenciamento",
        description="Mostra o painel administrativo e métricas do bot.",
    )
    async def gerenciamento(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_master(interaction):
            return

        is_owner = await is_bot_owner(self.bot, interaction.user)
        allow_multibot = bool(getattr(self.bot, "is_primary", False)) and is_owner
        embed = build_home_embed(self.bot, interaction.guild, self.start_time)
        view = ManagementPanelView(
            self.bot,
            interaction.guild,
            self.start_time,
            allow_multibot=allow_multibot,
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Management(bot))
