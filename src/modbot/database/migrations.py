"""Migrações leves de schema para bancos SQLite existentes."""

from __future__ import annotations

import logging

from tortoise import Tortoise

_log = logging.getLogger(__name__)


async def ensure_sqlite_columns() -> None:
    """Adiciona colunas novas em bancos SQLite existentes sem perda de dados."""
    conn = Tortoise.get_connection("default")
    try:
        columns = await conn.execute_query_dict(
            "PRAGMA table_info(guild_configurations)"
        )
    except Exception as exc:
        _log.warning("Falha ao inspecionar tabela guild_configurations: %s", exc)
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
        ("timesheet_panel_channel_id", "BIGINT NULL"),
        ("timesheet_panel_message_id", "BIGINT NULL"),
        ("staff_reg_channel_id", "BIGINT NULL"),
        ("roblox_entry_log_channel_id", "BIGINT NULL"),
        ("roblox_exit_log_channel_id", "BIGINT NULL"),
        ("timesheet_admin_log_channel_id", "BIGINT NULL"),
        ("timesheet_role_id", "BIGINT NULL"),
        ("staff_assigned_role_id", "BIGINT NULL"),
        ("timesheet_panel_title", "VARCHAR(256) NULL"),
        ("timesheet_panel_desc", "TEXT NULL"),
        ("timesheet_panel_instructions", "TEXT NULL"),
        ("timesheet_panel_color", "INTEGER NULL"),
        ("staff_reg_color", "INTEGER NULL"),
        ("staff_reg_text", "TEXT NULL"),
        ("roblox_entry_color", "INTEGER NULL"),
        ("roblox_exit_color", "INTEGER NULL"),
        ("roblox_map_name", "VARCHAR(128) NULL"),
        ("roblox_place_id", "BIGINT NULL"),
        ("roblox_api_secret", "VARCHAR(128) NULL"),
        ("roblox_tolerance_seconds", "INTEGER NOT NULL DEFAULT 120"),
        ("setup_completed", "INTEGER NOT NULL DEFAULT 0"),
        ("welcome_embed_color", "INTEGER NULL"),
        ("welcome_banner_url", "TEXT NULL"),
        ("leave_embed_color", "INTEGER NULL"),
        ("leave_banner_url", "TEXT NULL"),
    ]
    for col_name, col_def in migrations:
        if col_name not in col_names:
            await conn.execute_script(
                f"ALTER TABLE guild_configurations ADD COLUMN {col_name} {col_def}"
            )
            if col_name == "setup_completed":
                await conn.execute_script(
                    "UPDATE guild_configurations SET setup_completed = 1 "
                    "WHERE master_role_id IS NOT NULL "
                    "OR welcome_channel_id IS NOT NULL "
                    "OR ticket_category_id IS NOT NULL "
                    "OR staff_log_channel_id IS NOT NULL "
                    "OR presence_channel_id IS NOT NULL"
                )
            _log.info("Coluna '%s' adicionada à tabela guild_configurations.", col_name)

    try:
        ws_cols = await conn.execute_query_dict("PRAGMA table_info(work_shifts)")
        ws_names = {col["name"] for col in ws_cols}
        if ws_names:
            ws_migrations: list[tuple[str, str]] = [
                ("discord_user_id", "BIGINT NULL"),
                ("roblox_user_id", "BIGINT NULL"),
                ("roblox_username", "VARCHAR(64) NULL"),
                ("map_name", "VARCHAR(128) NULL"),
                ("total_connected_seconds", "INTEGER NOT NULL DEFAULT 0"),
                ("total_paused_seconds", "INTEGER NOT NULL DEFAULT 0"),
                ("effective_worked_seconds", "INTEGER NOT NULL DEFAULT 0"),
                ("source", "VARCHAR(24) NOT NULL DEFAULT 'roblox'"),
                ("last_place_id", "BIGINT NULL"),
                ("log_channel_id", "BIGINT NULL"),
                ("log_message_id", "BIGINT NULL"),
            ]
            for col_name, col_def in ws_migrations:
                if col_name not in ws_names:
                    await conn.execute_script(
                        f"ALTER TABLE work_shifts ADD COLUMN {col_name} {col_def}"
                    )
                    if col_name == "discord_user_id" and "user_id" in ws_names:
                        await conn.execute_script(
                            "UPDATE work_shifts SET discord_user_id = user_id "
                            "WHERE discord_user_id IS NULL"
                        )
                    _log.info("Coluna '%s' adicionada à tabela work_shifts.", col_name)

            legacy_notnull = any(
                col["name"] in ("user_id", "username") and col.get("notnull")
                for col in ws_cols
            )
            if legacy_notnull:
                await conn.execute_script(
                    """
                    PRAGMA foreign_keys=OFF;
                    CREATE TABLE IF NOT EXISTS work_shifts_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
                        guild_id BIGINT NOT NULL,
                        discord_user_id BIGINT NOT NULL,
                        roblox_user_id BIGINT NULL,
                        roblox_username VARCHAR(64) NULL,
                        map_name VARCHAR(128) NULL,
                        clock_in_at TIMESTAMP NOT NULL,
                        clock_out_at TIMESTAMP NULL,
                        total_connected_seconds INT NOT NULL DEFAULT 0,
                        total_paused_seconds INT NOT NULL DEFAULT 0,
                        effective_worked_seconds INT NOT NULL DEFAULT 0,
                        status VARCHAR(16) NOT NULL DEFAULT 'open',
                        source VARCHAR(24) NOT NULL DEFAULT 'roblox',
                        last_place_id BIGINT NULL,
                        log_channel_id BIGINT NULL,
                        log_message_id BIGINT NULL
                    );
                    INSERT INTO work_shifts_new (
                        id, guild_id, discord_user_id, roblox_user_id, roblox_username,
                        map_name, clock_in_at, clock_out_at, total_connected_seconds,
                        total_paused_seconds, effective_worked_seconds, status,
                        source, last_place_id, log_channel_id, log_message_id
                    )
                    SELECT
                        id,
                        guild_id,
                        COALESCE(discord_user_id, user_id, 0),
                        roblox_user_id,
                        COALESCE(roblox_username, username),
                        map_name,
                        clock_in_at,
                        clock_out_at,
                        COALESCE(total_connected_seconds, duration_seconds, 0),
                        COALESCE(total_paused_seconds, paused_seconds, 0),
                        COALESCE(effective_worked_seconds, 0),
                        COALESCE(status, 'open'),
                        COALESCE(source, 'roblox'),
                        last_place_id,
                        log_channel_id,
                        log_message_id
                    FROM work_shifts;
                    DROP TABLE work_shifts;
                    ALTER TABLE work_shifts_new RENAME TO work_shifts;
                    CREATE INDEX IF NOT EXISTS idx_work_shifts_guild_id
                        ON work_shifts (guild_id);
                    CREATE INDEX IF NOT EXISTS idx_work_shifts_discord_user_id
                        ON work_shifts (discord_user_id);
                    CREATE INDEX IF NOT EXISTS idx_work_shifts_roblox_user_id
                        ON work_shifts (roblox_user_id);
                    CREATE INDEX IF NOT EXISTS idx_work_shifts_clock_in_at
                        ON work_shifts (clock_in_at);
                    CREATE INDEX IF NOT EXISTS idx_work_shifts_status
                        ON work_shifts (status);
                    PRAGMA foreign_keys=ON;
                    """
                )
                _log.info(
                    "Tabela 'work_shifts' migrada "
                    "(removidas colunas legadas user_id/username NOT NULL)."
                )
    except Exception as exc:
        _log.warning("Falha na migração da tabela work_shifts: %s", exc)

    for tbl_name, extra_cols in (
        ("work_pauses", [("pause_type", "VARCHAR(16) NOT NULL DEFAULT 'manual'")]),
        (
            "roblox_presence_events",
            [
                ("place_id", "BIGINT NULL"),
                ("error_type", "VARCHAR(32) NULL"),
            ],
        ),
    ):
        try:
            t_cols = await conn.execute_query_dict(f"PRAGMA table_info({tbl_name})")
            t_names = {col["name"] for col in t_cols}
            if t_names:
                for col_name, col_def in extra_cols:
                    if col_name not in t_names:
                        await conn.execute_script(
                            f"ALTER TABLE {tbl_name} ADD COLUMN {col_name} {col_def}"
                        )
                        _log.info(
                            "Coluna '%s' adicionada à tabela %s.",
                            col_name,
                            tbl_name,
                        )
        except Exception as exc:
            _log.warning(
                "Falha ao verificar/migrar colunas da tabela %s: %s",
                tbl_name,
                exc,
            )
