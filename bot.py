import os
import re
import asyncio
import sys
import cloudscraper
from bs4 import BeautifulSoup
from pyrogram import Client, filters
from pyrogram.types import Message

# --- Environment Variables & Configuration ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))      # Required by Pyrogram
API_HASH = os.getenv("API_HASH")            # Required by Pyrogram

# Hardcoded Admin List
ADMIN_IDS = {2126626977, 1856765089}

# --- In-Memory Tracking Sets ---
USERS = set()
BANNED = set()

# Initialize Pyrogram Client
app = Client("scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# --- Core Scraping Logic (Executed in Thread Pool) ---
def get_target(session, target_url):
    try:
        r = session.get(target_url, timeout=10)
        raw = r.text + r.url
        for h in r.history:
            raw += h.url

        m = re.search(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)", raw)
        if m:
            return m.group(1)

        m2 = re.search(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)", raw)
        if m2:
            return m2.group(1).split("\\")[0]
    except Exception:
        pass
    return None

def scrape_links(url: str):
    bot = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "android", "desktop": False}
    )
    
    res = bot.get(url, timeout=15)
    if res.status_code != 200:
        return f"❌ Error: Site returned status code {res.status_code}"

    soup = BeautifulSoup(res.text, "html.parser")
    items = []

    matches = soup.find_all(string=re.compile(r"GDLink", re.I))
    for item in matches:
        parent = item.find_parent(["tr", "li", "div"])
        if not parent:
            continue

        anchors = parent.find_all("a", href=True)
        if not anchors and item.parent.name == "a":
            anchors = [item.parent]

        for a in anchors:
            href = a["href"]
            if "/links/" in href:
                q = item.strip()
                if href not in [i["url"] for i in items]:
                    items.append({"q": q, "url": href})

    if not items:
        return "❌ No GDLink tracks found on this page."

    output_lines = [f"📂 **Found {len(items)} links. Extracting targets...**\n"]
    
    for item in items:
        final = get_target(bot, item["url"])
        if final:
            output_lines.append(f"🔹 **{item['q']}**\n🔗 `{final}`\n")
        else:
            output_lines.append(f"🔹 **{item['q']}**\n❌ *Error bypassing link*\n")
            
    return "\n".join(output_lines)


# --- Filters & Middlewares ---
def is_banned(_, __, message: Message):
    return message.from_user and message.from_user.id in BANNED

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS


# --- Command Handlers ---

@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    USERS.add(message.from_user.id)
    await message.reply_text(
        f"👋 **Hello {message.from_user.first_name}!**\n\n"
        "Send me a supported link (e.g., Tollyflix), and I will extract the direct GDFlix links for you."
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 **Help Menu**\n\n"
        "Just send a valid movie/series link directly into the chat.\n\n"
        "**Commands:**\n"
        "/start - Start the bot\n"
        "/help - Show this message\n"
        "/ping - Check bot latency"
    )

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 **Pong! Bot is active.**")


# --- Admin Commands ---

@app.on_message(filters.command("restart") & filters.private & filters.create(is_admin))
async def restart_cmd(client, message: Message):
    await message.reply_text("🔄 **Restarting bot...**")
    os.execl(sys.executable, sys.executable, *sys.argv)

@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: `/ban user_id`")
    try:
        user_id = int(message.command[1])
        BANNED.add(user_id)
        await message.reply_text(f"✅ User `{user_id}` has been banned.")
    except ValueError:
        await message.reply_text("❌ Invalid User ID.")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: `/unban user_id`")
    try:
        user_id = int(message.command[1])
        BANNED.discard(user_id)
        await message.reply_text(f"✅ User `{user_id}` has been unbanned.")
    except ValueError:
        await message.reply_text("❌ Invalid User ID.")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    await message.reply_text(f"📊 **Total Active Users:** `{len(USERS)}` \n🚫 **Total Banned:** `{len(BANNED)}`")


# --- URL Scraping Handler ---

@app.on_message(filters.private & filters.text & ~filters.command(["start", "help", "ping", "restart", "ban", "unban", "users"]))
async def URL_handler(client, message: Message):
    USERS.add(message.from_user.id)
    text = message.text.strip()

    # URL Validation
    if not re.match(r"^https?://[^\s]+", text):
        return await message.reply_text("❌ Please send a valid HTTP/HTTPS URL.")

    status_msg = await message.reply_text("🔍 **Processing link, please wait...**")

    try:
        # Run blocking scraper inside a thread pool to maintain async capability
        result = await asyncio.to_thread(scrape_links, text)
        await status_msg.edit_text(result, disable_web_page_preview=True)
    except Exception as e:
        await status_msg.edit_text(f"⚠️ **An error occurred processing the request:**\n`{str(e)}`")


# --- Execution Entry Point ---
if __name__ == "__main__":
    print("Bot is starting...")
    app.run()
