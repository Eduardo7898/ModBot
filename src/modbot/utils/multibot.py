"""Gerenciamento de múltiplas instâncias isoladas (Multi-Bot), servidores e atualização."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

import aiohttp
import discord
from discord.ext import commands

from modbot.utils.crypto import (
    CONFIG_DIR,
    _secure_dir_permissions,
    _secure_file_permissions,
    decrypt_data,
    encrypt_data,
    load_token,
)

if TYPE_CHECKING:
    from modbot.bot import ModBot

_log = logging.getLogger(__name__)

INSTANCES_FILE = CONFIG_DIR / "instances.json"
INSTANCES_DIR = CONFIG_DIR / "instances"
REPO_URL = "https://github.com/Eduardo7898/ModBot.git"


def mask_token(token: str) -> str:
    """Retorna uma versão mascarada do token para exibição segura."""
    clean = token.strip()
    if len(clean) <= 12:
        return "******"
    return f"{clean[:6]}...{clean[-4:]}"


def build_progress_bar(percent: int, width: int = 12) -> str:
    """Monta uma barra de progresso visual em texto."""
    clamped = max(0, min(100, percent))
    filled = round((clamped / 100) * width)
    empty = width - filled
    return f"`[{'█' * filled}{'░' * empty}]` **{clamped}%**"


async def is_bot_owner(bot: commands.Bot, user: discord.abc.User) -> bool:
    """Verifica se o usuário é o dono do bot (via MODBOT_OWNER_ID ou Discord Application Owner)."""
    raw_owner_ids = (os.getenv("MODBOT_OWNER_ID") or "").strip()
    if raw_owner_ids:
        for part in raw_owner_ids.split(","):
            part = part.strip()
            if part.isdigit() and int(part) == user.id:
                return True
    try:
        return await bot.is_owner(user)
    except Exception:
        return False


async def validate_discord_token(
    token: str,
) -> tuple[bool, int | None, str | None, str]:
    """Valida um token de bot na API do Discord (/users/@me)."""
    clean = token.strip()
    if not clean or len(clean) < 20:
        return False, None, None, "❌ Token inválido (formato muito curto)."

    timeout = aiohttp.ClientTimeout(total=8)
    headers = {"Authorization": f"Bot {clean}"}
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                "https://discord.com/api/v10/users/@me", headers=headers
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    bot_id = int(data["id"])
                    username = str(data.get("username") or "Bot")
                    disc = str(data.get("discriminator") or "0")
                    tag = f"{username}#{disc}" if disc != "0" else username
                    return True, bot_id, tag, f"Token válido para `{tag}`."
                if resp.status == 401:
                    return (
                        False,
                        None,
                        None,
                        "❌ Token inválido ou rejeitado pela API do Discord (401).",
                    )
                return (
                    False,
                    None,
                    None,
                    f"❌ Erro da API do Discord ao validar token (`HTTP {resp.status}`).",
                )
    except Exception as exc:
        return (
            False,
            None,
            None,
            f"❌ Falha de conexão ao validar token ({type(exc).__name__}).",
        )


async def leave_guild_rest(token: str, guild_id: int) -> tuple[bool, str]:
    """Remove o bot de um servidor usando a API REST do Discord."""
    timeout = aiohttp.ClientTimeout(total=8)
    headers = {"Authorization": f"Bot {token.strip()}"}
    url = f"https://discord.com/api/v10/users/@me/guilds/{guild_id}"
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.delete(url, headers=headers) as resp:
                if resp.status in (200, 204):
                    return True, "Saiu do servidor com sucesso."
                return False, f"Falha da API do Discord (`HTTP {resp.status}`)."
    except Exception as exc:
        return False, f"Erro de conexão ({type(exc).__name__})."


@dataclass(slots=True)
class ServerInfo:
    """Representa um servidor conectado em qualquer instância (Matriz ou Filha)."""

    instance_key: str
    instance_label: str
    guild_id: int
    name: str
    member_count: int
    owner_id: int | None
    joined_at: str | None
    icon_url: str | None
    configured: bool = False


@dataclass(slots=True)
class BotInstanceConfig:
    """Configuração persistida de uma instância secundária do ModBot."""

    instance_id: str
    name: str
    encrypted_token: str
    enabled: bool = True
    created_at: str = ""
    bot_user_id: int | None = None
    bot_username: str | None = None


@dataclass(slots=True)
class ManagedInstance:
    """Estado em tempo de execução de uma instância secundária (subprocesso isolado)."""

    config: BotInstanceConfig
    process: asyncio.subprocess.Process | None = None
    monitor_task: asyncio.Task[None] | None = None
    status: str = "offline"  # offline | starting | online | error
    last_error: str | None = None
    started_at: datetime | None = None


def instance_dir(instance_id: str) -> Path:
    """Diretório isolado de dados e banco SQLite da instância secundária."""
    return INSTANCES_DIR / instance_id


def runtime_state_file(instance_id: str) -> Path:
    """Arquivo de estado em tempo real gravado pelo subprocesso filho."""
    return instance_dir(instance_id) / "runtime_state.json"


async def write_child_runtime_state(
    instance_id: str,
    bot: commands.Bot,
    *,
    status: str = "online",
) -> None:
    """Grava a lista de servidores e status de configuração (/setup) da instância secundária."""
    from modbot.database.models import GuildConfig

    base = instance_dir(instance_id)
    base.mkdir(parents=True, exist_ok=True)
    _secure_dir_permissions(base)

    guild_ids = [g.id for g in bot.guilds]
    configured_map: dict[int, bool] = {}
    if guild_ids:
        try:
            configs = await GuildConfig.filter(guild_id__in=guild_ids)
            for cfg in configs:
                configured_map[cfg.guild_id] = bool(
                    getattr(cfg, "setup_completed", False)
                    or cfg.master_role_id is not None
                )
        except Exception as exc:
            _log.warning(
                "Falha ao consultar GuildConfig no filho %s: %s", instance_id, exc
            )

    guilds_payload: list[dict[str, object]] = []
    for guild in bot.guilds:
        joined_iso = None
        if guild.me and guild.me.joined_at:
            joined_iso = guild.me.joined_at.isoformat()
        guilds_payload.append(
            {
                "guild_id": guild.id,
                "name": guild.name,
                "member_count": guild.member_count or 0,
                "owner_id": guild.owner_id,
                "joined_at": joined_iso,
                "icon_url": guild.icon.url if guild.icon else None,
                "configured": configured_map.get(guild.id, False),
            }
        )

    payload = {
        "status": status,
        "bot_user_id": bot.user.id if bot.user else None,
        "bot_username": str(bot.user) if bot.user else None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "guilds": guilds_payload,
    }
    target = runtime_state_file(instance_id)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    _secure_file_permissions(tmp)
    tmp.replace(target)
    _secure_file_permissions(target)


def read_child_runtime_state(instance_id: str) -> dict[str, object] | None:
    """Lê o estado em tempo real gravado pela instância secundária."""
    path = runtime_state_file(instance_id)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load_instance_configs() -> list[BotInstanceConfig]:
    """Carrega a lista de instâncias secundárias de ~/.modbot/instances.json."""
    if not INSTANCES_FILE.is_file():
        return []
    try:
        raw = json.loads(INSTANCES_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        _log.warning("Falha ao ler %s: %s", INSTANCES_FILE, exc)
        return []
    if not isinstance(raw, list):
        return []

    items: list[BotInstanceConfig] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        instance_id = str(entry.get("instance_id") or "").strip()
        name = str(entry.get("name") or "").strip()
        encrypted_token = str(entry.get("encrypted_token") or "").strip()
        if not instance_id or not name or not encrypted_token:
            continue
        items.append(
            BotInstanceConfig(
                instance_id=instance_id,
                name=name,
                encrypted_token=encrypted_token,
                enabled=bool(entry.get("enabled", True)),
                created_at=str(entry.get("created_at") or ""),
                bot_user_id=entry.get("bot_user_id"),
                bot_username=entry.get("bot_username"),
            )
        )
    return items


def save_instance_configs(configs: list[BotInstanceConfig]) -> None:
    """Salva a lista de instâncias secundárias com permissões restritas."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _secure_dir_permissions(CONFIG_DIR)
    payload = [asdict(cfg) for cfg in configs]
    tmp_file = INSTANCES_FILE.with_suffix(".tmp")
    tmp_file.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _secure_file_permissions(tmp_file)
    tmp_file.replace(INSTANCES_FILE)
    _secure_file_permissions(INSTANCES_FILE)


class MultiBotManager:
    """Gerencia instâncias secundárias isoladas (filhas) a partir do bot principal (matriz)."""

    def __init__(self, primary_bot: ModBot) -> None:
        self.primary_bot = primary_bot
        self._instances: dict[str, ManagedInstance] = {}
        self.reload_configs()

    def reload_configs(self) -> None:
        """Sincroniza o catálogo em memória com o arquivo instances.json."""
        configs = load_instance_configs()
        existing = self._instances
        reloaded: dict[str, ManagedInstance] = {}
        for cfg in configs:
            if cfg.instance_id in existing:
                managed = existing[cfg.instance_id]
                managed.config = cfg
                reloaded[cfg.instance_id] = managed
            else:
                reloaded[cfg.instance_id] = ManagedInstance(config=cfg)
        self._instances = reloaded

    def _persist(self) -> None:
        save_instance_configs([m.config for m in self._instances.values()])

    def list_instances(self) -> list[ManagedInstance]:
        return list(self._instances.values())

    def get_instance(self, instance_id: str) -> ManagedInstance | None:
        return self._instances.get(instance_id)

    def _is_process_running(self, managed: ManagedInstance) -> bool:
        return managed.process is not None and managed.process.returncode is None

    def sync_instance_runtime(self, managed: ManagedInstance) -> None:
        """Atualiza status e metadados da instância a partir do subprocesso e runtime_state.json."""
        if not self._is_process_running(managed):
            if managed.status not in ("error",):
                managed.status = "offline"
            return

        state = read_child_runtime_state(managed.config.instance_id)
        if state and state.get("status") == "online":
            managed.status = "online"
            bot_uid = state.get("bot_user_id")
            bot_uname = state.get("bot_username")
            changed = False
            if isinstance(bot_uid, int) and managed.config.bot_user_id != bot_uid:
                managed.config.bot_user_id = bot_uid
                changed = True
            if isinstance(bot_uname, str) and managed.config.bot_username != bot_uname:
                managed.config.bot_username = bot_uname
                changed = True
            if changed:
                self._persist()

    async def add_instance(
        self,
        name: str,
        token: str,
        *,
        auto_start: bool = True,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> tuple[bool, str, ManagedInstance | None]:
        """Valida, criptografa e cadastra uma nova instância secundária isolada."""
        clean_name = name.strip()[:48]
        clean_token = token.strip()
        if not clean_name:
            return False, "❌ O nome da instância não pode ser vazio.", None

        if on_progress:
            await on_progress(20, "Validando token na API do Discord...")
        valid, bot_uid, bot_tag, val_msg = await validate_discord_token(clean_token)
        if not valid:
            return False, val_msg, None

        primary_token = (
            os.getenv("DISCORD_TOKEN") or os.getenv("MODBOT_TOKEN") or ""
        ).strip() or (load_token() or "")
        if primary_token and clean_token == primary_token:
            return False, "❌ Este token já pertence ao Bot Principal (Matriz).", None

        for managed in self._instances.values():
            try:
                existing_tok = decrypt_data(managed.config.encrypted_token)
                if existing_tok == clean_token:
                    return (
                        False,
                        f"❌ Este token já está cadastrado na instância **{managed.config.name}** (`{managed.config.instance_id}`).",
                        None,
                    )
            except Exception:
                continue

        if on_progress:
            await on_progress(
                50, "Criptografando token e preparando diretório isolado..."
            )

        instance_id = secrets.token_hex(4)
        while instance_id in self._instances:
            instance_id = secrets.token_hex(4)

        inst_base = instance_dir(instance_id)
        (inst_base / "data").mkdir(parents=True, exist_ok=True)
        _secure_dir_permissions(inst_base)

        cfg = BotInstanceConfig(
            instance_id=instance_id,
            name=clean_name,
            encrypted_token=encrypt_data(clean_token),
            enabled=auto_start,
            created_at=datetime.now(timezone.utc).isoformat(),
            bot_user_id=bot_uid,
            bot_username=bot_tag,
        )
        managed = ManagedInstance(config=cfg)
        self._instances[instance_id] = managed
        self._persist()

        if auto_start:
            if on_progress:
                await on_progress(
                    75, f"Iniciando instância isolada **{clean_name}**..."
                )
            ok, msg = await self.start_instance(instance_id)
            if on_progress:
                await on_progress(100, "Concluído!")
            return ok, msg, managed

        if on_progress:
            await on_progress(100, "Instância cadastrada com segurança!")
        return (
            True,
            f"✅ Instância **{clean_name}** (`{instance_id}` • `{bot_tag}`) cadastrada!",
            managed,
        )

    async def _monitor_process(self, managed: ManagedInstance) -> None:
        proc = managed.process
        if proc is None:
            return
        rc = await proc.wait()
        if managed.process is proc:
            managed.process = None
            if managed.status != "offline" and rc != 0:
                managed.status = "error"
                managed.last_error = f"Processo encerrado (código {rc})."
            elif managed.status != "error":
                managed.status = "offline"

    async def start_instance(
        self,
        instance_id: str,
        *,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> tuple[bool, str]:
        """Liga uma instância secundária em subprocesso isolado."""
        managed = self._instances.get(instance_id)
        if managed is None:
            return False, "❌ Instância não encontrada."
        if self._is_process_running(managed):
            self.sync_instance_runtime(managed)
            return (
                True,
                f"ℹ️ Instância **{managed.config.name}** já está em execução (`{managed.status}`).",
            )

        if on_progress:
            await on_progress(
                25, f"Decifrando credenciais de **{managed.config.name}**..."
            )
        try:
            token = decrypt_data(managed.config.encrypted_token)
        except Exception:
            managed.status = "error"
            managed.last_error = "Falha ao decifrar token."
            return False, "❌ Não foi possível decifrar o token desta instância."

        inst_base = instance_dir(instance_id)
        data_dir = inst_base / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        _secure_dir_permissions(inst_base)
        db_path = inst_base / "modbot.db"

        # Limpa runtime_state anterior
        state_path = runtime_state_file(instance_id)
        if state_path.exists():
            try:
                state_path.unlink()
            except OSError:
                pass

        env = os.environ.copy()
        env["DISCORD_TOKEN"] = token
        env["MODBOT_IS_PRIMARY"] = "0"
        env["MODBOT_INSTANCE_ID"] = instance_id
        env["MODBOT_INSTANCE_NAME"] = managed.config.name
        env["MODBOT_DATA_DIR"] = str(data_dir)
        env["DATABASE_URL"] = f"sqlite://{db_path}"

        if on_progress:
            await on_progress(
                55, f"Iniciando subprocesso isolado de **{managed.config.name}**..."
            )

        managed.config.enabled = True
        self._persist()
        managed.status = "starting"
        managed.last_error = None
        managed.started_at = datetime.now(timezone.utc)

        log_path = inst_base / "instance.log"
        max_log_bytes = 5 * 1024 * 1024  # 5 MB
        try:
            if log_path.exists() and log_path.stat().st_size >= max_log_bytes:
                backup_path = inst_base / "instance.log.1"
                os.replace(log_path, backup_path)
        except OSError as exc:
            _log.warning(
                "Não foi possível rotacionar log da instância %s: %s",
                instance_id,
                exc,
            )
        log_file = log_path.open("a", encoding="utf-8")
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "modbot.main",
                "start",
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
        finally:
            log_file.close()

        managed.process = proc
        managed.monitor_task = asyncio.create_task(self._monitor_process(managed))

        if on_progress:
            await on_progress(80, "Aguardando conexão com o Gateway do Discord...")

        for _ in range(20):
            await asyncio.sleep(0.25)
            self.sync_instance_runtime(managed)
            if managed.status == "online":
                if on_progress:
                    await on_progress(100, "Instância conectada!")
                return (
                    True,
                    f"🟢 Instância **{managed.config.name}** conectada como `{managed.config.bot_username}`!",
                )
            if not self._is_process_running(managed):
                managed.status = "error"
                managed.last_error = "Falha ao conectar (verifique o token)."
                return (
                    False,
                    f"❌ Falha ao iniciar **{managed.config.name}**: {managed.last_error}",
                )

        if on_progress:
            await on_progress(100, "Instância iniciada em segundo plano!")
        return (
            True,
            f"🟡 Instância **{managed.config.name}** está iniciando em segundo plano...",
        )

    async def stop_instance(
        self,
        instance_id: str,
        *,
        persist_disabled: bool = True,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> tuple[bool, str]:
        """Desliga o subprocesso de uma instância secundária."""
        managed = self._instances.get(instance_id)
        if managed is None:
            return False, "❌ Instância não encontrada."

        if on_progress:
            await on_progress(
                35, f"Encerrando processo de **{managed.config.name}**..."
            )

        if persist_disabled:
            managed.config.enabled = False
            self._persist()

        managed.status = "offline"
        proc = managed.process
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                proc.kill()
                try:
                    await proc.wait()
                except Exception as exc:
                    _log.debug(
                        "Erro ao aguardar kill da instância %s: %s", instance_id, exc
                    )
            except Exception as exc:
                _log.warning(
                    "Erro ao encerrar processo da instância %s: %s", instance_id, exc
                )

        if managed.monitor_task is not None and not managed.monitor_task.done():
            managed.monitor_task.cancel()
            try:
                await managed.monitor_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                _log.debug(
                    "Erro ao cancelar monitor_task da instância %s: %s",
                    instance_id,
                    exc,
                )

        managed.process = None
        managed.monitor_task = None
        managed.started_at = None

        state_path = runtime_state_file(instance_id)
        if state_path.exists():
            try:
                state_path.unlink()
            except OSError:
                pass

        if on_progress:
            await on_progress(100, "Instância desligada!")
        return (
            True,
            f"⏹️ Instância **{managed.config.name}** (`{instance_id}`) desligada.",
        )

    async def restart_instance(
        self,
        instance_id: str,
        *,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> tuple[bool, str]:
        """Reinicia uma instância secundária."""
        if on_progress:
            await on_progress(20, "Desligando instância...")
        await self.stop_instance(instance_id, persist_disabled=False)
        if on_progress:
            await on_progress(50, "Religando instância...")
        return await self.start_instance(instance_id, on_progress=on_progress)

    async def remove_instance(
        self,
        instance_id: str,
        *,
        on_progress: Callable[[int, str], Awaitable[None]] | None = None,
    ) -> tuple[bool, str]:
        """Desliga, remove do catálogo e limpa os arquivos isolados da instância."""
        managed = self._instances.get(instance_id)
        if managed is None:
            return False, "❌ Instância não encontrada."
        name = managed.config.name
        if on_progress:
            await on_progress(35, f"Desligando **{name}**...")
        await self.stop_instance(instance_id, persist_disabled=False)
        if on_progress:
            await on_progress(75, "Removendo credenciais e dados isolados...")
        self._instances.pop(instance_id, None)
        self._persist()
        shutil.rmtree(instance_dir(instance_id), ignore_errors=True)
        if on_progress:
            await on_progress(100, "Instância removida!")
        return True, f"🗑️ Instância **{name}** (`{instance_id}`) removida com sucesso."

    async def start_enabled_instances(self) -> None:
        """Inicia automaticamente todas as instâncias habilitadas no boot da Matriz."""
        for instance_id, managed in list(self._instances.items()):
            if managed.config.enabled:
                await self.start_instance(instance_id)

    async def stop_all(self) -> None:
        """Encerra todas as instâncias secundárias no desligamento da Matriz."""
        for instance_id in list(self._instances.keys()):
            await self.stop_instance(instance_id, persist_disabled=False)

    def get_all_servers(self, instance_filter: str = "all") -> list[ServerInfo]:
        """Retorna lista de servidores conectados (Matriz e/ou Filhas) com detalhes completos."""
        results: list[ServerInfo] = []
        if instance_filter in ("all", "primary"):
            for guild in self.primary_bot.guilds:
                joined_iso = (
                    guild.me.joined_at.isoformat()
                    if guild.me and guild.me.joined_at
                    else None
                )
                results.append(
                    ServerInfo(
                        instance_key="primary",
                        instance_label="Matriz",
                        guild_id=guild.id,
                        name=guild.name,
                        member_count=guild.member_count or 0,
                        owner_id=guild.owner_id,
                        joined_at=joined_iso,
                        icon_url=guild.icon.url if guild.icon else None,
                    )
                )

        for instance_id, managed in self._instances.items():
            if instance_filter not in ("all", instance_id):
                continue
            self.sync_instance_runtime(managed)
            if not self._is_process_running(managed):
                continue
            state = read_child_runtime_state(instance_id)
            if not state:
                continue
            raw_guilds = state.get("guilds")
            if not isinstance(raw_guilds, list):
                continue
            for item in raw_guilds:
                if not isinstance(item, dict):
                    continue
                gid = item.get("guild_id")
                if not isinstance(gid, int):
                    continue
                results.append(
                    ServerInfo(
                        instance_key=instance_id,
                        instance_label=f"Filha: {managed.config.name}",
                        guild_id=gid,
                        name=str(item.get("name") or f"Servidor {gid}"),
                        member_count=int(item.get("member_count") or 0),
                        owner_id=item.get("owner_id")
                        if isinstance(item.get("owner_id"), int)
                        else None,
                        joined_at=str(item.get("joined_at"))
                        if item.get("joined_at")
                        else None,
                        icon_url=str(item.get("icon_url"))
                        if item.get("icon_url")
                        else None,
                        configured=bool(item.get("configured", False)),
                    )
                )
        return results

    async def get_all_servers_with_status(
        self,
        instance_filter: str = "all",
    ) -> list[ServerInfo]:
        """Retorna servidores com status de configuração (/setup) preenchido para Matriz e Filhas."""
        from modbot.database.models import GuildConfig

        servers = self.get_all_servers(instance_filter)
        primary_ids = [s.guild_id for s in servers if s.instance_key == "primary"]
        if primary_ids:
            try:
                configs = await GuildConfig.filter(guild_id__in=primary_ids)
                cfg_map = {
                    c.guild_id: bool(
                        getattr(c, "setup_completed", False)
                        or c.master_role_id is not None
                    )
                    for c in configs
                }
                for srv in servers:
                    if srv.instance_key == "primary":
                        srv.configured = cfg_map.get(srv.guild_id, False)
            except Exception as exc:
                _log.warning("Falha ao consultar status /setup da Matriz: %s", exc)
        return servers

    def get_instance_setup_badge(self, instance_id: str) -> str:
        """Retorna indicador textual de configuração (/setup) da instância secundária."""
        state = read_child_runtime_state(instance_id)
        if not state:
            return "⚠️ Não configurado"
        raw_guilds = state.get("guilds")
        if not isinstance(raw_guilds, list) or not raw_guilds:
            return "⚠️ Não configurado"
        total = len(raw_guilds)
        configured_count = sum(
            1
            for g in raw_guilds
            if isinstance(g, dict) and bool(g.get("configured", False))
        )
        if configured_count == total:
            return "🟢 Configurado"
        if configured_count > 0:
            return f"🟡 Parcial ({configured_count}/{total} configurados)"
        return "⚠️ Não configurado"

    async def leave_server(self, instance_key: str, guild_id: int) -> tuple[bool, str]:
        """Faz a instância especificada sair de um servidor."""
        if instance_key == "primary":
            guild = self.primary_bot.get_guild(guild_id)
            if guild is None:
                return False, "❌ Servidor não encontrado na Matriz."
            guild_name = guild.name
            try:
                await guild.leave()
                return (
                    True,
                    f"🚪 A instância **Matriz** saiu do servidor **{guild_name}** (`{guild_id}`).",
                )
            except discord.HTTPException as exc:
                return False, f"❌ Falha ao sair do servidor **{guild_name}**: {exc}"

        managed = self._instances.get(instance_key)
        if managed is None:
            return False, "❌ Instância secundária não encontrada."
        try:
            token = decrypt_data(managed.config.encrypted_token)
        except Exception:
            return False, "❌ Falha ao decifrar token da instância."

        ok, msg = await leave_guild_rest(token, guild_id)
        if not ok:
            return False, f"❌ {msg}"

        # Atualiza runtime_state.json imediatamente para refletir a saída no painel
        state = read_child_runtime_state(instance_key)
        if state and isinstance(state.get("guilds"), list):
            state["guilds"] = [
                g
                for g in state["guilds"]
                if isinstance(g, dict) and g.get("guild_id") != guild_id
            ]
            target = runtime_state_file(instance_key)
            from modbot.utils.json_store import atomic_write_json

            atomic_write_json(target, state)

        return (
            True,
            f"🚪 A instância **{managed.config.name}** saiu do servidor `{guild_id}`.",
        )


async def _run_subprocess(cmd: list[str], cwd: Path) -> tuple[int, str]:
    """Executa um comando assíncrono e retorna (returncode, output)."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await proc.communicate()
    output = stdout.decode("utf-8", errors="replace").strip() if stdout else ""
    return proc.returncode or 0, output


async def run_bot_update(
    on_progress: Callable[[int, str], Awaitable[None]],
) -> tuple[bool, str, bool]:
    """Executa a atualização do ModBot reportando progresso para a barra de carregamento."""
    project_root = Path(__file__).resolve().parents[3]
    is_git_repo = (project_root / ".git").is_dir()

    await on_progress(15, "Verificando atualizações e estado do repositório...")
    await asyncio.sleep(0.3)

    if is_git_repo and shutil.which("git"):
        rc, fetch_out = await _run_subprocess(
            ["git", "fetch", "--all", "--prune"], project_root
        )
        if rc != 0:
            return False, f"Falha no `git fetch`:\n```{fetch_out[:600]}```", False

        await on_progress(
            45, "Baixando atualizações do repositório (`git pull --ff-only`)..."
        )
        rc, pull_out = await _run_subprocess(["git", "pull", "--ff-only"], project_root)
        if rc != 0:
            return (
                False,
                f"Não foi possível aplicar `git pull --ff-only` (verifique alterações locais):\n```{pull_out[:600]}```",
                False,
            )

        already_up_to_date = (
            "Already up to date" in pull_out or "Já atualizado" in pull_out
        )
        await on_progress(80, "Sincronizando dependências do ambiente...")
        uv_path = shutil.which("uv")
        if uv_path and (project_root / "pyproject.toml").is_file():
            rc_sync, sync_out = await _run_subprocess([uv_path, "sync"], project_root)
            if rc_sync != 0:
                return False, f"Falha no `uv sync`:\n```{sync_out[:600]}```", False

        await on_progress(100, "Atualização finalizada!")
        if already_up_to_date:
            return True, "✅ O ModBot já está na versão mais recente.", False
        return True, f"✅ Atualizado com sucesso!\n```{pull_out[:600]}```", True

    await on_progress(45, "Atualizando pacote ModBot via pip/uv...")
    uv_path = shutil.which("uv")
    if uv_path:
        rc, out = await _run_subprocess(
            [uv_path, "pip", "install", "--upgrade", f"git+{REPO_URL}"],
            project_root,
        )
    else:
        rc, out = await _run_subprocess(
            [sys.executable, "-m", "pip", "install", "--upgrade", f"git+{REPO_URL}"],
            project_root,
        )
    if rc != 0:
        return False, f"Falha ao atualizar pacote:\n```{out[:600]}```", False

    await on_progress(100, "Atualização finalizada!")
    return True, "✅ ModBot atualizado com sucesso!", True


def schedule_service_restart(delay_seconds: float = 1.5) -> bool:
    """Agenda o reinício do serviço systemd do usuário se ele estiver ativo."""
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return False
    try:
        safe_delay = max(0.0, float(delay_seconds))
        res = subprocess.run(
            [systemctl, "--user", "is-active", "--quiet", "modbot.service"],
            check=False,
        )
        if res.returncode != 0:
            return False
        subprocess.Popen(
            [
                "sh",
                "-c",
                f"sleep {safe_delay:.2f} && systemctl --user restart modbot.service",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception as exc:
        _log.warning("Falha ao agendar reinício do serviço systemd: %s", exc)
        return False
