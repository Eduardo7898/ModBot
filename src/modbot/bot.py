"""Módulo principal do bot do Discord (ModBot).

Gerencia a classe ModBot, intents, carregamento de cogs, inicialização do Tortoise ORM
e encerramento limpo das conexões.
"""

from __future__ import annotations

import logging
from pathlib import Path

import discord
from discord.ext import commands, tasks
from tortoise import Tortoise

from modbot.database import TORTOISE_ORM
from modbot.utils.bot_personalization import (
    STATUS_MAP,
    build_discord_activity,
    get_presence_settings,
)

_log = logging.getLogger(__name__)
TARGET_GUILD_ID = 1560521461561557062
STREAMING_URL = "https://www.twitch.tv/discord"


class ModBot(commands.Bot):
    """Bot principal do ModBot.

    Gerencia intents, carregamento de cogs, eventos e encerramento.
    """

    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.voice_states = True
        intents.message_content = True

        super().__init__(command_prefix="!", intents=intents)
        self._status_index = 0

    
    async def setup_hook(self) -> None:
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
        conn = Tortoise.get_connection("default")
        try:
            columns = await conn.execute_query_dict("PRAGMA table_info(guild_configurations)")
        except Exception:
            return
        col_names = {col["name"] for col in columns}
        if not col_names:
            return

        migrations: list[tuple[str, str]] = [
            ("timezone", "VARCHAR(64) NOT NULL DEFAULT 'America/Sao_Paulo'"),
            ("mod_security_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_tickets_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_welcome_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_voice_logs_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_staff_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_team_set_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("mod_presence_enabled", "INTEGER NOT NULL DEFAULT 1"),
            ("presence_channel_id", "BIGINT NULL"),
            ("presence_special_role_id", "BIGINT NULL"),
        ]
        for col_name, col_def in migrations:
            if col_name not in col_names:
                await conn.execute_script(
                    f"ALTER TABLE guild_configurations ADD COLUMN {col_name} {col_def}"
                )
                _log.info("Coluna '%s' adicionada à tabela guild_configurations.", col_name)


    @tasks.loop(seconds=30)
    async def rotate_presence(self) -> None:
        guild = self.get_guild(TARGET_GUILD_ID)
        member_count = guild.member_count if guild and guild.member_count is not None else 0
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
        _log.info(
            "Conectado como %s (ID: %s)",
            self.user,
            self.user.id if self.user else "desconhecido",
        )

    async def close(self) -> None:
        if self.rotate_presence.is_running():
            self.rotate_presence.cancel()
        try:
            if getattr(Tortoise, "_inited", False):
                await Tortoise.close_connections()
        except Exception as exc:
            _log.warning("Falha ao fechar conexões com banco: %s", exc)
        finally:
            await super().close()
