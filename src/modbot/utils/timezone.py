"""Utilitários de fuso horário por servidor."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from modbot.database.models import get_guild_config

DEFAULT_TIMEZONE = "America/Sao_Paulo"

TIMEZONE_OPTIONS: list[tuple[str, str, str]] = [
    ("America/Sao_Paulo", "Brasília (UTC-3)", "Horário oficial de Brasília"),
    ("America/Manaus", "Manaus / Amazonas (UTC-4)", "Horário do Amazonas"),
    ("America/Rio_Branco", "Rio Branco / Acre (UTC-5)", "Horário do Acre"),
    ("America/Noronha", "Fernando de Noronha (UTC-2)", "Horário de Noronha"),
    ("Europe/Lisbon", "Lisboa (UTC+0 / +1)", "Horário de Portugal"),
    ("UTC", "UTC (UTC+0)", "Tempo Universal Coordenado"),
    ("America/New_York", "Nova York (UTC-5 / -4)", "Horário do Leste (EUA)"),
    ("Europe/London", "Londres (UTC+0 / +1)", "Horário do Reino Unido"),
    ("Asia/Tokyo", "Tóquio (UTC+9)", "Horário do Japão"),
]


def validate_timezone(tz_name: str | None) -> str | None:
    """Valida um identificador IANA e retorna o nome normalizado, ou None se inválido."""
    if not tz_name:
        return None
    cleaned = tz_name.strip()
    if not cleaned:
        return None
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return None
    return cleaned


def resolve_timezone(tz_name: str | None) -> ZoneInfo:
    """Retorna o ZoneInfo correspondente ou o fuso padrão (America/Sao_Paulo)."""
    valid = validate_timezone(tz_name)
    if valid:
        return ZoneInfo(valid)
    return ZoneInfo(DEFAULT_TIMEZONE)


async def get_guild_timezone(guild_id: int) -> ZoneInfo:
    """Obtém o ZoneInfo configurado para o servidor."""
    config = await get_guild_config(guild_id)
    return resolve_timezone(getattr(config, "timezone", None))


def format_now(tz: ZoneInfo | str | None = None, fmt: str = "%d/%m/%Y %H:%M") -> str:
    """Formata a data/hora atual no fuso informado."""
    zone = tz if isinstance(tz, ZoneInfo) else resolve_timezone(tz)
    return datetime.now(zone).strftime(fmt)
