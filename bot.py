import discord
import os
from discord.ext import commands

# Securely pull your IDs from Railway Environment Variables
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f'✅ Logged in as {bot.user.name}')
    print(f'Watching for Role ID: {FORBIDDEN_ROLE_ID}')
    print(f'Logging to Channel ID: {LOG_CHANNEL_ID}')

@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

@bot.event
async def on_member_update(before, after):
    # DEBUG: This prints to Railway logs every time a user is updated
    print(f"--- Update Detected: {after.name} ---")
    
    # Check if the specific role exists in the server
    role = discord.utils.get(after.guild.roles, id=FORBIDDEN_ROLE_ID)
    
    if not role:
        print(f"❌ Error: Could not find a role with ID {FORBIDDEN_ROLE_ID} in this server.")
        return

    # Logical Check: Did they get the role just now?
    if role in after.roles and role not in before.roles:
        print(f"🎯 Target role '{role.name}' detected on {after.name}!")
        
        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        
        if log_channel:
            embed = discord.Embed(
                title="⚠️ Restricted Role Assigned",
                description=f"**User:** {after.mention} ({after.name})\n**Role:** {role.mention}",
                color=0xFF0000 
            )
            embed.set_timestamp()
            try:
                await log_channel.send(embed=embed)
                print(f"✅ Log message sent successfully to #{log_channel.name}")
            except Exception as e:
                print(f"❌ Failed to send message: {e}")
        else:
            print(f"❌ Error: Bot cannot find channel {LOG_CHANNEL_ID}. Is it a text channel?")
    else:
        print(f"ℹ️ Update for {after.name} was not the restricted role assignment.")

if TOKEN:
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing.")
