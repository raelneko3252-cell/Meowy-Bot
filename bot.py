import discord
import os
from discord.ext import commands
from dotenv import load_dotenv

# Load environment variables from a .env file (for local testing)
load_dotenv()

# Securely pull your IDs from the hosting environment
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))

intents = discord.Intents.default()
intents.members = True 

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f'✅ Logged in as {bot.user.name}')
    print('Monitoring for restricted role assignments...')

@bot.event
async def on_member_update(before, after):
    # Detect if the specific role was added
    role = discord.utils.get(after.guild.roles, id=FORBIDDEN_ROLE_ID)
    
    if role and role in after.roles and role not in before.roles:
        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        
        if log_channel:
            embed = discord.Embed(
                title="⚠️ Restricted Role Assigned",
                description=f"**User:** {after.mention} ({after.name})\n**Role:** {role.mention}",
                color=0xFF0000 # Red
            )
            embed.set_timestamp()
            embed.set_footer(text=f"User ID: {after.id}")
            
            await log_channel.send(embed=embed)
            print(f"Logged: {after.name} received restricted role.")

if TOKEN:
    bot.run(TOKEN)
else:
    print("❌ ERROR: No DISCORD_TOKEN found in environment variables.")