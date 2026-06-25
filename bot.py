import os
import re
import asyncio
import sys
import cloudscraper
from bs4 import BeautifulSoup
from pyrogram import Client, filters
from pyrogram.types import Message
from pyrogram.errors import FloodWait

# --- Environment Variables & Configuration ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))      # Required by Pyrogram
API_HASH = os.getenv("API_HASH")            # Required by Pyrogram

# Hardcoded Configuration
ADMIN_IDS = {2126626977, 1856765089}
LOG_GROUP_ID = -1003846600411
DELETE_DELAY = 300  # 5 minutes in seconds

# --- File-Based Persistent Tracking ---
USERS_FILE = "users.txt"
BANNED_FILE = "banned.txt"

def load_ids(file_path):
    if not os.path.exists(file_path):
        return set()
    with open(file_path, "r") as f:
        return {int(line.strip()) for line in f if line.strip().isdigit()}

def save_id(file_path, user_id):
    ids = load_ids(file_path)
    if user_id not in ids:
        with open(file_path, "a") as f:
            f.write(f"{user_id}\n")

def remove_id(file_path, user_id):
    ids = load_ids(file_path)
    if user_id in ids:
        ids.remove(user_id)
        with open(file_path, "w") as f:
            for uid in ids:
                f.write(f"{uid}\n")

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


# --- Background Auto-Delete Task ---
async def auto_delete_messages(user_msg: Message, bot_msg: Message):
    """Waits for specified delay and safely deletes the user input and bot output."""
    await asyncio.sleep(DELETE_DELAY)
    try:
        await user_msg.delete()
    except Exception:
        pass
        
    try:
        await bot_msg.delete()
    except Exception:
        pass


# --- Filters & Middlewares ---
def is_banned(_, __, message: Message):
    banned_set = load_ids(BANNED_FILE)
    return message.from_user and message.from_user.id in banned_set

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS


# --- Command Handlers ---

@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    await message.reply_text(
        f"👋 **Hello {message.from_user.first_name}!**\n\n"
        "Welcome! To use this bot, make sure to updates/join:\n"
        "📢 @s95hub & @nachannel4\n\n"
        "Send me a supported link (e.g., Tollyflix), and I will extract the direct GDFlix links for you."
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 **Help Menu**\n\n"
        "Give me a Tollyflix link, and I will scrape the GDFlix links for you.\n\n"
        "⚠️ **Note:** To keep the chat clean, generated link results will automatically delete after 5 minutes!\n\n"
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
        save_id(BANNED_FILE, user_id)
        await message.reply_text(f"✅ User `{user_id}` has been banned.")
    except ValueError:
        await message.reply_text("❌ Invalid User ID.")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: `/unban user_id`")
    try:
        user_id = int(message.command[1])
        remove_id(BANNED_FILE, user_id)
        await message.reply_text(f"✅ User `{user_id}` has been unbanned.")
    except ValueError:
        await message.reply_text("❌ Invalid User ID.")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    all_users = load_ids(USERS_FILE)
    all_banned = load_ids(BANNED_FILE)
    
    if not all_users:
        return await message.reply_text("📊 **Total Active Users:** `0` \n\nNo users recorded yet.")
    
    response_text = f"📊 **Bot Users Status Overview**\n"
    response_text += f"━━━━━━━━━━━━━━━━━━━━\n"
    response_text += f"👥 **Total Active:** `{len(all_users)}`\n"
    response_text += f"🚫 **Total Banned:** `{len(all_banned)}`\n\n"
    response_text += f"📋 **Registered User ID List:**\n"
    
    for i, user_id in enumerate(all_users, 1):
        status_tag = " [BANNED]" if user_id in all_banned else ""
        response_text += f"{i}. `{user_id}`{status_tag}\n"
        
    await message.reply_text(response_text)

@app.on_message(filters.command("banned") & filters.private & filters.create(is_admin))
async def banned_list_cmd(client, message: Message):
    all_banned = load_ids(BANNED_FILE)
    if not all_banned:
        return await message.reply_text("🚫 **No users are currently banned.**")
    
    response_text = f"🚫 **Banned Users List ({len(all_banned)}):**\n━━━━━━━━━━━━━━━━━━━━\n"
    for i, user_id in enumerate(all_banned, 1):
        response_text += f"{i}. `{user_id}`\n"
    await message.reply_text(response_text)

@app.on_message(filters.command("broadcast") & filters.private & filters.create(is_admin))
async def broadcast_cmd(client, message: Message):
    if len(message.command) < 2 and not message.reply_to_message:
        return await message.reply_text("❌ Usage: `/broadcast text` or reply to a message with `/broadcast`")
    
    broadcast_text = message.text.split(None, 1)[1] if len(message.command) >= 2 else message.reply_to_message.text
    all_users = load_ids(USERS_FILE)
    all_banned = load_ids(BANNED_FILE)
    
    # Filter out banned users from broadcast targets
    targets = [uid for uid in all_users if uid not in all_banned]
    
    if not targets:
        return await message.reply_text("❌ No active users to broadcast to.")
        
    status_msg = await message.reply_text(f"📢 **Sending broadcast to {len(targets)} users...**")
    
    success = 0
    failed = 0
    
    for user_id in targets:
        try:
            await client.send_message(chat_id=user_id, text=broadcast_text)
            success += 1
            await asyncio.sleep(0.1) # Soft anti-flood wait
        except FloodWait as e:
            await asyncio.sleep(e.value)
            await client.send_message(chat_id=user_id, text=broadcast_text)
            success += 1
        except Exception:
            failed += 1
            
    await status_msg.edit_text(
        f"📢 **Broadcast Complete!**\n\n"
        f"✅ **Success:** `{success}`\n"
        f"❌ **Failed/Blocked:** `{failed}`"
    )


# --- URL Scraping & Global Log Handler ---

@app.on_message(filters.private & filters.text & ~filters.command(["start", "help", "ping", "restart", "ban", "unban", "users", "banned", "broadcast"]))
async def URL_handler(client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)
    text = message.text.strip()

    # 📝 Generate and Send Log to Group asynchronously
    username_field = f"@{user.username}" if user.username else "None"
    log_text = (
        f"📝 **New User Activity Log**\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **Name:** {user.first_name} {user.last_name or ''}\n"
        f"🆔 **User ID:** `{user.id}`\n"
        f"🌐 **Username:** {username_field}\n"
        f"💬 **Message Sent:** `{text}`"
    )
    
    try:
        await client.send_message(chat_id=LOG_GROUP_ID, text=log_text, disable_web_page_preview=True)
    except Exception as log_err:
        print(f"Log Error: Make sure bot is admin in logs group! {log_err}")

    # URL Validation
    if not re.match(r"^https?://[^\s]+", text):
        return await message.reply_text("❌ Please send a valid HTTP/HTTPS URL.")

    status_msg = await message.reply_text("🔍 **Processing link, please wait...**")

    try:
        # Run blocking scraper inside a thread pool to maintain async capability
        result = await asyncio.to_thread(scrape_links, text)
        
        # Append a clean notice to the bottom of the user's results
        result += f"\n\n⏱️ *This message and your link will automatically delete in 5 minutes.*"
        await status_msg.edit_text(result, disable_web_page_preview=True)
        
        # 🚀 Spin up the safe background task to count down and delete messages
        asyncio.create_task(auto_delete_messages(message, status_msg))
        
    except Exception as e:
        await status_msg.edit_text(f"⚠️ **An error occurred processing the request:**\n`{str(e)}`")


# --- Execution Entry Point ---
if __name__ == "__main__":
    print("Bot is starting...")
    app.run()
