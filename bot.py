import asyncio
import logging
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import os
import re
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

logging.basicConfig(format='%(asctime)s - %(levelname)s - %(message)s', level=logging.WARNING)

BOT_TOKEN = "8300643776:AAE6yL4dVQCEDNJKVKg5yyTbYSYmf1A7S60"
CHANNEL_ID = -1003777354316  

# --- KEEP ALIVE ---
class HealthCheckServer(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot Running")

def run_health_server():
    port = int(os.environ.get("PORT", 8000))
    HTTPServer(("0.0.0.0", port), HealthCheckServer).serve_forever()

# --- DATABASE ---
def get_db_connection():
    conn = sqlite3.connect("bot_data.db", timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            search_key TEXT,
            variant_key TEXT,
            file_id TEXT,
            file_size TEXT,
            full_title TEXT,
            UNIQUE(search_key, variant_key) ON CONFLICT REPLACE
        )
    """)
    conn.commit()
    conn.close()

def save_video_to_db(search_key, variant_key, file_id, file_size, full_title):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR REPLACE INTO videos (search_key, variant_key, file_id, file_size, full_title)
        VALUES (?, ?, ?, ?, ?)
    """, (search_key.lower().strip(), variant_key, file_id, file_size, full_title.strip()))
    conn.commit()
    conn.close()

def search_videos_from_db(user_query):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, search_key, variant_key, file_id, file_size, full_title FROM videos")
    rows = cursor.fetchall()
    conn.close()

    matches = []
    words = [w for w in re.split(r'[\s\-/\\|._]+', user_query.lower()) if w]

    for row in rows:
        db_id, key, variant, file_id, size, title = row
        if all(w in key for w in words):
            matches.append({
                "id": db_id,
                "file_id": file_id,
                "size": size,
                "full_title": title
            })
    return matches

def get_video_by_id(video_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT file_id, full_title, file_size FROM videos WHERE id=?", (video_id,))
    row = cursor.fetchone()
    conn.close()
    return row

def get_readable_file_size(size_in_bytes):
    if not size_in_bytes:
        return "Unknown"
    try:
        size_float = float(size_in_bytes)
        for unit in ['Bytes', 'KB', 'MB', 'GB']:
            if size_float < 1024.0:
                return f"{size_float:.1f} {unit}"
            size_float /= 1024.0
        return f"{size_float:.1f} GB"
    except:
        return "Unknown"

def process_and_index_caption(raw_caption, file_id, file_size_bytes):
    if not raw_caption:
        return
    first_line = raw_caption.split('\n')[0].strip()
    if not first_line:
        return

    readable_size = get_readable_file_size(file_size_bytes)
    save_video_to_db(first_line.lower(), "HD", file_id, readable_size, first_line)

# --- AUTO DELETE ---
async def system_message_purger(context, chat_id, message_id, delay=120):
    await asyncio.sleep(delay)
    try:
        await context.bot.delete_message(chat_id, message_id)
    except:
        pass

async def video_file_purger(context, chat_id, video_msg_id):
    await asyncio.sleep(120)
    try:
        await context.bot.delete_message(chat_id, video_msg_id)
    except:
        pass

# --- START ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    msg = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "✨ *Welcome to Petwal Extracts!* ✨\n\n"
            "🎬 Unlimited Movies & Web Series\n\n"
            "🔍 Type movie name to search\n"
            "⚡ Instant download links\n\n"
            "👉 Example:\n"
            "`Pushpa 2`\n`Avatar`"
        ),
        parse_mode="Markdown"
    )
    asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

# --- SEARCH ---
async def handle_user_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    query = update.message.text

    results = search_videos_from_db(query)

    if not results:
        msg = await update.message.reply_text("❌ Movie not found")
        asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))
        return

    keyboard = []
    for item in results:
        clean_title = item['full_title']
        if len(clean_title) > 30:
            clean_title = clean_title[:30] + "..."
            
        keyboard.append([
            InlineKeyboardButton(
                f"📁 {clean_title} | 📦 {item['size']}",
                callback_data=f"dl|{item['id']}"
            )
        ])

    msg = await update.message.reply_text(
        "🍿 *Results Found!*\n\nSelect your preferred version:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )
    asyncio.create_task(system_message_purger(context, chat_id, msg.message_id))

# --- DOWNLOAD ---
async def handle_callback_queries(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    _, vid = query.data.split("|")
    data = get_video_by_id(int(vid))

    if not data:
        msg = await query.edit_message_text("❌ File not found")
        asyncio.create_task(system_message_purger(context, update.effective_chat.id, msg.message_id))
        return

    file_id, title, size = data

    await query.edit_message_text("⏳ Preparing your file...")

    msg = await context.bot.send_video(
        chat_id=update.effective_chat.id,
        video=file_id,
        caption=(
            f"🎬 *{title}*\n"
            f"📦 Size: {size}\n\n"
            f"⚠️ This file will be deleted in 2 minutes.\n"
            f"👉 Forward it to Saved Messages to keep it."
        ),
        parse_mode="Markdown"
    )

    asyncio.create_task(video_file_purger(context, update.effective_chat.id, msg.message_id))

# --- TRACK CHANNEL ---
async def track(update: Update, context: ContextTypes.DEFAULT_TYPE):
    post = update.channel_post
    if post.video:
        process_and_index_caption(post.caption, post.video.file_id, post.video.file_size)

# --- MAIN ---
async def start_bot_app():
    init_db()
    threading.Thread(target=run_health_server, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(handle_callback_queries))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_search))
    app.add_handler(MessageHandler(filters.ChatType.CHANNEL, track))

    await app.initialize()
    await app.start()
    await app.updater.start_polling()

    while True:
        await asyncio.sleep(3600)

if __name__ == "__main__":
    asyncio.run(start_bot_app())