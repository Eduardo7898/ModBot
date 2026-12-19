"""Cog dedicada à verificação independente de saúde do sistema."""

from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from discord.ext import commands, tasks
from tortoise import Tortoise

from modbot.utils.timezone import DEFAULT_TIMEZONE, resolve_timezone

_log = logging.getLogger(__name__)


@dataclass(slots=True)
class SystemHealthReport:
    """Resultado consolidado das verificações de saúde do ModBot."""

    all_ok: bool
    details: list[str]
    checked_at: datetime


class SystemHealth(commands.Cog):
    """Executa verificações periódicas e independentes de DB, APIs e cogs."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.latest_report: SystemHealthReport | None = None
        self.history: deque[SystemHealthReport] = deque(maxlen=20)
        self.current_progress: str | None = None
        self._http_session: aiohttp.ClientSession | None = None
        self._last_all_ok: bool | None = None
        self._checks_since_info_log: int = 0

    async def cog_load(self) -> None:
        if self._http_session is None or self._http_session.closed:
            timeout = aiohttp.ClientTimeout(total=5)
            self._http_session = aiohttp.ClientSession(timeout=timeout)
        if not self.health_loop.is_running():
            self.health_loop.start()

    async def cog_unload(self) -> None:
        if self.health_loop.is_running():
            self.health_loop.cancel()
        if self._http_session is not None and not self._http_session.closed:
            await self._http_session.close()
        self._http_session = None

    async def _check_database(self) -> tuple[bool, str]:
        try:
            conn = Tortoise.get_connection("default")
            await conn.execute_query("SELECT 1")
            return True, "🟢 **Banco de Dados (SQLite/Tortoise):** Conectado"
        except Exception as exc:
            return (
                False,
                f"🔴 **Banco de Dados (SQLite/Tortoise):** Falha ({type(exc).__name__})",
            )

    def _check_discord(self) -> tuple[bool, str]:
        if not self.bot.is_ready() or self.bot.is_closed() or self.bot.user is None:
            return False, "🔴 **API do Discord:** Desconectada ou inicializando"
        if not math.isfinite(self.bot.latency):
            return False, "🔴 **API do Discord:** Latência indisponível"
        latency_ms = round(self.bot.latency * 1000)
        return True, f"🟢 **API do Discord:** Online (`{latency_ms}ms`)"

    async def _check_roblox(self) -> tuple[bool, str]:
        try:
            if self._http_session is None or self._http_session.closed:
                timeout = aiohttp.ClientTimeout(total=5)
                self._http_session = aiohttp.ClientSession(timeout=timeout)
            async with self._http_session.get(
                "https://users.roblox.com/v1/users/1"
            ) as resp:
                if resp.status == 200:
                    return True, "🟢 **API do Roblox:** Online"
                return False, f"🔴 **API do Roblox:** Falha (`HTTP {resp.status}`)"
        except Exception as exc:
            return (
                False,
                f"🔴 **API do Roblox:** Falha de conexão ({type(exc).__name__})",
            )

    def _check_cogs(self) -> tuple[bool, str]:
        cogs_dir = Path(__file__).parent
        expected = sorted(
            f"modbot.cogs.{p.stem}"
            for p in cogs_dir.glob("*.py")
            if not p.name.startswith("_")
        )
        loaded = set(self.bot.extensions.keys())
        missing = [
            ext.removeprefix("modbot.cogs.") for ext in expected if ext not in loaded
        ]
        total = len(expected)
        active = total - len(missing)
        if not missing:
            return True, f"🟢 **Cogs Ativas:** `{active}/{total}` carregadas"
        return (
            False,
            f"🔴 **Cogs Ativas:** `{active}/{total}` (falha em: `{', '.join(missing)}`)",
        )

    async def run_checks(self, on_progress=None) -> SystemHealthReport:
        """Executa todas as verificações com progresso descritivo e atualiza `latest_report`."""
        steps: list[str] = []

        async def _notify(step_msg: str) -> None:
            self.current_progress = step_msg
            if on_progress is not None:
                await on_progress(step_msg)

        await _notify(
            "⏳ **1/4** Testando conexão com o **Banco de Dados (SQLite/Tortoise)**..."
        )
        db_ok, db_msg = await self._check_database()
        steps.append(db_msg)

        await _notify(
            "\n".join(steps) + "\n⏳ **2/4** Validando saúde da **API do Discord**..."
        )
        discord_ok, discord_msg = self._check_discord()
        steps.append(discord_msg)

        await _notify(
            "\n".join(steps) + "\n⏳ **3/4** Testando acesso à **API do Roblox**..."
        )
        rblx_ok, rblx_msg = await self._check_roblox()
        steps.append(rblx_msg)

        await _notify(
            "\n".join(steps) + "\n⏳ **4/4** Verificando **Cogs Ativas** do sistema..."
        )
        cogs_ok, cogs_msg = self._check_cogs()
        steps.append(cogs_msg)

        self.current_progress = None
        all_ok = db_ok and discord_ok and rblx_ok and cogs_ok
        report = SystemHealthReport(
            all_ok=all_ok,
            details=steps,
            checked_at=datetime.now(timezone.utc),
        )
        self.latest_report = report
        self.history.appendleft(report)
        local_dt = report.checked_at.astimezone(resolve_timezone(DEFAULT_TIMEZONE))
        ts = local_dt.strftime("%Y-%m-%d %H:%M:%S")
        header = "OK" if report.all_ok else "FALHA"
        block = f"[{ts}] Health Check ({header})\n" + "\n".join(report.details)
        status_changed = self._last_all_ok != report.all_ok
        self._last_all_ok = report.all_ok
        self._checks_since_info_log += 1

        if not report.all_ok:
            _log.warning("Health Check detectou falha:\n%s", block)
            self._checks_since_info_log = 0
        elif status_changed or self._checks_since_info_log >= 20:
            _log.info("Health Check concluído:\n%s", block)
            self._checks_since_info_log = 0
        else:
            _log.debug("Health Check OK (%s)", ts)
        return report

    @tasks.loop(seconds=90)
    async def health_loop(self) -> None:
        await self.run_checks()

    @health_loop.before_loop
    async def before_health_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SystemHealth(bot))
