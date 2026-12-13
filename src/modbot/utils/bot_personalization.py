"""Configurações persistentes de status, atividade e frases do ModBot."""

from __future__ import annotations

import json
import os
from pathlib import Path

import discord

DEFAULT_STATUS = "online"
DEFAULT_ACTIVITY_TYPE = "streaming"
DEFAULT_SYSTEM_COLOR = 0x5865F2
DEFAULT_STREAMING_URL = "https://www.twitch.tv/discord"
DEFAULT_PHRASES = [
    "Gerenciando tickets 🎟️",
    "Bateu de frente com a Vila, passa mal.",
    "Fazendo a segurança de {membros} pessoas na Vila 🛡️",
]

STATUS_MAP: dict[str, discord.Status] = {
    "online": discord.Status.online,
    "idle": discord.Status.idle,
    "dnd": discord.Status.dnd,
    "invisible": discord.Status.invisible,
}

ACTIVITY_LABELS: dict[str, str] = {
    "streaming": "📡 Transmitindo",
    "playing": "🎮 Jogando",
    "watching": "👀 Assistindo",
    "listening": "🎧 Ouvindo",
}

STATUS_LABELS: dict[str, str] = {
    "online": "🟢 Online",
    "idle": "🌙 Ausente",
    "dnd": "⛔ Não Perturbe",
    "invisible": "⚫ Invisível",
}


def _config_path() -> Path:
    return Path(os.getenv("MODBOT_DATA_DIR", "data")) / "bot_personalization.json"


def get_presence_settings() -> dict:
    path = _config_path()
    raw: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}

    status_type = str(raw.get("status_type") or DEFAULT_STATUS)
    if status_type not in STATUS_MAP:
        status_type = DEFAULT_STATUS

    activity_type = str(raw.get("activity_type") or DEFAULT_ACTIVITY_TYPE)
    if activity_type not in ACTIVITY_LABELS:
        activity_type = DEFAULT_ACTIVITY_TYPE

    raw_phrases = raw.get("phrases")
    phrases = (
        [str(p).strip() for p in raw_phrases if str(p).strip()]
        if isinstance(raw_phrases, list)
        else []
    )
    if not phrases:
        phrases = list(DEFAULT_PHRASES)

    return {
        "status_type": status_type,
        "activity_type": activity_type,
        "phrases": phrases[:20],
    }


def save_presence_settings(
    *,
    status_type: str | None = None,
    activity_type: str | None = None,
    phrases: list[str] | None = None,
) -> dict:
    current = get_presence_settings()
    if status_type in STATUS_MAP:
        current["status_type"] = status_type
    if activity_type in ACTIVITY_LABELS:
        current["activity_type"] = activity_type
    if phrases is not None:
        cleaned = [p.strip()[:128] for p in phrases if p.strip()][:20]
        if cleaned:
            current["phrases"] = cleaned

    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return current


def reset_presence_settings() -> dict:
    path = _config_path()
    if path.exists():
        path.unlink(missing_ok=True)
    return get_presence_settings()


def get_system_color() -> int:
    path = _config_path()
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded.get("system_color")
                if isinstance(raw, int) and 0 <= raw <= 0xFFFFFF:
                    return raw
        except Exception:
            pass
    return DEFAULT_SYSTEM_COLOR


def save_system_color(color: int) -> int:
    path = _config_path()
    raw: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}
    raw["system_color"] = color
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    return color


def build_discord_activity(activity_type: str, text: str) -> discord.BaseActivity:
    if activity_type == "playing":
        return discord.Game(name=text)
    if activity_type == "watching":
        return discord.Activity(type=discord.ActivityType.watching, name=text)
    if activity_type == "listening":
        return discord.Activity(type=discord.ActivityType.listening, name=text)
    return discord.Streaming(name=text, url=DEFAULT_STREAMING_URL)
