Here is the final, polished version of your bot.py. I have fixed the AttributeError by ensuring the correct method set_timestamp() is used, and I’ve kept the debug prints so you can see exactly when it's working in your Railway logs.

The Final Fixed bot.py
Python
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
    print(f'✅ Meowy Bot is online!')
    print(f'Monitoring Role ID: {FORBIDDEN_ROLE_ID}')
    print(f'Logging to Channel ID: {LOG_CHANNEL_ID}')

@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

@bot.event
async def on_member_update(before, after):
    # This helps us track activity in the Railway logs
    role = discord.utils.get(after.guild.roles, id=FORBIDDEN_ROLE_ID)
    
    if not role:
        return

    # Logic: If they have the role now, but didn't have it 'before'
    if role in after.roles and role not in before.roles:
        print(f"🎯 Target role '{role.name}' detected on {after.name}!")
        
        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        
        if log_channel:
            # Create the embed message
            embed = discord.Embed(
                title="⚠️ Restricted Role Assigned",
                description=f"**User:** {after.mention} ({after.name})\n**Role:** {role.mention}",
                color=0xFF0000 # Red color
            )
            
            # The Fix: Correctly setting the timestamp
            embed.set_timestamp()
            embed.set_footer(text=f"User ID: {after.id}")
            
            try:
                await log_channel.send(embed=embed)
                print(f"✅ Log message sent successfully to #{log_channel.name}")
            except Exception as e:
                print(f"❌ Failed to send message: {e}")
        else:
            print(f"❌ Error: Bot cannot find channel {LOG_CHANNEL_ID}.")

if TOKEN:
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing in Railway.")
