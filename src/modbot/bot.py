"""Módulo principal do bot do Discord (ModBot).

Gerencia a classe ModBot, intents, carregamento de cogs, inicialização do Tortoise ORM
e encerramento limpo das conexões.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import discord
from discord.ext import commands, tasks
from tortoise import Tortoise

from modbot.database import TORTOISE_ORM
from modbot.database.migrations import ensure_sqlite_columns
from modbot.utils.bot_personalization import (
    STATUS_MAP,
    build_discord_activity,
    get_presence_settings,
)
from modbot.utils.multibot import MultiBotManager, write_child_runtime_state

_log = logging.getLogger(__name__)
TARGET_GUILD_ID = 1560521461561557062


class ModBot(commands.Bot):
    """Bot principal do ModBot.

    Gerencia intents, carregamento de cogs, eventos e encerramento.
    """

    def __init__(
        self,
        *,
        is_primary: bool = True,
        instance_id: str | None = None,
        instance_name: str | None = None,
    ) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.voice_states = True
        intents.message_content = True

        super().__init__(command_prefix="!", intents=intents)
        self.is_primary = is_primary
        self.instance_id = instance_id
        self.instance_name = instance_name or ("Matriz" if is_primary else "Secundário")
        self.multibot_manager: MultiBotManager | None = (
            MultiBotManager(self) if is_primary else None
        )
        self._children_started = False
        self._status_index = 0
        self.tree.interaction_check = self._global_tree_interaction_check
        self.add_check(self._global_prefix_check)

    async def _is_guild_configured(self, guild_id: int) -> bool:
        from modbot.database.models import GuildConfig

        cfg = await GuildConfig.get_or_none(guild_id=guild_id)
        return bool(
            cfg is not None
            and (
                getattr(cfg, "setup_completed", False) or cfg.master_role_id is not None
            )
        )

    async def _global_tree_interaction_check(
        self, interaction: discord.Interaction
    ) -> bool:
        if interaction.guild is None:
            return True
        cmd = interaction.command
        if cmd is not None and cmd.name == "setup":
            return True
        if await self._is_guild_configured(interaction.guild.id):
            return True

        msg = (
            "⚠️ Este servidor está **Não configurado** neste bot.\n"
            "Execute o comando `/setup` primeiro para concluir a configuração inicial "
            "e liberar os comandos do servidor."
        )
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
        return False

    async def _global_prefix_check(self, ctx: commands.Context[commands.Bot]) -> bool:
        if ctx.guild is None:
            return True
        if await self._is_guild_configured(ctx.guild.id):
            return True
        await ctx.reply(
            "⚠️ Este servidor está **Não configurado** neste bot. "
            "Execute o comando `/setup` primeiro para liberar os comandos.",
            mention_author=False,
        )
        return False

    async def setup_hook(self) -> None:
        if self.is_primary or not getattr(Tortoise, "_inited", False):
            await Tortoise.init(config=TORTOISE_ORM)
            await Tortoise.generate_schemas(safe=True)
            await self._ensure_sqlite_columns()

        cogs_dir = Path(__file__).parent / "cogs"

        for path in sorted(cogs_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue

            extension = f"modbot.cogs.{path.stem}"
            await self.load_extension(extension)
            _log.info("Cog carregado: %s", extension)

        # Sincroniza os comandos de barra com o Discord de forma resiliente
        try:
            synced = await self.tree.sync()
            _log.info(
                "Sincronização concluída: %s comandos de aplicação registrados.",
                len(synced),
            )
        except discord.HTTPException as exc:
            _log.warning(
                "Falha ao sincronizar comandos no boot (possível rate limit do Discord): %s. "
                "Use o comando /sync manualmente se necessário.",
                exc,
            )

    async def _ensure_sqlite_columns(self) -> None:
        """Adiciona colunas novas em bancos SQLite existentes sem perda de dados."""
        await ensure_sqlite_columns()

    async def _sync_child_state(self, *, status: str = "online") -> None:
        if not self.is_primary and self.instance_id:
            try:
                await write_child_runtime_state(self.instance_id, self, status=status)
            except Exception as exc:
                _log.warning(
                    "Falha ao gravar runtime_state da instância %s: %s",
                    self.instance_id,
                    exc,
                )

    @tasks.loop(seconds=30)
    async def rotate_presence(self) -> None:
        await self._sync_child_state(status="online")
        guild = self.get_guild(TARGET_GUILD_ID) or (
            self.guilds[0] if self.guilds else None
        )
        member_count = (
            guild.member_count if guild and guild.member_count is not None else 0
        )
        guild_name = guild.name if guild else "Servidor"
        cfg = get_presence_settings()
        phrases = cfg["phrases"]
        raw_phrase = phrases[self._status_index % len(phrases)]
        self._status_index = (self._status_index + 1) % len(phrases)
        phrase = raw_phrase.replace("{membros}", str(member_count)).replace(
            "{servidor}", guild_name
        )
        status = STATUS_MAP.get(cfg["status_type"], discord.Status.online)
        activity = (
            None
            if status == discord.Status.invisible
            else build_discord_activity(cfg["activity_type"], phrase)
        )
        await self.change_presence(status=status, activity=activity)

    @rotate_presence.before_loop
    async def before_rotate_presence(self) -> None:
        await self.wait_until_ready()

    async def on_ready(self) -> None:
        if not self.rotate_presence.is_running():
            self.rotate_presence.start()
        await self._sync_child_state(status="online")
        if (
            self.is_primary
            and self.multibot_manager is not None
            and not self._children_started
        ):
            self._children_started = True
            asyncio.create_task(self.multibot_manager.start_enabled_instances())
        _log.info(
            "[%s] Conectado como %s (ID: %s)",
            self.instance_name,
            self.user,
            self.user.id if self.user else "desconhecido",
        )

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._sync_child_state(status="online")

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        await self._sync_child_state(status="online")

    async def close(self) -> None:
        if self.rotate_presence.is_running():
            self.rotate_presence.cancel()
        if self.is_primary and self.multibot_manager is not None:
            try:
                await self.multibot_manager.stop_all()
            except Exception as exc:
                _log.warning("Falha ao encerrar instâncias secundárias: %s", exc)
        try:
            if self.is_primary and getattr(Tortoise, "_inited", False):
                await Tortoise.close_connections()
        except Exception as exc:
            _log.warning("Falha ao fechar conexões com banco: %s", exc)
        finally:
            await super().close()
