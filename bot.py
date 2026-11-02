import discord
import os
import threading
import asyncio
from http.server import SimpleHTTPRequestHandler, HTTPServer
from discord.ext import commands

# Securely pulling your private IDs and Tokens from the server's settings
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))
HONEYPOT_CHANNEL_ID = int(os.getenv('HONEYPOT_CHANNEL_ID', 0))
SUPPORTER_ROLE_ID = int(os.getenv('SUPPORTER_ROLE_ID', 0))
TWITCH_SUB_ROLE_ID = int(os.getenv('TWITCH_SUB_ROLE_ID', 0))
REACTION_ROLE_ID = int(os.getenv('REACTION_ROLE_ID', 0)) 
REACTION_EMOJI = os.getenv('REACTION_EMOJI', '🥜')
STICKY_CHANNEL_ID = int(os.getenv('STICKY_CHANNEL_ID', 0))
STICKY_REACTION_ROLE_ID = int(os.getenv('STICKY_REACTION_ROLE_ID', 0)) 

intents = discord.Intents.default()
intents.members = True 
intents.message_content = True 
intents.reactions = True

bot = commands.Bot(command_prefix="!", intents=intents)

# Track active sticky message IDs and background timers per channel
active_sticky_ids = {} # channel_id -> message_id
sticky_tasks = {}      # channel_id -> asyncio.Task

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

# --- ON READY, SYNC SWEEP, & INITIAL STICKY SETUP ---
@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Activity(
        type=discord.ActivityType.watching, 
        name="for roles"
    ))
    print(f'✅ Meowy Bot is logged in and active!')

    # 1. Retroactive Twitch Subscriber Sync
    if TWITCH_SUB_ROLE_ID and SUPPORTER_ROLE_ID:
        print("🔍 Scanning server to sync existing Twitch subscribers...")
        for guild in bot.guilds:
            twitch_sub_role = guild.get_role(TWITCH_SUB_ROLE_ID)
            supporter_role = guild.get_role(SUPPORTER_ROLE_ID)
            
            if twitch_sub_role and supporter_role:
                for member in guild.members:
                    if twitch_sub_role in member.roles and supporter_role not in member.roles:
                        try:
                            await member.add_roles(supporter_role, reason="Retroactive sync for existing Twitch Subs.")
                            print(f"🎉 Retroactively synchronized Supporter role for: {member.name}")
                        except Exception as e:
                            print(f"❌ Error syncing {member.name}: {e}")
        print("✅ Retroactive subscriber sync sweep complete!")

    # 2. Initial Sticky Message Post on Startup
    if STICKY_CHANNEL_ID:
        channel = bot.get_channel(STICKY_CHANNEL_ID)
        if channel:
            try:
                embed = discord.Embed(
                    title="📌 Reaction Role Menu",
                    description=f"React with {REACTION_EMOJI} to this message to automatically claim your new role!",
                    color=0x5865F2
                )
                new_sticky = await channel.send(embed=embed)
                await new_sticky.add_reaction(REACTION_EMOJI)
                active_sticky_ids[channel.id] = new_sticky.id
                print(f"📌 Initial sticky message posted in channel #{channel.name}")
            except Exception as e:
                print(f"❌ Failed to post initial sticky message: {e}")

@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')

# --- COMBINED ROLE MONITORING TRACKER ---
@bot.event
async def on_member_update(before, after):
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

    twitch_sub_role = discord.utils.get(after.guild.roles, id=TWITCH_SUB_ROLE_ID)
    supporter_role = discord.utils.get(after.guild.roles, id=SUPPORTER_ROLE_ID)
    
    if twitch_sub_role and supporter_role:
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
                except Exception as e:
                    print(f"❌ Error assigning supporter role: {e}")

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
                except Exception as e:
                    print(f"❌ Error removing supporter role: {e}")

# --- BACKGROUND WORKER FOR STICKY MESSAGE 30-SECOND TIMER ---
async def handle_sticky_message(channel):
    try:
        # Wait 30 seconds of quiet time before posting
        await asyncio.sleep(30)

        # Delete the old sticky message if it exists
        old_msg_id = active_sticky_ids.get(channel.id)
        if old_msg_id:
            try:
                old_msg = await channel.fetch_message(old_msg_id)
                await old_msg.delete()
            except Exception:
                pass 

        # Send the new sticky message at the bottom
        embed = discord.Embed(
            title="🥛 Challenge Checkpoint",
            description=f"React with {REACTION_EMOJI} to this message if you've lost the NNN challenge!",
            color=0x5865F2
        )
        new_sticky = await channel.send(embed=embed)
        
        try:
            await new_sticky.add_reaction(REACTION_EMOJI)
        except Exception as e:
            print(f"❌ Failed to add sticky reaction: {e}")

        # Save the new message ID and clear task reference
        active_sticky_ids[channel.id] = new_sticky.id
        sticky_tasks.pop(channel.id, None)
    except asyncio.CancelledError:
        pass

# --- HONEYPOT SPAM TRAP & STICKY MESSAGE MANAGER ---
@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    # 1. HONEYPOT CHECK
    if message.channel.id == HONEYPOT_CHANNEL_ID:
        user = message.author
        guild = message.guild
        print(f"🚨 HONEYPOT TRIGGERED BY: {user.name} ({user.id})")
        
        try:
            await message.delete()
        except Exception as e:
            print(f"❌ Error deleting message: {e}")
        
        try:
            await guild.ban(user, reason="Triggered the Honeypot spam trap.", delete_message_seconds=604800)
            print(f"🔨 Successfully banned spammer: {user.name}")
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
            await log_channel.send(embed=embed)

    # 2. STICKY MESSAGE 30-SECOND TIMER TRIGGER
    elif message.channel.id == STICKY_CHANNEL_ID:
        if message.channel.id in sticky_tasks:
            sticky_tasks[message.channel.id].cancel()

        sticky_tasks[message.channel.id] = asyncio.create_task(handle_sticky_message(message.channel))

    await bot.process_commands(message)

# --- REACTION ROLES (ADD ROLE) ---
@bot.event
async def on_raw_reaction_add(payload):
    if payload.user_id == bot.user.id:
        return

    target_msg_id = active_sticky_ids.get(payload.channel_id)
    if target_msg_id and payload.message_id == target_msg_id:
        emoji_match = False
        if str(payload.emoji.id) == REACTION_EMOJI or str(payload.emoji.name) == REACTION_EMOJI:
            emoji_match = True

        if emoji_match:
            guild = bot.get_guild(payload.guild_id)
            if not guild:
                return

            role = guild.get_role(STICKY_REACTION_ROLE_ID) 
            member = guild.get_member(payload.user_id)
            
            if not member:
                try:
                    member = await guild.fetch_member(payload.user_id)
                except Exception as e:
                    print(f"❌ Could not fetch member: {e}")
                    return

            if role and member:
                try:
                    await member.add_roles(role, reason="Sticky Reaction Role Assignment")
                    print(f"✅ Added sticky role to {member.name}")
                except discord.Forbidden:
                    print("❌ Permission Error: Bot role must be ABOVE the Sticky Reaction Role.")
                except Exception as e:
                    print(f"❌ Error adding role: {e}")

# --- REACTION ROLES (REMOVE ROLE) ---
@bot.event
async def on_raw_reaction_remove(payload):
    target_msg_id = active_sticky_ids.get(payload.channel_id)
    if target_msg_id and payload.message_id == target_msg_id:
        emoji_match = False
        if str(payload.emoji.id) == REACTION_EMOJI or str(payload.emoji.name) == REACTION_EMOJI:
            emoji_match = True

        if emoji_match:
            guild = bot.get_guild(payload.guild_id)
            if not guild:
                return

            role = guild.get_role(STICKY_REACTION_ROLE_ID) 
            member = guild.get_member(payload.user_id)
            
            if not member:
                try:
                    member = await guild.fetch_member(payload.user_id)
                except Exception as e:
                    print(f"❌ Could not fetch member: {e}")
                    return

            if role and member:
                try:
                    await member.remove_roles(role, reason="Sticky Reaction Role Removal")
                    print(f"📉 Removed sticky role from {member.name}")
                except discord.Forbidden:
                    print("❌ Permission Error: Bot role must be ABOVE the Sticky Reaction Role.")
                except Exception as e:
                    print(f"❌ Error removing role: {e}")

if TOKEN:
    threading.Thread(target=run_dummy_server, daemon=True).start()
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing.")
