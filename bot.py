import asyncio
import json
import os
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler
import discord
from discord.ext import commands

# Securely pulling your private IDs and Tokens from the server's settings
TOKEN = os.getenv('DISCORD_TOKEN')
FORBIDDEN_ROLE_ID = int(os.getenv('FORBIDDEN_ROLE_ID', 0))
LOG_CHANNEL_ID = int(os.getenv('LOG_CHANNEL_ID', 0))
HONEYPOT_CHANNEL_ID = int(os.getenv('HONEYPOT_CHANNEL_ID', 0))
SUPPORTER_ROLE_ID = int(os.getenv('SUPPORTER_ROLE_ID', 0))
TWITCH_SUB_ROLE_ID = int(os.getenv('TWITCH_SUB_ROLE_ID', 0))
REACTION_ROLE_ID = int(os.getenv('REACTION_ROLE_ID', 0))
REACTION_EMOJI = os.getenv('REACTION_EMOJI', '✅')
STICKY_CHANNEL_ID = int(os.getenv('STICKY_CHANNEL_ID', 0))
STICKY_REACTION_ROLE_ID = int(os.getenv('STICKY_REACTION_ROLE_ID', 0))

# New game channel and emoji settings
GAME_CHANNEL_ID = int(os.getenv('GAME_CHANNEL_ID', 0))
GAME_EMOJI = os.getenv('GAME_EMOJI', '🎯')
SCORES_FILE = 'game_scores.json'

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.reactions = True

bot = commands.Bot(command_prefix="!", intents=intents)

# Sticky reaction-role tracking
active_sticky_ids = {}  # channel_id -> message_id
sticky_tasks = {}       # channel_id -> asyncio.Task

# Game sticky & score tracking
active_game_msg_id = None
game_sticky_task = None
game_awarded_users = set()  # user_ids awarded on the current active game message cycle
file_lock = threading.Lock()


def load_scores():
    if not os.path.exists(SCORES_FILE):
        return {}
    try:
        with file_lock:
            with open(SCORES_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return {str(k): int(v) for k, v in data.items()}
    except Exception as e:
        print(f"❌ Failed to load {SCORES_FILE}: {e}")
        return {}


def save_scores(scores):
    try:
        with file_lock:
            with open(SCORES_FILE, 'w', encoding='utf-8') as f:
                json.dump(scores, f, indent=2)
    except Exception as e:
        print(f"❌ Failed to save {SCORES_FILE}: {e}")


def matches_emoji(payload_emoji, configured_emoji):
    if not configured_emoji:
        return False
    return str(payload_emoji.id) == configured_emoji or str(payload_emoji.name) == configured_emoji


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


async def post_game_sticky(channel):
    global active_game_msg_id, game_awarded_users

    if active_game_msg_id:
        try:
            old_msg = await channel.fetch_message(active_game_msg_id)
            await old_msg.delete()
        except Exception:
            pass

    embed = discord.Embed(
        title="💦 Goon Checkpoint",
        description=(
            f"React with {GAME_EMOJI} to earn **+1 goon**!\n"
            f"Removing your reaction on this message removes **-1 goon**.\n"
            f"Use `!leaderboard` in this channel to check the Top 10 gooners."
        ),
        color=0x00B0F4
    )
    new_msg = await channel.send(embed=embed)
    try:
        await new_msg.add_reaction(GAME_EMOJI)
    except Exception as e:
        print(f"❌ Failed to add game reaction: {e}")

    active_game_msg_id = new_msg.id
    game_awarded_users = set()


async def handle_game_sticky_timer(channel):
    global game_sticky_task
    try:
        await asyncio.sleep(30)
        await post_game_sticky(channel)
    except asyncio.CancelledError:
        pass
    finally:
        game_sticky_task = None


# --- ON READY, SYNC SWEEP, & INITIAL STICKY SETUP ---
@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Activity(
        type=discord.ActivityType.watching,
        name="for roles & points"
    ))
    print("✅ Meowy Bot is logged in and active!")

    # Ensure score file exists on startup
    if not os.path.exists(SCORES_FILE):
        save_scores({})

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

    # 2. Initial Sticky Reaction-Role Message on Startup
    if STICKY_CHANNEL_ID:
        channel = bot.get_channel(STICKY_CHANNEL_ID)
        if channel:
            try:
                embed = discord.Embed(
                    title="🥛 Challenge Checkpoint",
                    description=f"React with {REACTION_EMOJI} to this message if you've lost the NNN challenge!",
                    color=0x5865F2
                )
                new_sticky = await channel.send(embed=embed)
                await new_sticky.add_reaction(REACTION_EMOJI)
                active_sticky_ids[channel.id] = new_sticky.id
                print(f"📌 Initial sticky message posted in channel #{channel.name}")
            except Exception as e:
                print(f"❌ Failed to post initial sticky message: {e}")

    # 3. Initial Game Sticky Message on Startup
    if GAME_CHANNEL_ID:
        game_channel = bot.get_channel(GAME_CHANNEL_ID)
        if game_channel:
            try:
                await post_game_sticky(game_channel)
                print(f"Goon Channel #{game_channel.name}")
            except Exception as e:
                print(f"❌ Failed to post initial game sticky message: {e}")


@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')


@bot.command()
async def leaderboard(ctx):
    if not GAME_CHANNEL_ID or ctx.channel.id != GAME_CHANNEL_ID:
        return

    scores = load_scores()
    if not scores:
        await ctx.send("📊 No goons recorded yet. React to the game message to earn goons!")
        return

    sorted_scores = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_10 = sorted_scores[:10]

    lines = []
    for idx, (user_id_str, pts) in enumerate(top_10, start=1):
        member = ctx.guild.get_member(int(user_id_str)) if ctx.guild else None
        display_name = member.display_name if member else f"User `{user_id_str}`"
        lines.append(f"**#{idx}** — {display_name}: **{pts}** pts")

    requester_id_str = str(ctx.author.id)
    user_rank = next((i for i, (uid, _) in enumerate(sorted_scores, start=1) if uid == requester_id_str), None)
    user_pts = scores.get(requester_id_str, 0)

    if user_rank is not None:
        your_status = f"Your Goon: **{user_pts}** times (Rank **#{user_rank}** of {len(sorted_scores)})"
    else:
        your_status = "Your Goon: **0** (Not ranked yet)"

    embed = discord.Embed(
        title="🏆 Game Leaderboard (Top 10)",
        description="\n".join(lines),
        color=0xF1C40F
    )
    embed.set_footer(text=f"Requested by {ctx.author.display_name} • {your_status}")
    await ctx.send(embed=embed)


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
            try:
                await log_channel.send(embed=embed)
            except Exception as e:
                print(f"❌ Failed to send log: {e}")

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


# --- BACKGROUND WORKER FOR STICKY REACTION-ROLE 30-SECOND TIMER ---
async def handle_sticky_message(channel):
    try:
        await asyncio.sleep(30)

        old_msg_id = active_sticky_ids.get(channel.id)
        if old_msg_id:
            try:
                old_msg = await channel.fetch_message(old_msg_id)
                await old_msg.delete()
            except Exception:
                pass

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

        active_sticky_ids[channel.id] = new_sticky.id
        sticky_tasks.pop(channel.id, None)
    except asyncio.CancelledError:
        pass


# --- HONEYPOT SPAM TRAP & STICKY TIMERS ---
@bot.event
async def on_message(message):
    global game_sticky_task

    if message.author.bot:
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

    # 2. STICKY REACTION-ROLE CHANNEL TIMER (30s quiet time)
    elif message.channel.id == STICKY_CHANNEL_ID:
        if message.channel.id in sticky_tasks:
            sticky_tasks[message.channel.id].cancel()

        sticky_tasks[message.channel.id] = asyncio.create_task(handle_sticky_message(message.channel))

    # 3. GAME CHANNEL STICKY TIMER (30s quiet time)
    elif message.channel.id == GAME_CHANNEL_ID:
        if game_sticky_task:
            game_sticky_task.cancel()

        game_sticky_task = asyncio.create_task(handle_game_sticky_timer(message.channel))

    await bot.process_commands(message)


# --- RAW REACTION ADD (REACTION ROLE + GAME POINTS) ---
@bot.event
async def on_raw_reaction_add(payload):
    if not bot.user or payload.user_id == bot.user.id:
        return

    # A. Game Point Award (+1 once per active sticky cycle)
    if GAME_CHANNEL_ID and payload.channel_id == GAME_CHANNEL_ID and payload.message_id == active_game_msg_id:
        if matches_emoji(payload.emoji, GAME_EMOJI):
            user_key = str(payload.user_id)
            if payload.user_id not in game_awarded_users:
                scores = load_scores()
                scores[user_key] = scores.get(user_key, 0) + 1
                save_scores(scores)
                game_awarded_users.add(payload.user_id)
                print(f"➕ Awarded +1 game point to user {payload.user_id} (Total: {scores[user_key]})")
        return

    # B. Sticky Reaction Role Assignment
    target_msg_id = active_sticky_ids.get(payload.channel_id)
    if target_msg_id and payload.message_id == target_msg_id:
        if matches_emoji(payload.emoji, REACTION_EMOJI):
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


# --- RAW REACTION REMOVE (REACTION ROLE REMOVAL + GAME POINT REMOVAL) ---
@bot.event
async def on_raw_reaction_remove(payload):
    if bot.user and payload.user_id == bot.user.id:
        return

    # A. Game Point Removal (-1 if they previously earned +1 on this active sticky cycle)
    if GAME_CHANNEL_ID and payload.channel_id == GAME_CHANNEL_ID and payload.message_id == active_game_msg_id:
        if matches_emoji(payload.emoji, GAME_EMOJI):
            user_key = str(payload.user_id)
            if payload.user_id in game_awarded_users:
                scores = load_scores()
                new_score = max(0, scores.get(user_key, 0) - 1)
                scores[user_key] = new_score
                save_scores(scores)
                game_awarded_users.remove(payload.user_id)
                print(f"➖ Removed 1 game point from user {payload.user_id} (Total: {new_score})")
        return

    # B. Sticky Reaction Role Removal
    target_msg_id = active_sticky_ids.get(payload.channel_id)
    if target_msg_id and payload.message_id == target_msg_id:
        if matches_emoji(payload.emoji, REACTION_EMOJI):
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
