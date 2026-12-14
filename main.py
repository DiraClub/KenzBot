# -*- coding: utf-8 -*-
"""
Kenz Ticket Bot — بوت تذاكر كامل (بميزات TicketTool) + لوحة KenzStore، كله في ملف واحد.

الملفات المطلوبة بجانبه: keep_alive.py  Procfile  requirements.txt
requirements.txt لازم يحتوي:  discord.py>=2.4.0  و  aiosqlite
"""
import asyncio
import html
import io
import json
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple, Union

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks

try:  # اختياري: سيرفر ويب صغير للاستضافات اللي تحتاجه
    from keep_alive import keep_alive
except ImportError:
    keep_alive = None

# حط التوكن هنا أو في متغيرات الاستضافة باسم DISCORD_TOKEN
TOKEN = os.getenv("DISCORD_TOKEN") or "YOUR_BOT_TOKEN_HERE"

log = logging.getLogger("ticketbot")



# ═══════════════════════════════════════════════════════════════════════════
#  قاعدة البيانات (SQLite)
# ═══════════════════════════════════════════════════════════════════════════
SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id              INTEGER PRIMARY KEY,
    log_channel_id        INTEGER,
    transcript_channel_id INTEGER,
    closed_category_id    INTEGER,
    staff_roles           TEXT    NOT NULL DEFAULT '',
    auto_close_hours      INTEGER NOT NULL DEFAULT 0,
    close_mode            TEXT    NOT NULL DEFAULT 'lock',
    rating_enabled        INTEGER NOT NULL DEFAULT 1,
    dm_transcript         INTEGER NOT NULL DEFAULT 1,
    ticket_counter        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS panels (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id           INTEGER NOT NULL,
    name               TEXT    NOT NULL COLLATE NOCASE,
    category_id        INTEGER,
    support_roles      TEXT    NOT NULL DEFAULT '',
    button_label       TEXT    NOT NULL DEFAULT 'فتح تذكرة',
    button_emoji       TEXT             DEFAULT '🎫',
    button_style       TEXT    NOT NULL DEFAULT 'primary',
    name_format        TEXT    NOT NULL DEFAULT 'ticket-{number}',
    max_tickets        INTEGER NOT NULL DEFAULT 1,
    ping_support       INTEGER NOT NULL DEFAULT 1,
    panel_title        TEXT,
    panel_desc         TEXT,
    panel_color        INTEGER,
    panel_image        TEXT,
    panel_thumb        TEXT,
    welcome_title      TEXT,
    welcome_message    TEXT,
    questions          TEXT    NOT NULL DEFAULT '[]',
    message_channel_id INTEGER,
    message_id         INTEGER,
    UNIQUE (guild_id, name)
);

CREATE TABLE IF NOT EXISTS tickets (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id           INTEGER NOT NULL,
    number             INTEGER NOT NULL,
    channel_id         INTEGER NOT NULL UNIQUE,
    panel_id           INTEGER,
    opener_id          INTEGER NOT NULL,
    claimed_by         INTEGER,
    status             TEXT    NOT NULL DEFAULT 'open',
    priority           TEXT    NOT NULL DEFAULT 'normal',
    created_at         INTEGER NOT NULL,
    closed_at          INTEGER,
    closed_by          INTEGER,
    close_reason       TEXT,
    control_message_id INTEGER,
    rating             INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tickets_guild_status ON tickets (guild_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_opener ON tickets (guild_id, opener_id, status);

CREATE TABLE IF NOT EXISTS blacklist (
    guild_id  INTEGER NOT NULL,
    target_id INTEGER NOT NULL,
    is_role   INTEGER NOT NULL DEFAULT 0,
    reason    TEXT,
    added_by  INTEGER,
    PRIMARY KEY (guild_id, target_id)
);
"""

SETTINGS_FIELDS = {
    "log_channel_id", "transcript_channel_id", "closed_category_id", "staff_roles",
    "auto_close_hours", "close_mode", "rating_enabled", "dm_transcript",
}
PANEL_FIELDS = {
    "name", "category_id", "support_roles", "button_label", "button_emoji", "button_style",
    "name_format", "max_tickets", "ping_support", "panel_title", "panel_desc", "panel_color",
    "panel_image", "panel_thumb", "welcome_title", "welcome_message", "questions",
    "message_channel_id", "message_id",
}


class Database:
    def __init__(self, path: str = "tickets.db"):
        self.path = path
        self.conn: Optional[aiosqlite.Connection] = None
        self._counter_lock: Optional[asyncio.Lock] = None

    async def connect(self) -> None:
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()
        self._counter_lock = asyncio.Lock()

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    # ------------------------------------------------------------ helpers
    async def _fetchone(self, sql: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def _fetchall(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def _exec(self, sql: str, params: tuple = ()) -> int:
        cur = await self.conn.execute(sql, params)
        await self.conn.commit()
        rowcount = cur.rowcount
        await cur.close()
        return rowcount

    async def _insert(self, sql: str, params: tuple = ()) -> int:
        cur = await self.conn.execute(sql, params)
        await self.conn.commit()
        row_id = cur.lastrowid
        await cur.close()
        return row_id

    async def _update(self, table: str, key_col: str, key: Any, allowed: set, fields: dict) -> None:
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        await self._exec(f"UPDATE {table} SET {sets} WHERE {key_col}=?", (*fields.values(), key))

    # ----------------------------------------------------------- settings
    async def get_settings(self, guild_id: int) -> Dict[str, Any]:
        await self._exec("INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)", (guild_id,))
        return await self._fetchone("SELECT * FROM guild_settings WHERE guild_id=?", (guild_id,))

    async def update_settings(self, guild_id: int, **fields) -> None:
        await self.get_settings(guild_id)
        await self._update("guild_settings", "guild_id", guild_id, SETTINGS_FIELDS, fields)

    async def next_number(self, guild_id: int) -> int:
        await self.get_settings(guild_id)
        async with self._counter_lock:
            await self._exec("UPDATE guild_settings SET ticket_counter = ticket_counter + 1 WHERE guild_id=?", (guild_id,))
            row = await self._fetchone("SELECT ticket_counter FROM guild_settings WHERE guild_id=?", (guild_id,))
        return row["ticket_counter"]

    # ------------------------------------------------------------- panels
    async def create_panel(self, guild_id: int, name: str, **fields) -> int:
        fields = {k: v for k, v in fields.items() if k in PANEL_FIELDS and k != "name"}
        cols = ["guild_id", "name", *fields.keys()]
        marks = ",".join("?" * len(cols))
        return await self._insert(
            f"INSERT INTO panels ({','.join(cols)}) VALUES ({marks})",
            (guild_id, name, *fields.values()),
        )

    async def get_panel(self, panel_id: int) -> Optional[Dict[str, Any]]:
        return await self._fetchone("SELECT * FROM panels WHERE id=?", (panel_id,))

    async def get_panel_by_name(self, guild_id: int, name: str) -> Optional[Dict[str, Any]]:
        return await self._fetchone("SELECT * FROM panels WHERE guild_id=? AND name=?", (guild_id, name))

    async def list_panels(self, guild_id: int) -> List[Dict[str, Any]]:
        return await self._fetchall("SELECT * FROM panels WHERE guild_id=? ORDER BY id", (guild_id,))

    async def update_panel(self, panel_id: int, **fields) -> None:
        await self._update("panels", "id", panel_id, PANEL_FIELDS, fields)

    async def delete_panel(self, panel_id: int) -> None:
        await self._exec("DELETE FROM panels WHERE id=?", (panel_id,))

    # ------------------------------------------------------------ tickets
    async def create_ticket(self, guild_id: int, number: int, channel_id: int, panel_id: int, opener_id: int) -> int:
        return await self._insert(
            "INSERT INTO tickets (guild_id, number, channel_id, panel_id, opener_id, created_at) VALUES (?,?,?,?,?,?)",
            (guild_id, number, channel_id, panel_id, opener_id, int(time.time())),
        )

    async def get_ticket(self, ticket_id: int) -> Optional[Dict[str, Any]]:
        return await self._fetchone("SELECT * FROM tickets WHERE id=?", (ticket_id,))

    async def get_ticket_by_channel(self, channel_id: int) -> Optional[Dict[str, Any]]:
        return await self._fetchone("SELECT * FROM tickets WHERE channel_id=?", (channel_id,))

    async def user_open_tickets(self, guild_id: int, user_id: int, panel_id: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM tickets WHERE guild_id=? AND opener_id=? AND status='open'"
        params: list = [guild_id, user_id]
        if panel_id is not None:
            sql += " AND panel_id=?"
            params.append(panel_id)
        return await self._fetchall(sql + " ORDER BY id", tuple(params))

    async def list_open_tickets(self, guild_id: int) -> List[Dict[str, Any]]:
        return await self._fetchall("SELECT * FROM tickets WHERE guild_id=? AND status='open'", (guild_id,))

    async def mark_closed(self, channel_id: int, closer_id: Optional[int], reason: Optional[str]) -> bool:
        """يرجع True فقط للمرة الأولى (يمنع الإغلاق المزدوج)."""
        rc = await self._exec(
            "UPDATE tickets SET status='closed', closed_at=?, closed_by=?, close_reason=? "
            "WHERE channel_id=? AND status='open'",
            (int(time.time()), closer_id, reason, channel_id),
        )
        return rc > 0

    async def mark_reopened(self, channel_id: int) -> None:
        await self._exec(
            "UPDATE tickets SET status='open', closed_at=NULL, closed_by=NULL, close_reason=NULL, rating=NULL "
            "WHERE channel_id=?",
            (channel_id,),
        )

    async def mark_deleted(self, channel_id: int) -> None:
        await self._exec(
            "UPDATE tickets SET status='deleted', closed_at=? WHERE channel_id=? AND status='open'",
            (int(time.time()), channel_id),
        )

    async def set_claim(self, channel_id: int, user_id: Optional[int]) -> None:
        await self._exec("UPDATE tickets SET claimed_by=? WHERE channel_id=?", (user_id, channel_id))

    async def set_priority(self, channel_id: int, priority: str) -> None:
        await self._exec("UPDATE tickets SET priority=? WHERE channel_id=?", (priority, channel_id))

    async def set_control_message(self, channel_id: int, message_id: int) -> None:
        await self._exec("UPDATE tickets SET control_message_id=? WHERE channel_id=?", (message_id, channel_id))

    async def set_rating(self, ticket_id: int, rating: int) -> bool:
        rc = await self._exec("UPDATE tickets SET rating=? WHERE id=? AND rating IS NULL", (rating, ticket_id))
        return rc > 0

    async def stats(self, guild_id: int) -> Dict[str, Any]:
        row = await self._fetchone(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
            "SUM(CASE WHEN status='closed' THEN 1 ELSE 0 END) AS closed_count, "
            "AVG(rating) AS avg_rating, COUNT(rating) AS rated "
            "FROM tickets WHERE guild_id=?",
            (guild_id,),
        )
        return {
            "total": row["total"] or 0,
            "open": row["open_count"] or 0,
            "closed": row["closed_count"] or 0,
            "avg_rating": row["avg_rating"],
            "rated": row["rated"] or 0,
        }

    # ---------------------------------------------------------- blacklist
    async def add_blacklist(self, guild_id: int, target_id: int, is_role: bool, reason: Optional[str], added_by: int) -> None:
        await self._exec(
            "INSERT OR REPLACE INTO blacklist (guild_id, target_id, is_role, reason, added_by) VALUES (?,?,?,?,?)",
            (guild_id, target_id, int(is_role), reason, added_by),
        )

    async def remove_blacklist(self, guild_id: int, target_id: int) -> bool:
        rc = await self._exec("DELETE FROM blacklist WHERE guild_id=? AND target_id=?", (guild_id, target_id))
        return rc > 0

    async def list_blacklist(self, guild_id: int) -> List[Dict[str, Any]]:
        return await self._fetchall("SELECT * FROM blacklist WHERE guild_id=?", (guild_id,))

    async def is_blacklisted(self, guild_id: int, ids: List[int]) -> Optional[Dict[str, Any]]:
        if not ids:
            return None
        marks = ",".join("?" * len(ids))
        return await self._fetchone(
            f"SELECT * FROM blacklist WHERE guild_id=? AND target_id IN ({marks}) LIMIT 1",
            (guild_id, *ids),
        )


# ═══════════════════════════════════════════════════════════════════════════
#  نسخ المحادثات (Transcript)
# ═══════════════════════════════════════════════════════════════════════════
CSS = """
*{box-sizing:border-box}
body{margin:0;padding:24px;background:#313338;color:#dbdee1;font-family:'Segoe UI',Tahoma,Arial,sans-serif;font-size:15px}
.wrap{max-width:900px;margin:0 auto}
.header{background:#2b2d31;border-radius:10px;padding:18px 20px;margin-bottom:18px;border-right:4px solid #5865f2}
.header h1{margin:0 0 8px;font-size:20px;color:#fff}
.header .meta{color:#b5bac1;font-size:13px;line-height:1.9}
.msg{display:flex;gap:12px;padding:8px 6px;border-radius:6px}
.msg:hover{background:#2e3035}
.avatar{width:40px;height:40px;border-radius:50%;flex-shrink:0;background:#4f545c}
.body{min-width:0;flex:1}
.name{font-weight:600;color:#fff}
.tag{background:#5865f2;color:#fff;font-size:10px;border-radius:3px;padding:1px 5px;margin:0 6px}
.time{color:#949ba4;font-size:12px;margin:0 6px}
.content{overflow-wrap:anywhere;line-height:1.55}
pre{background:#2b2d31;padding:8px;border-radius:6px;overflow:auto;white-space:pre-wrap;direction:ltr;text-align:left}
code{background:#2b2d31;padding:1px 4px;border-radius:4px}
.att{max-width:420px;max-height:320px;border-radius:6px;margin-top:6px}
.file{margin-top:6px}
a{color:#00a8fc}
.embed{border-right:4px solid #4f545c;background:#2b2d31;border-radius:6px;padding:8px 12px;margin-top:6px;max-width:520px}
.footer{text-align:center;color:#949ba4;margin-top:24px;font-size:12px}
"""


def _fmt(text: str) -> str:
    """تنسيق بسيط: كود، عريض، تسطير + أسطر جديدة (مع تهريب HTML)."""
    text = html.escape(text)
    text = re.sub(r"```(?:[a-zA-Z0-9]+\n)?(.*?)```", lambda m: f"<pre>{m.group(1)}</pre>", text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<u>\1</u>", text)
    return text.replace("\n", "<br>")


def _render_message(m: discord.Message) -> str:
    author = m.author
    name = html.escape(author.display_name)
    tag = '<span class="tag">BOT</span>' if author.bot else ""
    when = m.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    parts = []

    if m.content:
        parts.append(f'<div class="content" dir="auto">{_fmt(m.clean_content)}</div>')

    for a in m.attachments:
        url = html.escape(a.url)
        if a.content_type and a.content_type.startswith("image/"):
            parts.append(f'<div><a href="{url}" target="_blank"><img class="att" src="{url}" loading="lazy"></a></div>')
        else:
            parts.append(f'<div class="file">📎 <a href="{url}" target="_blank">{html.escape(a.filename)}</a></div>')

    for e in m.embeds:
        bits = []
        if e.title:
            bits.append(f"<b>{html.escape(e.title)}</b>")
        if e.description:
            bits.append(_fmt(e.description))
        for f in e.fields:
            bits.append(f"<b>{html.escape(f.name)}</b><br>{_fmt(f.value)}")
        if bits:
            color = f"#{e.color.value:06x}" if e.color else "#4f545c"
            parts.append(f'<div class="embed" style="border-color:{color}" dir="auto">{"<br>".join(bits)}</div>')

    if not parts:
        return ""

    return (
        '<div class="msg">'
        f'<img class="avatar" src="{html.escape(author.display_avatar.url)}" loading="lazy">'
        '<div class="body">'
        f'<div><span class="name">{name}</span>{tag}<span class="time">{when}</span></div>'
        f'{"".join(parts)}'
        "</div></div>"
    )


async def build_transcript(channel: discord.TextChannel, ticket: dict, opener_name: str, limit: int = 5000) -> Tuple[bytes, int]:
    """يرجع (محتوى ملف HTML، عدد الرسائل)."""
    blocks = []
    count = 0
    async for message in channel.history(limit=limit, oldest_first=True):
        block = _render_message(message)
        if block:
            blocks.append(block)
            count += 1

    title = html.escape(f"تذكرة #{ticket['number']:04d} — {channel.guild.name}")
    page = (
        '<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>'
        f"<style>{CSS}</style></head><body><div class=\"wrap\">"
        f'<div class="header"><h1>{title}</h1><div class="meta">'
        f"القناة: #{html.escape(channel.name)}<br>"
        f"صاحب التذكرة: {html.escape(opener_name)}<br>"
        f"عدد الرسائل: {count}"
        "</div></div>"
        f'{"".join(blocks)}'
        '<div class="footer">تم إنشاء هذه النسخة بواسطة Kenz Ticket Bot</div>'
        "</div></body></html>"
    )
    return page.encode("utf-8"), count


# ═══════════════════════════════════════════════════════════════════════════
#  منطق نظام التذاكر (الأزرار / المودالات / فتح وإغلاق)
# ═══════════════════════════════════════════════════════════════════════════
BRAND, GREEN, YELLOW, RED = 0x5865F2, 0x57F287, 0xFEE75C, 0xED4245

BUTTON_STYLES = {
    "primary": discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
}

MEMBER_PERMS = dict(view_channel=True, send_messages=True, read_message_history=True,
                    attach_files=True, embed_links=True)
STAFF_PERMS = dict(MEMBER_PERMS, manage_messages=True)
BOT_PERMS = dict(STAFF_PERMS)

DEFAULT_WELCOME = (
    "أهلاً {user} 👋\n"
    "تم فتح تذكرتك بنجاح، سيرد عليك فريق الدعم في أقرب وقت.\n"
    "من فضلك اشرح طلبك أو مشكلتك بالتفصيل."
)

_creation_locks: Dict[Tuple[int, int], asyncio.Lock] = {}


class UserError(app_commands.AppCommandError):
    """خطأ تُعرض رسالته للمستخدم كما هي."""


# ====================================================================== helpers
def make_embed(text: str, color: int = BRAND, title: Optional[str] = None) -> discord.Embed:
    return discord.Embed(title=title, description=text, color=color)


def ts(value: int) -> str:
    return f"<t:{int(value)}:F>"


def parse_ids(value: Optional[str]) -> List[int]:
    return [int(x) for x in (value or "").split(",") if x.strip().isdigit()]


def join_ids(ids) -> str:
    return ",".join(str(i) for i in dict.fromkeys(ids))


def render_text(text: str, **values) -> str:
    for key, val in values.items():
        text = text.replace("{" + key + "}", str(val))
    return text


def staff_role_ids(panel: Optional[dict], settings: dict) -> List[int]:
    ids = parse_ids(settings.get("staff_roles"))
    if panel:
        ids += parse_ids(panel.get("support_roles"))
    return list(dict.fromkeys(ids))


def is_staff(member: discord.Member, panel: Optional[dict], settings: dict) -> bool:
    if member.guild_permissions.administrator:
        return True
    ids = set(staff_role_ids(panel, settings))
    return any(r.id in ids for r in member.roles)


def ensure_can_close(member: discord.Member, ticket: dict, panel: Optional[dict], settings: dict) -> None:
    if member.id == ticket["opener_id"] or is_staff(member, panel, settings):
        return
    raise UserError("❌ فقط صاحب التذكرة أو فريق الدعم يستطيع إغلاقها.")


def channel_name(fmt: str, number: int, member: discord.abc.User, panel_name: str) -> str:
    name = (fmt.replace("{number}", f"{number:04d}")
               .replace("{user}", member.name)
               .replace("{panel}", panel_name))
    name = "-".join(name.lower().split())
    return name[:100] or f"ticket-{number:04d}"


async def fetch_member(guild: discord.Guild, user_id: int) -> Optional[discord.Member]:
    member = guild.get_member(user_id)
    if member:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.HTTPException:
        return None


async def safe_rename(channel: discord.TextChannel, name: str) -> bool:
    """تغيير اسم القناة بدون تعليق البوت إذا ديسكورد حاط ريت ليمت (2 تعديل كل 10 دقائق)."""
    try:
        await asyncio.wait_for(channel.edit(name=name, reason="Ticket rename"), timeout=8)
        return True
    except (asyncio.TimeoutError, discord.HTTPException):
        return False


def ticket_channel(interaction: discord.Interaction) -> discord.TextChannel:
    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel):
        raise UserError("❌ هذا الأمر يعمل داخل قنوات التذاكر فقط.")
    return channel


async def load_ticket_ctx(interaction: discord.Interaction, require_open: bool = True):
    bot = interaction.client
    ticket = await bot.db.get_ticket_by_channel(interaction.channel_id)
    if ticket is None:
        raise UserError("❌ هذه القناة ليست تذكرة.")
    if require_open and ticket["status"] != "open":
        raise UserError("❌ هذه التذكرة مغلقة.")
    panel = await bot.db.get_panel(ticket["panel_id"]) if ticket["panel_id"] else None
    settings = await bot.db.get_settings(interaction.guild_id)
    return ticket, panel, settings


async def staff_ctx(interaction: discord.Interaction, require_open: bool = True):
    ticket, panel, settings = await load_ticket_ctx(interaction, require_open)
    if not is_staff(interaction.user, panel, settings):
        raise UserError("❌ هذا الإجراء لفريق الدعم فقط.")
    return ticket, panel, settings


def get_log_channel(guild: discord.Guild, settings: dict, transcript: bool = False) -> Optional[discord.TextChannel]:
    cid = settings.get("transcript_channel_id") if transcript else None
    cid = cid or settings.get("log_channel_id")
    channel = guild.get_channel(cid) if cid else None
    return channel if isinstance(channel, discord.TextChannel) else None


async def send_log(bot, guild: discord.Guild, embed: discord.Embed) -> None:
    settings = await bot.db.get_settings(guild.id)
    channel = get_log_channel(guild, settings)
    if channel:
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            pass


async def handle_error(interaction: discord.Interaction, error: Exception) -> None:
    """معالج أخطاء موحّد للأوامر والأزرار والمودالات."""
    if isinstance(error, app_commands.CommandInvokeError):
        error = error.original
    elif isinstance(error, app_commands.TransformerError) and error.__cause__:
        error = error.__cause__

    if isinstance(error, UserError):
        msg = str(error)
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "❌ هذا الأمر لمن لديه صلاحية **Administrator** فقط."
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "❌ هذا الأمر يعمل داخل السيرفرات فقط."
    elif isinstance(error, discord.Forbidden):
        msg = "❌ لا أملك صلاحيات كافية لتنفيذ ذلك. تأكد من صلاحيات البوت (يُفضّل Administrator)."
    elif isinstance(error, discord.HTTPException):
        msg = f"❌ خطأ من ديسكورد: {error.text}"
    else:
        log.error("Unhandled interaction error", exc_info=error)
        msg = "❌ حدث خطأ غير متوقع، حاول مرة أخرى."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


class BaseView(discord.ui.View):
    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        await handle_error(interaction, error)


class BaseModal(discord.ui.Modal):
    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await handle_error(interaction, error)


# ================================================================ panel message
def build_panel_embed(panel: dict) -> discord.Embed:
    embed = discord.Embed(
        title=panel.get("panel_title") or "🎫 الدعم الفني",
        description=panel.get("panel_desc") or "اضغط على الزر بالأسفل لفتح تذكرة جديدة وسيرد عليك فريق الدعم.",
        color=panel.get("panel_color") or BRAND,
    )
    if panel.get("panel_image"):
        embed.set_image(url=panel["panel_image"])
    if panel.get("panel_thumb"):
        embed.set_thumbnail(url=panel["panel_thumb"])
    return embed


def build_panel_view(panel: dict) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(OpenTicketButton(
        panel["id"],
        panel.get("button_label") or "فتح تذكرة",
        panel.get("button_emoji") or None,
        BUTTON_STYLES.get(panel.get("button_style"), discord.ButtonStyle.primary),
    ))
    return view


async def refresh_panel_message(bot, guild: discord.Guild, panel: dict) -> bool:
    """يحدّث رسالة اللوحة المرسلة سابقاً (إن وُجدت) بعد تعديل الإعدادات."""
    if not panel.get("message_id") or not panel.get("message_channel_id"):
        return False
    channel = guild.get_channel(panel["message_channel_id"])
    if not isinstance(channel, discord.TextChannel):
        return False
    try:
        await channel.get_partial_message(panel["message_id"]).edit(
            embed=build_panel_embed(panel), view=build_panel_view(panel))
        return True
    except discord.HTTPException:
        return False


# ============================================================ opening a ticket
class OpenTicketButton(discord.ui.DynamicItem[discord.ui.Button], template=r"tk:open:(?P<pid>[0-9]+)"):
    """زر فتح التذكرة - يبقى شغّال بعد إعادة تشغيل البوت."""

    def __init__(self, panel_id: int, label: str = "فتح تذكرة", emoji: Optional[str] = "🎫",
                 style: discord.ButtonStyle = discord.ButtonStyle.primary):
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"tk:open:{panel_id}"))
        self.panel_id = panel_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["pid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            await start_ticket_flow(interaction, self.panel_id)
        except Exception as e:  # noqa: BLE001
            await handle_error(interaction, e)


class TicketMenu(BaseView):
    """قائمة منسدلة لاختيار نوع التذكرة (Multi-panel dropdown)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(custom_id="tk:menu", placeholder="اختر نوع التذكرة...",
                       options=[discord.SelectOption(label="placeholder", value="0")])
    async def menu(self, interaction: discord.Interaction, select: discord.ui.Select):
        await start_ticket_flow(interaction, int(select.values[0]))
        await self._reset(interaction.message)

    @staticmethod
    async def _reset(message: Optional[discord.Message]) -> None:
        """يرجّع القائمة لوضعها الأصلي حتى يقدر العضو يختار نفس الخيار مرة ثانية."""
        if message is None:
            return
        try:
            old = message.components[0].children[0]
            view = TicketMenu()
            view.menu.options = old.options
            view.menu.placeholder = old.placeholder
            await message.edit(view=view)
        except Exception:  # noqa: BLE001
            pass


async def check_can_open(bot, guild: discord.Guild, member: discord.Member, panel: dict) -> Optional[str]:
    black = await bot.db.is_blacklisted(guild.id, [member.id] + [r.id for r in member.roles])
    if black:
        reason = black.get("reason")
        return "🚫 أنت محظور من فتح التذاكر." + (f"\nالسبب: {reason}" if reason else "")
    open_ones = await bot.db.user_open_tickets(guild.id, member.id, panel["id"])
    if len(open_ones) >= panel["max_tickets"]:
        ch = guild.get_channel(open_ones[0]["channel_id"])
        where = ch.mention if ch else "تذكرة مفتوحة"
        return f"⚠️ وصلت للحد الأقصى من التذاكر المفتوحة ({panel['max_tickets']}). تذكرتك: {where}"
    return None


async def start_ticket_flow(interaction: discord.Interaction, panel_id: int) -> None:
    bot = interaction.client
    panel = await bot.db.get_panel(panel_id)
    if panel is None:
        await interaction.response.send_message("❌ هذه اللوحة لم تعد موجودة.", ephemeral=True)
        return
    problem = await check_can_open(bot, interaction.guild, interaction.user, panel)
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return
    questions = json.loads(panel["questions"] or "[]")
    if questions:
        await interaction.response.send_modal(QuestionsModal(panel, questions))
    else:
        await create_ticket(interaction, panel, [])


class QuestionsModal(BaseModal):
    """نافذة الأسئلة التي تظهر قبل فتح التذكرة."""

    def __init__(self, panel: dict, questions: List[str]):
        super().__init__(title=(panel["name"] or "تذكرة جديدة")[:45])
        self.panel = panel
        self.inputs: List[discord.ui.TextInput] = []
        for q in questions[:5]:
            field = discord.ui.TextInput(label=q[:45], style=discord.TextStyle.paragraph,
                                         required=True, max_length=1000)
            self.add_item(field)
            self.inputs.append(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        answers = [(f.label, f.value) for f in self.inputs]
        await create_ticket(interaction, self.panel, answers)


def build_overwrites(guild: discord.Guild, member: discord.Member, panel: dict, settings: dict) -> dict:
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(**BOT_PERMS),
        member: discord.PermissionOverwrite(**MEMBER_PERMS),
    }
    for rid in staff_role_ids(panel, settings):
        role = guild.get_role(rid)
        if role:
            overwrites[role] = discord.PermissionOverwrite(**STAFF_PERMS)
    return overwrites


async def create_ticket(interaction: discord.Interaction, panel: dict, answers: List[Tuple[str, str]]) -> None:
    bot = interaction.client
    guild = interaction.guild
    member = interaction.user
    await interaction.response.defer(ephemeral=True)

    lock = _creation_locks.setdefault((guild.id, member.id), asyncio.Lock())
    async with lock:
        problem = await check_can_open(bot, guild, member, panel)
        if problem:
            await interaction.followup.send(problem, ephemeral=True)
            return

        settings = await bot.db.get_settings(guild.id)
        number = await bot.db.next_number(guild.id)
        category = guild.get_channel(panel["category_id"]) if panel.get("category_id") else None
        if not isinstance(category, discord.CategoryChannel):
            category = None

        try:
            channel = await guild.create_text_channel(
                name=channel_name(panel["name_format"], number, member, panel["name"]),
                category=category,
                overwrites=build_overwrites(guild, member, panel, settings),
                topic=f"تذكرة #{number:04d} | {member} | {member.id}",
                reason=f"Ticket opened by {member}",
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ لا أملك صلاحية إنشاء القنوات هنا. أعطني صلاحيات **Manage Channels** و **Manage Roles**.",
                ephemeral=True)
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"❌ تعذّر إنشاء التذكرة: {e.text}", ephemeral=True)
            return

        await bot.db.create_ticket(guild.id, number, channel.id, panel["id"], member.id)

        values = dict(user=member.mention, username=member.display_name, server=guild.name,
                      number=f"{number:04d}", panel=panel["name"])
        embed = discord.Embed(
            title=render_text(panel.get("welcome_title") or "🎫 تذكرة #{number}", **values),
            description=render_text(panel.get("welcome_message") or DEFAULT_WELCOME, **values),
            color=BRAND,
        )
        for question, answer in answers:
            embed.add_field(name=question, value=answer[:1024], inline=False)
        embed.set_footer(text=f"{panel['name']} • Ticket #{number:04d}")

        mentions = [member.mention]
        if panel.get("ping_support"):
            for rid in staff_role_ids(panel, settings):
                role = guild.get_role(rid)
                if role:
                    mentions.append(role.mention)
        try:
            msg = await channel.send(
                content=" ".join(mentions), embed=embed, view=TicketControls(),
                allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False))
            await bot.db.set_control_message(channel.id, msg.id)
        except discord.HTTPException:
            log.exception("Failed to send ticket welcome message")

        log_embed = discord.Embed(title=f"🎫 تذكرة جديدة #{number:04d}", color=GREEN)
        log_embed.add_field(name="صاحب التذكرة", value=member.mention)
        log_embed.add_field(name="اللوحة", value=panel["name"])
        log_embed.add_field(name="القناة", value=channel.mention)
        await send_log(bot, guild, log_embed)

        await interaction.followup.send(f"✅ تم فتح تذكرتك: {channel.mention}", ephemeral=True)


# ============================================================ ticket controls
class TicketControls(BaseView):
    """أزرار التحكم داخل التذكرة (إغلاق / إغلاق بسبب / استلام)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="إغلاق", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="tk:close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket, panel, settings = await load_ticket_ctx(interaction)
        ensure_can_close(interaction.user, ticket, panel, settings)
        await interaction.response.send_message("⚠️ هل أنت متأكد من إغلاق هذه التذكرة؟", view=ConfirmClose(), ephemeral=True)

    @discord.ui.button(label="إغلاق مع سبب", emoji="📝", style=discord.ButtonStyle.secondary, custom_id="tk:close_reason")
    async def reason_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket, panel, settings = await load_ticket_ctx(interaction)
        ensure_can_close(interaction.user, ticket, panel, settings)
        await interaction.response.send_modal(CloseReasonModal())

    @discord.ui.button(label="استلام", emoji="🙋", style=discord.ButtonStyle.success, custom_id="tk:claim")
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        ticket, panel, settings = await staff_ctx(interaction)
        if ticket["claimed_by"]:
            raise UserError(f"❌ التذكرة مستلمة بالفعل من <@{ticket['claimed_by']}>.")
        await claim_ticket(interaction.client, ticket_channel(interaction), ticket, interaction.user)
        await interaction.response.send_message(
            embed=make_embed(f"🙋 تم استلام التذكرة بواسطة {interaction.user.mention}", GREEN))


class ConfirmClose(BaseView):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="تأكيد الإغلاق", emoji="✅", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = ticket_channel(interaction)
        await interaction.response.edit_message(content="⏳ جاري إغلاق التذكرة...", view=None)
        await close_ticket(interaction.client, channel, interaction.user, None)

    @discord.ui.button(label="إلغاء", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="تم إلغاء الإغلاق.", view=None)


class CloseReasonModal(BaseModal, title="إغلاق التذكرة"):
    reason = discord.ui.TextInput(label="سبب الإغلاق", style=discord.TextStyle.paragraph,
                                  required=True, max_length=500)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        channel = ticket_channel(interaction)
        await interaction.response.send_message("⏳ جاري إغلاق التذكرة...", ephemeral=True)
        await close_ticket(interaction.client, channel, interaction.user, self.reason.value)


class ClosedControls(BaseView):
    """أزرار تظهر بعد إغلاق التذكرة (وضع القفل): إعادة فتح / حذف."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="إعادة فتح", emoji="🔓", style=discord.ButtonStyle.success, custom_id="tk:reopen")
    async def reopen_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await staff_ctx(interaction, require_open=False)
        channel = ticket_channel(interaction)
        await interaction.response.defer()
        await reopen_ticket(interaction.client, channel, interaction.user)
        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="حذف التذكرة", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="tk:delete")
    async def delete_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await staff_ctx(interaction, require_open=False)
        channel = ticket_channel(interaction)
        await interaction.response.defer()
        await delete_ticket_channel(channel, interaction.user)


# ======================================================================= claim
async def refresh_controls(channel: discord.TextChannel, ticket: dict, claimed: bool) -> None:
    mid = ticket.get("control_message_id")
    if not mid:
        return
    view = TicketControls()
    if claimed:
        view.claim_btn.disabled = True
        view.claim_btn.label = "تم الاستلام"
    try:
        await channel.get_partial_message(mid).edit(view=view)
    except discord.HTTPException:
        pass


async def claim_ticket(bot, channel: discord.TextChannel, ticket: dict, staff: discord.Member) -> None:
    await bot.db.set_claim(channel.id, staff.id)
    await refresh_controls(channel, ticket, claimed=True)
    e = discord.Embed(title=f"🙋 استلام تذكرة #{ticket['number']:04d}", color=YELLOW)
    e.add_field(name="المستلم", value=staff.mention)
    e.add_field(name="القناة", value=channel.mention)
    await send_log(bot, channel.guild, e)


async def unclaim_ticket(bot, channel: discord.TextChannel, ticket: dict) -> None:
    await bot.db.set_claim(channel.id, None)
    await refresh_controls(channel, ticket, claimed=False)


# ======================================================================= close
def build_summary_embed(guild: discord.Guild, ticket: dict, panel: Optional[dict],
                        closer: discord.abc.User, reason: Optional[str], count: int) -> discord.Embed:
    e = discord.Embed(title=f"🔒 تم إغلاق التذكرة #{ticket['number']:04d}", color=RED)
    e.add_field(name="صاحب التذكرة", value=f"<@{ticket['opener_id']}>")
    e.add_field(name="اللوحة", value=panel["name"] if panel else "—")
    e.add_field(name="أُغلقت بواسطة", value=closer.mention)
    e.add_field(name="المستلم", value=f"<@{ticket['claimed_by']}>" if ticket["claimed_by"] else "لم تُستلم")
    e.add_field(name="تاريخ الفتح", value=ts(ticket["created_at"]))
    e.add_field(name="عدد الرسائل", value=str(count))
    e.add_field(name="السبب", value=reason or "لم يُذكر سبب", inline=False)
    e.set_footer(text=guild.name)
    return e


async def lock_channel(channel: discord.TextChannel, settings: dict) -> None:
    """يسحب صلاحية الأعضاء من القناة (يبقى فريق الدعم) وينقلها لفئة المغلقة إن وُجدت."""
    guild = channel.guild
    for target in list(channel.overwrites):
        if isinstance(target, discord.Role) or getattr(target, "type", None) is discord.Role:
            continue
        if target.id == guild.me.id:
            continue
        try:
            await channel.set_permissions(target, overwrite=None, reason="Ticket closed")
        except discord.HTTPException:
            pass
    closed_cat = guild.get_channel(settings["closed_category_id"]) if settings.get("closed_category_id") else None
    if isinstance(closed_cat, discord.CategoryChannel) and channel.category_id != closed_cat.id:
        try:
            await channel.edit(category=closed_cat, sync_permissions=False, reason="Ticket closed")
        except discord.HTTPException:
            pass


async def close_ticket(bot, channel: discord.TextChannel, closer: discord.abc.User,
                       reason: Optional[str] = None) -> bool:
    db = bot.db
    ticket = await db.get_ticket_by_channel(channel.id)
    if not ticket or ticket["status"] != "open":
        return False
    if not await db.mark_closed(channel.id, closer.id, reason):
        return False

    ticket = await db.get_ticket_by_channel(channel.id)
    guild = channel.guild
    settings = await db.get_settings(guild.id)
    panel = await db.get_panel(ticket["panel_id"]) if ticket["panel_id"] else None
    opener = await fetch_member(guild, ticket["opener_id"])

    try:
        await channel.send(embed=make_embed("🔒 جاري إغلاق التذكرة وتجهيز نسخة المحادثة...", YELLOW))
    except discord.HTTPException:
        pass

    data: Optional[bytes] = None
    count = 0
    try:
        data, count = await build_transcript(channel, ticket, str(opener) if opener else f"ID {ticket['opener_id']}")
    except Exception:  # noqa: BLE001
        log.exception("Transcript generation failed")

    filename = f"transcript-{ticket['number']:04d}.html"

    def make_file() -> Optional[discord.File]:
        return discord.File(io.BytesIO(data), filename=filename) if data else None

    summary = build_summary_embed(guild, ticket, panel, closer, reason, count)

    log_channel = get_log_channel(guild, settings, transcript=True)
    if log_channel:
        try:
            await log_channel.send(embed=summary, file=make_file())
        except discord.HTTPException:
            log.exception("Failed to send transcript to log channel")

    if settings["dm_transcript"] or settings["rating_enabled"]:
        try:
            user = opener or await bot.fetch_user(ticket["opener_id"])
            if user and not user.bot:
                view = None
                content = None
                if settings["rating_enabled"]:
                    view = discord.ui.View(timeout=None)
                    for stars in range(1, 6):
                        view.add_item(RateButton(ticket["id"], stars))
                    content = "⭐ كيف تقيّم الدعم الذي حصلت عليه؟"
                await user.send(content=content, embed=summary,
                                file=make_file() if settings["dm_transcript"] else None, view=view)
        except (discord.HTTPException, AttributeError):
            pass

    if settings["close_mode"] == "delete":
        await asyncio.sleep(3)
        try:
            await channel.delete(reason=f"Ticket closed by {closer}")
        except discord.HTTPException:
            pass
        return True

    await lock_channel(channel, settings)
    closed = discord.Embed(
        title="🔒 التذكرة مغلقة",
        description=f"أُغلقت بواسطة {closer.mention}\n**السبب:** {reason or 'لم يُذكر سبب'}\n\n"
                    "يستطيع فريق الدعم إعادة فتحها أو حذفها من الأزرار بالأسفل.",
        color=RED,
    )
    try:
        await channel.send(embed=closed, view=ClosedControls())
    except discord.HTTPException:
        pass
    return True


async def reopen_ticket(bot, channel: discord.TextChannel, by: discord.abc.User) -> None:
    db = bot.db
    ticket = await db.get_ticket_by_channel(channel.id)
    if not ticket or ticket["status"] != "closed":
        raise UserError("❌ هذه التذكرة ليست مغلقة.")
    guild = channel.guild
    opener = await fetch_member(guild, ticket["opener_id"])
    if opener is None:
        raise UserError("❌ لا يمكن إعادة الفتح لأن صاحب التذكرة غادر السيرفر.")

    await channel.set_permissions(opener, reason=f"Ticket reopened by {by}", **MEMBER_PERMS)
    panel = await db.get_panel(ticket["panel_id"]) if ticket["panel_id"] else None
    category = guild.get_channel(panel["category_id"]) if panel and panel.get("category_id") else None
    if isinstance(category, discord.CategoryChannel) and channel.category_id != category.id:
        try:
            await channel.edit(category=category, sync_permissions=False)
        except discord.HTTPException:
            pass

    await db.mark_reopened(channel.id)
    await channel.send(content=opener.mention,
                       embed=make_embed(f"🔓 أُعيد فتح التذكرة بواسطة {by.mention}", GREEN),
                       allowed_mentions=discord.AllowedMentions(users=True))
    e = discord.Embed(title=f"🔓 إعادة فتح تذكرة #{ticket['number']:04d}", color=GREEN)
    e.add_field(name="بواسطة", value=by.mention)
    e.add_field(name="القناة", value=channel.mention)
    await send_log(bot, guild, e)


async def delete_ticket_channel(channel: discord.TextChannel, by: discord.abc.User) -> None:
    await channel.send(embed=make_embed(f"🗑️ سيتم حذف هذه القناة خلال 5 ثوانٍ بواسطة {by.mention}", RED))
    await asyncio.sleep(5)
    await channel.delete(reason=f"Ticket deleted by {by}")


# ===================================================================== rating
class RateButton(discord.ui.DynamicItem[discord.ui.Button], template=r"tk:rate:(?P<tid>[0-9]+):(?P<stars>[1-5])"):
    """أزرار تقييم الخدمة (1-5 نجوم) تُرسل في الخاص بعد الإغلاق."""

    def __init__(self, ticket_id: int, stars: int):
        super().__init__(discord.ui.Button(label=str(stars), emoji="⭐", style=discord.ButtonStyle.secondary,
                                           custom_id=f"tk:rate:{ticket_id}:{stars}"))
        self.ticket_id = ticket_id
        self.stars = stars

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(int(match["tid"]), int(match["stars"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        ticket = await bot.db.get_ticket(self.ticket_id)
        if not ticket or ticket["opener_id"] != interaction.user.id:
            await interaction.response.send_message("❌ هذا التقييم غير متاح لك.", ephemeral=True)
            return
        if not await bot.db.set_rating(self.ticket_id, self.stars):
            await interaction.response.send_message("ℹ️ سبق وقيّمت هذه التذكرة، شكراً لك!", ephemeral=True)
            return
        await interaction.response.edit_message(content=f"شكراً لتقييمك! {'⭐' * self.stars}", view=None)

        guild = bot.get_guild(ticket["guild_id"])
        if guild:
            e = discord.Embed(title=f"⭐ تقييم جديد لتذكرة #{ticket['number']:04d}", color=YELLOW)
            e.add_field(name="التقييم", value=f"{'⭐' * self.stars} ({self.stars}/5)")
            e.add_field(name="العضو", value=interaction.user.mention)
            if ticket["claimed_by"]:
                e.add_field(name="المستلم", value=f"<@{ticket['claimed_by']}>")
            await send_log(bot, guild, e)


# ═══════════════════════════════════════════════════════════════════════════
#  أوامر /ticket + الإغلاق التلقائي
# ═══════════════════════════════════════════════════════════════════════════
PRIORITIES = {
    "low": ("🟢", "منخفضة"),
    "normal": ("", "عادية"),
    "high": ("🟠", "عالية"),
    "urgent": ("🔴", "عاجلة"),
}
PRIORITY_EMOJIS = tuple(e for e, _ in PRIORITIES.values() if e)


def strip_priority(name: str) -> str:
    for e in PRIORITY_EMOJIS:
        if name.startswith(e):
            return name[len(e):].lstrip("-")
    return name


class TicketCommands(commands.Cog):
    ticket_group = app_commands.Group(name="ticket", description="أوامر إدارة التذكرة الحالية", guild_only=True)

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.auto_close_loop.start()

    async def cog_unload(self) -> None:
        self.auto_close_loop.cancel()

    # ---------------------------------------------------------------- commands
    @ticket_group.command(name="add", description="إضافة عضو إلى التذكرة")
    @app_commands.describe(user="العضو المراد إضافته")
    async def add(self, interaction: discord.Interaction, user: discord.Member):
        await staff_ctx(interaction)
        channel = ticket_channel(interaction)
        await channel.set_permissions(user, reason=f"Added by {interaction.user}", **MEMBER_PERMS)
        await interaction.response.send_message(
            embed=make_embed(f"✅ تمت إضافة {user.mention} إلى التذكرة بواسطة {interaction.user.mention}", GREEN))

    @ticket_group.command(name="remove", description="إزالة عضو من التذكرة")
    @app_commands.describe(user="العضو المراد إزالته")
    async def remove(self, interaction: discord.Interaction, user: discord.Member):
        ticket, panel, settings = await staff_ctx(interaction)
        if user.id == ticket["opener_id"]:
            raise UserError("❌ لا يمكن إزالة صاحب التذكرة. استخدم الإغلاق بدلاً من ذلك.")
        channel = ticket_channel(interaction)
        await channel.set_permissions(user, overwrite=None, reason=f"Removed by {interaction.user}")
        await interaction.response.send_message(
            embed=make_embed(f"✅ تمت إزالة {user.mention} من التذكرة بواسطة {interaction.user.mention}", YELLOW))

    @ticket_group.command(name="rename", description="تغيير اسم قناة التذكرة")
    @app_commands.describe(name="الاسم الجديد")
    async def rename(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 90]):
        await staff_ctx(interaction)
        channel = ticket_channel(interaction)
        await interaction.response.defer()
        new_name = "-".join(name.lower().split())
        if await safe_rename(channel, new_name):
            await interaction.followup.send(embed=make_embed(f"✏️ تم تغيير الاسم إلى **{new_name}**", GREEN))
        else:
            await interaction.followup.send(
                embed=make_embed("⚠️ تعذّر تغيير الاسم الآن بسبب حدود ديسكورد (مرتين كل 10 دقائق). جرّب لاحقاً.", YELLOW))

    @ticket_group.command(name="claim", description="استلام التذكرة")
    async def claim(self, interaction: discord.Interaction):
        ticket, panel, settings = await staff_ctx(interaction)
        if ticket["claimed_by"]:
            raise UserError(f"❌ التذكرة مستلمة بالفعل من <@{ticket['claimed_by']}>.")
        await claim_ticket(self.bot, ticket_channel(interaction), ticket, interaction.user)
        await interaction.response.send_message(
            embed=make_embed(f"🙋 تم استلام التذكرة بواسطة {interaction.user.mention}", GREEN))

    @ticket_group.command(name="unclaim", description="التخلي عن استلام التذكرة")
    async def unclaim(self, interaction: discord.Interaction):
        ticket, panel, settings = await staff_ctx(interaction)
        if not ticket["claimed_by"]:
            raise UserError("❌ التذكرة غير مستلمة.")
        if ticket["claimed_by"] != interaction.user.id and not interaction.user.guild_permissions.administrator:
            raise UserError(f"❌ فقط <@{ticket['claimed_by']}> أو الإدارة يستطيع التخلي عنها.")
        await unclaim_ticket(self.bot, ticket_channel(interaction), ticket)
        await interaction.response.send_message(
            embed=make_embed(f"↩️ {interaction.user.mention} تخلّى عن استلام التذكرة.", YELLOW))

    @ticket_group.command(name="transfer", description="نقل استلام التذكرة إلى موظف آخر")
    @app_commands.describe(staff="الموظف الجديد")
    async def transfer(self, interaction: discord.Interaction, staff: discord.Member):
        ticket, panel, settings = await staff_ctx(interaction)
        if not is_staff(staff, panel, settings):
            raise UserError("❌ هذا العضو ليس من فريق الدعم.")
        channel = ticket_channel(interaction)
        await channel.set_permissions(staff, reason="Ticket transfer", **MEMBER_PERMS)
        await self.bot.db.set_claim(channel.id, staff.id)
        await interaction.response.send_message(
            embed=make_embed(f"🔁 تم نقل التذكرة إلى {staff.mention} بواسطة {interaction.user.mention}", GREEN))

    @ticket_group.command(name="close", description="إغلاق التذكرة الحالية")
    @app_commands.describe(reason="سبب الإغلاق (اختياري)")
    async def close(self, interaction: discord.Interaction, reason: Optional[app_commands.Range[str, 1, 500]] = None):
        ticket, panel, settings = await load_ticket_ctx(interaction)
        ensure_can_close(interaction.user, ticket, panel, settings)
        channel = ticket_channel(interaction)
        await interaction.response.send_message("⏳ جاري إغلاق التذكرة...", ephemeral=True)
        await close_ticket(self.bot, channel, interaction.user, reason)

    @ticket_group.command(name="reopen", description="إعادة فتح تذكرة مغلقة")
    async def reopen(self, interaction: discord.Interaction):
        await staff_ctx(interaction, require_open=False)
        channel = ticket_channel(interaction)
        await interaction.response.defer(ephemeral=True)
        await reopen_ticket(self.bot, channel, interaction.user)
        await interaction.followup.send("✅ تمت إعادة فتح التذكرة.", ephemeral=True)

    @ticket_group.command(name="delete", description="حذف قناة التذكرة نهائياً")
    async def delete(self, interaction: discord.Interaction):
        await staff_ctx(interaction, require_open=False)
        channel = ticket_channel(interaction)
        await interaction.response.defer(ephemeral=True)
        await delete_ticket_channel(channel, interaction.user)

    @ticket_group.command(name="priority", description="تحديد أولوية التذكرة")
    @app_commands.describe(level="مستوى الأولوية")
    @app_commands.choices(level=[
        app_commands.Choice(name=f"{emoji} {label}".strip(), value=key)
        for key, (emoji, label) in PRIORITIES.items()
    ])
    async def priority(self, interaction: discord.Interaction, level: app_commands.Choice[str]):
        await staff_ctx(interaction)
        channel = ticket_channel(interaction)
        await interaction.response.defer()
        await self.bot.db.set_priority(channel.id, level.value)
        emoji, label = PRIORITIES[level.value]
        base = strip_priority(channel.name)
        new_name = f"{emoji}-{base}" if emoji else base
        renamed = True
        if new_name != channel.name:
            renamed = await safe_rename(channel, new_name)
        text = f"📌 تم تحديد الأولوية: **{label}** بواسطة {interaction.user.mention}"
        if not renamed:
            text += "\n⚠️ تم حفظ الأولوية لكن تعذّر تغيير اسم القناة الآن بسبب حدود ديسكورد."
        await interaction.followup.send(embed=make_embed(text, YELLOW))

    @ticket_group.command(name="transcript", description="إنشاء نسخة HTML من محادثة التذكرة")
    async def transcript(self, interaction: discord.Interaction):
        ticket, panel, settings = await staff_ctx(interaction, require_open=False)
        channel = ticket_channel(interaction)
        await interaction.response.defer(ephemeral=True)
        opener = await fetch_member(interaction.guild, ticket["opener_id"])
        data, count = await build_transcript(channel, ticket, str(opener) if opener else f"ID {ticket['opener_id']}")
        file = discord.File(io.BytesIO(data), filename=f"transcript-{ticket['number']:04d}.html")
        await interaction.followup.send(f"📄 النسخة جاهزة ({count} رسالة).", file=file, ephemeral=True)

    @ticket_group.command(name="info", description="معلومات التذكرة الحالية")
    async def info(self, interaction: discord.Interaction):
        ticket, panel, settings = await load_ticket_ctx(interaction, require_open=False)
        emoji, label = PRIORITIES.get(ticket["priority"], ("", "عادية"))
        e = discord.Embed(title=f"🎫 تذكرة #{ticket['number']:04d}", color=BRAND)
        e.add_field(name="صاحب التذكرة", value=f"<@{ticket['opener_id']}>")
        e.add_field(name="اللوحة", value=panel["name"] if panel else "—")
        e.add_field(name="الحالة", value="🟢 مفتوحة" if ticket["status"] == "open" else "🔴 مغلقة")
        e.add_field(name="المستلم", value=f"<@{ticket['claimed_by']}>" if ticket["claimed_by"] else "—")
        e.add_field(name="الأولوية", value=f"{emoji} {label}".strip())
        e.add_field(name="تاريخ الفتح", value=ts(ticket["created_at"]))
        await interaction.response.send_message(embed=e, ephemeral=True)

    # --------------------------------------------------------------- listeners
    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self.bot.db.mark_deleted(channel.id)

    # --------------------------------------------------------------- auto close
    @tasks.loop(minutes=10)
    async def auto_close_loop(self) -> None:
        now = discord.utils.utcnow()
        for guild in self.bot.guilds:
            try:
                settings = await self.bot.db.get_settings(guild.id)
                hours = settings["auto_close_hours"]
                if hours <= 0:
                    continue
                for ticket in await self.bot.db.list_open_tickets(guild.id):
                    channel = guild.get_channel(ticket["channel_id"])
                    if not isinstance(channel, discord.TextChannel):
                        continue
                    if channel.last_message_id:
                        last = discord.utils.snowflake_time(channel.last_message_id)
                    else:
                        last = channel.created_at
                    if (now - last).total_seconds() >= hours * 3600:
                        await close_ticket(self.bot, channel, guild.me,
                                           f"تم الإغلاق تلقائياً بسبب عدم النشاط لمدة {hours} ساعة")
            except Exception:  # noqa: BLE001
                log.exception("auto-close failed for guild %s", guild.id)

    @auto_close_loop.before_loop
    async def before_auto_close(self) -> None:
        await self.bot.wait_until_ready()


# ═══════════════════════════════════════════════════════════════════════════
#  أوامر الإدارة /panel /config /blacklist /quicksetup
# ═══════════════════════════════════════════════════════════════════════════
MAX_PANELS = 25


# ------------------------------------------------------------------ transformer
class PanelTransformer(app_commands.Transformer):
    """يحوّل اسم اللوحة (مع اقتراحات تلقائية) إلى بيانات اللوحة."""

    async def transform(self, interaction: discord.Interaction, value: str) -> dict:
        panel = await interaction.client.db.get_panel_by_name(interaction.guild_id, value)
        if panel is None:
            raise UserError(f"❌ لا توجد لوحة باسم **{value}**. أنشئ واحدة بالأمر `/panel create`.")
        return panel

    async def autocomplete(self, interaction: discord.Interaction, value: str) -> List[app_commands.Choice[str]]:
        panels = await interaction.client.db.list_panels(interaction.guild_id)
        value = value.lower()
        return [app_commands.Choice(name=p["name"], value=p["name"])
                for p in panels if value in p["name"].lower()][:25]


PanelArg = app_commands.Transform[dict, PanelTransformer]


def parse_color(text: str) -> Optional[int]:
    text = text.strip().lstrip("#")
    try:
        return int(text, 16) if len(text) == 6 else None
    except ValueError:
        return None


def clean_url(text: str) -> Optional[str]:
    text = text.strip()
    if not text:
        return None
    if not text.startswith(("http://", "https://")):
        raise UserError("❌ الرابط يجب أن يبدأ بـ http:// أو https://")
    return text


# ----------------------------------------------------------------------- modals
class PanelEmbedModal(BaseModal, title="تعديل شكل اللوحة"):
    def __init__(self, panel: dict):
        super().__init__()
        self.panel = panel
        self.f_title = discord.ui.TextInput(label="العنوان", default=panel.get("panel_title") or "",
                                            required=False, max_length=256)
        self.f_desc = discord.ui.TextInput(label="الوصف", style=discord.TextStyle.paragraph,
                                           default=panel.get("panel_desc") or "", required=False, max_length=2000)
        self.f_color = discord.ui.TextInput(
            label="اللون (HEX مثل 5865F2)", required=False, max_length=7,
            default=f"{panel['panel_color']:06X}" if panel.get("panel_color") else "")
        self.f_image = discord.ui.TextInput(label="رابط صورة كبيرة (اختياري)", required=False,
                                            default=panel.get("panel_image") or "")
        self.f_thumb = discord.ui.TextInput(label="رابط صورة مصغّرة (اختياري)", required=False,
                                            default=panel.get("panel_thumb") or "")
        for f in (self.f_title, self.f_desc, self.f_color, self.f_image, self.f_thumb):
            self.add_item(f)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        color = None
        if self.f_color.value.strip():
            color = parse_color(self.f_color.value)
            if color is None:
                raise UserError("❌ اللون غير صحيح. اكتب 6 خانات HEX مثل `5865F2`.")
        bot = interaction.client
        await bot.db.update_panel(
            self.panel["id"],
            panel_title=self.f_title.value.strip() or None,
            panel_desc=self.f_desc.value.strip() or None,
            panel_color=color,
            panel_image=clean_url(self.f_image.value),
            panel_thumb=clean_url(self.f_thumb.value),
        )
        panel = await bot.db.get_panel(self.panel["id"])
        refreshed = await refresh_panel_message(bot, interaction.guild, panel)
        note = "\nتم تحديث رسالة اللوحة المرسلة." if refreshed else "\nأرسل اللوحة بالأمر `/panel send`."
        await interaction.response.send_message(f"✅ تم حفظ شكل اللوحة.{note}", ephemeral=True)


class WelcomeModal(BaseModal, title="رسالة الترحيب داخل التذكرة"):
    def __init__(self, panel: dict):
        super().__init__()
        self.panel = panel
        self.f_title = discord.ui.TextInput(label="العنوان", default=panel.get("welcome_title") or "",
                                            required=False, max_length=256,
                                            placeholder="🎫 تذكرة #{number}")
        self.f_msg = discord.ui.TextInput(
            label="الرسالة", style=discord.TextStyle.paragraph, required=False, max_length=2000,
            default=panel.get("welcome_message") or "",
            placeholder="المتغيرات: {user} {username} {server} {number} {panel}")
        self.add_item(self.f_title)
        self.add_item(self.f_msg)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.client.db.update_panel(
            self.panel["id"],
            welcome_title=self.f_title.value.strip() or None,
            welcome_message=self.f_msg.value.strip() or None,
        )
        await interaction.response.send_message("✅ تم حفظ رسالة الترحيب.", ephemeral=True)


class EditQuestionsModal(BaseModal, title="أسئلة فتح التذكرة"):
    def __init__(self, panel: dict):
        super().__init__()
        self.panel = panel
        current = "\n".join(json.loads(panel["questions"] or "[]"))
        self.f_questions = discord.ui.TextInput(
            label="سؤال في كل سطر (حتى 5، كل سؤال 45 حرف)", style=discord.TextStyle.paragraph,
            default=current, required=False, max_length=600,
            placeholder="ما هي مشكلتك؟\nما اسم حسابك؟")
        self.add_item(self.f_questions)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        lines = [ln.strip()[:45] for ln in self.f_questions.value.splitlines() if ln.strip()][:5]
        await interaction.client.db.update_panel(self.panel["id"], questions=json.dumps(lines, ensure_ascii=False))
        msg = f"✅ تم حفظ {len(lines)} سؤال." if lines else "✅ تم حذف الأسئلة."
        await interaction.response.send_message(msg, ephemeral=True)


# -------------------------------------------------------------------------- cog
class PanelAdmin(commands.Cog):
    panel_group = app_commands.Group(
        name="panel", description="إدارة لوحات التذاكر", guild_only=True,
        default_permissions=discord.Permissions(administrator=True))
    config_group = app_commands.Group(
        name="config", description="إعدادات نظام التذاكر", guild_only=True,
        default_permissions=discord.Permissions(administrator=True))
    blacklist_group = app_commands.Group(
        name="blacklist", description="حظر أعضاء أو رتب من فتح التذاكر", guild_only=True,
        default_permissions=discord.Permissions(administrator=True))

    def __init__(self, bot):
        self.bot = bot

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not interaction.user.guild_permissions.administrator:
            raise app_commands.MissingPermissions(["administrator"])
        return True

    # ================================================================== /panel
    @panel_group.command(name="create", description="إنشاء لوحة تذاكر جديدة")
    @app_commands.describe(name="اسم اللوحة (مثال: support)",
                           category="الفئة التي تُفتح فيها التذاكر",
                           support_role="رتبة فريق الدعم لهذه اللوحة")
    async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 40],
                     category: Optional[discord.CategoryChannel] = None,
                     support_role: Optional[discord.Role] = None):
        db = self.bot.db
        if await db.get_panel_by_name(interaction.guild_id, name):
            raise UserError("❌ يوجد لوحة بهذا الاسم مسبقاً.")
        if len(await db.list_panels(interaction.guild_id)) >= MAX_PANELS:
            raise UserError(f"❌ الحد الأقصى {MAX_PANELS} لوحة.")
        await db.create_panel(
            interaction.guild_id, name,
            category_id=category.id if category else None,
            support_roles=str(support_role.id) if support_role else "",
        )
        await interaction.response.send_message(
            embed=make_embed(
                f"✅ تم إنشاء اللوحة **{name}**.\n\n"
                "الخطوات التالية:\n"
                "• `/panel embed` لتعديل شكل اللوحة\n"
                "• `/panel welcome` لرسالة الترحيب\n"
                "• `/panel questions` لأسئلة فتح التذكرة\n"
                "• `/panel send` لإرسالها في قناة", GREEN),
            ephemeral=True)

    @panel_group.command(name="set", description="تعديل إعدادات لوحة")
    @app_commands.describe(
        panel="اللوحة", category="فئة التذاكر", button_label="نص الزر",
        button_emoji="إيموجي الزر (اكتب - لحذفه)", button_style="لون الزر",
        name_format="صيغة اسم القناة: {number} {user} {panel}",
        max_tickets="أقصى عدد تذاكر مفتوحة للعضو الواحد", ping_support="منشن الدعم عند فتح التذكرة",
        new_name="اسم جديد للوحة")
    @app_commands.choices(button_style=[
        app_commands.Choice(name="أزرق", value="primary"),
        app_commands.Choice(name="رمادي", value="secondary"),
        app_commands.Choice(name="أخضر", value="success"),
        app_commands.Choice(name="أحمر", value="danger"),
    ])
    async def panel_set(self, interaction: discord.Interaction, panel: PanelArg,
                   category: Optional[discord.CategoryChannel] = None,
                   button_label: Optional[app_commands.Range[str, 1, 80]] = None,
                   button_emoji: Optional[str] = None,
                   button_style: Optional[app_commands.Choice[str]] = None,
                   name_format: Optional[app_commands.Range[str, 1, 80]] = None,
                   max_tickets: Optional[app_commands.Range[int, 1, 25]] = None,
                   ping_support: Optional[bool] = None,
                   new_name: Optional[app_commands.Range[str, 1, 40]] = None):
        fields = {}
        if category is not None:
            fields["category_id"] = category.id
        if button_label is not None:
            fields["button_label"] = button_label
        if button_emoji is not None:
            fields["button_emoji"] = None if button_emoji.strip() == "-" else button_emoji.strip()
        if button_style is not None:
            fields["button_style"] = button_style.value
        if name_format is not None:
            fields["name_format"] = name_format
        if max_tickets is not None:
            fields["max_tickets"] = max_tickets
        if ping_support is not None:
            fields["ping_support"] = int(ping_support)
        if new_name is not None:
            fields["name"] = new_name
        if not fields:
            raise UserError("❌ حدّد خياراً واحداً على الأقل لتعديله.")
        try:
            await self.bot.db.update_panel(panel["id"], **fields)
        except sqlite3.IntegrityError:
            raise UserError("❌ يوجد لوحة أخرى بهذا الاسم.")
        updated = await self.bot.db.get_panel(panel["id"])
        refreshed = await refresh_panel_message(self.bot, interaction.guild, updated)
        note = "\nتم تحديث رسالة اللوحة المرسلة." if refreshed else ""
        await interaction.response.send_message(f"✅ تم تحديث اللوحة **{updated['name']}**.{note}", ephemeral=True)

    @panel_group.command(name="embed", description="تعديل شكل رسالة اللوحة (عنوان، وصف، لون، صور)")
    @app_commands.describe(panel="اللوحة")
    async def embed(self, interaction: discord.Interaction, panel: PanelArg):
        await interaction.response.send_modal(PanelEmbedModal(panel))

    @panel_group.command(name="welcome", description="تعديل رسالة الترحيب داخل التذكرة")
    @app_commands.describe(panel="اللوحة")
    async def welcome(self, interaction: discord.Interaction, panel: PanelArg):
        await interaction.response.send_modal(WelcomeModal(panel))

    @panel_group.command(name="questions", description="تعديل أسئلة فتح التذكرة")
    @app_commands.describe(panel="اللوحة")
    async def questions(self, interaction: discord.Interaction, panel: PanelArg):
        await interaction.response.send_modal(EditQuestionsModal(panel))

    @panel_group.command(name="add_role", description="إضافة رتبة دعم للوحة")
    @app_commands.describe(panel="اللوحة", role="رتبة الدعم")
    async def add_role(self, interaction: discord.Interaction, panel: PanelArg, role: discord.Role):
        ids = parse_ids(panel["support_roles"])
        if role.id in ids:
            raise UserError("❌ هذه الرتبة مضافة مسبقاً.")
        await self.bot.db.update_panel(panel["id"], support_roles=join_ids(ids + [role.id]))
        await interaction.response.send_message(f"✅ أُضيفت {role.mention} كرتبة دعم للوحة **{panel['name']}**.",
                                                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @panel_group.command(name="remove_role", description="إزالة رتبة دعم من اللوحة")
    @app_commands.describe(panel="اللوحة", role="رتبة الدعم")
    async def remove_role(self, interaction: discord.Interaction, panel: PanelArg, role: discord.Role):
        ids = parse_ids(panel["support_roles"])
        if role.id not in ids:
            raise UserError("❌ هذه الرتبة غير مضافة لهذه اللوحة.")
        ids.remove(role.id)
        await self.bot.db.update_panel(panel["id"], support_roles=join_ids(ids))
        await interaction.response.send_message(f"✅ أُزيلت {role.mention} من اللوحة **{panel['name']}**.",
                                                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @panel_group.command(name="send", description="إرسال اللوحة في قناة")
    @app_commands.describe(panel="اللوحة", channel="القناة (الافتراضي: القناة الحالية)")
    async def send(self, interaction: discord.Interaction, panel: PanelArg,
                   channel: Optional[discord.TextChannel] = None):
        channel = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)
        try:
            msg = await channel.send(embed=build_panel_embed(panel), view=build_panel_view(panel))
        except discord.Forbidden:
            raise UserError(f"❌ لا أملك صلاحية الإرسال في {channel.mention}.")
        except discord.HTTPException as e:
            raise UserError(f"❌ تعذّر إرسال اللوحة: {e.text}")
        await self.bot.db.update_panel(panel["id"], message_channel_id=channel.id, message_id=msg.id)
        await interaction.followup.send(f"✅ تم إرسال اللوحة في {channel.mention}", ephemeral=True)

    @panel_group.command(name="send_menu", description="إرسال عدة لوحات في قائمة منسدلة واحدة")
    @app_commands.describe(channel="القناة", title="عنوان الرسالة", description="وصف الرسالة")
    async def send_menu(self, interaction: discord.Interaction, channel: discord.TextChannel,
                        panel1: PanelArg, panel2: PanelArg, panel3: PanelArg = None,
                        panel4: PanelArg = None, panel5: PanelArg = None,
                        title: Optional[str] = None, description: Optional[str] = None):
        panels = list({p["id"]: p for p in (panel1, panel2, panel3, panel4, panel5) if p}.values())
        await interaction.response.defer(ephemeral=True)
        embed = discord.Embed(title=title or "🎫 مركز الدعم",
                              description=description or "اختر نوع التذكرة من القائمة بالأسفل.",
                              color=BRAND)
        view = TicketMenu()
        view.menu.options = [
            discord.SelectOption(label=p["name"][:100], value=str(p["id"]), emoji=p.get("button_emoji") or None)
            for p in panels
        ]
        try:
            await channel.send(embed=embed, view=view)
        except discord.Forbidden:
            raise UserError(f"❌ لا أملك صلاحية الإرسال في {channel.mention}.")
        except discord.HTTPException as e:
            raise UserError(f"❌ تعذّر إرسال القائمة: {e.text}")
        await interaction.followup.send(f"✅ تم إرسال القائمة في {channel.mention}", ephemeral=True)

    @panel_group.command(name="list", description="عرض كل اللوحات")
    async def panel_list(self, interaction: discord.Interaction):
        panels = await self.bot.db.list_panels(interaction.guild_id)
        if not panels:
            raise UserError("ℹ️ لا توجد لوحات بعد. استخدم `/panel create` أو `/quicksetup`.")
        lines = []
        for p in panels:
            cat = f"<#{p['category_id']}>" if p["category_id"] else "بدون فئة"
            roles = " ".join(f"<@&{r}>" for r in parse_ids(p["support_roles"])) or "—"
            qn = len(json.loads(p["questions"] or "[]"))
            lines.append(f"**{p['name']}** — {cat} — الدعم: {roles} — الحد: {p['max_tickets']} — أسئلة: {qn}")
        await interaction.response.send_message(
            embed=make_embed("\n".join(lines), BRAND, "📋 لوحات التذاكر"), ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    @panel_group.command(name="delete", description="حذف لوحة")
    @app_commands.describe(panel="اللوحة")
    async def delete(self, interaction: discord.Interaction, panel: PanelArg):
        await interaction.response.defer(ephemeral=True)
        if panel.get("message_id") and panel.get("message_channel_id"):
            channel = interaction.guild.get_channel(panel["message_channel_id"])
            if isinstance(channel, discord.TextChannel):
                try:
                    await channel.get_partial_message(panel["message_id"]).delete()
                except discord.HTTPException:
                    pass
        await self.bot.db.delete_panel(panel["id"])
        await interaction.followup.send(f"🗑️ تم حذف اللوحة **{panel['name']}** (التذاكر المفتوحة تبقى كما هي).",
                                        ephemeral=True)

    # ================================================================= /config
    @config_group.command(name="set", description="تعديل الإعدادات العامة")
    @app_commands.describe(
        log_channel="قناة اللوج (فتح/استلام/تقييم)",
        transcript_channel="قناة نسخ المحادثات (الافتراضي: نفس قناة اللوج)",
        closed_category="فئة تُنقل إليها التذاكر المغلقة",
        auto_close_hours="إغلاق تلقائي بعد X ساعة بدون نشاط (0 = إيقاف)",
        close_mode="ماذا يحدث عند الإغلاق",
        rating="طلب تقييم من العضو في الخاص بعد الإغلاق",
        dm_transcript="إرسال نسخة المحادثة لصاحب التذكرة في الخاص")
    @app_commands.choices(close_mode=[
        app_commands.Choice(name="قفل القناة (مع أزرار إعادة فتح / حذف)", value="lock"),
        app_commands.Choice(name="حذف القناة تلقائياً", value="delete"),
    ])
    async def config_set(self, interaction: discord.Interaction,
                   log_channel: Optional[discord.TextChannel] = None,
                   transcript_channel: Optional[discord.TextChannel] = None,
                   closed_category: Optional[discord.CategoryChannel] = None,
                   auto_close_hours: Optional[app_commands.Range[int, 0, 720]] = None,
                   close_mode: Optional[app_commands.Choice[str]] = None,
                   rating: Optional[bool] = None,
                   dm_transcript: Optional[bool] = None):
        fields = {}
        if log_channel is not None:
            fields["log_channel_id"] = log_channel.id
        if transcript_channel is not None:
            fields["transcript_channel_id"] = transcript_channel.id
        if closed_category is not None:
            fields["closed_category_id"] = closed_category.id
        if auto_close_hours is not None:
            fields["auto_close_hours"] = auto_close_hours
        if close_mode is not None:
            fields["close_mode"] = close_mode.value
        if rating is not None:
            fields["rating_enabled"] = int(rating)
        if dm_transcript is not None:
            fields["dm_transcript"] = int(dm_transcript)
        if not fields:
            raise UserError("❌ حدّد خياراً واحداً على الأقل لتعديله.")
        await self.bot.db.update_settings(interaction.guild_id, **fields)
        await interaction.response.send_message("✅ تم حفظ الإعدادات. شاهدها بالأمر `/config show`.", ephemeral=True)

    @config_group.command(name="staff_add", description="إضافة رتبة دعم عامة (تنطبق على كل اللوحات)")
    @app_commands.describe(role="الرتبة")
    async def staff_add(self, interaction: discord.Interaction, role: discord.Role):
        settings = await self.bot.db.get_settings(interaction.guild_id)
        ids = parse_ids(settings["staff_roles"])
        if role.id in ids:
            raise UserError("❌ الرتبة مضافة مسبقاً.")
        await self.bot.db.update_settings(interaction.guild_id, staff_roles=join_ids(ids + [role.id]))
        await interaction.response.send_message(f"✅ أُضيفت {role.mention} لفريق الدعم العام.", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @config_group.command(name="staff_remove", description="إزالة رتبة دعم عامة")
    @app_commands.describe(role="الرتبة")
    async def staff_remove(self, interaction: discord.Interaction, role: discord.Role):
        settings = await self.bot.db.get_settings(interaction.guild_id)
        ids = parse_ids(settings["staff_roles"])
        if role.id not in ids:
            raise UserError("❌ الرتبة غير موجودة في فريق الدعم العام.")
        ids.remove(role.id)
        await self.bot.db.update_settings(interaction.guild_id, staff_roles=join_ids(ids))
        await interaction.response.send_message(f"✅ أُزيلت {role.mention} من فريق الدعم العام.", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @config_group.command(name="show", description="عرض الإعدادات الحالية")
    async def show(self, interaction: discord.Interaction):
        s = await self.bot.db.get_settings(interaction.guild_id)

        def ch(cid):
            return f"<#{cid}>" if cid else "غير محدد"

        roles = " ".join(f"<@&{r}>" for r in parse_ids(s["staff_roles"])) or "غير محدد"
        e = discord.Embed(title="⚙️ إعدادات نظام التذاكر", color=BRAND)
        e.add_field(name="قناة اللوج", value=ch(s["log_channel_id"]))
        e.add_field(name="قناة النسخ", value=ch(s["transcript_channel_id"]))
        e.add_field(name="فئة المغلقة", value=ch(s["closed_category_id"]))
        e.add_field(name="الإغلاق التلقائي", value=f"{s['auto_close_hours']} ساعة" if s["auto_close_hours"] else "متوقف")
        e.add_field(name="عند الإغلاق", value="قفل القناة" if s["close_mode"] == "lock" else "حذف القناة")
        e.add_field(name="التقييم", value="مفعّل" if s["rating_enabled"] else "متوقف")
        e.add_field(name="نسخة في الخاص", value="مفعّلة" if s["dm_transcript"] else "متوقفة")
        e.add_field(name="فريق الدعم العام", value=roles, inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @config_group.command(name="stats", description="إحصائيات التذاكر")
    async def stats(self, interaction: discord.Interaction):
        st = await self.bot.db.stats(interaction.guild_id)
        e = discord.Embed(title="📊 إحصائيات التذاكر", color=BRAND)
        e.add_field(name="الإجمالي", value=str(st["total"]))
        e.add_field(name="المفتوحة", value=str(st["open"]))
        e.add_field(name="المغلقة", value=str(st["closed"]))
        if st["avg_rating"] is not None:
            e.add_field(name="متوسط التقييم", value=f"{st['avg_rating']:.2f}/5 ({st['rated']} تقييم)")
        await interaction.response.send_message(embed=e, ephemeral=True)

    # =============================================================== /blacklist
    @blacklist_group.command(name="add", description="حظر عضو أو رتبة من فتح التذاكر")
    @app_commands.describe(target="العضو أو الرتبة", reason="السبب (اختياري)")
    async def bl_add(self, interaction: discord.Interaction, target: Union[discord.Member, discord.Role],
                     reason: Optional[app_commands.Range[str, 1, 200]] = None):
        is_role = isinstance(target, discord.Role)
        await self.bot.db.add_blacklist(interaction.guild_id, target.id, is_role, reason, interaction.user.id)
        await interaction.response.send_message(f"🚫 تم حظر {target.mention} من فتح التذاكر.", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @blacklist_group.command(name="remove", description="إلغاء حظر عضو أو رتبة")
    @app_commands.describe(target="العضو أو الرتبة")
    async def bl_remove(self, interaction: discord.Interaction, target: Union[discord.Member, discord.Role]):
        if not await self.bot.db.remove_blacklist(interaction.guild_id, target.id):
            raise UserError("❌ هذا الهدف غير محظور.")
        await interaction.response.send_message(f"✅ تم إلغاء حظر {target.mention}.", ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @blacklist_group.command(name="list", description="عرض المحظورين")
    async def bl_list(self, interaction: discord.Interaction):
        rows = await self.bot.db.list_blacklist(interaction.guild_id)
        if not rows:
            raise UserError("ℹ️ لا يوجد أحد في القائمة السوداء.")
        lines = [f"{'<@&' if r['is_role'] else '<@'}{r['target_id']}> — {r['reason'] or 'بدون سبب'}" for r in rows]
        await interaction.response.send_message(
            embed=make_embed("\n".join(lines)[:4000], RED, "🚫 القائمة السوداء"), ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    # ============================================================== /quicksetup
    @app_commands.command(name="quicksetup", description="إعداد نظام التذاكر كاملاً بضغطة واحدة")
    @app_commands.describe(support_role="رتبة الدعم (إن تركتها فارغة سأنشئ رتبة جديدة)")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def quicksetup(self, interaction: discord.Interaction, support_role: Optional[discord.Role] = None):
        guild = interaction.guild
        await interaction.response.defer(ephemeral=True)
        db = self.bot.db
        try:
            role = support_role or await guild.create_role(
                name="Ticket Support", colour=discord.Colour.blurple(), mentionable=True,
                reason="Ticket quick setup")
            bot_ow = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                 embed_links=True, attach_files=True, manage_messages=True)
            hidden = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                guild.me: bot_ow,
                role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                  manage_messages=True),
            }
            tickets_cat = await guild.create_category("🎫 التذاكر", overwrites=hidden, reason="Ticket quick setup")
            closed_cat = await guild.create_category("📁 التذاكر المغلقة", overwrites=hidden,
                                                     reason="Ticket quick setup")
            logs = await guild.create_text_channel("ticket-logs", overwrites=hidden, topic="سجل ونسخ التذاكر",
                                                   reason="Ticket quick setup")
            open_ch = await guild.create_text_channel(
                "open-ticket",
                overwrites={
                    guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                                    read_message_history=True),
                    guild.me: bot_ow,
                },
                topic="افتح تذكرة من هنا", reason="Ticket quick setup")
        except discord.Forbidden:
            raise UserError("❌ لا أملك الصلاحيات الكافية. أعطني **Manage Channels** و **Manage Roles** "
                            "(أو Administrator) وأعد المحاولة.")

        base, name, i = "support", "support", 1
        while await db.get_panel_by_name(guild.id, name):
            i += 1
            name = f"{base}-{i}"
        panel_id = await db.create_panel(
            guild.id, name, category_id=tickets_cat.id, support_roles=str(role.id),
            panel_title="🎫 الدعم الفني",
            panel_desc="تحتاج مساعدة؟ اضغط على الزر بالأسفل لفتح تذكرة وسيرد عليك فريق الدعم في أقرب وقت.",
            welcome_message=DEFAULT_WELCOME,
        )
        await db.update_settings(guild.id, log_channel_id=logs.id, closed_category_id=closed_cat.id)

        panel = await db.get_panel(panel_id)
        msg = await open_ch.send(embed=build_panel_embed(panel), view=build_panel_view(panel))
        await db.update_panel(panel_id, message_channel_id=open_ch.id, message_id=msg.id)

        e = discord.Embed(title="✅ تم إعداد نظام التذاكر", color=GREEN)
        e.add_field(name="لوحة التذاكر", value=open_ch.mention)
        e.add_field(name="فئة التذاكر", value=tickets_cat.mention)
        e.add_field(name="فئة المغلقة", value=closed_cat.mention)
        e.add_field(name="قناة اللوج", value=logs.mention)
        e.add_field(name="رتبة الدعم", value=role.mention)
        e.add_field(name="اسم اللوحة", value=name)
        e.set_footer(text="عدّل الشكل بـ /panel embed ، والأسئلة بـ /panel questions ، والإعدادات بـ /config set")
        await interaction.followup.send(embed=e, ephemeral=True)


# ═══════════════════════════════════════════════════════════════════════════
#  لوحة KenzStore القديمة (!setup)
# ═══════════════════════════════════════════════════════════════════════════
class StorePanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    # الصف الأول
    @discord.ui.button(label="لوحة الترحيب", emoji="👋", style=discord.ButtonStyle.primary, custom_id="btn_welcome", row=0)
    async def welcome(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("👋 أهلاً بك! هنا يمكنك إعداد رسالة الترحيب بالأعضاء الجدد.", ephemeral=True)

    @discord.ui.button(label="لوحة القوانين", emoji="📜", style=discord.ButtonStyle.primary, custom_id="btn_rules", row=0)
    async def rules(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📜 يرجى قراءة قوانين المتجر قبل البدء بالشراء.", ephemeral=True)

    @discord.ui.button(label="لوحة التقييمات", emoji="⭐", style=discord.ButtonStyle.primary, custom_id="btn_reviews", row=0)
    async def reviews(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⭐ هنا تجد تقييمات العملاء السابقين للمتجر.", ephemeral=True)

    @discord.ui.button(label="لوحة البرودكاست", emoji="📢", style=discord.ButtonStyle.primary, custom_id="btn_broadcast", row=0)
    async def broadcast(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📢 هذه اللوحة مخصصة للإدارة لإرسال الإعلانات.", ephemeral=True)

    # الصف الثاني
    @discord.ui.button(label="لوحة الاستدعاء", emoji="💠", style=discord.ButtonStyle.primary, custom_id="btn_invite", row=1)
    async def invite(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("💠 يمكنك الحصول على روابط الاستدعاء الخاصة بك من هنا.", ephemeral=True)

    @discord.ui.button(label="لوحة الدعم", emoji="🎧", style=discord.ButtonStyle.primary, custom_id="btn_support", row=1)
    async def support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎧 جاري تحويلك إلى فريق الدعم الفني...", ephemeral=True)

    @discord.ui.button(label="لوحة التكت", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="btn_tickets", row=1)
    async def tickets(self, interaction: discord.Interaction, button: discord.ui.Button):
        # نظام التذاكر الحقيقي صار يعمل عبر /panel و /quicksetup
        if interaction.user.guild_permissions.administrator:
            msg = ("🎫 نظام التذاكر الكامل جاهز!\n"
                   "• `/quicksetup` إعداد كل شيء بضغطة واحدة\n"
                   "• `/panel create` لإنشاء لوحة جديدة\n"
                   "• `/config set` لإعدادات اللوج والإغلاق التلقائي")
        else:
            msg = "🎫 لفتح تذكرة، اضغط على زر فتح التذكرة في قناة لوحة التذاكر."
        await interaction.response.send_message(msg, ephemeral=True)

    @discord.ui.button(label="لوحة الأوتو", emoji="⚙️", style=discord.ButtonStyle.primary, custom_id="btn_auto", row=1)
    async def auto(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("⚙️ إعدادات الردود التلقائية للمتجر.", ephemeral=True)

    # الصف الثالث
    @discord.ui.button(label="إرسال برودكاست", emoji="📩", style=discord.ButtonStyle.secondary, custom_id="btn_send_bc", row=2)
    async def send_bc(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📩 يرجى تحديد الرسالة التي تريد إرسالها.", ephemeral=True)

    @discord.ui.button(label="استدعاء شخص أو رتبة", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="btn_ping", row=2)
    async def ping(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("👥 تم إرسال الاستدعاء بنجاح.", ephemeral=True)

    @discord.ui.button(label="لوحة الألعاب", emoji="🎮", style=discord.ButtonStyle.secondary, custom_id="btn_games", row=2)
    async def games(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎮 ألعاب المتجر والجوائز.", ephemeral=True)

    # الصف الرابع
    @discord.ui.button(label="التقييم", emoji="📝", style=discord.ButtonStyle.secondary, custom_id="btn_rate", row=3)
    async def rate(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📝 شكراً لتقييمك! يرجى كتابة تقييمك في الشات.", ephemeral=True)

    @discord.ui.button(label="الحضور", emoji="🕒", style=discord.ButtonStyle.secondary, custom_id="btn_attendance", row=3)
    async def attendance(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🕒 تم تسجيل حضورك في المتجر.", ephemeral=True)

    @discord.ui.button(label="الغيف أواي", emoji="🎁", style=discord.ButtonStyle.secondary, custom_id="btn_giveaway", row=3)
    async def giveaway(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎁 جاري الدخول في السحب على الجوائز...", ephemeral=True)

    @discord.ui.button(label="السجلات", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="btn_logs", row=3)
    async def logs(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("📋 سجلات عمليات المتجر.", ephemeral=True)

    # الصف الخامس
    @discord.ui.button(label="لوحة الشارات", emoji="🏅", style=discord.ButtonStyle.secondary, custom_id="btn_badges", row=4)
    async def badges(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🏅 الشارات المتاحة في المتجر.", ephemeral=True)


class StoreCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="setup")
    @commands.has_permissions(administrator=True)
    async def setup_panel(self, ctx: commands.Context):
        try:
            await ctx.message.delete()
        except discord.HTTPException:
            pass

        embed = discord.Embed(
            title="KenzStore Control Panel",
            description="""🛠️ **System Panel | لوحة تحكم السیستم**
اختر النظام الذي تريد إدارته. ينقح كل زر لوحة أو طلبًا جديدًا. وتبقى اللوحة مكانها.

**لوحات الأنظمة**
الترحيب • القوانین • التقييمات • البرودكاست • الاستدعاء • الدعم • التكت • الألعاب • الأوتو
• التقييم • الحضور • الغیف أواي • السجلات • الشارات

**اختصارات سريعة**
إرسال برودكاست • استدعاء عضو أو رتبة

التحكم مخصص لمن لديه صلاحية **Administrator**.""",
            color=0x2b2d31,
        )
        embed.set_thumbnail(url="https://i.ibb.co/yBqfbLP5/32d018c8caf137b4d485db7ca94360ae.webp")
        embed.set_footer(text="Kenz Bot • Kenz System")

        await ctx.send(embed=embed, view=StorePanel())

# ═══════════════════════════════════════════════════════════════════════════
#  تشغيل البوت
# ═══════════════════════════════════════════════════════════════════════════
class TicketBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # مطلوب لقراءة محتوى الرسائل في النسخ (Transcript) وأوامر !
        super().__init__(command_prefix="!", intents=intents)
        self.db = Database(os.getenv("DB_PATH", "tickets.db"))

    async def _register(self) -> None:
        await self.db.connect()

        # الأزرار الدائمة (تبقى شغّالة بعد إعادة التشغيل)
        self.add_dynamic_items(OpenTicketButton, RateButton)
        self.add_view(TicketControls())
        self.add_view(ClosedControls())
        self.add_view(TicketMenu())
        self.add_view(StorePanel())

        self.tree.error(handle_error)
        await self.add_cog(TicketCommands(self))
        await self.add_cog(PanelAdmin(self))
        await self.add_cog(StoreCog(self))

    async def setup_hook(self) -> None:
        await self._register()
        synced = await self.tree.sync()
        log.info("Synced %d slash commands", len(synced))

    async def on_ready(self) -> None:
        print(f"✅ البوت شغال باسم: {self.user} | السيرفرات: {len(self.guilds)}")

    async def close(self) -> None:
        await self.db.close()
        await super().close()


if __name__ == "__main__":
    if TOKEN == "YOUR_BOT_TOKEN_HERE":
        raise SystemExit("❌ ضع توكن البوت في متغير DISCORD_TOKEN أو داخل main.py")
    if keep_alive:
        keep_alive()
    TicketBot().run(TOKEN)
