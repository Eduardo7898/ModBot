import asyncio
import json
import os
import re
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from modbot.database.models import get_guild_config
from modbot.utils.modules import require_module_enabled
from modbot.utils.permissions import require_master
from modbot.utils.timezone import format_now, get_guild_timezone

# IDs padrão de fallback (legado)
DEFAULT_CANAL_RESPOSTAS_ID = 1562821067506982932
DEFAULT_CANAL_RESULTADOS_ID = 1562820824602378263
DEFAULT_CARGO_EQUIPE_ID = 1562855905953976472
STAFF_RUNTIME_FILE = Path(os.getenv("MODBOT_DATA_DIR", "data")) / "staff_runtime.json"


def _load_staff_runtime() -> dict:
    if not STAFF_RUNTIME_FILE.exists():
        return {}
    try:
        data = json.loads(STAFF_RUNTIME_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_staff_runtime(data: dict) -> None:
    from modbot.utils.json_store import atomic_write_json

    atomic_write_json(STAFF_RUNTIME_FILE, data)


def _get_guild_bucket(data: dict, guild_id: int) -> dict:
    raw = data.get(str(guild_id))
    return dict(raw) if isinstance(raw, dict) else {}


def get_staff_approved_role_id(guild_id: int) -> int | None:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    raw = bucket.get("approved_role_id") if isinstance(bucket, dict) else None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return None


DEFAULT_STAFF_PANEL_COLOR = 0xF1C40F
DEFAULT_STAFF_PANEL_TEXT = (
    "Você quer fazer parte da equipe de moderação e suporte?\n\n"
    "**O que buscamos:**\n"
    "🎯 Maturidade e responsabilidade\n"
    "🛡️ Conhecimento de regras e comandos de administração\n"
    "🎥 Facilidade em registrar provas (prints/vídeos)\n"
    "🤝 Boa comunicação e postura respeitosa\n\n"
    "**Como se candidatar:**\n"
    "Clique no botão abaixo e responda o formulário. Um canal exclusivo será criado para você!\n\n"
    "⚠️ Todas as perguntas são obrigatórias. Abusos resultarão em desclassificação."
)


def parse_staff_color(raw: str) -> int | None:
    cleaned = raw.strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        val = int(cleaned, 16)
    except ValueError:
        return None
    return val if 0 <= val <= 0xFFFFFF else None


def get_staff_panel_color(guild_id: int) -> int:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    color = bucket.get("panel_color") if isinstance(bucket, dict) else None
    return (
        color
        if isinstance(color, int) and 0 <= color <= 0xFFFFFF
        else DEFAULT_STAFF_PANEL_COLOR
    )


def get_staff_panel_text(guild_id: int) -> str:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    text = bucket.get("panel_text") if isinstance(bucket, dict) else None
    return (
        text.strip()
        if isinstance(text, str) and text.strip()
        else DEFAULT_STAFF_PANEL_TEXT
    )


def set_staff_panel_visual(guild_id: int, panel_color: int, panel_text: str) -> None:
    data = _load_staff_runtime()
    bucket = data.setdefault(str(guild_id), {})
    bucket["panel_color"] = panel_color
    if panel_text.strip():
        bucket["panel_text"] = panel_text.strip()
    else:
        bucket.pop("panel_text", None)
    _save_staff_runtime(data)


def get_staff_questions(guild_id: int) -> list[str]:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    qs = bucket.get("questions") if isinstance(bucket, dict) else None
    if isinstance(qs, list):
        cleaned = [str(q).strip() for q in qs if str(q).strip()]
        if cleaned:
            return cleaned
    return list(PERGUNTAS)


def save_staff_questions(guild_id: int, questions: list[str]) -> list[str]:
    cleaned = [q.strip() for q in questions if q.strip()][:25]
    data = _load_staff_runtime()
    bucket = data.setdefault(str(guild_id), {})
    bucket["questions"] = cleaned
    _save_staff_runtime(data)
    return cleaned


def reset_staff_questions(guild_id: int) -> list[str]:
    data = _load_staff_runtime()
    bucket = data.get(str(guild_id))
    if isinstance(bucket, dict) and "questions" in bucket:
        bucket.pop("questions", None)
        _save_staff_runtime(data)
    return list(PERGUNTAS)


def set_staff_approved_role_id(guild_id: int, role_id: int) -> None:
    data = _load_staff_runtime()
    bucket = _get_guild_bucket(data, guild_id)
    bucket["approved_role_id"] = role_id
    data[str(guild_id)] = bucket
    _save_staff_runtime(data)


def is_staff_form_open(guild_id: int) -> bool:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    if isinstance(bucket, dict) and isinstance(bucket.get("form_open"), bool):
        return bucket["form_open"]
    return True


def set_staff_form_open(guild_id: int, aberto: bool) -> bool:
    data = _load_staff_runtime()
    bucket = _get_guild_bucket(data, guild_id)
    bucket["form_open"] = bool(aberto)
    data[str(guild_id)] = bucket
    _save_staff_runtime(data)
    return bool(aberto)


def _normalize_user_ids(raw: object) -> list[int]:
    if not isinstance(raw, list):
        return []
    ids: list[int] = []
    for item in raw:
        if isinstance(item, int):
            ids.append(item)
        elif isinstance(item, str) and item.isdigit():
            ids.append(int(item))
    return ids


def has_submitted_staff_form(guild_id: int, user_id: int) -> bool:
    bucket = _load_staff_runtime().get(str(guild_id), {})
    if not isinstance(bucket, dict):
        return False
    return user_id in _normalize_user_ids(bucket.get("submitted_users"))


def add_submitted_staff_user(guild_id: int, user_id: int) -> None:
    data = _load_staff_runtime()
    bucket = _get_guild_bucket(data, guild_id)
    submitted = _normalize_user_ids(bucket.get("submitted_users"))
    if user_id not in submitted:
        submitted.append(user_id)
    bucket["submitted_users"] = submitted
    data[str(guild_id)] = bucket
    _save_staff_runtime(data)


def clear_submitted_staff_users(guild_id: int) -> int:
    data = _load_staff_runtime()
    bucket = _get_guild_bucket(data, guild_id)
    submitted = _normalize_user_ids(bucket.get("submitted_users"))
    count = len(submitted)
    bucket["submitted_users"] = []
    data[str(guild_id)] = bucket
    _save_staff_runtime(data)
    return count


PERGUNTAS = [
    "1️⃣ **Nome/Nick no Roblox (ou Nick Principal):**",
    "2️⃣ **Idade:** *(Buscamos maturidade para o cargo)*",
    "3️⃣ **Em quais horários você costuma ficar online?** *(Manhã, Tarde, Noite ou Madrugada)*",
    "4️⃣ **Já trabalhou em algum outro servidor, mapa ou evento?** Se sim, qual era seu cargo?",
    "5️⃣ **Por que você quer entrar para a Staff da nossa comunidade?**",
    "6️⃣ **O que diferencia você dos outros candidatos?**",
    "7️⃣ **Como você reage em situações de conflito ou desrespeito às regras?**",
    "8️⃣ **De 0 a 10, qual seu nível de conhecimento sobre comandos de administração?** Cite alguns.",
    "9️⃣ **Se um influencer descumprir as regras, qual seria sua postura?**",
    "🔟 **Você tem facilidade em gravar provas (vídeos/prints) caso precise punir alguém?**",
    "1️⃣1️⃣ **Termo de Ciência:** *Estou ciente de que o cargo exige responsabilidade e que abusos de poder resultarão em remoção imediata.* Responda com **Sim** para confirmar.",
    "1️⃣2️⃣ **Compromisso:** *Comprometo-me a seguir o padrão de conduta e regras da equipe durante os eventos.* Responda com **Sim** para confirmar.",
]

formularios_ativos: set[int] = set()


def _bloco(texto: str, limite: int = 1024) -> str:
    limpo = texto.replace("```", "`\u200b``").strip() or "[Anexo/Sem texto]"
    return f"```\n{limpo[: max(1, limite - 8)]}\n```"


async def _roblox_async(username: str) -> dict | None:
    """Verifica usuário na API do Roblox de forma assíncrona sem travar o loop."""
    url = "https://users.roblox.com/v1/usernames/users"
    payload = {"usernames": [username], "excludeBannedUsers": False}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, json=payload, timeout=aiohttp.ClientTimeout(total=6)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    users = data.get("data", [])
                    return users[0] if users else None
    except Exception:
        return None
    return None


async def _extrair_membro_e_cargo(
    interaction: discord.Interaction, candidato_id: int | None
) -> tuple[discord.Member | None, discord.Role | None]:
    if not interaction.guild or not candidato_id:
        return None, None
    membro = interaction.guild.get_member(candidato_id)
    if membro is None:
        try:
            membro = await interaction.guild.fetch_member(candidato_id)
        except discord.NotFound:
            membro = None

    cargo_id = get_staff_approved_role_id(interaction.guild.id)
    cargo = interaction.guild.get_role(cargo_id) if cargo_id else None
    return membro, cargo


class AprovacaoStaffDMView(discord.ui.LayoutView):
    """DM em Contêiner (Components V2) enviada ao candidato aprovado na Staff."""

    def __init__(
        self,
        member_name: str,
        guild_name: str,
        role_name: str,
        accent_color: int,
        sent_time: str,
    ) -> None:
        super().__init__(timeout=None)
        texto = (
            f"# 🎉 Parabéns, {member_name}!\n\n"
            f"Sua candidatura para a equipe de **{guild_name}** foi **aprovada**!"
        )
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(texto),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.TextDisplay(
                    f"-# Sistema de Formulário • {guild_name} • {sent_time}"
                ),
                accent_color=accent_color,
            )
        )


class DecisaoCandidaturaView(discord.ui.View):
    def __init__(self, candidato_id: int | None = None) -> None:
        super().__init__(timeout=None)
        self.candidato_id = candidato_id

    def _candidato_id(self, interaction: discord.Interaction) -> int | None:
        if self.candidato_id is not None:
            return self.candidato_id
        if interaction.message and interaction.message.embeds:
            embed = interaction.message.embeds[0]
            textos = [embed.author.name if embed.author else ""] + [
                f.value or "" for f in embed.fields if f.name and "Usuário" in f.name
            ]
            for txt in textos:
                if m := re.search(r"\((\d{15,22})\)", txt):
                    return int(m.group(1))
        return None

    def _nick_roblox(self, interaction: discord.Interaction) -> str:
        if interaction.message and interaction.message.embeds:
            for f in interaction.message.embeds[0].fields:
                if f.name and ("1️⃣" in f.name or "nick" in f.name.lower()):
                    val = (f.value or "Não informado").strip()
                    if (
                        val.startswith("```")
                        and val.endswith("```")
                        and len(val.splitlines()) >= 3
                    ):
                        return (
                            "\n".join(val.splitlines()[1:-1]).strip() or "Não informado"
                        )
                    return val
        return "Não informado"

    async def _finalizar_ficha(
        self, interaction: discord.Interaction, aprovado: bool, membro_id: int | None
    ) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        if interaction.message and interaction.message.embeds:
            emb = interaction.message.embeds[0].copy()
            emb.color = discord.Color.green() if aprovado else discord.Color.red()
            emb.add_field(
                name="🔍 Avaliador", value=interaction.user.mention, inline=True
            )
            tag = "APROVADO" if aprovado else "REPROVADO"
            emb.set_footer(
                text=f"{'✅' if aprovado else '❌'} {tag} por {interaction.user.display_name} | ID: {membro_id or 'N/A'}"
            )
            await interaction.message.edit(embed=emb, view=self)
        elif interaction.message:
            await interaction.message.edit(view=self)

    @discord.ui.button(
        label="✅ Aprovar",
        style=discord.ButtonStyle.success,
        custom_id="candidatura_aprovar_baile_da_vila",
    )
    async def aprovar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_master(interaction):
            return

        candidato_id = self._candidato_id(interaction)
        membro, cargo = await _extrair_membro_e_cargo(interaction, candidato_id)
        if not membro:
            return await interaction.response.send_message(
                "❌ Candidato não encontrado no servidor.", ephemeral=True
            )
        if not cargo:
            return await interaction.response.send_message(
                "❌ Cargo do Aprovado não encontrado ou não configurado em `/gerenciamento`.",
                ephemeral=True,
            )

        try:
            await membro.add_roles(
                cargo, reason=f"Candidatura de Staff aprovada por {interaction.user}"
            )
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ Sem permissão de cargos para adicionar o cargo da equipe.",
                ephemeral=True,
            )

        await self._finalizar_ficha(interaction, True, membro.id)

        config = await get_guild_config(interaction.guild.id)
        res_id = config.staff_results_channel_id or DEFAULT_CANAL_RESULTADOS_ID
        canal_res = interaction.guild.get_channel(res_id)

        if isinstance(canal_res, discord.TextChannel):
            avatar = membro.display_avatar.url if membro.display_avatar else None
            emb = discord.Embed(
                title="🎉 Novo Staff Aprovado!",
                description=f"{membro.mention} foi **aprovado(a)** na candidatura para a Equipe!",
                color=discord.Color.green(),
                timestamp=discord.utils.utcnow(),
            )
            emb.set_author(name=membro.display_name, icon_url=avatar)
            if avatar:
                emb.set_thumbnail(url=avatar)
            emb.add_field(
                name="👤 Usuário", value=f"{membro.mention}\n({membro.id})", inline=True
            )
            emb.add_field(
                name="🎮 Identificação/Nick",
                value=self._nick_roblox(interaction),
                inline=True,
            )
            emb.add_field(
                name="✅ Aprovado por", value=interaction.user.mention, inline=True
            )
            emb.set_footer(text=f"{interaction.guild.name} • Sistema de Candidatura")
            try:
                await canal_res.send(content=membro.mention, embed=emb)
            except discord.HTTPException:
                pass

        try:
            tz = await get_guild_timezone(interaction.guild.id)
            sent_time = format_now(tz, "%d/%m/%Y %H:%M")
            panel_color = get_staff_panel_color(interaction.guild.id)
            await membro.send(
                view=AprovacaoStaffDMView(
                    member_name=membro.display_name,
                    guild_name=interaction.guild.name,
                    role_name=cargo.name,
                    accent_color=panel_color,
                    sent_time=sent_time,
                )
            )
            pv = "PV enviado com sucesso."
        except discord.Forbidden:
            pv = "Não foi possível enviar PV (DM fechada)."

        await interaction.response.send_message(
            f"✅ {membro.mention} aprovado! ({pv})", ephemeral=True
        )

    @discord.ui.button(
        label="❌ Reprovar",
        style=discord.ButtonStyle.danger,
        custom_id="candidatura_reprovar_baile_da_vila",
    )
    async def reprovar(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_master(interaction):
            return

        candidato_id = self._candidato_id(interaction)
        membro = interaction.guild.get_member(candidato_id) if candidato_id else None
        await self._finalizar_ficha(interaction, False, candidato_id)

        if membro:
            try:
                await membro.send(
                    f"📋 Olá {membro.mention}, agradecemos sua participação no processo seletivo de **{interaction.guild.name}**. "
                    "Desta vez sua candidatura não foi aprovada, mas você poderá tentar novamente em uma próxima oportunidade!"
                )
            except discord.Forbidden:
                pass

        await interaction.response.send_message(
            "❌ Candidatura marcada como reprovada.", ephemeral=True
        )


async def _excluir_canal(canal: discord.TextChannel, motivo: str) -> None:
    try:
        await canal.delete(reason=motivo)
    except (discord.Forbidden, discord.NotFound):
        pass


async def iniciar_entrevista_ticket(
    bot: commands.Bot, canal: discord.TextChannel, candidato: discord.Member
) -> None:
    respostas: list[tuple[str, str]] = []

    def check(m: discord.Message) -> bool:
        return (
            m.author.id == candidato.id
            and m.channel.id == canal.id
            and not m.author.bot
        )

    try:
        await canal.send(
            f"👋 Olá {candidato.mention}! Bem-vindo ao seu formulário de candidatura para a Staff de **{candidato.guild.name}**.\n"
            f"Responda cada pergunta abaixo enviando uma mensagem neste canal. *(Digite `cancelar` a qualquer momento para encerrar)*."
        )

        perguntas = get_staff_questions(canal.guild.id)
        panel_color = get_staff_panel_color(canal.guild.id)
        for idx, pergunta in enumerate(perguntas, start=1):
            await canal.send(
                embed=discord.Embed(
                    title=f"Pergunta {idx} de {len(perguntas)}",
                    description=pergunta,
                    color=panel_color,
                )
            )
            try:
                msg = await bot.wait_for("message", timeout=600.0, check=check)
            except asyncio.TimeoutError:
                await canal.send(
                    "⏰ Tempo esgotado (10 minutos sem resposta). Este canal será excluído em 10 segundos."
                )
                await asyncio.sleep(10)
                await _excluir_canal(canal, "Tempo limite da candidatura expirado")
                return

            if msg.content.strip().lower() == "cancelar":
                await canal.send(
                    "❌ Candidatura cancelada. Este canal será excluído em 5 segundos."
                )
                await asyncio.sleep(5)
                await _excluir_canal(canal, "Candidatura cancelada pelo usuário")
                return

            respostas.append((pergunta, msg.content.strip() or "[Anexo/Sem texto]"))

        config = await get_guild_config(candidato.guild.id)
        ans_id = config.staff_answers_channel_id or DEFAULT_CANAL_RESPOSTAS_ID
        canal_res = candidato.guild.get_channel(ans_id)

        if isinstance(canal_res, discord.TextChannel):
            nick = respostas[0][1] if respostas else "Não informado"
            avatar = candidato.display_avatar.url if candidato.display_avatar else None

            ficha = discord.Embed(
                title="📋 Nova Candidatura de Staff",
                color=discord.Color.gold(),
                timestamp=discord.utils.utcnow(),
            )
            ficha.set_author(
                name=f"{candidato.display_name} ({candidato.id})", icon_url=avatar
            )
            ficha.add_field(
                name="👤 Usuário",
                value=f"{candidato.mention}\n({candidato.id})",
                inline=False,
            )

            if getattr(config, "staff_roblox_enabled", True):
                conta = await _roblox_async(nick.strip())
                if conta:
                    ficha.add_field(
                        name="✅ Conta Roblox Verificada",
                        value=_bloco(f"{conta.get('name')} (ID: {conta.get('id')})"),
                        inline=False,
                    )
                else:
                    ficha.add_field(
                        name="⚠️ Conta Roblox não encontrada",
                        value=f"Não foi possível verificar a conta **{nick}** na API do Roblox.",
                        inline=False,
                    )
            else:
                ficha.add_field(
                    name="🎮 Identificação", value=_bloco(nick), inline=False
                )

            for perg, resp in respostas:
                clean_title = perg.replace("**", "").replace("*", "")[:256]
                ficha.add_field(name=clean_title, value=_bloco(resp), inline=False)

            cargo_eq_id = config.staff_team_role_id or DEFAULT_CARGO_EQUIPE_ID
            cargo_eq = candidato.guild.get_role(cargo_eq_id)
            mencao = cargo_eq.mention if cargo_eq else f"<@&{cargo_eq_id}>"

            await canal_res.send(
                content=mencao,
                embed=ficha,
                view=DecisaoCandidaturaView(candidato_id=candidato.id),
            )

        add_submitted_staff_user(candidato.guild.id, candidato.id)
        await canal.send(
            f"✅ **Formulário concluído!** Suas respostas foram enviadas para a equipe de **{candidato.guild.name}**.\nEste canal será fechado automaticamente em 10 segundos."
        )
        await asyncio.sleep(10)
        await _excluir_canal(canal, "Formulário de candidatura concluído")
    finally:
        formularios_ativos.discard(candidato.id)


class BotaoCandidatar(discord.ui.Button):
    def __init__(self) -> None:
        super().__init__(
            label="📋 Quero me candidatar!",
            style=discord.ButtonStyle.danger,
            custom_id="candidatura_staff_baile_da_vila",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "staff"):
            return
        if not is_staff_form_open(interaction.guild.id):
            return await interaction.response.send_message(
                "🔒 O recrutamento para a Staff está **encerrado** no momento.",
                ephemeral=True,
            )
        if has_submitted_staff_form(interaction.guild.id, interaction.user.id):
            return await interaction.response.send_message(
                "Candidatura já enviada! Aguarde o retorno da equipe antes de tentar novamente.",
                ephemeral=True,
            )
        if interaction.user.id in formularios_ativos:
            return await interaction.response.send_message(
                "⚠️ Você já possui um formulário de candidatura em andamento!",
                ephemeral=True,
            )

        slug = re.sub(r"[^a-z0-9]", "", interaction.user.name.lower()) or str(
            interaction.user.id
        )
        nome_canal = f"form-{slug}"[:95]
        if existente := discord.utils.get(
            interaction.guild.text_channels, name=nome_canal
        ):
            return await interaction.response.send_message(
                f"⚠️ Você já tem um canal de formulário aberto: {existente.mention}",
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        config = await get_guild_config(interaction.guild.id)
        cat_id = config.staff_form_category_id
        categoria = (
            interaction.guild.get_channel(cat_id)
            if cat_id
            else getattr(interaction.channel, "category", None)
        )
        if not isinstance(categoria, discord.CategoryChannel):
            categoria = None

        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(
                view_channel=False
            ),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
            interaction.guild.me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                read_message_history=True,
            ),
        }
        try:
            ticket = await interaction.guild.create_text_channel(
                name=nome_canal,
                category=categoria,
                overwrites=overwrites,
                reason=f"Formulário de Staff por {interaction.user}",
            )
        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ Não tenho permissão para criar canais (`Gerenciar Canais`).",
                ephemeral=True,
            )

        formularios_ativos.add(interaction.user.id)
        await interaction.followup.send(
            f"✅ Seu formulário foi criado! Acesse {ticket.mention} para responder às perguntas.",
            ephemeral=True,
        )
        bot: commands.Bot = interaction.client  # type: ignore[assignment]
        bot.loop.create_task(iniciar_entrevista_ticket(bot, ticket, interaction.user))


class PainelStaffLayout(discord.ui.LayoutView):
    def __init__(
        self,
        guild_name: str = "Nossa Comunidade",
        custom_text: str | None = None,
        accent_color: int = DEFAULT_STAFF_PANEL_COLOR,
    ) -> None:
        super().__init__(timeout=None)
        body = (custom_text or DEFAULT_STAFF_PANEL_TEXT).strip()
        texto = (
            f"# 🛠️ Candidatura para Staff — {guild_name}\n\n"
            f"{body}\n\n"
            f"-# {guild_name} • Processo Seletivo de Staff"
        )
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(texto),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.ActionRow(BotaoCandidatar()),
                accent_color=accent_color,
            )
        )

    @classmethod
    def for_guild(cls, guild: discord.Guild) -> "PainelStaffLayout":
        return cls(
            guild.name,
            custom_text=get_staff_panel_text(guild.id),
            accent_color=get_staff_panel_color(guild.id),
        )


class Staff(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="painel_staff",
        description="Envia o painel de candidatura para Staff no canal atual",
    )
    async def painel_staff(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "staff"):
            return
        if not await require_master(interaction):
            return
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "Não foi possível enviar o painel neste canal.", ephemeral=True
            )
        try:
            await interaction.channel.send(
                view=PainelStaffLayout.for_guild(interaction.guild)
            )
            await interaction.response.send_message(
                "✅ Painel de candidatura enviado com sucesso neste canal!",
                ephemeral=True,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "Não tenho permissão para enviar mensagens neste canal.", ephemeral=True
            )

    @app_commands.command(
        name="form_staff",
        description="Abre ou fecha o formulário de recrutamento para Staff neste servidor",
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(aberto="True para abrir o formulário, False para fechar")
    async def form_staff(self, interaction: discord.Interaction, aberto: bool) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "staff"):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Apenas **Administradores** podem usar este comando.",
                ephemeral=True,
            )
        status = set_staff_form_open(interaction.guild.id, aberto)
        status_txt = "🟢 **ABERTO** (`True`)" if status else "🔴 **FECHADO** (`False`)"
        await interaction.response.send_message(
            f"📋 Formulário de recrutamento definido como: {status_txt}.",
            ephemeral=True,
        )

    @app_commands.command(
        name="reset_form_staff",
        description="Limpa a lista de quem já enviou a ficha e libera novas candidaturas",
    )
    @app_commands.default_permissions(administrator=True)
    async def reset_form_staff(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_module_enabled(interaction, "staff"):
            return
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Apenas **Administradores** podem usar este comando.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        ativos = len(formularios_ativos)
        formularios_ativos.clear()
        enviados_limpos = clear_submitted_staff_users(interaction.guild.id)
        removidos = 0
        for canal in list(interaction.guild.text_channels):
            if canal.name.startswith("form-"):
                try:
                    await canal.delete(
                        reason=f"Reset geral de candidaturas por {interaction.user}"
                    )
                    removidos += 1
                except (discord.Forbidden, discord.NotFound):
                    pass
        await interaction.followup.send(
            f"✅ Todas as candidaturas foram resetadas! "
            f"({enviados_limpos} registro(s) de envio limpo(s), {ativos} bloqueio(s) ativo(s) limpo(s) e {removidos} canal(is) `#form-*` removido(s). Geral liberado!)",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Staff(bot))
    bot.add_view(PainelStaffLayout())
    bot.add_view(DecisaoCandidaturaView())
