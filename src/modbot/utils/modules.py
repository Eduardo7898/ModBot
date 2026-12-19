"""Registro e controle de módulos ativáveis/desativáveis por servidor."""

from __future__ import annotations

from dataclasses import dataclass

import discord

from modbot.database.models import GuildConfig, get_guild_config, update_guild_config


@dataclass(frozen=True, slots=True)
class ModuleDef:
    """Definição de um módulo do ModBot."""

    key: str
    name: str
    description: str
    emoji: str
    field_name: str
    default: bool = True


MODULES: tuple[ModuleDef, ...] = (
    ModuleDef(
        key="security",
        name="Sistema de Segurança",
        description="Anti-Raid (Anti-Bot) e Anti-Spam automático",
        emoji="🛡️",
        field_name="mod_security_enabled",
    ),
    ModuleDef(
        key="presence",
        name="Sistema de Presença",
        description="Registro de ponto (!ponto), relatórios e ranking de frequência",
        emoji="⏰",
        field_name="mod_presence_enabled",
    ),
    ModuleDef(
        key="tickets",
        name="Sistema de Tickets",
        description="Painel de atendimento, categorias e ranking da staff",
        emoji="🎫",
        field_name="mod_tickets_enabled",
    ),
    ModuleDef(
        key="welcome",
        name="Boas-vindas e Saídas",
        description="Mensagens automáticas de entrada e saída de membros",
        emoji="👋",
        field_name="mod_welcome_enabled",
    ),
    ModuleDef(
        key="voice_logs",
        name="Logs de Voz",
        description="Registro de entrada, saída e troca de canais de voz",
        emoji="🔊",
        field_name="mod_voice_logs_enabled",
    ),
    ModuleDef(
        key="staff",
        name="Recrutamento de Staff",
        description="Formulários de candidatura e avaliação de novos staffs",
        emoji="📋",
        field_name="mod_staff_enabled",
    ),
    ModuleDef(
        key="team_set",
        name="Set de Equipes",
        description="Painel de solicitação e aprovação de cargos de equipe",
        emoji="🏷️",
        field_name="mod_team_set_enabled",
    ),
)

MODULES_BY_KEY: dict[str, ModuleDef] = {m.key: m for m in MODULES}


def get_module_state_from_config(config: GuildConfig | None, module_key: str) -> bool:
    """Retorna se um módulo está ativo a partir de um objeto GuildConfig."""
    mod = MODULES_BY_KEY.get(module_key)
    if mod is None:
        return True
    if config is None:
        return mod.default
    return bool(getattr(config, mod.field_name, mod.default))


async def is_module_enabled(guild_id: int, module_key: str) -> bool:
    """Verifica no banco se o módulo está ativo para o servidor."""
    config = await get_guild_config(guild_id)
    return get_module_state_from_config(config, module_key)


async def set_module_enabled(guild_id: int, module_key: str, enabled: bool) -> bool:
    """Atualiza o estado de um módulo para o servidor e retorna o novo estado."""
    mod = MODULES_BY_KEY.get(module_key)
    if mod is None:
        raise ValueError(f"Módulo desconhecido: {module_key}")
    await update_guild_config(guild_id, **{mod.field_name: enabled})
    return enabled


async def get_all_module_states(guild_id: int) -> dict[str, bool]:
    """Retorna um dicionário {module_key: enabled} para o servidor."""
    config = await get_guild_config(guild_id)
    return {mod.key: get_module_state_from_config(config, mod.key) for mod in MODULES}


async def require_module_enabled(
    interaction: discord.Interaction, module_key: str
) -> bool:
    """Garante que o módulo esteja ativo; caso contrário responde ao usuário e retorna False."""
    if not interaction.guild:
        return False
    if await is_module_enabled(interaction.guild.id, module_key):
        return True
    mod = MODULES_BY_KEY.get(module_key)
    label = f"{mod.emoji} **{mod.name}**" if mod else f"**{module_key}**"
    msg = (
        f"❌ O módulo {label} está **desativado** neste servidor.\n"
        "Um administrador pode ativá-lo em `/gerenciamento` → **Módulos**."
    )
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)
    return False
