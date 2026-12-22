"""
بوت نقاط الإداريين
التثبيت:  pip install -U discord.py
التشغيل:  python bot.py
"""
import os
import time
import sqlite3

import discord
from discord import app_commands
from discord.ext import tasks

# ================= الإعدادات (عدّلها) =================
TOKEN = os.getenv("DISCORD_TOKEN", "ضع_التوكن_هنا")
GUILD_ID = 1569353769261731890               # آيدي السيرفر
ADMIN_ROLE_ID = 1584718910786371735         # آيدي رتبة الإدارة
TICKET_CATEGORY_IDS = []   # آيديات أقسام التكتات، مثال: [123, 456]
TICKET_PREFIX = "ticket"   # أو أي روم يبدأ اسمه بهذه الكلمة
PUBLISH_CHANNEL_ID = 1584717763140911284     # روم إثبات النشر (اختياري، 0 = إيقاف)

# النقاط
POINTS_MESSAGE = 10         # لكل رسالة (بفاصل 5 ثوانٍ لمنع السبام)
POINTS_TICKET = 30         # لكل تكت
POINTS_PUBLISH = 15        # لكل نشر للسيرفر
POINTS_ACTIVE_HOUR = 30    # لكل ساعة تفاعل (صوتي + كتابي)
# =====================================================

DISBOARD_ID = 302050872383242240

DB_DIR = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", ".")
db = sqlite3.connect(os.path.join(DB_DIR, "admin_points.db"))
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS stats(
    user_id INTEGER PRIMARY KEY,
    messages INTEGER DEFAULT 0,
    scored INTEGER DEFAULT 0,
    tickets INTEGER DEFAULT 0,
    publishes INTEGER DEFAULT 0,
    chat_seconds INTEGER DEFAULT 0,
    voice_seconds INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tickets(channel_id INTEGER PRIMARY KEY, user_id INTEGER);
CREATE TABLE IF NOT EXISTS board(id INTEGER PRIMARY KEY, channel_id INTEGER, message_id INTEGER);
""")


def add(user_id, column, amount=1):
    # اسم العمود يأتي من الكود فقط وليس من المستخدم
    with db:
        db.execute("INSERT OR IGNORE INTO stats(user_id) VALUES(?)", (user_id,))
        db.execute(f"UPDATE stats SET {column} = {column} + ? WHERE user_id = ?",
                   (amount, user_id))


def points(r):
    hours = (r["chat_seconds"] + r["voice_seconds"]) / 3600
    return int(r["scored"] * POINTS_MESSAGE
               + r["tickets"] * POINTS_TICKET
               + r["publishes"] * POINTS_PUBLISH
               + hours * POINTS_ACTIVE_HOUR)


def duration(seconds):
    return f"{seconds // 3600}س {seconds % 3600 // 60}د"


def is_admin(member):
    return (isinstance(member, discord.Member) and not member.bot
            and any(role.id == ADMIN_ROLE_ID for role in member.roles))


def is_ticket(channel):
    if isinstance(channel, discord.Thread):
        name, parent = channel.name, channel.parent
        if parent and parent.name.startswith(TICKET_PREFIX):
            return True
        category = parent.category_id if parent else None
    else:
        name = getattr(channel, "name", "")
        category = getattr(channel, "category_id", None)
    return category in TICKET_CATEGORY_IDS or name.startswith(TICKET_PREFIX)


def line(r):
    return (f"💬 {r['messages']} رسالة | 🎫 {r['tickets']} تكت | "
            f"📢 {r['publishes']} نشر | ⏱️ {duration(r['chat_seconds'] + r['voice_seconds'])}")


def top_embed(guild):
    rows = []
    for r in db.execute("SELECT * FROM stats"):
        member = guild.get_member(r["user_id"])
        if member and is_admin(member):
            rows.append((points(r), member, r))
    rows.sort(key=lambda x: x[0], reverse=True)

    medals = ["🥇", "🥈", "🥉"]
    text = []
    for i, (pts, member, r) in enumerate(rows[:10]):
        rank = medals[i] if i < 3 else f"**#{i + 1}**"
        text.append(f"{rank} {member.mention} — **{pts}** نقطة\n{line(r)}")

    embed = discord.Embed(title="🏆 أفضل 10 إداريين",
                          description="\n\n".join(text) or "لا توجد بيانات بعد.",
                          color=discord.Color.gold(),
                          timestamp=discord.utils.utcnow())
    embed.set_footer(text="آخر تحديث")
    return embed


class Bot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.last_message = {}
        self.last_scored = {}

    async def setup_hook(self):
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        voice_loop.start()
        board_loop.start()

    async def on_ready(self):
        print(f"تم تشغيل البوت: {self.user}")

    async def on_message(self, message):
        if not message.guild or message.guild.id != GUILD_ID:
            return

        # بمب Disboard (أمر /bump)
        if message.author.id == DISBOARD_ID:
            meta = message.interaction_metadata
            done = any("Bump done" in (e.description or "") for e in message.embeds)
            if meta and done:
                member = message.guild.get_member(meta.user.id)
                if is_admin(member):
                    add(member.id, "publishes")
            return

        member = message.author
        if not is_admin(member):
            return

        now = time.time()
        add(member.id, "messages")

        if now - self.last_scored.get(member.id, 0) >= 5:
            add(member.id, "scored")
            self.last_scored[member.id] = now

        # وقت التفاعل الكتابي: الفاصل الأقل من 5 دقائق يُحسب
        gap = now - self.last_message.get(member.id, 0)
        if gap < 300:
            add(member.id, "chat_seconds", int(gap))
        self.last_message[member.id] = now

        # التكت يُحسب لأول إداري يرد فيه
        if is_ticket(message.channel):
            with db:
                cur = db.execute("INSERT OR IGNORE INTO tickets VALUES(?, ?)",
                                 (message.channel.id, member.id))
            if cur.rowcount:
                add(member.id, "tickets")

        # إثبات النشر: رسالة فيها رابط دعوة أو صورة
        if message.channel.id == PUBLISH_CHANNEL_ID:
            if "discord.gg/" in message.content or message.attachments:
                add(member.id, "publishes")


bot = Bot()


@tasks.loop(minutes=1)
async def voice_loop():
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return
    for channel in [*guild.voice_channels, *guild.stage_channels]:
        if channel == guild.afk_channel:
            continue
        if sum(not m.bot for m in channel.members) < 2:  # لا يُحسب لمن هو وحده
            continue
        for m in channel.members:
            if is_admin(m) and m.voice and not (m.voice.self_deaf or m.voice.deaf):
                add(m.id, "voice_seconds", 60)


@tasks.loop(minutes=5)
async def board_loop():
    row = db.execute("SELECT * FROM board WHERE id = 1").fetchone()
    guild = bot.get_guild(GUILD_ID)
    if not row or not guild:
        return
    channel = guild.get_channel(row["channel_id"])
    if not channel:
        return
    try:
        await channel.get_partial_message(row["message_id"]).edit(embed=top_embed(guild))
    except discord.HTTPException as error:
        print("تعذر تحديث اللوحة:", error)


@voice_loop.before_loop
@board_loop.before_loop
async def wait_ready():
    await bot.wait_until_ready()


@bot.tree.command(name="top", description="أفضل 10 إداريين")
async def top(interaction: discord.Interaction):
    await interaction.response.send_message(embed=top_embed(interaction.guild))


@bot.tree.command(name="stats", description="إحصائيات إداري")
async def stats(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    r = db.execute("SELECT * FROM stats WHERE user_id = ?", (member.id,)).fetchone()
    text = f"**{points(r)}** نقطة\n{line(r)}" if r else "لا توجد بيانات."
    await interaction.response.send_message(f"{member.mention}\n{text}", ephemeral=True)


@bot.tree.command(name="setup_top", description="لوحة ترتيب تتحدث تلقائياً في هذا الروم")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
async def setup_top(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    message = await interaction.channel.send(embed=top_embed(interaction.guild))
    with db:
        db.execute("INSERT OR REPLACE INTO board VALUES(1, ?, ?)",
                   (message.channel.id, message.id))
    await interaction.followup.send("تم إنشاء اللوحة ✅")


@bot.tree.command(name="reset", description="تصفير النقاط (بداية أسبوع جديد)")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
async def reset(interaction: discord.Interaction):
    with db:
        db.execute("DELETE FROM stats")  # سجل التكتات يبقى حتى لا تُحسب مرتين
    await interaction.response.send_message("تم تصفير النقاط ✅", ephemeral=True)


bot.run(TOKEN)
