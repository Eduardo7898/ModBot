"""Cog do comando /enviar_mensagem com seletor de canal, menções e foto."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands

from modbot.utils.permissions import require_master


def _parse_hex_color(raw: str) -> int | None:
    cleaned = raw.strip().lstrip("#")
    if not cleaned:
        return 0x5865F2
    if len(cleaned) != 6:
        return None
    try:
        val = int(cleaned, 16)
    except ValueError:
        return None
    return val if 0 <= val <= 0xFFFFFF else None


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


class EnviarMensagemModal(discord.ui.Modal, title="Escrever Mensagem"):
    titulo_input = discord.ui.TextInput(
        label="Título (opcional)",
        placeholder="Ex: Aviso Importante",
        required=False,
        max_length=256,
    )
    texto_input = discord.ui.TextInput(
        label="Texto Livre (suporta formatação e @)",
        placeholder="Escreva usando **negrito**, *itálico*, @usuario...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=3500,
    )
    cor_input = discord.ui.TextInput(
        label="Cor HEX (opcional)",
        placeholder="Ex: #5865F2",
        required=False,
        max_length=12,
    )

    def __init__(self, parent_view: EnviarMensagemView) -> None:
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.guild:
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )

        color_val = _parse_hex_color(self.cor_input.value)
        if color_val is None:
            return await interaction.response.send_message(
                "⚠️ Cor inválida. Use um HEX como `#5865F2` ou deixe vazio.",
                ephemeral=True,
            )

        await interaction.response.defer(ephemeral=True)
        target = self.parent_view.target_channel
        titulo = self.titulo_input.value.strip() or None
        raw_texto = self.texto_input.value.strip()
        texto = _resolve_inline_mentions(raw_texto, interaction.guild)

        mention_parts: list[str] = []
        if self.parent_view.mention_everyone:
            mention_parts.append("@everyone")
        if self.parent_view.initial_mention:
            mention_parts.append(self.parent_view.initial_mention)
        mention_parts.extend(self.parent_view.selected_mentions)
        content = " ".join(dict.fromkeys(mention_parts)) or None

        embed = discord.Embed(
            title=titulo,
            description=texto,
            color=color_val,
            timestamp=datetime.now(UTC),
        )
        embed.set_footer(
            text=interaction.guild.name,
            icon_url=interaction.guild.icon.url if interaction.guild.icon else None,
        )

        files: list[discord.File] = []
        if self.parent_view.foto is not None:
            file = await self.parent_view.foto.to_file()
            files.append(file)
            embed.set_image(url=f"attachment://{file.filename}")

        try:
            msg = await target.send(
                content=content,
                embed=embed,
                files=files,
                allowed_mentions=discord.AllowedMentions(
                    everyone=True, roles=True, users=True
                ),
            )
        except discord.Forbidden:
            return await interaction.followup.send(
                f"❌ Sem permissão para enviar em {target.mention}.", ephemeral=True
            )

        await interaction.followup.send(
            f"✅ Mensagem enviada em {target.mention}! ([Ver]({msg.jump_url}))",
            ephemeral=True,
        )


class EnviarMensagemView(discord.ui.View):
    """Painel interativo para escolher canal, menções e abrir o modal."""

    def __init__(
        self,
        owner_id: int,
        target_channel: discord.TextChannel | discord.Thread,
        foto: discord.Attachment | None = None,
        initial_mention: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.target_channel = target_channel
        self.foto = foto
        self.initial_mention = initial_mention
        self.selected_mentions: list[str] = []
        self.mention_everyone = False

        ch_sel = discord.ui.ChannelSelect(
            placeholder="Selecione o canal de destino...",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
            row=0,
        )
        ch_sel.callback = self.on_channel_select
        self.add_item(ch_sel)

        m_sel = discord.ui.MentionableSelect(
            placeholder="Marcar usuários ou cargos (opcional)...",
            min_values=0,
            max_values=10,
            row=1,
        )
        m_sel.callback = self.on_mention_select
        self.add_item(m_sel)

    def build_embed(self) -> discord.Embed:
        everyone_txt = "✅ Sim (`@everyone`)" if self.mention_everyone else "❌ Não"
        mentions = []
        if self.initial_mention:
            mentions.append(self.initial_mention)
        mentions.extend(self.selected_mentions)
        m_txt = ", ".join(mentions) if mentions else "`Nenhuma`"
        foto_txt = f"📎 `{self.foto.filename}`" if self.foto else "`Sem foto`"
        return discord.Embed(
            title="✉️ Enviar Mensagem Personalizada",
            description=(
                f"📺 **Canal de Destino:** {self.target_channel.mention}\n"
                f"📢 **@everyone:** {everyone_txt}\n"
                f"👥 **Menções:** {m_txt}\n"
                f"🖼️ **Foto Anexada:** {foto_txt}\n\n"
                "Ajuste acima se quiser e clique em **Escrever e Enviar**."
            ),
            color=0x5865F2,
        )

    async def _check_owner(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "❌ Apenas quem abriu este menu pode interagir.", ephemeral=True
            )
            return False
        return True

    async def on_channel_select(self, interaction: discord.Interaction) -> None:
        if not await self._check_owner(interaction) or not interaction.guild:
            return
        cid = int(interaction.data["values"][0])  # type: ignore[index]
        ch = interaction.guild.get_channel(cid)
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            self.target_channel = ch
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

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
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(
        label="Escrever e Enviar", style=discord.ButtonStyle.success, emoji="✍️", row=2
    )
    async def open_modal(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._check_owner(interaction):
            return
        await interaction.response.send_modal(EnviarMensagemModal(self))

    @discord.ui.button(
        label="Alternar @everyone",
        style=discord.ButtonStyle.secondary,
        emoji="📢",
        row=2,
    )
    async def toggle_everyone(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._check_owner(interaction):
            return
        self.mention_everyone = not self.mention_everyone
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class Messenger(commands.Cog):
    """Envia mensagens personalizadas com seletor de canal, menções e foto."""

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
        description="Envia uma mensagem com canal, menções, título e foto.",
    )
    @app_commands.describe(
        mencionar="Usuário ou @everyone/@here para marcar (digite @ para buscar)",
        foto="Imagem/foto anexada para exibir na mensagem (opcional)",
    )
    @app_commands.autocomplete(mencionar=mention_autocomplete)
    async def enviar_mensagem(
        self,
        interaction: discord.Interaction,
        mencionar: str | None = None,
        foto: discord.Attachment | None = None,
    ) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message(
                "Use em um servidor.", ephemeral=True
            )
        if not await require_master(interaction):
            return
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Use em um canal de texto.", ephemeral=True
            )
        if (
            foto is not None
            and foto.content_type
            and not foto.content_type.startswith("image/")
        ):
            return await interaction.response.send_message(
                "❌ O anexo precisa ser uma imagem.", ephemeral=True
            )

        view = EnviarMensagemView(
            owner_id=interaction.user.id,
            target_channel=interaction.channel,
            foto=foto,
            initial_mention=mencionar.strip() if mencionar else None,
        )
        await interaction.response.send_message(
            embed=view.build_embed(), view=view, ephemeral=True
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Messenger(bot))
