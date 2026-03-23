import discord
import os
from discord.ext import commands

# Securely pull your IDs from Railway Environment Variables
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True # Required to read the "!ping" command

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f'✅ {bot.user.name} is online and monitoring roles.')

# --- THE NEW PING COMMAND ---
@bot.command()
async def ping(ctx):
    # Calculate the speed of the connection in milliseconds
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

@bot.event
async def on_member_update(before, after):
    role = discord.utils.get(after.guild.roles, id=FORBIDDEN_ROLE_ID)
    
    if role and role in after.roles and role not in before.roles:
        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        
        if log_channel:
            embed = discord.Embed(
                title="⚠️ Restricted Role Assigned",
                description=f"**User:** {after.mention} ({after.name})\n**Role:** {role.mention}",
                color=0xFF0000 
            )
            embed.set_timestamp()
            await log_channel.send(embed=embed)

if TOKEN:
    bot.run(TOKEN)
