import asyncio
import time
from collections import defaultdict, deque
from datetime import timedelta

import discord
from discord.ext import commands

from modbot.database.models import get_guild_config
from modbot.utils.bot_personalization import get_system_color
from modbot.utils.modules import is_module_enabled
from modbot.utils.timezone import format_now, get_guild_timezone

SPAM_MAX_MESSAGES = 5
SPAM_WINDOW_SECONDS = 5.0
SPAM_REPEAT_COUNT = 3
SPAM_REPEAT_WINDOW_SECONDS = 10.0
SPAM_TIMEOUT_MINUTES = 30


class AntiSpamNoticeView(discord.ui.LayoutView):
    """Contêiner V2 para avisos e punições do Anti-Spam."""

    def __init__(
        self,
        title: str,
        description: str,
        guild_name: str,
        timestamp_str: str,
        accent_color: int,
    ) -> None:
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(f"### {title}\n{description}"),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.TextDisplay(
                    f"-# Sistema de Segurança • {guild_name} • {timestamp_str}"
                ),
                accent_color=accent_color,
            )
        )


class Moderation(commands.Cog):
    """Cog de moderação, proteção Anti-Raid (Anti-Bot) e Anti-Spam."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._antispam_cache: dict[int, tuple[bool, int | None]] = {}
        self._spam_history: dict[
            tuple[int, int], deque[tuple[float, str, discord.Message]]
        ] = defaultdict(deque)
        self._spam_strikes: dict[tuple[int, int], int] = {}
        self._spam_locks: dict[tuple[int, int], asyncio.Lock] = defaultdict(
            asyncio.Lock
        )

    def invalidate_guild_cache(self, guild_id: int) -> None:
        self._antispam_cache.pop(guild_id, None)

    async def _get_antispam_settings(self, guild_id: int) -> tuple[bool, int | None]:
        if guild_id in self._antispam_cache:
            return self._antispam_cache[guild_id]
        config = await get_guild_config(guild_id)
        security_enabled = bool(getattr(config, "mod_security_enabled", True))
        antispam_enabled = security_enabled and bool(
            getattr(config, "anti_spam_enabled", True)
        )
        settings = (antispam_enabled, getattr(config, "master_role_id", None))
        self._antispam_cache[guild_id] = settings
        return settings

    async def _get_log_channel(
        self, guild: discord.Guild
    ) -> discord.TextChannel | None:
        config = await get_guild_config(guild.id)
        if not config or not config.antiraid_channel_id:
            return None
        channel = guild.get_channel(config.antiraid_channel_id)
        return channel if isinstance(channel, discord.TextChannel) else None

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not member.bot:
            return

        guild = member.guild
        if not await is_module_enabled(guild.id, "security"):
            return
        config = await get_guild_config(guild.id)

        if not config or not getattr(config, "raid_protection_enabled", True):
            return

        added_by = None
        now = discord.utils.utcnow()

        try:
            async for entry in guild.audit_logs(
                limit=6, action=discord.AuditLogAction.bot_add
            ):
                if entry.target and entry.target.id == member.id:
                    if (now - entry.created_at).total_seconds() <= 60:
                        added_by = entry.user
                        break
        except (discord.Forbidden, discord.HTTPException):
            pass

        # Verifica se o autor da adição possui autorização (apenas Dono ou Cargo Master)
        if added_by:
            if added_by.id == guild.owner_id:
                return

            if isinstance(added_by, discord.Member):
                if config.master_role_id and any(
                    r.id == config.master_role_id for r in added_by.roles
                ):
                    return

        # 1. Expulsa o bot não autorizado
        if guild.me and guild.me.guild_permissions.kick_members:
            try:
                await member.kick(
                    reason="Anti-Raid: Bot adicionado sem autorização da administração."
                )
            except discord.HTTPException:
                pass

        # 2. Executa punição em quem adicionou, se configurado
        punish_mode = getattr(config, "antiraid_punish_mode", "strip_roles")
        roles_stripped = False

        if added_by and not added_by.bot and isinstance(added_by, discord.Member):
            if (
                punish_mode == "strip_roles"
                and guild.me
                and guild.me.guild_permissions.manage_roles
            ):
                try:
                    cargos_para_manter = [c for c in added_by.roles if c.is_default()]
                    await added_by.edit(
                        roles=cargos_para_manter,
                        reason="Anti-Raid: Adicionou bot sem autorização.",
                    )
                    roles_stripped = True
                except (discord.Forbidden, discord.HTTPException):
                    pass

        # 3. Envia o alerta para o canal de logs Anti-Raid
        log_channel = await self._get_log_channel(guild)
        if log_channel:
            tz = await get_guild_timezone(guild.id)
            timestamp_str = format_now(tz, "%d/%m/%Y %H:%M")
            adder_text = (
                added_by.mention
                if added_by
                else "Não identificado (verifique Audit Logs)"
            )
            punish_text = (
                "O usuário perdeu seus cargos."
                if roles_stripped
                else "Nenhum cargo foi retirado (Modo apenas expulsar)."
            )

            descricao = (
                "🚨 **BOT NÃO AUTORIZADO DETECTADO**\n"
                "🛡️ **Ação Anti-Raid Executada**\n\n"
                f"• **Bot Expulso:** `{member.name}` (`{member.id}`)\n"
                f"• **Adicionado por:** {adder_text}\n"
                f"• **Punição:** {punish_text}"
            )

            view = AntiSpamNoticeView(
                "🚨 Alerta Anti-Raid",
                descricao,
                guild.name,
                timestamp_str,
                get_system_color(),
            )
            try:
                await log_channel.send(
                    view=view, allowed_mentions=discord.AllowedMentions(users=True)
                )
            except discord.HTTPException:
                pass

    async def _delete_spam_messages(
        self, channel: discord.abc.Messageable, messages: list[discord.Message]
    ) -> None:
        unique_msgs = list({msg.id: msg for msg in messages}.values())
        if not unique_msgs:
            return
        if len(unique_msgs) > 1 and isinstance(
            channel, (discord.TextChannel, discord.Thread)
        ):
            try:
                await channel.delete_messages(
                    unique_msgs, reason="Anti-Spam: Remoção automática de spam/flood."
                )
                return
            except (discord.Forbidden, discord.HTTPException):
                pass
        for msg in unique_msgs:
            try:
                await msg.delete()
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                pass

    async def _apply_antispam_punishment(
        self,
        member: discord.Member,
        guild: discord.Guild,
        master_role_id: int | None,
    ) -> str:
        """Aplica punição na ocorrência 2/2 e retorna a descrição do resultado."""
        if member.bot:
            try:
                await member.kick(
                    reason="Anti-Spam: Bot reincidente (2/2) em spam/flood."
                )
                return "foi **expulso do servidor**."
            except (discord.Forbidden, discord.HTTPException):
                return "teve as mensagens de spam removidas (não foi possível expulsar o bot)."

        if member.id == guild.owner_id:
            return "teve as mensagens de spam removidas (não foi possível aplicar timeout)."

        is_admin = member.guild_permissions.administrator
        has_master = bool(
            master_role_id and any(r.id == master_role_id for r in member.roles)
        )
        roles_stripped = False

        if is_admin or has_master:
            try:
                cargos_para_manter = [
                    r
                    for r in member.roles
                    if r.is_default()
                    or r.managed
                    or (guild.me is not None and r >= guild.me.top_role)
                ]
                if len(cargos_para_manter) < len(member.roles):
                    await member.edit(
                        roles=cargos_para_manter,
                        reason="Anti-Spam: Remoção de cargos para aplicação de timeout (2/2).",
                    )
                    roles_stripped = True
            except (discord.Forbidden, discord.HTTPException):
                pass

        try:
            await member.timeout(
                timedelta(minutes=SPAM_TIMEOUT_MINUTES),
                reason="Anti-Spam: Reincidência (2/2) de spam/flood.",
            )
            if roles_stripped:
                return f"teve os cargos removidos e recebeu um **timeout de {SPAM_TIMEOUT_MINUTES} minutos**."
            return f"recebeu um **timeout de {SPAM_TIMEOUT_MINUTES} minutos**."
        except (discord.Forbidden, discord.HTTPException):
            return "teve as mensagens de spam removidas (não foi possível aplicar timeout)."

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (
            not message.guild
            or not self.bot.user
            or message.author.id == self.bot.user.id
        ):
            return
        antispam_enabled, master_role_id = await self._get_antispam_settings(
            message.guild.id
        )
        if not antispam_enabled:
            return

        key = (message.guild.id, message.author.id)
        async with self._spam_locks[key]:
            now_mono = time.monotonic()
            history = self._spam_history[key]
            normalized = message.content.strip().lower()
            history.append((now_mono, normalized, message))

            while history and (now_mono - history[0][0]) > SPAM_REPEAT_WINDOW_SECONDS:
                history.popleft()

            recent_burst = [
                item for item in history if (now_mono - item[0]) <= SPAM_WINDOW_SECONDS
            ]
            repeated_msgs = [
                item for item in history if normalized and item[1] == normalized
            ]

            is_burst = len(recent_burst) >= SPAM_MAX_MESSAGES
            is_repeat = bool(normalized) and len(repeated_msgs) >= SPAM_REPEAT_COUNT
            if not (is_burst or is_repeat):
                return

            to_delete = [
                item[2] for item in (recent_burst if is_burst else repeated_msgs)
            ]
            history.clear()

            strikes = self._spam_strikes.get(key, 0) + 1
            self._spam_strikes[key] = 1 if strikes == 1 else 0

        await self._delete_spam_messages(message.channel, to_delete)

        tz = await get_guild_timezone(message.guild.id)
        timestamp_str = format_now(tz, "%d/%m/%Y %H:%M")

        if strikes == 1:
            title = "🚫 Aviso de Anti-Spam (1/2)"
            description = (
                f"{message.author.mention}, você está enviando mensagens repetidas ou em excesso muito rápido.\n"
                f"Reduza o ritmo agora ou na próxima ocorrência (**2/2**) você receberá um "
                f"**timeout de {SPAM_TIMEOUT_MINUTES} minutos**."
            )
        else:
            if isinstance(message.author, discord.Member):
                punish_detail = await self._apply_antispam_punishment(
                    message.author, message.guild, master_role_id
                )
            else:
                punish_detail = "teve as mensagens de spam removidas (não foi possível aplicar timeout)."

            title = "⛔ Punição de Anti-Spam (2/2)"
            description = (
                f"{message.author.mention} continuou enviando mensagens repetidas ou em excesso "
                f"após o aviso e {punish_detail}"
            )

        view = AntiSpamNoticeView(
            title, description, message.guild.name, timestamp_str, get_system_color()
        )
        try:
            await message.channel.send(
                view=view, allowed_mentions=discord.AllowedMentions(users=True)
            )
        except (discord.Forbidden, discord.HTTPException):
            pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Moderation(bot))
