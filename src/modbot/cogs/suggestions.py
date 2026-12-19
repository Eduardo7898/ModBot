"""Sistema universal de Painel de Sugestões (Música ou Geral) por servidor."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Self
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from modbot.utils.timezone import format_now, get_guild_timezone

SUGGESTIONS_RUNTIME_FILE = (
    Path(os.getenv("MODBOT_DATA_DIR", "data")) / "suggestions_runtime.json"
)

DEFAULT_COLOR = 0x5865F2

COLOR_PRESETS: dict[str, tuple[str, int, discord.ButtonStyle]] = {
    "blurple": ("🔵 Azul (Blurple)", 0x5865F2, discord.ButtonStyle.primary),
    "green": ("🟢 Verde", 0x57F287, discord.ButtonStyle.success),
    "red": ("🔴 Vermelho", 0xED4245, discord.ButtonStyle.danger),
    "gray": ("⚫ Cinza", 0x4F545C, discord.ButtonStyle.secondary),
    "gold": ("🟡 Dourado", 0xFEE75C, discord.ButtonStyle.primary),
    "purple": ("🟣 Roxo", 0x9B59B6, discord.ButtonStyle.primary),
}

STYLE_RGB_ANCHORS: tuple[tuple[discord.ButtonStyle, tuple[int, int, int]], ...] = (
    (discord.ButtonStyle.primary, (0x58, 0x65, 0xF2)),
    (discord.ButtonStyle.success, (0x57, 0xF2, 0x87)),
    (discord.ButtonStyle.danger, (0xED, 0x42, 0x45)),
    (discord.ButtonStyle.secondary, (0x4F, 0x54, 0x5C)),
)

TYPE_DEFAULTS: dict[str, dict[str, str]] = {
    "musica": {
        "title": "🎵 Sugestões de Música",
        "description": (
            "Quer ouvir alguma música especial por aqui?\n"
            "Clique no botão abaixo e envie o **nome da música** e o **link** "
            "(YouTube, Deezer ou Spotify)."
        ),
        "button_label": "🎵 Sugerir Música",
    },
    "geral": {
        "title": "💡 Painel de Sugestões",
        "description": (
            "Tem alguma ideia para melhorar o servidor?\n"
            "Clique no botão abaixo e envie sua sugestão para a equipe!"
        ),
        "button_label": "💡 Enviar Sugestão",
    },
}

ALLOWED_MUSIC_HOSTS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "deezer.com",
    "www.deezer.com",
    "deezer.page.link",
    "open.spotify.com",
    "spotify.link",
)


def _load_runtime() -> dict:
    if not SUGGESTIONS_RUNTIME_FILE.exists():
        return {}
    try:
        data = json.loads(SUGGESTIONS_RUNTIME_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_runtime(data: dict) -> None:
    from modbot.utils.json_store import atomic_write_json

    atomic_write_json(SUGGESTIONS_RUNTIME_FILE, data)


def _parse_optional_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def get_guild_suggestion_config(guild_id: int) -> dict:
    """Retorna a configuração do painel de sugestões para o servidor."""
    raw_all = _load_runtime()
    raw = raw_all.get(str(guild_id))
    bucket = dict(raw) if isinstance(raw, dict) else {}

    panel_type = bucket.get("type")
    if panel_type not in TYPE_DEFAULTS:
        panel_type = "geral"
    defaults = TYPE_DEFAULTS[panel_type]

    color = _parse_optional_int(bucket.get("color"))
    if color is None or not (0 <= color <= 0xFFFFFF):
        color = DEFAULT_COLOR

    title = str(bucket.get("title") or defaults["title"])[:256]
    description = str(bucket.get("description") or defaults["description"])[:4000]
    button_label = str(bucket.get("button_label") or defaults["button_label"])[:80]

    banner_raw = bucket.get("banner_url")
    banner_url = (
        str(banner_raw).strip()
        if isinstance(banner_raw, str) and banner_raw.strip()
        else None
    )

    published = bucket.get("published_panels")
    published_panels = dict(published) if isinstance(published, dict) else {}

    return {
        "type": panel_type,
        "title": title,
        "description": description,
        "button_label": button_label,
        "color": color,
        "target_channel_id": _parse_optional_int(bucket.get("target_channel_id")),
        "publish_channel_id": _parse_optional_int(bucket.get("publish_channel_id")),
        "banner_url": banner_url,
        "published_panels": published_panels,
    }


def save_guild_suggestion_config(guild_id: int, config: dict) -> dict:
    """Persiste a configuração do painel de sugestões para o servidor."""
    data = _load_runtime()
    data[str(guild_id)] = config
    _save_runtime(data)
    return config


def register_published_panel(
    guild_id: int,
    message_id: int,
    panel_type: str,
    target_channel_id: int,
    color: int,
) -> None:
    """Registra um painel publicado para manter funcionamento independente por mensagem."""
    config = get_guild_suggestion_config(guild_id)
    published = dict(config.get("published_panels", {}))
    published[str(message_id)] = {
        "type": panel_type,
        "target_channel_id": target_channel_id,
        "color": color,
    }
    config["published_panels"] = published
    save_guild_suggestion_config(guild_id, config)


def record_music_vote(
    guild_id: int,
    message_id: int,
    user_id: int,
    approve: bool,
) -> tuple[bool, int, int]:
    """Registra voto único por usuário em uma sugestão de música.

    Retorna (voto_registrado, total_aprovados, total_recusados).
    """
    data = _load_runtime()
    raw_guild = data.get(str(guild_id))
    guild_bucket = dict(raw_guild) if isinstance(raw_guild, dict) else {}

    raw_votes = guild_bucket.get("music_votes")
    votes_map = dict(raw_votes) if isinstance(raw_votes, dict) else {}

    raw_msg = votes_map.get(str(message_id))
    msg_votes = dict(raw_msg) if isinstance(raw_msg, dict) else {}

    approve_ids = [
        uid
        for uid in (_parse_optional_int(x) for x in msg_votes.get("approve", []))
        if uid is not None
    ]
    reject_ids = [
        uid
        for uid in (_parse_optional_int(x) for x in msg_votes.get("reject", []))
        if uid is not None
    ]

    if user_id in approve_ids or user_id in reject_ids:
        return False, len(approve_ids), len(reject_ids)

    if approve:
        approve_ids.append(user_id)
    else:
        reject_ids.append(user_id)

    msg_votes["approve"] = approve_ids
    msg_votes["reject"] = reject_ids
    votes_map[str(message_id)] = msg_votes
    guild_bucket["music_votes"] = votes_map
    data[str(guild_id)] = guild_bucket
    _save_runtime(data)
    return True, len(approve_ids), len(reject_ids)


async def fetch_music_metadata(url: str) -> dict[str, str | None]:
    """Extrai título, autor e thumbnail via APIs públicas (YouTube, Deezer, Spotify)."""
    result: dict[str, str | None] = {"title": None, "author": None, "thumbnail": None}
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower().split(":")[0]
    timeout = aiohttp.ClientTimeout(total=6)

    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if "youtube.com" in host or "youtu.be" in host:
                async with session.get(
                    "https://www.youtube.com/oembed",
                    params={"url": url, "format": "json"},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        result["title"] = data.get("title")
                        result["author"] = data.get("author_name")
                        result["thumbnail"] = data.get("thumbnail_url")
            elif "deezer." in host:
                track_match = re.search(r"/track/(\d+)", parsed.path)
                if track_match:
                    track_id = track_match.group(1)
                    async with session.get(
                        f"https://api.deezer.com/track/{track_id}"
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            result["title"] = data.get("title")
                            artist = data.get("artist")
                            if isinstance(artist, dict):
                                result["author"] = artist.get("name")
                            album = data.get("album")
                            if isinstance(album, dict):
                                result["thumbnail"] = album.get(
                                    "cover_medium"
                                ) or album.get("cover")
                if not result["title"]:
                    async with session.get(
                        "https://api.deezer.com/oembed",
                        params={"url": url},
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            result["title"] = data.get("title")
                            result["author"] = data.get("author_name")
                            result["thumbnail"] = data.get("thumbnail_url")
            elif "spotify." in host:
                async with session.get(
                    "https://open.spotify.com/oembed",
                    params={"url": url},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        result["title"] = data.get("title")
                        result["author"] = data.get("author_name")
                        result["thumbnail"] = data.get("thumbnail_url")
                if not result["author"]:
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            html = await resp.text()
                            og_desc = re.search(
                                r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
                                html,
                                re.IGNORECASE,
                            )
                            if og_desc:
                                parts = [p.strip() for p in og_desc.group(1).split("·")]
                                if parts and parts[0]:
                                    result["author"] = parts[0]
    except Exception:
        return result

    return result


def color_to_button_style(color: int) -> discord.ButtonStyle:
    """Mapeia uma cor RGB para o ButtonStyle mais próximo do Discord."""
    for _, preset_color, style in COLOR_PRESETS.values():
        if color == preset_color:
            return style

    r = (color >> 16) & 0xFF
    g = (color >> 8) & 0xFF
    b = color & 0xFF

    best_style = discord.ButtonStyle.primary
    best_dist = float("inf")
    for style, (ar, ag, ab) in STYLE_RGB_ANCHORS:
        dist = (r - ar) ** 2 + (g - ag) ** 2 + (b - ab) ** 2
        if dist < best_dist:
            best_dist = dist
            best_style = style
    return best_style


def is_valid_http_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def is_valid_music_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    host = parsed.netloc.lower().split(":")[0]
    return any(
        host == allowed or host.endswith(f".{allowed}")
        for allowed in ALLOWED_MUSIC_HOSTS
    )


def build_panel_embed(guild: discord.Guild, config: dict) -> discord.Embed:
    """Constrói o embed do painel (usado na prévia e na publicação definitiva)."""
    embed = discord.Embed(
        title=config["title"],
        description=config["description"],
        color=discord.Color(config["color"]),
    )
    if config.get("banner_url"):
        embed.set_image(url=config["banner_url"])
    embed.set_footer(text=f"{guild.name} • PAINEL DE SUGESTÃO")
    return embed


def build_preview_summary(guild: discord.Guild, config: dict) -> str:
    tipo_label = "🎵 Música" if config["type"] == "musica" else "💡 Geral"
    target_id = config.get("target_channel_id")
    publish_id = config.get("publish_channel_id")
    target_txt = f"<#{target_id}>" if target_id else "❌ *Não selecionado*"
    publish_txt = f"<#{publish_id}>" if publish_id else "📍 *Canal atual*"
    banner_txt = "✅ Configurado" if config.get("banner_url") else "Nenhum"
    return (
        f"**Prévia do Painel de Sugestões**\n"
        f"• **Tipo:** {tipo_label}\n"
        f"• **Cor:** `#{config['color']:06X}`\n"
        f"• **Canal de destino das respostas:** {target_txt}\n"
        f"• **Canal de publicação:** {publish_txt}\n"
        f"• **Banner:** {banner_txt}"
    )


class MusicaVotacaoView(discord.ui.View):
    """Botões persistentes de votação (Aprovar / Recusar) com voto único."""

    def __init__(self, approve_count: int = 0, reject_count: int = 0) -> None:
        super().__init__(timeout=None)
        self.aprovar_btn.label = f"✅ Aprovar ({approve_count})"
        self.recusar_btn.label = f"❌ Recusar ({reject_count})"

    async def _handle_vote(
        self, interaction: discord.Interaction, approve: bool
    ) -> None:
        if not interaction.guild or not interaction.message:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )

        voted, approve_count, reject_count = record_music_vote(
            interaction.guild.id,
            interaction.message.id,
            interaction.user.id,
            approve=approve,
        )
        if not voted:
            return await interaction.response.send_message(
                "⚠️ Você já votou nesta sugestão de música! Cada membro pode votar apenas uma vez.",
                ephemeral=True,
            )

        tz = await get_guild_timezone(interaction.guild.id)
        horario = format_now(tz, fmt="%d/%m/%Y %H:%M:%S")
        updated_view = MusicaVotacaoView(
            approve_count=approve_count, reject_count=reject_count
        )

        if interaction.message.embeds:
            embed = interaction.message.embeds[0].copy()
            embed.set_footer(
                text=f"{interaction.guild.name} • Último voto às {horario}"
            )
            await interaction.response.edit_message(embed=embed, view=updated_view)
        else:
            await interaction.response.edit_message(view=updated_view)

    @discord.ui.button(
        label="✅ Aprovar (0)",
        style=discord.ButtonStyle.success,
        custom_id="sugestoes:voto:aprovar",
    )
    async def aprovar_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self._handle_vote(interaction, approve=True)

    @discord.ui.button(
        label="❌ Recusar (0)",
        style=discord.ButtonStyle.danger,
        custom_id="sugestoes:voto:recusar",
    )
    async def recusar_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self._handle_vote(interaction, approve=False)


class MusicaSugestaoModal(discord.ui.Modal, title="🎵 Sugestão de Música"):
    nome_musica = discord.ui.TextInput(
        label="Nome da música",
        placeholder="Ex.: Evidências - Chitãozinho & Xororó",
        max_length=150,
        required=True,
    )
    link_musica = discord.ui.TextInput(
        label="Link (YouTube, Deezer ou Spotify)",
        placeholder="https://open.spotify.com/track/...",
        max_length=300,
        required=True,
    )

    def __init__(self, target_channel_id: int, color: int) -> None:
        super().__init__()
        self.target_channel_id = target_channel_id
        self.color = color

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )

        link = self.link_musica.value.strip()
        if not is_valid_music_url(link):
            return await interaction.response.send_message(
                "❌ Link inválido! Envie um link do **YouTube**, **Deezer** ou **Spotify**.",
                ephemeral=True,
            )

        canal = interaction.guild.get_channel(self.target_channel_id)
        if not isinstance(canal, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ O canal de destino configurado não foi encontrado.",
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        meta = await fetch_music_metadata(link)
        titulo_musica = (meta.get("title") or self.nome_musica.value.strip())[:256]
        autor_musica = (meta.get("author") or "Não identificado")[:256]

        embed = discord.Embed(
            title=f"🎵 {titulo_musica}",
            color=discord.Color(self.color),
            timestamp=discord.utils.utcnow(),
        )
        avatar = (
            interaction.user.display_avatar.url
            if interaction.user.display_avatar
            else None
        )
        embed.set_author(name=interaction.user.display_name, icon_url=avatar)
        if meta.get("thumbnail"):
            embed.set_thumbnail(url=meta["thumbnail"])
        embed.add_field(name="🎶 Música", value=titulo_musica, inline=True)
        embed.add_field(name="🎤 Autor / Artista", value=autor_musica, inline=True)
        embed.add_field(name="🔗 Link", value=link, inline=False)
        embed.add_field(
            name="👤 Enviado por",
            value=f"{interaction.user.mention} (`{interaction.user.id}`)",
            inline=False,
        )
        embed.set_footer(text=f"{interaction.guild.name} • PAINEL DE SUGESTÃO")

        try:
            await canal.send(embed=embed, view=MusicaVotacaoView())
        except discord.Forbidden:
            return await interaction.followup.send(
                "❌ Não tenho permissão para enviar mensagens no canal de destino.",
                ephemeral=True,
            )

        await interaction.followup.send(
            "✅ Sua sugestão de música foi enviada com sucesso!",
            ephemeral=True,
        )


class GeralSugestaoModal(discord.ui.Modal, title="💡 Enviar Sugestão"):
    titulo_sugestao = discord.ui.TextInput(
        label="Título",
        placeholder="Resumo curto da sua sugestão",
        max_length=150,
        required=True,
    )
    descricao_sugestao = discord.ui.TextInput(
        label="Descrição",
        style=discord.TextStyle.paragraph,
        placeholder="Explique sua ideia com detalhes...",
        max_length=1500,
        required=True,
    )

    def __init__(self, target_channel_id: int, color: int) -> None:
        super().__init__()
        self.target_channel_id = target_channel_id
        self.color = color

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )

        canal = interaction.guild.get_channel(self.target_channel_id)
        if not isinstance(canal, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ O canal de destino configurado não foi encontrado.",
                ephemeral=True,
            )

        embed = discord.Embed(
            title=f"💡 {self.titulo_sugestao.value.strip()}",
            description=self.descricao_sugestao.value.strip(),
            color=discord.Color(self.color),
            timestamp=discord.utils.utcnow(),
        )
        avatar = (
            interaction.user.display_avatar.url
            if interaction.user.display_avatar
            else None
        )
        embed.set_author(name=interaction.user.display_name, icon_url=avatar)
        embed.add_field(
            name="👤 Enviado por",
            value=f"{interaction.user.mention} (`{interaction.user.id}`)",
            inline=False,
        )
        embed.set_footer(text=f"{interaction.guild.name} • PAINEL DE SUGESTÃO")

        try:
            await canal.send(embed=embed)
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ Não tenho permissão para enviar mensagens no canal de destino.",
                ephemeral=True,
            )

        await interaction.response.send_message(
            "✅ Sua sugestão foi enviada com sucesso!",
            ephemeral=True,
        )


class BotaoSugestao(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"sugestoes:abrir:(?P<ptype>musica|geral):(?P<style>primary|success|danger|secondary)",
):
    """Botão persistente do painel de sugestões publicado."""

    def __init__(
        self, panel_type: str, button_style: discord.ButtonStyle, label: str
    ) -> None:
        self.panel_type = panel_type
        super().__init__(
            discord.ui.Button(
                label=label,
                style=button_style,
                custom_id=f"sugestoes:abrir:{panel_type}:{button_style.name}",
            )
        )

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> Self:
        panel_type = match.group("ptype")
        style_name = match.group("style")
        style = getattr(discord.ButtonStyle, style_name, discord.ButtonStyle.primary)
        label = item.label or TYPE_DEFAULTS[panel_type]["button_label"]
        return cls(panel_type, style, label)

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )

        config = get_guild_suggestion_config(interaction.guild.id)
        published_meta = None
        if interaction.message:
            published_meta = config.get("published_panels", {}).get(
                str(interaction.message.id)
            )

        panel_type = (
            published_meta.get("type")
            if isinstance(published_meta, dict)
            and published_meta.get("type") in TYPE_DEFAULTS
            else self.panel_type
        )
        target_channel_id = (
            _parse_optional_int(published_meta.get("target_channel_id"))
            if isinstance(published_meta, dict)
            else None
        ) or config.get("target_channel_id")
        color = (
            _parse_optional_int(published_meta.get("color"))
            if isinstance(published_meta, dict)
            else None
        )
        if color is None:
            color = config["color"]

        if not target_channel_id:
            return await interaction.response.send_message(
                "❌ Nenhum canal de destino está configurado para este painel.",
                ephemeral=True,
            )

        if panel_type == "musica":
            await interaction.response.send_modal(
                MusicaSugestaoModal(target_channel_id, color)
            )
        else:
            await interaction.response.send_modal(
                GeralSugestaoModal(target_channel_id, color)
            )


class PainelPublicadoView(discord.ui.View):
    def __init__(self, panel_type: str, color: int, button_label: str) -> None:
        super().__init__(timeout=None)
        self.add_item(
            BotaoSugestao(panel_type, color_to_button_style(color), button_label)
        )


class EditarTextoModal(discord.ui.Modal, title="✏️ Editar Texto do Painel"):
    titulo = discord.ui.TextInput(
        label="Título do embed",
        max_length=256,
        required=True,
    )
    descricao = discord.ui.TextInput(
        label="Texto / Descrição do embed",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=True,
    )
    texto_botao = discord.ui.TextInput(
        label="Texto do botão",
        max_length=80,
        required=True,
    )

    def __init__(self, view: ConfigPainelView, config: dict) -> None:
        super().__init__()
        self.config_view = view
        self.titulo.default = config["title"]
        self.descricao.default = config["description"]
        self.texto_botao.default = config["button_label"]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        config["title"] = self.titulo.value.strip()
        config["description"] = self.descricao.value.strip()
        config["button_label"] = self.texto_botao.value.strip()
        save_guild_suggestion_config(interaction.guild.id, config)
        await self.config_view.refresh(interaction)


class CorHexModal(discord.ui.Modal, title="🎨 Cor Personalizada (Hex)"):
    hex_input = discord.ui.TextInput(
        label="Código Hex da cor",
        placeholder="Ex.: #5865F2 ou FF5500",
        min_length=6,
        max_length=7,
        required=True,
    )

    def __init__(self, view: ConfigPainelView, current_color: int) -> None:
        super().__init__()
        self.config_view = view
        self.hex_input.default = f"#{current_color:06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        raw = self.hex_input.value.strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
            return await interaction.response.send_message(
                "❌ Cor inválida! Informe um código hexadecimal de 6 dígitos (ex.: `#5865F2`).",
                ephemeral=True,
            )
        config = get_guild_suggestion_config(interaction.guild.id)
        config["color"] = int(raw, 16)
        save_guild_suggestion_config(interaction.guild.id, config)
        await self.config_view.refresh(interaction)


class BannerModal(discord.ui.Modal, title="🖼️ Banner Opcional"):
    banner_input = discord.ui.TextInput(
        label="URL da imagem do banner (vazio para remover)",
        placeholder="https://exemplo.com/banner.png",
        max_length=500,
        required=False,
    )

    def __init__(self, view: ConfigPainelView, current_banner: str | None) -> None:
        super().__init__()
        self.config_view = view
        if current_banner:
            self.banner_input.default = current_banner

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        url = self.banner_input.value.strip()
        if url and not is_valid_http_url(url):
            return await interaction.response.send_message(
                "❌ URL inválida! Informe um link começando com `http://` ou `https://`, ou deixe vazio para remover.",
                ephemeral=True,
            )
        config = get_guild_suggestion_config(interaction.guild.id)
        config["banner_url"] = url or None
        save_guild_suggestion_config(interaction.guild.id, config)
        await self.config_view.refresh(interaction)


class ConfigPainelView(discord.ui.View):
    """View interativa de configuração e prévia do Painel de Sugestões."""

    def __init__(self, guild_id: int, author_id: int) -> None:
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.author_id = author_id
        self._sync_components()

    def _sync_components(self) -> None:
        config = get_guild_suggestion_config(self.guild_id)
        current_type = config["type"]
        current_color = config["color"]

        self.tipo_select.options = [
            discord.SelectOption(
                label="Música",
                value="musica",
                description="Modal com nome da música e link (YouTube, Deezer ou Spotify)",
                emoji="🎵",
                default=(current_type == "musica"),
            ),
            discord.SelectOption(
                label="Geral",
                value="geral",
                description="Modal com título e descrição da sugestão",
                emoji="💡",
                default=(current_type == "geral"),
            ),
        ]

        color_options: list[discord.SelectOption] = []
        matched_preset = False
        for key, (label, hex_val, _) in COLOR_PRESETS.items():
            is_default = current_color == hex_val
            if is_default:
                matched_preset = True
            color_options.append(
                discord.SelectOption(label=label, value=key, default=is_default)
            )
        color_options.append(
            discord.SelectOption(
                label="🎨 Cor Hex Personalizada...",
                value="custom_hex",
                description="Digite um código hexadecimal (ex.: #FF5500)",
                default=not matched_preset,
            )
        )
        self.cor_select.options = color_options
        self.publicar_btn.style = color_to_button_style(current_color)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Apenas quem abriu esta configuração pode interagir com ela.",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        self._sync_components()
        config = get_guild_suggestion_config(interaction.guild.id)
        await interaction.response.edit_message(
            content=build_preview_summary(interaction.guild, config),
            embed=build_panel_embed(interaction.guild, config),
            view=self,
        )

    @discord.ui.select(placeholder="Escolha o tipo do painel...", row=0)
    async def tipo_select(
        self, interaction: discord.Interaction, select: discord.ui.Select
    ) -> None:
        if not interaction.guild:
            return
        new_type = select.values[0]
        config = get_guild_suggestion_config(interaction.guild.id)
        old_type = config["type"]
        if new_type != old_type and new_type in TYPE_DEFAULTS:
            old_defaults = TYPE_DEFAULTS[old_type]
            new_defaults = TYPE_DEFAULTS[new_type]
            if config["title"] == old_defaults["title"]:
                config["title"] = new_defaults["title"]
            if config["description"] == old_defaults["description"]:
                config["description"] = new_defaults["description"]
            if config["button_label"] == old_defaults["button_label"]:
                config["button_label"] = new_defaults["button_label"]
            config["type"] = new_type
            save_guild_suggestion_config(interaction.guild.id, config)
        await self.refresh(interaction)

    @discord.ui.select(placeholder="Escolha a cor do embed...", row=1)
    async def cor_select(
        self, interaction: discord.Interaction, select: discord.ui.Select
    ) -> None:
        if not interaction.guild:
            return
        choice = select.values[0]
        config = get_guild_suggestion_config(interaction.guild.id)
        if choice == "custom_hex":
            return await interaction.response.send_modal(
                CorHexModal(self, config["color"])
            )
        if choice in COLOR_PRESETS:
            config["color"] = COLOR_PRESETS[choice][1]
            save_guild_suggestion_config(interaction.guild.id, config)
        await self.refresh(interaction)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Canal de destino das respostas...",
        min_values=1,
        max_values=1,
        row=2,
    )
    async def canal_destino_select(
        self, interaction: discord.Interaction, select: discord.ui.ChannelSelect
    ) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        config["target_channel_id"] = select.values[0].id
        save_guild_suggestion_config(interaction.guild.id, config)
        await self.refresh(interaction)

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Canal para publicar o painel (opcional — padrão: canal atual)...",
        min_values=1,
        max_values=1,
        row=3,
    )
    async def canal_publicar_select(
        self, interaction: discord.Interaction, select: discord.ui.ChannelSelect
    ) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        config["publish_channel_id"] = select.values[0].id
        save_guild_suggestion_config(interaction.guild.id, config)
        await self.refresh(interaction)

    @discord.ui.button(
        label="✏️ Editar texto", style=discord.ButtonStyle.secondary, row=4
    )
    async def editar_texto_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        await interaction.response.send_modal(EditarTextoModal(self, config))

    @discord.ui.button(label="🖼️ Banner", style=discord.ButtonStyle.secondary, row=4)
    async def banner_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        await interaction.response.send_modal(
            BannerModal(self, config.get("banner_url"))
        )

    @discord.ui.button(
        label="Publicar painel", style=discord.ButtonStyle.primary, emoji="🚀", row=4
    )
    async def publicar_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not interaction.guild:
            return
        config = get_guild_suggestion_config(interaction.guild.id)
        target_id = config.get("target_channel_id")
        if not target_id:
            return await interaction.response.send_message(
                "⚠️ Selecione primeiro o **canal de destino das respostas**.",
                ephemeral=True,
            )

        publish_id = config.get("publish_channel_id")
        canal_publicar = (
            interaction.guild.get_channel(publish_id)
            if publish_id
            else interaction.channel
        )
        if not isinstance(canal_publicar, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Não foi possível identificar um canal de texto válido para publicar o painel.",
                ephemeral=True,
            )

        embed = build_panel_embed(interaction.guild, config)
        view = PainelPublicadoView(
            config["type"], config["color"], config["button_label"]
        )

        try:
            msg = await canal_publicar.send(embed=embed, view=view)
        except discord.Forbidden:
            return await interaction.response.send_message(
                f"❌ Não tenho permissão para enviar mensagens em {canal_publicar.mention}.",
                ephemeral=True,
            )

        register_published_panel(
            interaction.guild.id,
            msg.id,
            config["type"],
            target_id,
            config["color"],
        )
        await interaction.response.send_message(
            f"✅ Painel publicado em {canal_publicar.mention}! ([Ver mensagem]({msg.jump_url}))",
            ephemeral=True,
        )


class Suggestions(commands.Cog):
    """Cog do sistema universal de Painel de Sugestões."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="painel_sugestoes",
        description="Configura, visualiza prévia e publica o Painel de Sugestões",
    )
    @app_commands.default_permissions(administrator=True)
    async def painel_sugestoes(self, interaction: discord.Interaction) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "❌ Apenas **Administradores** podem usar este comando.",
                ephemeral=True,
            )

        config = get_guild_suggestion_config(interaction.guild.id)
        view = ConfigPainelView(interaction.guild.id, interaction.user.id)
        await interaction.response.send_message(
            content=build_preview_summary(interaction.guild, config),
            embed=build_panel_embed(interaction.guild, config),
            view=view,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    bot.add_dynamic_items(BotaoSugestao)
    bot.add_view(MusicaVotacaoView())
    await bot.add_cog(Suggestions(bot))
