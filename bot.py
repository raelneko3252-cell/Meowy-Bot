import discord
import os
import threading
from http.server import SimpleHTTPRequestHandler, HTTPServer
from discord.ext import commands

# Securely pulling your private IDs and Tokens from the server's settings
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))
HONEYPOT_CHANNEL_ID = int(os.getenv('HONEYPOT_CHANNEL_ID', 0))
SUPPORTER_ROLE_ID = int(os.getenv('SUPPORTER_ROLE_ID', 0))
TWITCH_SUB_ROLE_ID = int(os.getenv('TWITCH_SUB_ROLE_ID', 0))

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 

bot = commands.Bot(command_prefix="!", intents=intents)

# --- WEB SERVER FOR SERVER HEALTH CHECKS ---
def run_dummy_server():
    class HealthCheckHandler(SimpleHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-type", "text/html")
            self.end_headers()
            self.wfile.write(b"Meowy Bot is alive!")
            
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-type", "text/html")
            self.end_headers()

        def log_message(self, format, *args):
            return # Suppresses annoying ping spam in your logs

    # Port 10000 is Render's default, fallback to 7860 or 3000 if needed
    port = int(os.getenv('PORT', 10000))
    server_address = ('0.0.0.0', port)
    httpd = HTTPServer(server_address, HealthCheckHandler)
    print(f"🌐 Internal web server running on port {port}...")
    httpd.serve_forever()

@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Activity(
        type=discord.ActivityType.watching, 
        name="for roles"
    ))
    print(f'✅ Meowy Bot is logged in and active!')

@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

# --- COMBINED ROLE MONITORING TRACKER ---
@bot.event
async def on_member_update(before, after):
    # --- 1. EXISTING RESTRICTED ROLE LOGIC ---
    forbidden_role = discord.utils.get(after.guild.roles, id=FORBIDDEN_ROLE_ID)
    if forbidden_role and (forbidden_role in after.roles and forbidden_role not in before.roles):
        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        if log_channel:
            embed = discord.Embed(
                title="⚠️ Restricted Role Assigned",
                description=f"**User:** {after.mention} ({after.name})\n**Role:** {forbidden_role.mention}",
                color=0xFF0000,
                timestamp=discord.utils.utcnow()
            )
            embed.set_footer(text=f"User ID: {after.id}")
            try: 
                await log_channel.send(embed=embed)
            except Exception as e: 
                print(f"❌ Failed to send log: {e}")

    # --- 2. NEW TWITCH AUTO-SUPPORTER LOGIC ---
    twitch_sub_role = discord.utils.get(after.guild.roles, id=TWITCH_SUB_ROLE_ID)
    supporter_role = discord.utils.get(after.guild.roles, id=SUPPORTER_ROLE_ID)
    
    # If both roles exist in the server config
    if twitch_sub_role and supporter_role:
        # Check if they just gained the Twitch Subscriber role
        if twitch_sub_role in after.roles and twitch_sub_role not in before.roles:
            # Check if they don't already have the Supporter role
            if supporter_role not in after.roles:
                try:
                    await after.add_roles(supporter_role, reason="Auto-assigned for subscribing on Twitch!")
                    print(f"🎉 Awarded Supporter role to {after.name} for subscribing on Twitch!")
                    
                    # Log the event to your log channel
                    log_channel = bot.get_channel(LOG_CHANNEL_ID)
                    if log_channel:
                        embed = discord.Embed(
                            title="🎉 New Twitch Supporter Linked!",
                            description=f"{after.mention} has been given the **Supporter** role automatically for subscribing on Twitch!",
                            color=0x00FF00,
                            timestamp=discord.utils.utcnow()
                        )
                        await log_channel.send(embed=embed)
                except discord.Forbidden:
                    print(f"❌ Permission Error: Bot role must be ABOVE the Supporter role to assign it.")
                except Exception as e:
                    print(f"❌ Error assigning supporter role: {e}")

# --- HONEYPOT SPAM TRAP ---
@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    if message.channel.id == HONEYPOT_CHANNEL_ID:
        user = message.author
        guild = message.guild
        print(f"🚨 HONEYPOT TRIGGERED BY: {user.name} ({user.id})")
        
        # Delete the spam message immediately so nobody sees it
        try:
            await message.delete()
            print(f"🗑️ Deleted honeypot message from {user.name}")
        except discord.Forbidden:
            print("❌ Permission Error: Bot cannot delete the message.")
        except Exception as e:
            print(f"❌ Error deleting message: {e}")
        
        try:
            # Setting delete_message_seconds removes their recent history across the server
            await guild.ban(user, reason="Triggered the Honeypot spam trap.", delete_message_seconds=604800)
            print(f"🔨 Successfully banned spammer: {user.name}")
        except discord.Forbidden:
            print(f"❌ Permission Error: Bot cannot ban {user.name}")
            return
        except Exception as e:
            print(f"❌ Error during ban: {e}")
            return

        log_channel = bot.get_channel(LOG_CHANNEL_ID)
        if log_channel:
            embed = discord.Embed(
                title="⚡ Honeypot Trap Triggered!",
                description=f"**Spammer Banned:** {user.name} ({user.mention})\n**Message Content:** {message.content}",
                color=0x990000,
                timestamp=discord.utils.utcnow()
            )
            embed.set_footer(text=f"Spammer ID: {user.id}")
            await log_channel.send(embed=embed)

    await bot.process_commands(message)

if TOKEN:
    # Start the web port in the background so hosting providers stay happy
    threading.Thread(target=run_dummy_server, daemon=True).start()
    # Connect the bot to Discord
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing.")
