from tortoise import fields
from tortoise.models import Model


class GuildConfig(Model):
    """Configuração persistente de cada servidor Discord."""

    guild_id = fields.BigIntField(primary_key=True)
    master_role_id = fields.BigIntField(null=True)
    welcome_channel_id = fields.BigIntField(null=True)
    leave_channel_id = fields.BigIntField(null=True)
    antiraid_channel_id = fields.BigIntField(null=True)
    call_log_channel_id = fields.BigIntField(null=True)
    ticket_category_id = fields.BigIntField(null=True)
    ticket_support_role_id = fields.BigIntField(null=True)
    staff_log_channel_id = fields.BigIntField(null=True)
    ticket_log_channel_id = fields.BigIntField(null=True)
    raid_protection_enabled = fields.BooleanField(default=True)
    antiraid_punish_mode = fields.CharField(max_length=32, default="strip_roles")
    anti_spam_enabled = fields.BooleanField(default=True)
    welcome_embed_color = fields.IntField(null=True)
    welcome_banner_url = fields.TextField(null=True)
    leave_embed_color = fields.IntField(null=True)
    leave_banner_url = fields.TextField(null=True)
    staff_answers_channel_id = fields.BigIntField(null=True)
    staff_results_channel_id = fields.BigIntField(null=True)
    staff_team_role_id = fields.BigIntField(null=True)
    staff_form_category_id = fields.BigIntField(null=True)
    staff_roblox_enabled = fields.BooleanField(default=True)
    timezone = fields.CharField(max_length=64, default="America/Sao_Paulo")
    # Módulos ativáveis/desativáveis por servidor
    mod_security_enabled = fields.BooleanField(default=True)
    mod_tickets_enabled = fields.BooleanField(default=True)
    mod_welcome_enabled = fields.BooleanField(default=True)
    mod_voice_logs_enabled = fields.BooleanField(default=True)
    mod_staff_enabled = fields.BooleanField(default=True)
    mod_team_set_enabled = fields.BooleanField(default=True)
    mod_presence_enabled = fields.BooleanField(default=True)
    # Configurações do módulo de presença (Ponto)
    presence_channel_id = fields.BigIntField(null=True)
    presence_special_role_id = fields.BigIntField(null=True)
    # Configurações do Sistema de Staff e Bate-Ponto Roblox (categoria Presença)
    timesheet_panel_channel_id = fields.BigIntField(null=True)
    timesheet_panel_message_id = fields.BigIntField(null=True)
    staff_reg_channel_id = fields.BigIntField(null=True)
    roblox_entry_log_channel_id = fields.BigIntField(null=True)
    roblox_exit_log_channel_id = fields.BigIntField(null=True)
    timesheet_admin_log_channel_id = fields.BigIntField(null=True)
    timesheet_role_id = fields.BigIntField(null=True)
    staff_assigned_role_id = fields.BigIntField(null=True)
    timesheet_panel_title = fields.CharField(max_length=256, null=True)
    timesheet_panel_desc = fields.TextField(null=True)
    timesheet_panel_instructions = fields.TextField(null=True)
    timesheet_panel_color = fields.IntField(null=True)
    staff_reg_color = fields.IntField(null=True)
    staff_reg_text = fields.TextField(null=True)
    roblox_entry_color = fields.IntField(null=True)
    roblox_exit_color = fields.IntField(null=True)
    roblox_map_name = fields.CharField(max_length=128, null=True)
    roblox_place_id = fields.BigIntField(null=True)
    roblox_api_secret = fields.CharField(max_length=128, null=True)
    roblox_tolerance_seconds = fields.IntField(default=120)
    setup_completed = fields.BooleanField(default=False)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "guild_configurations"


class Ticket(Model):
    """Registro de tickets criados nos servidores."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    ticket_number = fields.IntField()
    channel_id = fields.BigIntField(null=True)
    opener_id = fields.BigIntField(index=True)
    staff_id = fields.BigIntField(null=True, index=True)
    category = fields.CharField(max_length=64)
    status = fields.CharField(max_length=20, default="open")  # open, closed
    rating = fields.SmallIntField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    closed_at = fields.DatetimeField(null=True)

    class Meta:
        table = "tickets"


class StaffTicketStat(Model):
    """Métricas agregadas de atendimento e avaliações da equipe de suporte."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    staff_id = fields.BigIntField(index=True)
    atendimentos = fields.IntField(default=0)
    total_ratings = fields.IntField(default=0)
    rating_sum = fields.IntField(default=0)

    class Meta:
        table = "staff_ticket_stats"
        unique_together = (("guild_id", "staff_id"),)


class PresenceMember(Model):
    """Membro registrado no sistema de presença (ponto) por servidor."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    user_id = fields.BigIntField(index=True)
    username = fields.CharField(max_length=255)
    nick = fields.CharField(max_length=255)
    registered_at = fields.DateField()

    class Meta:
        table = "presence_members"
        unique_together = (("guild_id", "user_id"),)


class PresenceRecord(Model):
    """Registro diário de ponto (presença) de um membro."""

    id = fields.IntField(primary_key=True)
    date = fields.DateField(index=True)
    member = fields.ForeignKeyField(
        "models.PresenceMember",
        related_name="records",
        on_delete=fields.CASCADE,
    )
    checked_in_at = fields.DatetimeField()

    class Meta:
        table = "presence_records"
        unique_together = (("date", "member"),)


class PresenceMetadata(Model):
    """Metadados do sistema de presença por servidor (ex.: última verificação)."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    key = fields.CharField(max_length=255)
    value = fields.DatetimeField()

    class Meta:
        table = "presence_metadata"
        unique_together = (("guild_id", "key"),)


class StaffMember(Model):
    """Cadastro oficial de funcionários Staff autorizados para bate-ponto por servidor."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    discord_user_id = fields.BigIntField(index=True)
    team_or_role = fields.CharField(max_length=128)
    registered_by_id = fields.BigIntField(null=True)
    active = fields.BooleanField(default=True, index=True)
    registered_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "staff_members"
        unique_together = (("guild_id", "discord_user_id"),)


class RobloxLink(Model):
    """Vinculação verificada entre conta Discord e conta Roblox por servidor."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    discord_user_id = fields.BigIntField(index=True)
    roblox_user_id = fields.BigIntField(index=True)
    roblox_username = fields.CharField(max_length=64)
    roblox_display_name = fields.CharField(max_length=64, null=True)
    verified = fields.BooleanField(default=True)
    linked_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "roblox_links"
        unique_together = (
            ("guild_id", "discord_user_id"),
            ("guild_id", "roblox_user_id"),
        )


class WorkShift(Model):
    """Sessão de expediente (entrada, pausas e saída) por servidor."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    discord_user_id = fields.BigIntField(index=True)
    roblox_user_id = fields.BigIntField(null=True, index=True)
    roblox_username = fields.CharField(max_length=64, null=True)
    map_name = fields.CharField(max_length=128, null=True)
    clock_in_at = fields.DatetimeField(index=True)
    clock_out_at = fields.DatetimeField(null=True)
    total_connected_seconds = fields.IntField(default=0)
    total_paused_seconds = fields.IntField(default=0)
    effective_worked_seconds = fields.IntField(default=0)
    status = fields.CharField(
        max_length=16, default="open", index=True
    )  # open, paused, closed
    source = fields.CharField(max_length=24, default="roblox")
    last_place_id = fields.BigIntField(null=True)
    log_channel_id = fields.BigIntField(null=True)
    log_message_id = fields.BigIntField(null=True)

    class Meta:
        table = "work_shifts"


class WorkPause(Model):
    """Registro individual de pausa vinculada a uma sessão de expediente."""

    id = fields.IntField(primary_key=True)
    shift = fields.ForeignKeyField(
        "models.WorkShift",
        related_name="pauses",
        on_delete=fields.CASCADE,
    )
    pause_start_at = fields.DatetimeField()
    pause_end_at = fields.DatetimeField(null=True)
    duration_seconds = fields.IntField(default=0)
    pause_type = fields.CharField(max_length=16, default="manual")  # manual, auto

    class Meta:
        table = "work_pauses"


class RobloxPresenceEvent(Model):
    """Fila/registro idempotente de eventos de presença recebidos do Roblox."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    event_id = fields.CharField(max_length=128)
    roblox_user_id = fields.BigIntField(index=True)
    action = fields.CharField(max_length=16)  # join, leave, pause, resume
    place_id = fields.BigIntField(null=True)
    occurred_at = fields.DatetimeField(index=True)
    processed = fields.BooleanField(default=False, index=True)
    error_type = fields.CharField(
        max_length=32, null=True
    )  # network_error, api_error, real_leave
    error_message = fields.TextField(null=True)
    received_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "roblox_presence_events"
        unique_together = (("guild_id", "event_id"),)


class AdminAuditLog(Model):
    """Registro de ações administrativas do sistema de Staff e Bate-Ponto."""

    id = fields.IntField(primary_key=True)
    guild_id = fields.BigIntField(index=True)
    actor_id = fields.BigIntField(index=True)
    action = fields.CharField(max_length=64)
    details = fields.TextField()
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "timesheet_admin_logs"


async def get_guild_config(guild_id: int) -> GuildConfig:
    """Retorna a configuração da guilda, criando-a se ainda não existir."""
    config, _ = await GuildConfig.get_or_create(guild_id=guild_id)
    return config


_ALLOWED_FIELDS = frozenset(
    {
        "master_role_id",
        "welcome_channel_id",
        "leave_channel_id",
        "antiraid_channel_id",
        "call_log_channel_id",
        "ticket_category_id",
        "ticket_support_role_id",
        "staff_log_channel_id",
        "ticket_log_channel_id",
        "raid_protection_enabled",
        "antiraid_punish_mode",
        "anti_spam_enabled",
        "welcome_embed_color",
        "welcome_banner_url",
        "leave_embed_color",
        "leave_banner_url",
        "staff_answers_channel_id",
        "staff_results_channel_id",
        "staff_team_role_id",
        "staff_form_category_id",
        "staff_roblox_enabled",
        "timezone",
        "mod_security_enabled",
        "mod_tickets_enabled",
        "mod_welcome_enabled",
        "mod_voice_logs_enabled",
        "mod_staff_enabled",
        "mod_team_set_enabled",
        "mod_presence_enabled",
        "presence_channel_id",
        "presence_special_role_id",
        "timesheet_panel_channel_id",
        "timesheet_panel_message_id",
        "staff_reg_channel_id",
        "roblox_entry_log_channel_id",
        "roblox_exit_log_channel_id",
        "timesheet_admin_log_channel_id",
        "timesheet_role_id",
        "staff_assigned_role_id",
        "timesheet_panel_title",
        "timesheet_panel_desc",
        "timesheet_panel_instructions",
        "timesheet_panel_color",
        "staff_reg_color",
        "staff_reg_text",
        "roblox_entry_color",
        "roblox_exit_color",
        "roblox_map_name",
        "roblox_place_id",
        "roblox_api_secret",
        "roblox_tolerance_seconds",
        "setup_completed",
    }
)


async def update_guild_config(guild_id: int, **kwargs: object) -> GuildConfig:
    """Atualiza campos da configuração da guilda de forma segura."""
    invalid = set(kwargs) - _ALLOWED_FIELDS
    if invalid:
        raise ValueError(f"Campos não permitidos: {', '.join(sorted(invalid))}")
    config = await get_guild_config(guild_id)
    for key, value in kwargs.items():
        setattr(config, key, value)
    if kwargs:
        await config.save(update_fields=list(kwargs.keys()))
    return config
