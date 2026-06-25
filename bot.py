import os
import re
import asyncio
import sys
import html
import time
import urllib.parse
import cloudscraper
from curl_cffi import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

# ============================================
# CONFIGURATION & SECURITY CONSTANTS
# ============================================
BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH")

ADMIN_IDS = {2126626977, 1856765089}
LOG_GROUP_ID = -1003846600411
DELETE_DELAY = 300  # 5 minutes

USERS_FILE = "users.txt"
BANNED_FILE = "banned.txt"

# ============================================
# COMPILED REGULAR EXPRESSIONS
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://[^&"\'\\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort.com|api.minifyurls.com)[^\s\"'>\\#]+)")
GDFLIX_RAW_MATCH = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'>\#]+)")
NAME_FIELD_MATCH = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')

# ============================================
# PERSISTENT STORAGE HELPERS
# ============================================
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

# ============================================
# HTML FORMATTING UTILITIES
# ============================================
def clean_url(url: str) -> str:
    if not url:
        return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')

def format_original_link(url: str) -> str:
    return f"🔗 <b>Original Link:</b> <code>{clean_url(url)}</code>"

def format_file_name(name: str) -> str:
    return f"📄 <b>File:</b> <code>{html.escape(name)}</code>"

def format_mirror_header(count: int) -> str:
    return f"📥 <b>Available Download Mirrors:</b>"

def format_download_link(label: str, url: str) -> str:
    emoji_map = {
        "Instant DL": "⚡", "Index Link": "📑", "Quick Link": "🚀",
        "Cloud Download": "☁️", "Pixeldrain DL": "📦", "Telegram Generate": "✈️",
        "Gofile / Multiup": "🔄", "Direct Server": "💾", "FSL Server": "🔹",
        "ZipDisk Server": "💿", "PixelServer": "🖼️", "Buzz Server": "🐝",
        "Telegram File": "📱", "Direct File": "📎", "Download Mirror": "📥"
    }
    emoji = emoji_map.get(label, "📎")
    return f"{emoji} {html.escape(label)}: <a href=\"{clean_url(url)}\">Link</a>"

# ============================================
# CRAWLER ENGINES (THREAD SAFE)
# ============================================
def extract_gdflix_from_tollyflix(tolly_url: str) -> tuple:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    resolved_endpoints = []
    page_title = "Media File"
    try:
        response = bot.get(tolly_url, timeout=12)
        if response.status_code != 200: return page_title, []
        soup = BeautifulSoup(response.text, "html.parser")
        
        if soup.title:
            page_title = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

        candidates = []
        matches = soup.find_all(string=re.compile(r"GDLink", re.I))
        for item in matches:
            parent = item.find_parent(["tr", "li", "div"])
            if not parent: continue
            anchors = parent.find_all("a", href=True)
            if not anchors and item.parent.name == "a": anchors = [item.parent]
            for a in anchors:
                href = a["href"].strip()
                if "/links/" in href and href not in candidates: candidates.append(href)

        for shortcut_url in candidates:
            try:
                redirect_trace = bot.get(shortcut_url, timeout=8)
                payload = redirect_trace.text + redirect_trace.url
                for history_frame in redirect_trace.history: payload += history_frame.url

                for strat in [GDFLIX_STRATEGY_A, GDFLIX_RAW_MATCH]:
                    m = strat.search(payload)
                    if m:
                        target = m.group(1).split("\\")[0]
                        if target not in resolved_endpoints: resolved_endpoints.append(target)
                        break
                else:
                    m_b = GDFLIX_STRATEGY_B.search(payload)
                    if m_b:
                        target = urllib.parse.unquote(m_b.group(1))
                        if target not in resolved_endpoints: resolved_endpoints.append(target)
                        continue
                    m_c = GDFLIX_STRATEGY_C.search(payload)
                    if m_c:
                        target = m_c.group(1)
                        if target not in resolved_endpoints: resolved_endpoints.append(target)
            except: pass
    except: pass
    return page_title, resolved_endpoints

def scrape_gdflix(url: str) -> dict:
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    headers = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9", "Upgrade-Insecure-Requests": "1"}
    links, fastcloud_url, file_name = {}, None, "Media File"

    # Engine 1: Cloudscraper (Bypasses Cloudflare Javascript/IUAM challenges safely)
    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    if proxies: scraper.proxies = proxies
    
    html_content = ""
    try:
        response = scraper.get(url, headers=headers, timeout=12)
        if response.status_code == 200:
            html_content = response.text
    except:
        pass

    # Engine 2 Fallback: curl_cffi TLS impersonation
    if not html_content:
        with requests.Session(impersonate="chrome120") as session:
            session.headers.update(headers)
            if proxies: session.proxies = proxies
            try:
                response = session.get(url, timeout=12)
                if response.status_code == 200:
                    html_content = response.text
            except:
                return None

    if not html_content:
        return None

    try:
        soup = BeautifulSoup(html_content, "html.parser")

        for element in soup.find_all(string=NAME_FIELD_MATCH):
            text_content = element.strip()
            if ":" in text_content:
                parsed_name = text_content.split(":", 1)[1].strip()
                if parsed_name and parsed_name.lower() != "file information":
                    file_name = parsed_name
                    break
        if file_name == "Media File":
            for tag in soup.find_all(["p", "div", "li", "span", "td"]):
                text = tag.get_text(strip=True)
                if text.upper().startswith("NAME :") or text.upper().startswith("NAME:"):
                    file_name = text.split(":", 1)[1].strip()
                    break
        if file_name == "Media File" and soup.title:
            file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

        for anchor in soup.find_all("a", href=True):
            href = urljoin(url, anchor["href"])
            text = anchor.get_text(strip=True).upper()
            if not anchor["href"] or anchor["href"].startswith("#") or "javascript" in anchor["href"]: continue
            
            # Robust flexible substring matching to withstand text variations
            if "INSTANT" in text: links["Instant DL"] = href
            elif "CLOUD" in text or "DRIVE" in text: links["Cloud Download"] = href
            elif "PIXELDRAIN" in text: links["Pixeldrain DL"] = href
            elif "TELEGRAM" in text: links["Telegram Generate"] = href
            elif "GOFILE" in text or "MULTIUP" in text: links["Gofile / Multiup"] = href
            elif "DIRECT SERVER" in text or "DIRECT LINK" in text: links["Direct Server"] = href
            elif "FAST CLOUD" in text or "ZIPDISK" in text or "FASTCLOUD" in text: fastcloud_url = href
            elif "DOWNLOAD" in text or "MIRROR" in text:
                if "Download Mirror" not in links: links["Download Mirror"] = href

        if fastcloud_url:
            # Reuses scraper session to hold cloudflare clearance tokens
            try:
                fc_res = scraper.get(fastcloud_url, timeout=10)
                if fc_res.status_code == 200:
                    fc_soup = BeautifulSoup(fc_res.text, "html.parser")
                    greens, reds, neutrals = [], [], []
                    for fc_anchor in fc_soup.find_all("a", href=True):
                        fc_href = fc_anchor["href"]
                        fc_text = fc_anchor.get_text(strip=True).lower()
                        if not fc_href or fc_href.startswith("#") or "javascript" in fc_href: continue
                        if any(x in fc_text for x in ["login", "register", "home"]): continue
                        full_link = urljoin(fastcloud_url, fc_href)
                        css = " ".join(fc_anchor.get("class", [])).lower()
                        style = fc_anchor.get("style", "").lower()
                        if "index" in fc_text or "success" in css or "green" in style: greens.append(full_link)
                        elif "quick" in fc_text or "danger" in css or "red" in style: reds.append(full_link)
                        else: neutrals.append(full_link)
                    if greens: links["Index Link"] = greens[0]
                    elif neutrals: links["Index Link"] = neutrals[0]
                    if reds: links["Quick Link"] = reds[0]
                    elif len(neutrals) > 1: links["Quick Link"] = neutrals[1]
            except: pass
            
        return {"file_name": file_name, "links": links}
    except: return None

def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"): return ""
    lines = [format_original_link(bypassed_url), "", "📁 <b>File Information</b>", format_file_name(scraped_data.get("file_name", "Media File")), "", format_mirror_header(len(scraped_data.get("links", {}))), ""]
    priority = ["Instant DL", "Index Link", "Quick Link", "Download Mirror"]
    for key in priority:
        if key in scraped_data["links"]: lines.append(format_download_link(key, scraped_data["links"][key]))
    for label, target_url in scraped_data["links"].items():
        if label not in priority: lines.append(format_download_link(label, target_url))
    return "\n".join(lines)

# ============================================
# BACKGROUND DISPATCH SYSTEM
# ============================================
async def auto_delete_messages(user_msg: Message, bot_msg: Message):
    await asyncio.sleep(DELETE_DELAY)
    try: await user_msg.delete()
    except: pass
    try: await bot_msg.delete()
    except: pass

# Initialize Client
app = Client("master_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# ============================================
# INTERCEPT FILTERS
# ============================================
def is_banned(_, __, message: Message):
    return message.from_user and message.from_user.id in load_ids(BANNED_FILE)

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS

# ============================================
# GENERAL SYSTEM HANDLERS
# ============================================
@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    welcome_text = (
        f"👋 <b>Hello {message.from_user.first_name}!</b>\n\n"
        "Welcome to the Master Scraper Bot. Send me your Tollyflix or GDFlix links, and I will clear/bypass them right up!\n\n"
        "📢 <b>Stay Updated:</b>\n"
        "Please join our updates channels to keep using the bot:\n"
        "👉 @S95Hub\n"
        "👉 @Nachannel4"
    )
    await message.reply_text(welcome_text)

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    guide_text = (
        "📖 <b>Bot Usage Guide</b>\n\n"
        "1️⃣ <b>Direct Scrape</b>\n"
        "• <b>i/p:</b> Drop a Tollyflix link directly or use <code>/scrape</code>.\n"
        "• <b>o/p:</b> Extracts the movie title and outputs clean, copyable raw GDFlix destination links.\n\n"
        "2️⃣ <b>Premium Multi-Bypass</b>\n"
        "• <b>i/p:</b> Use <code>/tf</code> followed by any Tollyflix link.\n"
        "• <b>o/p:</b> Extracts the GDFlix links <b>and</b> automatically unlocks all available download mirrors as clean hyperlinks.\n\n"
        "3️⃣ <b>Instant Cloud Bypass</b>\n"
        "• <b>i/p:</b> Drop a direct <b>GDFlix</b> link.\n"
        "• <b>o/p:</b> Instantly bypasses the landing page to deliver the final file name and clickable mirror links.\n\n"
        "--- \n"
        "⏱️ <i>Note: All processed links auto-delete in 5 minutes for privacy and server safety.</i>"
    )
    await message.reply_text(guide_text)

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 <b>Pong! System is running at optimal speeds.</b>")

# ============================================
# ADMIN BROADCAST & COMMANDS
# ============================================
@app.on_message(filters.command("restart") & filters.private & filters.create(is_admin))
async def restart_cmd(client, message: Message):
    await message.reply_text("🔄 <b>Rebooting core engines...</b>")
    os.execl(sys.executable, sys.executable, *sys.argv)

@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2: return await message.reply_text("❌ Usage: <code>/ban user_id</code>")
    try:
        uid = int(message.command[1])
        save_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> blacklisted successfully.")
    except: await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2: return await message.reply_text("❌ Usage: <code>/unban user_id</code>")
    try:
        uid = int(message.command[1])
        remove_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> whitelisted.")
    except: await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    users, banned = load_ids(USERS_FILE), load_ids(BANNED_FILE)
    if not users: return await message.reply_text("📊 <b>Database is empty.</b>")
    res = f"📊 <b>System Overview</b>\n👥 Total Users: <code>{len(users)}</code>\n🚫 Total Banned: <code>{len(banned)}</code>\n\n📋 <b>User Log List:</b>\n"
    for idx, uid in enumerate(users, 1):
        res += f"{idx}. <code>{uid}</code>{ ' [BANNED]' if uid in banned else ''}\n"
    await message.reply_text(res)

@app.on_message(filters.command("broadcast") & filters.private & filters.create(is_admin))
async def broadcast_cmd(client: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("❌ Please reply to a message or asset to broadcast it.")
    
    all_users = load_ids(USERS_FILE)
    status = await message.reply_text(f"📢 <b>Initializing broadcast to {len(all_users)} users...</b>")
    success, failed = 0, 0
    
    for uid in all_users:
        try:
            await message.reply_to_message.copy(chat_id=uid)
            success += 1
            await asyncio.sleep(0.2)
        except:
            failed += 1
            
    await status.edit_text(f"📢 <b>Broadcast Complete!</b>\n\n✅ Delivered: <code>{success}</code>\n❌ Failed/Blocked: <code>{failed}</code>")

# ============================================
# MASTER UNIFIED CRAWLER HANDLER
# ============================================
@app.on_message((filters.command(["scrape", "tf"]) | filters.text) & filters.private)
async def master_processing_node(client: Client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)

    is_tf_cmd = message.command and message.command[0] == "tf"
    payload = message.text.split(None, 1)[1] if message.command else message.text

    urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    if not urls:
        if message.command: await message.reply_text("❌ Please provide a valid link.")
        return

    log_text = (
        f"📝 <b>User Request Dispatched</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {user.first_name}\n🆔 <b>ID:</b> <code>{user.id}</code>\n"
        f"🌐 <b>Username:</b> @{user.username if user.username else 'None'}\n"
        f"⚙️ <b>Command Mode:</b> {'/tf premium' if is_tf_cmd else 'Direct Paste/Scrape'}\n"
        f"💬 <b>Input payload:</b>\n<code>{payload}</code>"
    )
    try: await client.send_message(chat_id=LOG_GROUP_ID, text=log_text, disable_web_page_preview=True)
    except: pass

    status_msg = await message.reply_text("🔍 <b>Processing links, please hold...</b>")
    results = []

    for idx, url_node in enumerate(urls, 1):
        url_lower = url_node.lower()
        result_text = None

        # 1. TOLLYFLIX DOMAINS
        if any(d in url_lower for d in ["tollyflix.", "tollyflix.one", "tollyflix.com"]):
            movie_title, inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            
            if not inner_urls:
                result_text = f"❌ <b>Failed to parse any GDLinks from:</b> <code>{clean_url(url_node)}</code>"
            elif is_tf_cmd:
                sub_results = []
                for inner_url in inner_urls:
                    if "gdflix.dev" in inner_url.lower():
                        data = await asyncio.to_thread(scrape_gdflix, inner_url)
                        bypass_res = format_scraper_output(data, inner_url)
                        if bypass_res: sub_results.append(bypass_res)
                    else:
                        sub_results.append(f"🔗 <b>Original:</b> <code>{clean_url(inner_url)}</code>\n\n🔹 <code>{clean_url(inner_url)}</code>")
                result_text = "\n\n====================\n\n".join(sub_results) if sub_results else None
            else:
                lines = [f"🎬 <b>{html.escape(movie_title)}</b>", "", "📂 <b>Extracted Raw GDLinks:</b>"]
                for i_url in inner_urls: 
                    lines.append(f"🔹 <code>{clean_url(i_url)}</code>")
                result_text = "\n".join(lines)

        # 2. GDFLIX DIRECT LINK BYPASS
        elif "gdflix" in url_lower:
            data = await asyncio.to_thread(scrape_gdflix, url_node)
            result_text = format_scraper_output(data, url_node)

        # 3. UNSUPPORTED SITES FILTER
        else:
            result_text = f"{format_original_link(url_node)}\n\n⚠️ <i>Unsupported domain node framework. Only Tollyflix and GDFlix are processed.</i>"

        if result_text:
            results.append(result_text)

    try: await status_msg.delete()
    except: pass

    if not results:
        await message.reply_text("❌ <b>Error extraction loop terminated empty.</b>")
        return

    for final_output in results:
        final_output += f"\n\n⏱️ <i>This prompt and response will auto-delete in 5 minutes.</i>"
        
        if len(final_output) > 4096:
            chunks = [final_output[i:i+4096] for i in range(0, len(final_output), 4096)]
            for chunk in chunks:
                out_msg = await message.reply_text(chunk, disable_web_page_preview=True)
                asyncio.create_task(auto_delete_messages(message, out_msg))
        else:
            out_msg = await message.reply_text(final_output, disable_web_page_preview=True)
            asyncio.create_task(auto_delete_messages(message, out_msg))

# ============================================
# SYSTEM INVOCATION
# ============================================
if __name__ == "__main__":
    print("Core Bot Engine Initialized Successfully...")
    app.run()
