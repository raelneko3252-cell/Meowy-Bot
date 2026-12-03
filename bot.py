import asyncio
import json
import os
import threading
import time
import urllib.error
import urllib.request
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

# Game channel, emoji, and GitHub Gist persistence settings
GAME_CHANNEL_ID = int(os.getenv('GAME_CHANNEL_ID', 0))
GAME_EMOJI = os.getenv('GAME_EMOJI', '🎯')
GIST_ID = os.getenv('GIST_ID', '').strip()
GITHUB_TOKEN = os.getenv('GITHUB_TOKEN', '').strip()
SCORES_FILENAME = 'game_scores.json'
STICKY_QUIET_SECONDS = 30

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
intents.reactions = True

bot = commands.Bot(command_prefix="!", intents=intents)

# Game sticky & score tracking
active_game_msg_id = None
last_game_msg_time = None
game_sticky_needs_post = False
game_watcher_started = False
game_awarded_users = set()  # user_ids awarded on the current active game message cycle
gist_lock = threading.Lock()


def _gist_request(method, url, payload=None):
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "MeowyBot/1.0",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_scores_sync():
    if not GIST_ID or not GITHUB_TOKEN:
        print("⚠️ GIST_ID or GITHUB_TOKEN missing; scores cannot be loaded from Gist.")
        return {}
    url = f"https://api.github.com/gists/{GIST_ID}"
    try:
        with gist_lock:
            gist_data = _gist_request("GET", url)
        files = gist_data.get("files", {})
        target_file = files.get(SCORES_FILENAME) or next(iter(files.values()), None)
        if not target_file:
            return {}
        raw_content = target_file.get("content") or "{}"
        parsed = json.loads(raw_content)
        return {str(k): int(v) for k, v in parsed.items()}
    except urllib.error.HTTPError as e:
        print(f"❌ GitHub Gist HTTP error on load ({e.code}): {e.reason}")
        return {}
    except Exception as e:
        print(f"❌ Failed to load scores from GitHub Gist: {e}")
        return {}


def save_scores_sync(scores):
    if not GIST_ID or not GITHUB_TOKEN:
        print("⚠️ GIST_ID or GITHUB_TOKEN missing; scores were not saved to Gist.")
        return False
    url = f"https://api.github.com/gists/{GIST_ID}"
    payload = {
        "files": {
            SCORES_FILENAME: {
                "content": json.dumps(scores, indent=2)
            }
        }
    }
    try:
        with gist_lock:
            _gist_request("PATCH", url, payload=payload)
        return True
    except urllib.error.HTTPError as e:
        print(f"❌ GitHub Gist HTTP error on save ({e.code}): {e.reason}")
        return False
    except Exception as e:
        print(f"❌ Failed to save scores to GitHub Gist: {e}")
        return False


async def load_scores():
    return await asyncio.to_thread(load_scores_sync)


async def save_scores(scores):
    return await asyncio.to_thread(save_scores_sync, scores)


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


async def delete_old_game_sticky(channel):
    global active_game_msg_id

    if active_game_msg_id:
        try:
            old_msg = await channel.fetch_message(active_game_msg_id)
            await old_msg.delete()
            print(f"🗑️ Deleted old game sticky message {active_game_msg_id}")
        except discord.NotFound:
            print(f"ℹ️ Old game sticky message {active_game_msg_id} already deleted.")
        except discord.Forbidden:
            print("❌ Permission Error: Bot needs 'Manage Messages' in the game channel to delete old sticky messages.")
        except Exception as e:
            print(f"❌ Failed to delete old game sticky message {active_game_msg_id}: {e}")

    try:
        async for msg in channel.history(limit=15):
            if bot.user and msg.author.id == bot.user.id and msg.id != active_game_msg_id:
                if msg.embeds and msg.embeds[0].title == "💦 Goon Checkpoint":
                    try:
                        await msg.delete()
                        print(f"🗑️ Cleaned up leftover game sticky message {msg.id}")
                    except Exception:
                        pass
    except Exception as e:
        print(f"⚠️ Could not scan channel history for leftover sticky messages: {e}")


async def post_game_sticky(channel):
    global active_game_msg_id, game_awarded_users

    await delete_old_game_sticky(channel)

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
    active_game_msg_id = new_msg.id
    game_awarded_users = set()

    try:
        await new_msg.add_reaction(GAME_EMOJI)
    except Exception as e:
        print(f"❌ Failed to add game reaction: {e}")


async def game_sticky_loop():
    global last_game_msg_time, game_sticky_needs_post

    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            if GAME_CHANNEL_ID and game_sticky_needs_post and last_game_msg_time is not None:
                elapsed = time.monotonic() - last_game_msg_time
                if elapsed >= STICKY_QUIET_SECONDS:
                    channel = bot.get_channel(GAME_CHANNEL_ID) or await bot.fetch_channel(GAME_CHANNEL_ID)
                    game_sticky_needs_post = False
                    last_game_msg_time = None
                    if channel:
                        await post_game_sticky(channel)
        except Exception as e:
            print(f"❌ Error in game_sticky_loop: {e}")

        await asyncio.sleep(1)


# --- ON READY, SYNC SWEEP, & INITIAL STICKY SETUP ---
@bot.event
async def on_ready():
    global game_watcher_started

    await bot.change_presence(activity=discord.Activity(
        type=discord.ActivityType.watching,
        name="for roles & points"
    ))
    print("✅ Meowy Bot is logged in and active!")

    # Verify Gist connection on startup
    initial_scores = await load_scores()
    print(f"☁️ Loaded {len(initial_scores)} player score(s) from GitHub Gist.")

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

    # 2. Initial Game Sticky Message on Startup & Start 30s Quiet Watcher
    if GAME_CHANNEL_ID:
        try:
            game_channel = bot.get_channel(GAME_CHANNEL_ID) or await bot.fetch_channel(GAME_CHANNEL_ID)
            if game_channel:
                await post_game_sticky(game_channel)
                print(f"Goon Channel #{game_channel.name}")
        except Exception as e:
            print(f"❌ Failed to post initial game sticky message: {e}")

        if not game_watcher_started:
            game_watcher_started = True
            bot.loop.create_task(game_sticky_loop())


@bot.command()
async def ping(ctx):
    latency = round(bot.latency * 1000)
    await ctx.send(f'🏓 Pong! Latency: {latency}ms')


@bot.command()
async def leaderboard(ctx):
    if not GAME_CHANNEL_ID or ctx.channel.id != GAME_CHANNEL_ID:
        return

    scores = await load_scores()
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
        your_status = f"Your Goon: {user_pts} times (Rank #{user_rank} of {len(sorted_scores)})"
    else:
        your_status = "Your Goon: 0 (Not ranked yet)"

    embed = discord.Embed(
        title="🏆 Goon Leaderboard (Top 10)",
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


# --- HONEYPOT SPAM TRAP & GAME STICKY TIMER ---
@bot.event
async def on_message(message):
    global last_game_msg_time, game_sticky_needs_post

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

    # 2. GAME CHANNEL STICKY TIMER (30s quiet time after latest human message)
    elif GAME_CHANNEL_ID and message.channel.id == GAME_CHANNEL_ID:
        last_game_msg_time = time.monotonic()
        game_sticky_needs_post = True

    await bot.process_commands(message)


# --- RAW REACTION ADD (GAME POINTS) ---
@bot.event
async def on_raw_reaction_add(payload):
    if not bot.user or payload.user_id == bot.user.id:
        return

    if GAME_CHANNEL_ID and payload.channel_id == GAME_CHANNEL_ID and payload.message_id == active_game_msg_id:
        if matches_emoji(payload.emoji, GAME_EMOJI):
            user_key = str(payload.user_id)
            if payload.user_id not in game_awarded_users:
                scores = await load_scores()
                new_score = scores.get(user_key, 0) + 1
                scores[user_key] = new_score
                if await save_scores(scores):
                    game_awarded_users.add(payload.user_id)
                    print(f"➕ Awarded +1 game point to user {payload.user_id} (Total: {new_score})")


# --- RAW REACTION REMOVE (GAME POINT REMOVAL) ---
@bot.event
async def on_raw_reaction_remove(payload):
    if bot.user and payload.user_id == bot.user.id:
        return

    if GAME_CHANNEL_ID and payload.channel_id == GAME_CHANNEL_ID and payload.message_id == active_game_msg_id:
        if matches_emoji(payload.emoji, GAME_EMOJI):
            user_key = str(payload.user_id)
            if payload.user_id in game_awarded_users:
                scores = await load_scores()
                new_score = max(0, scores.get(user_key, 0) - 1)
                scores[user_key] = new_score
                if await save_scores(scores):
                    game_awarded_users.remove(payload.user_id)
                    print(f"➖ Removed 1 game point from user {payload.user_id} (Total: {new_score})")


if TOKEN:
    threading.Thread(target=run_dummy_server, daemon=True).start()
    bot.run(TOKEN)
else:
    print("❌ ERROR: DISCORD_TOKEN variable is missing.")
