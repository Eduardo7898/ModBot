"""Cog do comando /enviar_mensagem com painel interativo em Discord Components V2."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands

from modbot.database.models import GuildConfig, get_guild_config
from modbot.utils.timezone import DEFAULT_TIMEZONE, resolve_timezone, validate_timezone

DEFAULT_ACCENT_COLOR = 0x5865F2
MAX_IMAGE_SIZE_BYTES = 25 * 1024 * 1024
ALLOWED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
RUNTIME_FILE = Path(os.getenv("MODBOT_DATA_DIR", "data")) / "messenger_runtime.json"

NATIVE_COLORS: list[tuple[str, str, int, str]] = [
    ("Azul (Padrão)", "5865F2", 0x5865F2, "🔵"),
    ("Verde", "57F287", 0x57F287, "🟢"),
    ("Vermelho", "ED4245", 0xED4245, "🔴"),
    ("Amarelo", "FEE75C", 0xFEE75C, "🟡"),
    ("Roxo", "9B59B6", 0x9B59B6, "🟣"),
    ("Branco", "FFFFFF", 0xFFFFFF, "⚪"),
    ("Preto", "23272A", 0x23272A, "⚫"),
]

COLOR_NAME_BY_VALUE: dict[int, str] = {val: name for name, _, val, _ in NATIVE_COLORS}


def _load_runtime() -> dict[str, dict[str, int]]:
    if not RUNTIME_FILE.exists():
        return {}
    try:
        data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_runtime(data: dict[str, dict[str, int]]) -> None:
    from modbot.utils.json_store import atomic_write_json

    atomic_write_json(RUNTIME_FILE, data)


def get_saved_color(guild_id: int, user_id: int) -> int:
    """Retorna a cor salva para o usuário ou padrão do servidor."""
    data = _load_runtime()
    guild_data = data.get(str(guild_id), {})
    user_color = guild_data.get(f"user:{user_id}")
    if isinstance(user_color, int) and 0 <= user_color <= 0xFFFFFF:
        return user_color
    guild_color = guild_data.get("default")
    if isinstance(guild_color, int) and 0 <= guild_color <= 0xFFFFFF:
        return guild_color
    return DEFAULT_ACCENT_COLOR


def save_color_preference(guild_id: int, user_id: int, color: int) -> None:
    """Salva a cor escolhida para os próximos envios do usuário e do servidor."""
    data = _load_runtime()
    gkey = str(guild_id)
    guild_data = data.setdefault(gkey, {})
    guild_data[f"user:{user_id}"] = color
    guild_data["default"] = color
    _save_runtime(data)


def _format_color_label(color: int) -> str:
    hex_str = f"#{color:06X}"
    name = COLOR_NAME_BY_VALUE.get(color)
    return f"{name} (`{hex_str}`)" if name else f"Personalizada (`{hex_str}`)"


def _parse_hex_color(raw: str) -> int | None:
    cleaned = raw.strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        val = int(cleaned, 16)
    except ValueError:
        return None
    return val if 0 <= val <= 0xFFFFFF else None


def _is_valid_http_url(url: str) -> bool:
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _validate_image_attachment(foto: discord.Attachment) -> str | None:
    """Valida tipo e tamanho do anexo de imagem. Retorna erro ou None."""
    valid_type = (
        foto.content_type.startswith("image/")
        if foto.content_type
        else foto.filename.lower().endswith(ALLOWED_IMAGE_EXTENSIONS)
    )
    if not valid_type:
        return "❌ O anexo precisa ser uma imagem válida (PNG, JPG, JPEG, GIF ou WEBP)."
    if foto.size > MAX_IMAGE_SIZE_BYTES:
        return "❌ A imagem anexada excede o limite máximo de 25 MB."
    return None


def _resolve_inline_mentions(text: str, guild: discord.Guild) -> str:
    """Converte @nome digitado no texto em menção real <@id> quando encontrar."""
    name_map: dict[str, str] = {}
    for m in guild.members:
        name_map[m.name.lower()] = m.mention
        name_map[m.display_name.lower()] = m.mention
    for r in guild.roles:
        if not r.is_default():
            name_map[r.name.lower()] = r.mention

    def _sub(match: re.Match[str]) -> str:
        token = match.group(1)
        low = token.lower()
        if low in ("everyone", "here"):
            return f"@{low}"
        return name_map.get(low, match.group(0))

    return re.sub(r"@([A-Za-z0-9_.\-]{2,32})", _sub, text)


async def _has_messenger_permission(interaction: discord.Interaction) -> bool:
    """Permite Admin, Gerenciar Mensagens, Mencionar everyone ou Cargo Master."""
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        return False
    perms = interaction.user.guild_permissions
    if perms.administrator or perms.manage_messages or perms.mention_everyone:
        return True
    config = await get_guild_config(interaction.guild.id)
    if config.master_role_id and any(
        role.id == config.master_role_id for role in interaction.user.roles
    ):
        return True
    msg = (
        "❌ Você precisa da permissão **Administrador**, **Gerenciar Mensagens**, "
        "**Mencionar @everyone** ou do **Cargo Master** para usar este comando."
    )
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)
    return False


def _format_setup_datetime(config: GuildConfig) -> str:
    """Formata data/hora conforme /setup; usa DD/MM/AAAA HH:mm como fallback."""
    valid_tz = validate_timezone(getattr(config, "timezone", None))
    tz_zone = resolve_timezone(valid_tz or DEFAULT_TIMEZONE)
    now = datetime.now(tz_zone)

    date_fmt = getattr(config, "date_format", None) or "%d/%m/%Y"
    time_fmt = getattr(config, "time_format", None) or "%H:%M"
    if time_fmt == "12h":
        time_fmt = "%I:%M %p"
    elif time_fmt == "24h":
        time_fmt = "%H:%M"

    try:
        return now.strftime(f"{date_fmt} {time_fmt}")
    except ValueError:
        return now.strftime("%d/%m/%Y %H:%M")


def _populate_message_view(
    view: discord.ui.LayoutView,
    *,
    texto: str,
    titulo: str | None = None,
    mention_line: str | None = None,
    media_url: str | None = None,
    link_url: str | None = None,
    link_label: str | None = None,
    footer_text: str,
    accent_color: int = DEFAULT_ACCENT_COLOR,
) -> None:
    """Adiciona menções fora/acima do Container e constrói o Container V2."""
    if mention_line:
        view.add_item(discord.ui.TextDisplay(mention_line))

    items: list[discord.ui.Item] = []

    body = f"# {titulo}\n\n{texto}" if titulo else texto
    items.append(discord.ui.TextDisplay(body))

    if media_url:
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(media_url)))

    if link_url:
        btn_label = (link_label or "Acessar Link").strip()[:80]
        items.append(
            discord.ui.ActionRow(
                discord.ui.Button(
                    label=btn_label,
                    style=discord.ButtonStyle.link,
                    url=link_url,
                    emoji="🔗",
                )
            )
        )

    items.append(
        discord.ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small)
    )
    items.append(discord.ui.TextDisplay(f"-# {footer_text}"))

    view.add_item(discord.ui.Container(*items, accent_color=accent_color))


class MensagemPersonalizadaLayout(discord.ui.LayoutView):
    """Mensagem final enviada no canal alvo usando Discord Components V2."""

    def __init__(
        self,
        *,
        texto: str,
        titulo: str | None = None,
        mention_line: str | None = None,
        media_url: str | None = None,
        link_url: str | None = None,
        link_label: str | None = None,
        footer_text: str,
        accent_color: int = DEFAULT_ACCENT_COLOR,
    ) -> None:
        super().__init__(timeout=None)
        _populate_message_view(
            self,
            texto=texto,
            titulo=titulo,
            mention_line=mention_line,
            media_url=media_url,
            link_url=link_url,
            link_label=link_label,
            footer_text=footer_text,
            accent_color=accent_color,
        )


class CorHexModal(discord.ui.Modal, title="Cor Hexadecimal Personalizada"):
    hex_input = discord.ui.TextInput(
        label="Código HEX da cor",
        placeholder="Ex: #5865F2 ou FF5733",
        required=True,
        min_length=6,
        max_length=7,
    )

    def __init__(self, panel: EnviarMensagemPanel) -> None:
        super().__init__()
        self.panel = panel
        self.hex_input.default = f"#{panel.accent_color:06X}"

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        color_val = _parse_hex_color(self.hex_input.value)
        if color_val is None:
            return await interaction.response.send_message(
                "⚠️ Código HEX inválido. Use 6 dígitos hexadecimais, ex: `#5865F2`.",
                ephemeral=True,
            )
        self.panel.accent_color = color_val
        save_color_preference(interaction.guild.id, interaction.user.id, color_val)
        self.panel.rebuild()
        await interaction.response.edit_message(view=self.panel)


class AnexarFotoModal(discord.ui.Modal, title="Anexar Foto / Imagem"):
    arquivo = discord.ui.Label(
        text="Selecione uma imagem da galeria",
        description="Formatos aceitos: PNG, JPG, JPEG, GIF ou WEBP (máx. 25 MB).",
        component=discord.ui.FileUpload(min_values=1, max_values=1, required=True),
    )

    def __init__(
        self,
        panel: EnviarMensagemPanel,
        *,
        target_view: discord.ui.LayoutView | None = None,
    ) -> None:
        super().__init__()
        self.panel = panel
        self.target_view = target_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        upload = self.arquivo.component
        if not isinstance(upload, discord.ui.FileUpload) or not upload.values:
            return await interaction.response.send_message(
                "❌ Nenhuma imagem foi enviada.", ephemeral=True
            )

        foto = upload.values[0]
        err = _validate_image_attachment(foto)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)

        self.panel.foto = foto
        self.panel.rebuild()
        if isinstance(self.target_view, ConfirmarEnvioPanel):
            await self.target_view.refresh_from_setup(interaction.guild)
            await interaction.response.edit_message(view=self.target_view)
        else:
            await interaction.response.edit_message(view=self.panel)


class ConteudoMensagemModal(discord.ui.Modal, title="Configurar Conteúdo da Mensagem"):
    titulo_input = discord.ui.TextInput(
        label="Título (opcional)",
        placeholder="Ex: Aviso Importante",
        required=False,
        max_length=256,
    )
    texto_input = discord.ui.TextInput(
        label="Texto / Descrição (Markdown e @)",
        placeholder="Escreva usando **negrito**, *itálico*, @usuario...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=3500,
    )
    link_url_input = discord.ui.TextInput(
        label="Link da Mensagem / Botão (opcional)",
        placeholder="https://...",
        required=False,
        max_length=500,
    )
    link_label_input = discord.ui.TextInput(
        label="Texto do Botão de Link (opcional)",
        placeholder="Ex: Saiba Mais (padrão: Acessar Link)",
        required=False,
        max_length=80,
    )

    def __init__(
        self, panel: EnviarMensagemPanel, *, open_confirm: bool = False
    ) -> None:
        super().__init__()
        self.panel = panel
        self.open_confirm = open_confirm
        if panel.titulo:
            self.titulo_input.default = panel.titulo
        if panel.texto:
            self.texto_input.default = panel.texto
        if panel.link_url:
            self.link_url_input.default = panel.link_url
        if panel.link_label:
            self.link_label_input.default = panel.link_label

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw_link = self.link_url_input.value.strip()
        if raw_link and not _is_valid_http_url(raw_link):
            return await interaction.response.send_message(
                "⚠️ URL do botão de link inválida. Use `http://` ou `https://`.",
                ephemeral=True,
            )

        self.panel.titulo = self.titulo_input.value.strip() or None
        self.panel.texto = self.texto_input.value.strip()
        self.panel.link_url = raw_link or None
        self.panel.link_label = self.link_label_input.value.strip() or None
        self.panel.rebuild()

        if self.open_confirm and interaction.guild:
            confirm_view = await ConfirmarEnvioPanel.create(
                self.panel, interaction.guild
            )
            await interaction.response.send_message(view=confirm_view, ephemeral=True)
        else:
            await interaction.response.edit_message(view=self.panel)


class PreviewMensagemPanel(discord.ui.LayoutView):
    """Pré-visualização efêmera em Components V2 com botão Atualize."""

    def __init__(
        self, panel: EnviarMensagemPanel, guild: discord.Guild, dt_str: str
    ) -> None:
        super().__init__(timeout=300)
        self.panel = panel
        self.dt_str = dt_str
        self._build(guild)

    @classmethod
    async def create(
        cls, panel: EnviarMensagemPanel, guild: discord.Guild
    ) -> PreviewMensagemPanel:
        config = await get_guild_config(guild.id)
        dt_str = _format_setup_datetime(config)
        return cls(panel, guild, dt_str)

    def _build(self, guild: discord.Guild) -> None:
        self.clear_items()
        resolved_text = _resolve_inline_mentions(self.panel.texto, guild)
        mention_line = " ".join(self.panel.build_mention_list()) or None
        media_url = self.panel.foto.url if self.panel.foto is not None else None
        footer_text = f"Sistema de Mensagem • {guild.name} • {self.dt_str}"

        _populate_message_view(
            self,
            texto=resolved_text,
            titulo=self.panel.titulo,
            mention_line=mention_line,
            media_url=media_url,
            link_url=self.panel.link_url,
            link_label=self.panel.link_label,
            footer_text=footer_text,
            accent_color=self.panel.accent_color,
        )

        btn_refresh = discord.ui.Button(
            label="Atualize", style=discord.ButtonStyle.secondary, emoji="🔄"
        )
        btn_refresh.callback = self.on_refresh
        self.add_item(discord.ui.ActionRow(btn_refresh))

    async def on_refresh(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.panel.owner_id:
            return await interaction.response.send_message(
                "❌ Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
        if not interaction.guild:
            return
        await self.panel.sync_from_storage(interaction.guild.id, interaction.user.id)
        config = await get_guild_config(interaction.guild.id)
        self.dt_str = _format_setup_datetime(config)
        self._build(interaction.guild)
        await interaction.response.edit_message(view=self)


class ConfirmarEnvioPanel(discord.ui.LayoutView):
    """Etapa de confirmação antes do envio, com suporte a anexar/trocar/remover foto."""

    def __init__(
        self, panel: EnviarMensagemPanel, guild: discord.Guild, dt_str: str
    ) -> None:
        super().__init__(timeout=300)
        self.panel = panel
        self.dt_str = dt_str
        self._build(guild)

    @classmethod
    async def create(
        cls, panel: EnviarMensagemPanel, guild: discord.Guild
    ) -> ConfirmarEnvioPanel:
        config = await get_guild_config(guild.id)
        dt_str = _format_setup_datetime(config)
        return cls(panel, guild, dt_str)

    async def refresh_from_setup(self, guild: discord.Guild | None) -> None:
        if not guild:
            return
        await self.panel.sync_from_storage(guild.id, self.panel.owner_id)
        config = await get_guild_config(guild.id)
        self.dt_str = _format_setup_datetime(config)
        self._build(guild)

    def _build(self, guild: discord.Guild) -> None:
        self.clear_items()
        resolved_text = _resolve_inline_mentions(self.panel.texto, guild)
        mention_line = " ".join(self.panel.build_mention_list()) or None
        media_url = self.panel.foto.url if self.panel.foto is not None else None
        footer_text = f"Sistema de Mensagem • {guild.name} • {self.dt_str}"

        _populate_message_view(
            self,
            texto=resolved_text,
            titulo=self.panel.titulo,
            mention_line=mention_line,
            media_url=media_url,
            link_url=self.panel.link_url,
            link_label=self.panel.link_label,
            footer_text=footer_text,
            accent_color=self.panel.accent_color,
        )

        has_foto = self.panel.foto is not None
        foto_info = (
            f"📎 **Anexo atual:** `{self.panel.foto.filename}` "
            "(você pode manter, trocar ou remover abaixo)"
            if self.panel.foto is not None
            else "🖼️ **Anexo:** Nenhum (opcional: clique em **Anexar Foto / Imagem**)"
        )

        btn_confirm = discord.ui.Button(
            label="Confirmar e Publicar",
            style=discord.ButtonStyle.success,
            emoji="✅",
        )
        btn_confirm.callback = self.on_confirm

        btn_attach = discord.ui.Button(
            label="Trocar Foto" if has_foto else "Anexar Foto / Imagem",
            style=discord.ButtonStyle.primary,
            emoji="📎",
        )
        btn_attach.callback = self.on_attach

        btn_remove = discord.ui.Button(
            label="Remover Foto",
            style=discord.ButtonStyle.danger,
            emoji="🗑️",
            disabled=not has_foto,
        )
        btn_remove.callback = self.on_remove

        btn_refresh = discord.ui.Button(
            label="Atualize",
            style=discord.ButtonStyle.secondary,
            emoji="🔄",
        )
        btn_refresh.callback = self.on_refresh

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    "### 🚀 Confirmação de Envio — "
                    f"{self.panel.target_channel.mention}\n"
                    f"{foto_info}"
                ),
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.ActionRow(btn_confirm, btn_attach, btn_remove, btn_refresh),
                accent_color=self.panel.accent_color,
            )
        )

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.panel.owner_id:
            await interaction.response.send_message(
                "❌ Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    async def on_confirm(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await self.panel.dispatch_message(interaction)

    async def on_attach(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(
            AnexarFotoModal(self.panel, target_view=self)
        )

    async def on_remove(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        self.panel.foto = None
        self.panel.rebuild()
        self._build(interaction.guild)
        await interaction.response.edit_message(view=self)

    async def on_refresh(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        await self.refresh_from_setup(interaction.guild)
        await interaction.response.edit_message(view=self)


class EnviarMensagemPanel(discord.ui.LayoutView):
    """Painel interativo em Components V2 para configurar e enviar mensagens."""

    def __init__(
        self,
        *,
        owner_id: int,
        guild_name: str,
        target_channel: discord.TextChannel | discord.Thread,
        accent_color: int,
        datetime_preview: str,
        foto: discord.Attachment | None = None,
        initial_mention: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.guild_name = guild_name
        self.target_channel = target_channel
        self.accent_color = accent_color
        self.datetime_preview = datetime_preview
        self.foto = foto

        self.titulo: str | None = None
        self.texto: str = ""
        self.link_url: str | None = None
        self.link_label: str | None = None

        self.mention_everyone: bool = initial_mention == "@everyone"
        self.mention_here: bool = initial_mention == "@here"
        self.initial_mention: str | None = (
            None if initial_mention in ("@everyone", "@here") else initial_mention
        )
        self.selected_mentions: list[str] = []

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="📺 Canal de destino...",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=1,
        )
        self.channel_select.callback = self.on_channel_select

        color_options = [
            discord.SelectOption(label=name, value=hex_val, emoji=emoji)
            for name, hex_val, _, emoji in NATIVE_COLORS
        ]
        color_options.append(
            discord.SelectOption(
                label="Código HEX Personalizado...",
                value="custom",
                description="Digite um código como #5865F2",
                emoji="🎨",
            )
        )
        self.color_select = discord.ui.Select(
            placeholder="🎨 Cor do Container...",
            options=color_options,
            min_values=1,
            max_values=1,
        )
        self.color_select.callback = self.on_color_select

        self.mention_select = discord.ui.MentionableSelect(
            placeholder="👥 Mencionar cargos/membros",
            min_values=0,
            max_values=10,
        )
        self.mention_select.callback = self.on_mention_select

        self.btn_everyone = discord.ui.Button(
            label="@everyone", style=discord.ButtonStyle.secondary, emoji="📢"
        )
        self.btn_everyone.callback = self.on_toggle_everyone

        self.btn_here = discord.ui.Button(
            label="@here", style=discord.ButtonStyle.secondary, emoji="📣"
        )
        self.btn_here.callback = self.on_toggle_here

        self.btn_attach = discord.ui.Button(
            label="Anexar Foto / Imagem",
            style=discord.ButtonStyle.secondary,
            emoji="📎",
        )
        self.btn_attach.callback = self.on_attach_photo

        self.btn_remove_photo = discord.ui.Button(
            label="Remover Foto",
            style=discord.ButtonStyle.danger,
            emoji="🗑️",
        )
        self.btn_remove_photo.callback = self.on_remove_photo

        self.btn_edit = discord.ui.Button(
            label="Editar Conteúdo", style=discord.ButtonStyle.primary, emoji="✍️"
        )
        self.btn_edit.callback = self.on_edit_content

        self.btn_refresh = discord.ui.Button(
            label="Atualize", style=discord.ButtonStyle.secondary, emoji="🔄"
        )
        self.btn_refresh.callback = self.on_refresh

        self.btn_preview = discord.ui.Button(
            label="Pré-visualizar", style=discord.ButtonStyle.secondary, emoji="👁️"
        )
        self.btn_preview.callback = self.on_preview

        self.btn_send = discord.ui.Button(
            label="Enviar Mensagem", style=discord.ButtonStyle.success, emoji="🚀"
        )
        self.btn_send.callback = self.on_send

        self.rebuild()

    def build_mention_list(self) -> list[str]:
        parts: list[str] = []
        if self.mention_everyone:
            parts.append("@everyone")
        if self.mention_here:
            parts.append("@here")
        if self.initial_mention:
            parts.append(self.initial_mention)
        parts.extend(self.selected_mentions)
        return list(dict.fromkeys(parts))

    async def sync_from_storage(self, guild_id: int, user_id: int) -> None:
        """Recarrega cor padronizada e formato de data/hora do /setup."""
        self.accent_color = get_saved_color(guild_id, user_id)
        config = await get_guild_config(guild_id)
        self.datetime_preview = _format_setup_datetime(config)
        self.rebuild()

    def rebuild(self) -> None:
        self.clear_items()
        mentions = self.build_mention_list()
        mentions_txt = (
            ", ".join(f"`{m}`" if m in ("@everyone", "@here") else m for m in mentions)
            if mentions
            else "`Nenhuma`"
        )
        titulo_txt = f"`{self.titulo}`" if self.titulo else "`Sem título`"
        texto_preview = (
            f"`{self.texto[:70]}...`"
            if len(self.texto) > 70
            else (f"`{self.texto}`" if self.texto else "`Não preenchido`")
        )
        has_foto = self.foto is not None
        media_txt = (
            f"📎 `{self.foto.filename}` ({self.foto.size // 1024} KB)"
            if self.foto is not None
            else "`Nenhuma`"
        )
        link_txt = (
            f"[{self.link_label or 'Acessar Link'}]({self.link_url})"
            if self.link_url
            else "`Nenhum`"
        )
        color_txt = _format_color_label(self.accent_color)

        self.btn_everyone.style = (
            discord.ButtonStyle.success
            if self.mention_everyone
            else discord.ButtonStyle.secondary
        )
        self.btn_everyone.emoji = "✅" if self.mention_everyone else "📢"
        self.btn_here.style = (
            discord.ButtonStyle.success
            if self.mention_here
            else discord.ButtonStyle.secondary
        )
        self.btn_here.emoji = "✅" if self.mention_here else "📣"
        self.btn_attach.label = "Trocar Foto" if has_foto else "Anexar Foto / Imagem"
        self.btn_remove_photo.disabled = not has_foto
        self.btn_preview.disabled = not bool(self.texto)

        summary = (
            "# ✉️ Painel de Mensagem Personalizada\n\n"
            f"📺 **Canal:** {self.target_channel.mention}\n"
            f"🎨 **Cor do Container:** {color_txt}\n"
            f"📢 **Menções:** {mentions_txt}\n"
            f"📝 **Título:** {titulo_txt}\n"
            f"💬 **Texto:** {texto_preview}\n"
            f"🖼️ **Anexo da Galeria:** {media_txt}\n"
            f"🔗 **Botão de Link:** {link_txt}"
        )

        items: list[discord.ui.Item] = [discord.ui.TextDisplay(summary)]

        if self.foto is not None:
            items.append(
                discord.ui.MediaGallery(discord.MediaGalleryItem(self.foto.url))
            )

        items.extend(
            [
                discord.ui.Separator(
                    visible=True, spacing=discord.SeparatorSpacing.small
                ),
                discord.ui.ActionRow(self.channel_select),
                discord.ui.ActionRow(self.color_select),
                discord.ui.ActionRow(self.mention_select),
                discord.ui.ActionRow(
                    self.btn_everyone,
                    self.btn_here,
                    self.btn_attach,
                    self.btn_remove_photo,
                ),
                discord.ui.ActionRow(
                    self.btn_edit,
                    self.btn_refresh,
                    self.btn_preview,
                    self.btn_send,
                ),
                discord.ui.TextDisplay(
                    f"-# Sistema de Mensagem • {self.guild_name} • "
                    f"{self.datetime_preview}"
                ),
            ]
        )

        self.add_item(discord.ui.Container(*items, accent_color=self.accent_color))

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "❌ Apenas quem abriu este painel pode interagir.", ephemeral=True
            )
            return False
        return True

    async def dispatch_message(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)

        files: list[discord.File] = []
        media_url: str | None = None
        if self.foto is not None:
            file = await self.foto.to_file()
            files.append(file)
            media_url = f"attachment://{file.filename}"

        config = await get_guild_config(interaction.guild.id)
        dt_str = _format_setup_datetime(config)
        footer_text = f"Sistema de Mensagem • {interaction.guild.name} • {dt_str}"
        resolved_text = _resolve_inline_mentions(self.texto, interaction.guild)
        mention_line = " ".join(self.build_mention_list()) or None

        layout = MensagemPersonalizadaLayout(
            texto=resolved_text,
            titulo=self.titulo,
            mention_line=mention_line,
            media_url=media_url,
            link_url=self.link_url,
            link_label=self.link_label,
            footer_text=footer_text,
            accent_color=self.accent_color,
        )

        try:
            msg = await self.target_channel.send(
                view=layout,
                files=files,
                allowed_mentions=discord.AllowedMentions(
                    everyone=True, roles=True, users=True
                ),
            )
        except discord.Forbidden:
            return await interaction.followup.send(
                f"❌ Sem permissão para enviar em {self.target_channel.mention}.",
                ephemeral=True,
            )
        except discord.HTTPException as exc:
            return await interaction.followup.send(
                f"❌ Erro ao enviar a mensagem: `{exc}`", ephemeral=True
            )

        await interaction.followup.send(
            f"✅ Mensagem enviada em {self.target_channel.mention}! "
            f"([Ver mensagem]({msg.jump_url}))",
            ephemeral=True,
        )

    async def on_channel_select(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        cid = int(interaction.data["values"][0])  # type: ignore[index]
        ch = interaction.guild.get_channel(cid)
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            self.target_channel = ch
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_color_select(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        choice = interaction.data["values"][0]  # type: ignore[index]
        if choice == "custom":
            return await interaction.response.send_modal(CorHexModal(self))
        color_val = _parse_hex_color(choice)
        if color_val is not None:
            self.accent_color = color_val
            save_color_preference(interaction.guild.id, interaction.user.id, color_val)
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_mention_select(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        ids = [int(v) for v in interaction.data.get("values", [])]  # type: ignore[union-attr]
        parts: list[str] = []
        for mid in ids:
            if interaction.guild.get_role(mid):
                parts.append(f"<@&{mid}>")
            else:
                parts.append(f"<@{mid}>")
        self.selected_mentions = parts
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_toggle_everyone(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        self.mention_everyone = not self.mention_everyone
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_toggle_here(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        self.mention_here = not self.mention_here
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_attach_photo(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(AnexarFotoModal(self))

    async def on_remove_photo(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        self.foto = None
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def on_edit_content(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(
            ConteudoMensagemModal(self, open_confirm=False)
        )

    async def on_refresh(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        await self.sync_from_storage(interaction.guild.id, interaction.user.id)
        await interaction.response.edit_message(view=self)

    async def on_preview(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        if not self.texto:
            return await interaction.response.send_message(
                "⚠️ Preencha o conteúdo primeiro clicando em **Editar Conteúdo**.",
                ephemeral=True,
            )
        preview = await PreviewMensagemPanel.create(self, interaction.guild)
        await interaction.response.send_message(view=preview, ephemeral=True)

    async def on_send(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        if not self.texto:
            return await interaction.response.send_modal(
                ConteudoMensagemModal(self, open_confirm=True)
            )
        confirm_view = await ConfirmarEnvioPanel.create(self, interaction.guild)
        await interaction.response.send_message(view=confirm_view, ephemeral=True)


class Messenger(commands.Cog):
    """Envia mensagens personalizadas em Components V2 com painel interativo."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def mention_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        query = current.lstrip("@").lower().strip()
        choices: list[app_commands.Choice[str]] = []
        for special in ("@everyone", "@here"):
            if not query or query in special:
                choices.append(app_commands.Choice(name=special, value=special))

        if interaction.guild:
            for m in interaction.guild.members:
                if m.bot:
                    continue
                if (
                    not query
                    or query in m.display_name.lower()
                    or query in m.name.lower()
                ):
                    choices.append(
                        app_commands.Choice(
                            name=f"@{m.display_name} ({m.name})"[:100],
                            value=m.mention,
                        )
                    )
                if len(choices) >= 25:
                    break
        return choices[:25]

    @app_commands.command(
        name="enviar_mensagem",
        description=(
            "Envia uma mensagem em Components V2 com painel interativo de configuração."
        ),
    )
    @app_commands.describe(
        canal="Canal de destino inicial (opcional; padrão: canal atual)",
        mencionar="Usuário ou @everyone/@here para marcar (digite @ para buscar)",
        foto="Imagem/foto anexada para exibir na mensagem (opcional)",
    )
    @app_commands.autocomplete(mencionar=mention_autocomplete)
    async def enviar_mensagem(
        self,
        interaction: discord.Interaction,
        canal: discord.TextChannel | None = None,
        mencionar: str | None = None,
        foto: discord.Attachment | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await _has_messenger_permission(interaction):
            return

        target_channel = canal or interaction.channel
        if not isinstance(target_channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Use em um canal de texto.", ephemeral=True
            )
        if foto is not None:
            err = _validate_image_attachment(foto)
            if err:
                return await interaction.response.send_message(err, ephemeral=True)

        config = await get_guild_config(interaction.guild.id)
        dt_preview = _format_setup_datetime(config)
        saved_color = get_saved_color(interaction.guild.id, interaction.user.id)

        view = EnviarMensagemPanel(
            owner_id=interaction.user.id,
            guild_name=interaction.guild.name,
            target_channel=target_channel,
            accent_color=saved_color,
            datetime_preview=dt_preview,
            foto=foto,
            initial_mention=mencionar.strip() if mencionar else None,
        )
        await interaction.response.send_message(view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Messenger(bot))
