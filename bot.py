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
REACTION_ROLE_MESSAGE_ID = int(os.getenv('REACTION_ROLE_MESSAGE_ID', 0))
REACTION_ROLE_ID = int(os.getenv('REACTION_ROLE_ID', 0))

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 
intents.reactions = True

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
            return 

    port = int(os.getenv('PORT', 10000))
    server_address = ('0.0.0.0', port)
    httpd = HTTPServer(server_address, HealthCheckHandler)
    print(f"🌐 Internal web server running on port {port}...")
    httpd.serve_forever()

# --- ON READY & EXISTING USER SYNC ---
@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Activity(
        type=discord.ActivityType.watching, 
        name="for roles"
    ))
    print(f'✅ Meowy Bot is logged in and active!')

    # --- NEW: EXISTING USERS BACKWARD-SYNC LOOP ---
    if TWITCH_SUB_ROLE_ID and SUPPORTER_ROLE_ID:
        print("🔍 Scanning server to sync existing Twitch subscribers...")
        for guild in bot.guilds:
            twitch_sub_role = guild.get_role(TWITCH_SUB_ROLE_ID)
            supporter_role = guild.get_role(SUPPORTER_ROLE_ID)
            
            if twitch_sub_role and supporter_role:
                for member in guild.members:
                    # If they have the Twitch role but are missing the Supporter role
                    if twitch_sub_role in member.roles and supporter_role not in member.roles:
                        try:
                            await member.add_roles(supporter_role, reason="Retroactive sync for existing Twitch Subs.")
                            print(f"🎉 Retroactively synchronized Supporter role for: {member.name}")
                        except discord.Forbidden:
                            print(f"❌ Permission Error: Can't assign Supporter role to {member.name}. Check role hierarchy!")
                        except Exception as e:
                            print(f"❌ Error syncing {member.name}: {e}")
        print("✅ Retroactive subscriber sync sweep complete!")

@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

# --- COMBINED ROLE MONITORING TRACKER (FOR REAL-TIME CHANGES) ---
@bot.event
async def on_member_update(before, after):
    # --- 1. RESTRICTED ROLE LOGIC ---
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
            try: await log_channel.send(embed=embed)
            except Exception as e: print(f"❌ Failed to send log: {e}")

    # --- 2. TWITCH AUTO-SUPPORTER LOGIC ---
    twitch_sub_role = discord.utils.get(after.guild.roles, id=TWITCH_SUB_ROLE_ID)
    supporter_role = discord.utils.get(after.guild.roles, id=SUPPORTER_ROLE_ID)
    
    if twitch_sub_role and supporter_role:
        # SCENARIO A: They just GAINED the Twitch Sub role -> Give them Supporter
        if twitch_sub_role in after.roles and twitch_sub_role not in before.roles:
            if supporter_role not in after.roles:
                try:
                    await after.add_roles(supporter_role, reason="Auto-assigned for subscribing on Twitch!")
                    print(f"🎉 Awarded Supporter role to {after.name} for subscribing on Twitch!")
                    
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

        # SCENARIO B: They just LOST the Twitch Sub role -> Remove Supporter
        elif twitch_sub_role not in after.roles and twitch_sub_role in before.roles:
            if supporter_role in after.roles:
                try:
                    await after.remove_roles(supporter_role, reason="Twitch subscription expired or unlinked.")
                    print(f"📉 Removed Supporter role from {after.name} (Twitch subscription ended).")
                    
                    log_channel = bot.get_channel(LOG_CHANNEL_ID)
                    if log_channel:
                        embed = discord.Embed(
                            title="📉 Supporter Role Removed",
                            description=f"{after.mention} lost the **Supporter** role because their Twitch subscription ended.",
                            color=0xFFAA00,
                            timestamp=discord.utils.utcnow()
                        )
                        await log_channel.send(embed=embed)
                except discord.Forbidden:
                    print(f"❌ Permission Error: Bot role must be ABOVE the Supporter role to remove it.")
                except Exception as e:
                    print(f"❌ Error removing supporter role: {e}")

# --- HONEYPOT SPAM TRAP ---
@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    if message.channel.id == HONEYPOT_CHANNEL_ID:
        user = message.author
        guild = message.guild
        print(f"🚨 HONEYPOT TRIGGERED BY: {user.name} ({user.id})")
        
        try:
            await message.delete()
            print(f"🗑️ Deleted honeypot message from {user.name}")
        except discord.Forbidden:
            print("❌ Permission Error: Bot cannot delete the message.")
        except Exception as e:
            print(f"❌ Error deleting message: {e}")
        
        try:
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
    threading.Thread(target=run_dummy_server, daemon=True).start()
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing.")

# --- REACTION ROLES (ADD ROLE WHEN CLICKED) ---
@bot.event
async def on_raw_reaction_add(payload):
    # Ignore reactions from the bot itself
    if payload.user_id == bot.user.id:
        return

    if payload.message_id == REACTION_ROLE_MESSAGE_ID:
        guild = bot.get_guild(payload.guild_id)
        if not guild:
            return

        role = guild.get_role(REACTION_ROLE_ID)
        member = guild.get_member(payload.user_id)
        
        # If the member isn't in cache, fetch them from API
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except Exception as e:
                print(f"❌ Could not fetch member for reaction role: {e}")
                return

        if role and member:
            try:
                await member.add_roles(role, reason="Reaction Role Assignment")
                print(f"✅ Added reaction role to {member.name}")
            except discord.Forbidden:
                print("❌ Permission Error: Bot role must be ABOVE the Reaction Role to assign it.")
            except Exception as e:
                print(f"❌ Error adding reaction role: {e}")

# --- REACTION ROLES (REMOVE ROLE WHEN UNCLICKED) ---
@bot.event
async def on_raw_reaction_remove(payload):
    if payload.message_id == REACTION_ROLE_MESSAGE_ID:
        guild = bot.get_guild(payload.guild_id)
        if not guild:
            return

        role = guild.get_role(REACTION_ROLE_ID)
        member = guild.get_member(payload.user_id)
        
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except Exception as e:
                print(f"❌ Could not fetch member for reaction removal: {e}")
                return

        if role and member:
            try:
                await member.remove_roles(role, reason="Reaction Role Removal")
                print(f"📉 Removed reaction role from {member.name}")
            except discord.Forbidden:
                print("❌ Permission Error: Bot role must be ABOVE the Reaction Role to remove it.")
            except Exception as e:
                print(f"❌ Error removing reaction role: {e}")
