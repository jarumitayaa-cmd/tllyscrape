import os
import re
import asyncio
import sys
import html
import cloudscraper
from bs4 import BeautifulSoup
from curl_cffi import requests
from urllib.parse import urljoin
from pyrogram import Client, filters
from pyrogram.types import Message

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

def clean_url(url: str) -> str:
    if not url:
        return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')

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

def deep_scrape_gdflix_landing(url: str) -> str:
    """
    Scrapes direct GDFlix pages natively without proxies, parses fastcloud targets, 
    and returns a well-formatted string output containing the links.
    """
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Upgrade-Insecure-Requests": "1"
    }

    links = {}
    fastcloud_url = None
    file_name = "Premium Media File"

    with requests.Session(impersonate="chrome120") as session:
        session.headers.update(headers)
        try:
            response = session.get(url, timeout=15)
            if response.status_code != 200:
                return f"❌ Error: GDFlix returned status code {response.status_code}"
                
            soup = BeautifulSoup(response.text, "html.parser")

            for element in soup.find_all(string=re.compile(r'(?i)\bName\s*:\s*')):
                text_match = element.strip()
                if ":" in text_match:
                    parsed_name = text_match.split(":", 1)[1].strip()
                    if parsed_name and parsed_name.lower() != "file information":
                        file_name = parsed_name
                        break
            
            if file_name == "Premium Media File" and soup.title:
                file_name = re.sub(r'(?i)\b(gdflix|download|watch online)\b.*', '', soup.title.get_text(strip=True)).strip(" -|")

            for anchor in soup.find_all("a", href=True):
                href = urljoin(url, anchor["href"])
                text = anchor.get_text(strip=True).upper()
                
                if not anchor["href"] or anchor["href"].startswith("#") or "javascript" in anchor["href"]:
                    continue
                
                if "INSTANT DL" in text:
                    links["Instant DL"] = href
                elif "CLOUD DOWNLOAD" in text:
                    links["Cloud Download"] = href
                elif "PIXELDRAIN" in text:
                    links["Pixeldrain DL"] = href
                elif "TELEGRAM" in text:
                    links["Telegram Generate"] = href
                elif "DIRECT SERVER" in text:
                    links["Direct Server"] = href
                elif "FAST CLOUD" in text or "ZIPDISK" in text:
                    fastcloud_url = href

            if fastcloud_url:
                fc_response = session.get(fastcloud_url, timeout=15)
                if fc_response.status_code == 200:
                    fc_soup = BeautifulSoup(fc_response.text, "html.parser")
                    greens, reds, neutrals = [], [], []

                    for fc_anchor in fc_soup.find_all("a", href=True):
                        fc_href = fc_anchor["href"]
                        fc_text = fc_anchor.get_text(strip=True).lower()
                        
                        if not fc_href or fc_href.startswith("#") or "javascript" in fc_href:
                            continue
                        if any(x in fc_text for x in ["login", "register", "home", "contact", "faq"]):
                            continue
                            
                        full_link = urljoin(fastcloud_url, fc_href)
                        css_class = " ".join(fc_anchor.get("class", [])).lower()
                        inline_style = fc_anchor.get("style", "").lower()
                        
                        if "index" in fc_text:
                            greens.append(full_link)
                        elif "quick" in fc_text:
                            reds.append(full_link)
                        elif "success" in css_class or "green" in inline_style or "download" in fc_text or "fast" in fc_text:
                            greens.append(full_link)
                        elif "danger" in css_class or "red" in inline_style or "stream" in fc_text or "watch" in fc_text:
                            reds.append(full_link)
                        else:
                            neutrals.append(full_link)

                    if greens:
                        links["Index Link"] = greens[0]
                    elif neutrals:
                        links["Index Link"] = neutrals[0]

                    if reds:
                        links["Quick Link"] = reds[0]
                    elif len(neutrals) > 1:
                        links["Quick Link"] = neutrals[1]
                    elif not reds and len(greens) > 1:
                        links["Quick Link"] = greens[1]

            if not links:
                return "❌ No active mirrors extracted from this GDFlix landing page."

            output = [
                "✨ **GDFlix File Extracted Successfully**",
                f"🎬 **File Name:** `{html.escape(file_name)}`\n",
                "⚡ **Available Mirrors:**"
            ]
            if "Index Link" in links: output.append(f"💎 **Index Link**: {clean_url(links['Index Link'])}")
            if "Quick Link" in links: output.append(f"🚀 **Quick Link**: {clean_url(links['Quick Link'])}")
            
            emojis = {"Instant DL": "📥", "Cloud Download": "☁️", "Pixeldrain DL": "🌀", "Telegram Generate": "🤖", "Direct Server": "🌐"}
            for label, target_url in links.items():
                if label not in ["Index Link", "Quick Link"]:
                    emoji = emojis.get(label, "🔗")
                    output.append(f"{emoji} **{label}**: {clean_url(target_url)}")
                    
            return "\n".join(output)
        except Exception as e:
            return f"❌ Error deeply parsing GDFlix landing page: `{str(e)}`"

def scrape_links(url: str):
    # Route directly to direct landing page parsing if it is already a gdflix URL
    if "gdflix." in url.lower():
        return deep_scrape_gdflix_landing(url)

    # Otherwise fallback seamlessly to original Tollyflix processing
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
        pass  # User might have deleted it manually already
        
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
        "Send me a supported link (e.g., Tollyflix or GDFlix direct link), and I will extract the direct download elements for you."
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 **Help Menu**\n\n"
        "Just send a valid movie/series link directly into the chat.\n\n"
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


# --- URL Scraping & Global Log Handler ---

@app.on_message(filters.private & filters.text & ~filters.command(["start", "help", "ping", "restart", "ban", "unban", "users"]))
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
