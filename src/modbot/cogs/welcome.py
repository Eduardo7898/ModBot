import discord
from discord.ext import commands

from modbot.cogs.management import get_visual_settings
from modbot.database.models import get_guild_config
from modbot.utils.modules import is_module_enabled


def _get_dynamic_member_count(guild: discord.Guild) -> int | str:
    """Retorna a contagem atual de membros do servidor."""
    if guild.member_count is not None:
        return guild.member_count
    cached_count = len(guild.members)
    return cached_count if cached_count > 0 else "?"


class Welcome(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not await is_module_enabled(member.guild.id, "welcome"):
            return

        config = await get_guild_config(member.guild.id)
        channel = (
            member.guild.get_channel(config.welcome_channel_id)
            if config.welcome_channel_id
            else None
        )
        if not isinstance(channel, discord.TextChannel):
            return

        welcome_color, welcome_image = get_visual_settings(
            member.guild.id, config, "welcome"
        )
        member_count = _get_dynamic_member_count(member.guild)

        embed = discord.Embed(
            title="「 B E M - V I N D O 」",
            description=(
                f"**{member.mention}** chegou ao baile! 🎉\n"
                f"📊 Agora somos **{member_count}** cidadãos."
            ),
            color=welcome_color,
            timestamp=discord.utils.utcnow(),
        )

        embed.set_author(
            name=member.guild.name,
            icon_url=member.guild.icon.url if member.guild.icon else None,
        )
        embed.set_thumbnail(url=member.display_avatar.url)

        embed.add_field(
            name="👤 Usuário",
            value=member.mention,
            inline=True,
        )
        embed.add_field(
            name="📅 Conta criada em",
            value=discord.utils.format_dt(member.created_at, style="D"),
            inline=True,
        )
        embed.add_field(
            name="🤖 Bot",
            value="Sim" if member.bot else "Não",
            inline=True,
        )

        if welcome_image:
            embed.set_image(url=welcome_image)

        embed.set_footer(text=f"ID: {member.id}")

        await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions(
                users=True, roles=False, everyone=False
            ),
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if not await is_module_enabled(member.guild.id, "welcome"):
            return
        config = await get_guild_config(member.guild.id)
        channel = (
            member.guild.get_channel(config.leave_channel_id)
            if config.leave_channel_id
            else None
        )
        if not isinstance(channel, discord.TextChannel):
            return

        leave_color, leave_image = get_visual_settings(member.guild.id, config, "leave")
        member_count = _get_dynamic_member_count(member.guild)

        embed = discord.Embed(
            title="「 S A Í D A 」",
            description=(
                f"**{member.mention}** saiu do servidor. 👋\n"
                f"📊 Agora somos **{member_count}** cidadãos."
            ),
            color=leave_color,
            timestamp=discord.utils.utcnow(),
        )

        embed.set_author(
            name=member.guild.name,
            icon_url=member.guild.icon.url if member.guild.icon else None,
        )
        embed.set_thumbnail(
            url=leave_image if leave_image else member.display_avatar.url
        )

        embed.add_field(
            name="👤 Usuário",
            value=member.mention,
            inline=True,
        )
        embed.add_field(
            name="📅 Conta criada em",
            value=discord.utils.format_dt(member.created_at, style="D"),
            inline=True,
        )
        joined_str = (
            discord.utils.format_dt(member.joined_at, style="D")
            if member.joined_at
            else "Desconhecido"
        )
        embed.add_field(
            name="📥 Entrou em",
            value=joined_str,
            inline=True,
        )
        embed.add_field(
            name="🤖 Bot",
            value="Sim" if member.bot else "Não",
            inline=True,
        )

        embed.set_footer(text=f"ID: {member.id}")

        await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions(
                users=True, roles=False, everyone=False
            ),
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Welcome(bot))
