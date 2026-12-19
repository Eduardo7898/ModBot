"""Módulo de Sistema de Presença (Ponto), adaptado do PontoBot."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.functions import Count

from modbot.database.models import (
    PresenceMember,
    PresenceMetadata,
    PresenceRecord,
    get_guild_config,
)
from modbot.utils.modules import is_module_enabled, require_module_enabled
from modbot.utils.permissions import is_master
from modbot.utils.timezone import resolve_timezone

_log = logging.getLogger(__name__)

DAYS_PER_PAGE = 5
PERIOD_DAYS: dict[str, int] = {"today": 1, "7days": 7, "30days": 30}
PERIOD_LABELS: dict[str, str] = {
    "all": "Todo o histórico",
    "today": "Hoje",
    "7days": "Últimos 7 dias",
    "30days": "Últimos 30 dias",
}

COLOR_SUCCESS = 0x2ECC71
COLOR_INFO = 0x3498DB
COLOR_WARNING = 0xF1C40F
COLOR_ERROR = 0xE74C3C


def _truncate_text(text: str, limit: int = 1024) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 4] + "\n..."


def _parse_custom_date(raw: str) -> date | None:
    try:
        return datetime.strptime(raw.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def _filter_dates_by_period(period: str, tz: ZoneInfo) -> list[date]:
    if period not in PERIOD_DAYS:
        return []
    today_dt = datetime.now(tz)
    return [(today_dt - timedelta(days=i)).date() for i in range(PERIOD_DAYS[period])]


async def _ensure_member(
    guild_id: int,
    user_id: int,
    username: str,
    nickname: str,
    registration_date: date,
) -> PresenceMember:
    member, created = await PresenceMember.get_or_create(
        guild_id=guild_id,
        user_id=user_id,
        defaults={
            "username": username,
            "nick": nickname,
            "registered_at": registration_date,
        },
    )
    if not created:
        updated_fields: list[str] = []
        if member.username != username:
            member.username = username
            updated_fields.append("username")
        if member.nick != nickname:
            member.nick = nickname
            updated_fields.append("nick")
        if updated_fields:
            await member.save(update_fields=updated_fields)
    return member


async def _register_attendance(
    member: PresenceMember, dt: datetime, tz: ZoneInfo
) -> bool:
    local_date = dt.astimezone(tz).date() if dt.tzinfo else dt.date()
    try:
        await PresenceRecord.create(member=member, date=local_date, checked_in_at=dt)
        return True
    except IntegrityError:
        return False
    except Exception as exc:
        _log.error("Erro ao registrar presença: %s", exc)
        return False


async def _get_last_verification(guild_id: int) -> datetime | None:
    meta = await PresenceMetadata.get_or_none(
        guild_id=guild_id, key="last_verification"
    )
    return meta.value if meta else None


async def _set_last_verification(guild_id: int, value: datetime) -> None:
    await PresenceMetadata.update_or_create(
        guild_id=guild_id,
        key="last_verification",
        defaults={"value": value},
    )


class PaginationView(discord.ui.View):
    """Paginação de relatórios de presença."""

    def __init__(
        self, pages: list[discord.Embed], owner_id: int, timeout: float = 180
    ) -> None:
        super().__init__(timeout=timeout)
        self.pages = pages
        self.owner_id = owner_id
        self.current = 0
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.prev_btn.disabled = self.current == 0
        self.next_btn.disabled = self.current >= len(self.pages) - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Apenas quem executou o comando pode navegar neste relatório.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self.current > 0:
            self.current -= 1
            self._update_buttons()
            await interaction.response.edit_message(
                embed=self.pages[self.current], view=self
            )

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if self.current < len(self.pages) - 1:
            self.current += 1
            self._update_buttons()
            await interaction.response.edit_message(
                embed=self.pages[self.current], view=self
            )


class Presence(commands.Cog):
    """Cog responsável pelo Sistema de Presença (Ponto)."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._has_synced = False

    async def sync_guild_history(self, guild: discord.Guild) -> int:
        """Limpa membros ausentes e recupera registros `!ponto` perdidos enquanto o bot esteve offline."""
        if not await is_module_enabled(guild.id, "presence"):
            return 0
        config = await get_guild_config(guild.id)
        if not config.presence_channel_id:
            return 0
        channel = guild.get_channel(config.presence_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return 0

        tz = resolve_timezone(config.timezone)
        server_member_ids = {m.id for m in guild.members}

        db_members = await PresenceMember.filter(guild_id=guild.id).all()
        for db_m in db_members:
            if db_m.user_id not in server_member_ids:
                await db_m.delete()

        since_when = await _get_last_verification(guild.id) or (
            datetime.now(tz) - timedelta(days=7)
        )
        new_records = 0
        report_details: list[str] = []

        async for msg in channel.history(
            after=since_when, limit=300, oldest_first=True
        ):
            if msg.author.bot or msg.content.strip().lower() not in {
                "!ponto",
                "!checkin",
            }:
                continue
            if msg.author.id not in server_member_ids:
                continue

            member = await _ensure_member(
                guild.id,
                msg.author.id,
                msg.author.name,
                msg.author.display_name,
                msg.created_at.astimezone(tz).date(),
            )
            if await _register_attendance(member, msg.created_at, tz):
                new_records += 1
                local_dt = msg.created_at.astimezone(tz)
                report_details.append(
                    f"⏰ {msg.author.mention} (`{msg.author.display_name}`) — "
                    f"{local_dt.strftime('%d/%m/%Y %H:%M:%S')}"
                )

        if new_records > 0:
            embed = discord.Embed(
                title="🔄 Recuperação de Pontos Offline",
                description="Registros de `!ponto` encontrados no histórico enquanto o bot estava offline:",
                color=COLOR_INFO,
                timestamp=datetime.now(tz),
            )
            embed.add_field(
                name=f"Registros Recuperados ({new_records})",
                value=_truncate_text("\n".join(report_details)),
                inline=False,
            )
            try:
                await channel.send(embed=embed)
            except discord.Forbidden:
                _log.warning(
                    "Sem permissão para enviar relatório offline em %s", guild.id
                )

        await _set_last_verification(guild.id, datetime.now(tz))
        return new_records

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._has_synced:
            return
        self._has_synced = True
        _log.info("🔄 Sincronizando histórico do Sistema de Presença...")
        for guild in self.bot.guilds:
            try:
                await self.sync_guild_history(guild)
            except Exception as exc:
                _log.exception(
                    "Erro na recuperação de presença da guild %s: %s", guild.id, exc
                )

    @commands.command(name="ponto", aliases=["checkin"])
    @commands.cooldown(1, 5, commands.BucketType.user)
    async def ponto(self, ctx: commands.Context) -> None:
        """Registra a presença diária do membro no canal de ponto configurado."""
        if not ctx.guild or ctx.author.bot:
            return
        if not await is_module_enabled(ctx.guild.id, "presence"):
            return

        config = await get_guild_config(ctx.guild.id)
        if not config.presence_channel_id:
            await ctx.message.reply(
                "⚠️ O canal de ponto ainda não foi configurado. Um administrador pode defini-lo em `/gerenciamento`.",
                delete_after=10,
            )
            return

        if ctx.channel.id != config.presence_channel_id:
            embed = discord.Embed(
                title="❌ Canal Incorreto",
                description=f"Use este comando apenas no canal <#{config.presence_channel_id}>.",
                color=COLOR_ERROR,
            )
            await ctx.message.reply(embed=embed, delete_after=10)
            return

        tz = resolve_timezone(config.timezone)
        now = datetime.now(tz)

        member = await _ensure_member(
            ctx.guild.id,
            ctx.author.id,
            ctx.author.name,
            ctx.author.display_name,
            now.date(),
        )
        if not await _register_attendance(member, now, tz):
            embed = discord.Embed(
                title="⚠️ Ponto já Registrado",
                description=f"{ctx.author.mention}, você já registrou sua presença hoje!",
                color=COLOR_WARNING,
            )
            await ctx.message.reply(embed=embed, delete_after=10)
            return

        await _set_last_verification(ctx.guild.id, now)

        success_embed = discord.Embed(
            title="✅ Presença Confirmada",
            color=COLOR_SUCCESS,
            timestamp=now,
        )
        success_embed.set_thumbnail(url=ctx.author.display_avatar.url)
        success_embed.set_footer(text="Sistema de Presença • ModBot")
        success_embed.add_field(name="👤 Membro", value=ctx.author.mention, inline=True)
        success_embed.add_field(
            name="🏷️ Apelido", value=ctx.author.display_name, inline=True
        )
        success_embed.add_field(
            name="📅 Data", value=now.strftime("%d/%m/%Y"), inline=True
        )
        success_embed.add_field(
            name="⏰ Horário", value=now.strftime("%H:%M:%S"), inline=True
        )

        await ctx.message.reply(embed=success_embed)

    async def period_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        options = [
            app_commands.Choice(name="Todo o histórico", value="all"),
            app_commands.Choice(name="Hoje", value="today"),
            app_commands.Choice(name="Últimos 7 dias", value="7days"),
            app_commands.Choice(name="Últimos 30 dias", value="30days"),
        ]
        q = current.lower()
        return [op for op in options if q in op.name.lower() or q in op.value.lower()][
            :25
        ]

    @app_commands.command(
        name="presenca",
        description="Consulta relatórios de presença geral ou individual.",
    )
    @app_commands.describe(
        usuario="Membro específico para relatório individual (opcional).",
        periodo="Período (all, today, 7days, 30days ou data DD/MM/AAAA).",
    )
    @app_commands.autocomplete(periodo=period_autocomplete)
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 5)
    async def presenca(
        self,
        interaction: discord.Interaction,
        usuario: discord.Member | None = None,
        periodo: str = "all",
    ) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "presence"):
            return

        is_ephemeral = usuario is not None
        if not await is_master(interaction) and interaction.user != usuario:
            return await interaction.response.send_message(
                "❌ Apenas administradores/Cargo Master podem consultar o relatório geral ou de outros membros.",
                ephemeral=True,
            )

        config = await get_guild_config(interaction.guild.id)
        tz = resolve_timezone(config.timezone)

        if periodo in PERIOD_LABELS:
            label_period = PERIOD_LABELS[periodo]
            target_dates = _filter_dates_by_period(periodo, tz)
        else:
            parsed = _parse_custom_date(periodo)
            if not parsed:
                return await interaction.response.send_message(
                    "❌ Data inválida. Use `all`, `today`, `7days`, `30days` ou `DD/MM/AAAA`.",
                    ephemeral=True,
                )
            if parsed > datetime.now(tz).date():
                return await interaction.response.send_message(
                    "⚠️ Não é possível consultar datas futuras.",
                    ephemeral=True,
                )
            periodo = "custom"
            label_period = f"Data: {parsed.strftime('%d/%m/%Y')}"
            target_dates = [parsed]

        await interaction.response.defer(ephemeral=is_ephemeral)

        if usuario is None:
            await self._send_general_report(
                interaction, label_period, periodo, target_dates, config, tz
            )
        else:
            await self._send_individual_report(
                interaction, usuario, label_period, periodo, target_dates
            )

    async def _send_general_report(
        self,
        interaction: discord.Interaction,
        label: str,
        period: str,
        dates: list[date],
        config,
        tz: ZoneInfo,
    ) -> None:
        assert interaction.guild is not None
        guild = interaction.guild
        all_members = await PresenceMember.filter(guild_id=guild.id).all()

        if period == "all":
            days_to_check = list(
                await PresenceRecord.filter(member__guild_id=guild.id)
                .distinct()
                .values_list("date", flat=True)
            )
        else:
            days_to_check = dates

        if not all_members or not days_to_check:
            embed = discord.Embed(
                title="📊 Relatório Geral de Presença",
                description=f"Nenhum registro encontrado para o filtro: **{label}**.",
                color=COLOR_INFO,
            )
            await interaction.followup.send(embed=embed, ephemeral=False)
            return

        query = PresenceRecord.filter(member__guild_id=guild.id).prefetch_related(
            "member"
        )
        if period != "all" and days_to_check:
            query = query.filter(date__in=days_to_check)
        records = await query.all()

        attendance_map: dict[date, dict[int, datetime]] = {}
        for rec in records:
            attendance_map.setdefault(rec.date, {})[rec.member.user_id] = (
                rec.checked_in_at
            )

        special_role_id = config.presence_special_role_id
        sorted_days = sorted(days_to_check, reverse=True)
        day_chunks = [
            sorted_days[i : i + DAYS_PER_PAGE]
            for i in range(0, len(sorted_days), DAYS_PER_PAGE)
        ]
        total_pages = len(day_chunks)
        pages: list[discord.Embed] = []

        for page_idx, chunk in enumerate(day_chunks, start=1):
            embed = discord.Embed(
                title="📊 Relatório Geral de Presença",
                description=f"Filtro aplicado: **{label}**",
                color=COLOR_INFO,
            )
            for day in chunk:
                present: list[str] = []
                absent: list[str] = []
                day_att = attendance_map.get(day, {})

                for m_db in all_members:
                    uid = m_db.user_id
                    nick = m_db.nick or m_db.username
                    d_member = guild.get_member(uid)

                    if (
                        d_member
                        and special_role_id
                        and any(r.id == special_role_id for r in d_member.roles)
                    ):
                        present.append(f"✅ **{nick}** (`Isento`)")
                    elif uid in day_att:
                        local_time = day_att[uid].astimezone(tz).strftime("%H:%M")
                        present.append(f"✅ **{nick}** (`{local_time}`)")
                    elif day >= m_db.registered_at:
                        absent.append(f"❌ {nick}")

                present_text = "\n".join(present) if present else "Nenhum registro."
                absent_text = "\n".join(absent) if absent else "Nenhuma ausência."
                field_value = (
                    f"**Presentes:**\n{present_text}\n\n**Ausentes:**\n{absent_text}"
                )
                embed.add_field(
                    name=f"📅 {day.strftime('%d/%m/%Y')}",
                    value=_truncate_text(field_value),
                    inline=False,
                )

            embed.set_footer(text=f"Página {page_idx} de {total_pages}")
            pages.append(embed)

        if total_pages > 1:
            view = PaginationView(pages, owner_id=interaction.user.id)
            await interaction.followup.send(embed=pages[0], view=view)
        else:
            await interaction.followup.send(embed=pages[0])

    async def _send_individual_report(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        label: str,
        period: str,
        dates: list[date],
    ) -> None:
        assert interaction.guild is not None
        member = await PresenceMember.get_or_none(
            guild_id=interaction.guild.id, user_id=user.id
        )
        if not member:
            total_days, checkins = 0, 0
        else:
            if period != "all" and dates:
                total_days = len([d for d in dates if d >= member.registered_at])
            else:
                distinct_days = (
                    await PresenceRecord.filter(
                        member__guild_id=interaction.guild.id,
                        date__gte=member.registered_at,
                    )
                    .distinct()
                    .values_list("date", flat=True)
                )
                total_days = len(distinct_days)

            q = Q(member=member)
            if period != "all" and dates:
                q &= Q(date__in=dates)
            checkins = await PresenceRecord.filter(q).count()

        absences = max(0, total_days - checkins)
        rate = (checkins / total_days * 100) if total_days else 0.0

        embed = discord.Embed(
            title="👤 Relatório Individual de Presença",
            description=f"Membro: {user.mention}\nFiltro: **{label}**",
            color=COLOR_INFO,
        )
        embed.set_thumbnail(url=user.display_avatar.url)
        embed.add_field(
            name="✅ Dias Presentes", value=f"`{checkins} dia(s)`", inline=True
        )
        embed.add_field(
            name="❌ Dias Ausentes", value=f"`{absences} dia(s)`", inline=True
        )
        embed.add_field(
            name="📈 Taxa de Presença", value=f"`{rate:.1f}%`", inline=False
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(
        name="presenca_ranking",
        description="Mostra o ranking de frequência do servidor.",
    )
    @app_commands.guild_only()
    async def presenca_ranking(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "presence"):
            return

        await interaction.response.defer(ephemeral=True)
        members = (
            await PresenceMember.filter(guild_id=interaction.guild.id)
            .annotate(qty=Count("records"))
            .order_by("-qty")
            .limit(20)
        )

        podium = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [
            f"{podium.get(pos, '🔹')} `{pos:02d}#` **{m.nick or m.username}** — `{m.qty} ponto(s)`"
            for pos, m in enumerate(members, start=1)
        ]
        ranking_text = (
            "\n".join(lines) if lines else "Nenhum registro de presença ainda."
        )

        embed = discord.Embed(
            title="🏆 Ranking de Presença",
            description="Classificação dos membros com maior número de pontos registrados:",
            color=COLOR_SUCCESS,
        )
        embed.add_field(
            name="Colocação", value=_truncate_text(ranking_text), inline=False
        )
        embed.set_footer(text="Sistema de Presença • ModBot")
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Presence(bot))
