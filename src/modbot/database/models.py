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
