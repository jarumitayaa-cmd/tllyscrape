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

# Clean and parse the global scraper proxy
RAW_PROXY = os.getenv("SCRAPER_PROXY", "").strip()
GLOBAL_PROXIES = None
if RAW_PROXY:
    GLOBAL_PROXIES = {"http": RAW_PROXY, "https": RAW_PROXY}

# ============================================
# COMPILED REGULAR EXPRESSIONS
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'`>\\#]+)")
GDFLIX_RAW_MATCH = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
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
        "GoFile Link": "📂", "Direct Server": "💾", "Direct File": "📎"
    }
    emoji = emoji_map.get(label, "📎")
    return f"{emoji} {html.escape(label)}: <a href=\"{clean_url(url)}\">Link</a>"

# ============================================
# RECURSIVE ROUTING & DEEP BYPASS LOGICS
# ============================================
def unwrap_url(target_link: str) -> str:
    if not target_link:
        return ""
    if "fastcdn-dl.pages.dev" in target_link.lower():
        parsed = urllib.parse.urlparse(target_link)
        queries = urllib.parse.parse_qs(parsed.query)
        if "url" in queries:
            return urllib.parse.unquote(queries["url"][0])
    return target_link

def extract_gofile_from_mirror(mirror_url, session) -> str:
    try:
        response = session.get(mirror_url, timeout=8)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = urllib.parse.urljoin(mirror_url, anchor["href"])
                unwrapped = unwrap_url(href)
                if "gofile.io" in unwrapped.lower():
                    return unwrapped
    except:
        pass
    return ""

def trace_busycdn_chain(target_url, session) -> str:
    try:
        response = session.get(target_url, timeout=8, allow_redirects=True)
        final_url = unwrap_url(response.url)
        if response.status_code == 200 and "busycdn" in target_url.lower():
            script_match = re.search(r'(?i)(?:window\.location\.href|const\s+downloadUrl|let\s+link)\s*=\s*[\'"]([^\'"]+)[\'"]', response.text)
            if script_match:
                return script_match.group(1)
            soup = BeautifulSoup(response.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = urllib.parse.urljoin(final_url, anchor["href"])
                text = anchor.get_text(strip=True).upper()
                if "DOWNLOAD" in text or "CLICK HERE" in text or "FSL" in href.upper():
                    if not any(x in href.lower() for x in ["login", "register", "telegram"]):
                        return href
        return final_url
    except:
        return target_url

def resolve_redirect_url(target_url, session) -> str:
    target_url = unwrap_url(target_url)
    
    if "goflix.sbs" in target_url.lower() or "multiup" in target_url.lower():
        gofile_target = extract_gofile_from_mirror(target_url, session)
        if gofile_target:
            return gofile_target

    if "filesgram.xyz" in target_url.lower():
        parsed = urllib.parse.urlparse(target_url)
        queries = urllib.parse.parse_qs(parsed.query)
        bot_id = queries.get("bot", [""])[0]
        start_id = queries.get("start", [""])[0]
        if bot_id and start_id:
            return f"https://t.me/{bot_id}?start={start_id}"

    if "busycdn" in target_url.lower():
        return trace_busycdn_chain(target_url, session)

    try:
        response = session.get(target_url, timeout=8, allow_redirects=True)
        final_url = unwrap_url(response.url)

        if "goflix.sbs" in final_url.lower() or "multiup" in final_url.lower():
            gofile_target = extract_gofile_from_mirror(final_url, session)
            if gofile_target:
                return gofile_target

        if "filesgram.xyz" in final_url.lower():
            parsed = urllib.parse.urlparse(final_url)
            queries = urllib.parse.parse_qs(parsed.query)
            bot_id = queries.get("bot", [""])[0]
            start_id = queries.get("start", [""])[0]
            if bot_id and start_id:
                return f"https://t.me/{bot_id}?start={start_id}"

        if "busycdn" in final_url.lower():
            return trace_busycdn_chain(final_url, session)

        return final_url
    except:
        return target_url

# ============================================
# EXTRACTION ENGINES
# ============================================
def extract_gdflix_from_tollyflix(tolly_url: str) -> tuple:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    if RAW_PROXY:
        bot.proxies = {"http": RAW_PROXY, "https": RAW_PROXY}
        
    resolved_pairs = []
    page_title = "Media File"
    try:
        response = bot.get(tolly_url, timeout=12)
        if response.status_code != 200: return page_title, []
        soup = BeautifulSoup(response.text, "html.parser")
        
        if soup.title:
            page_title = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

        matches = soup.find_all(string=re.compile(r"GDLink", re.I))
        for item in matches:
            label = item.strip()
            parent = item.find_parent(["tr", "li", "div"])
            if not parent: continue
            anchors = parent.find_all("a", href=True)
            if not anchors and item.parent.name == "a": anchors = [item.parent]
            for a in anchors:
                href = a["href"].strip()
                if "/links/" in href:
                    try:
                        redirect_trace = bot.get(href, timeout=8)
                        payload = redirect_trace.text + redirect_trace.url
                        for history_frame in redirect_trace.history: payload += history_frame.url

                        found_url = None
                        for strat in [GDFLIX_STRATEGY_A, GDFLIX_RAW_MATCH]:
                            m = strat.search(payload)
                            if m:
                                found_url = m.group(1).split("\\")[0]
                                break
                        else:
                            m_b = GDFLIPS_STRATEGY_B.search(payload) if 'GDFLIPS_STRATEGY_B' in globals() else GDFLIX_STRATEGY_B.search(payload)
                            if m_b: found_url = urllib.parse.unquote(m_b.group(1))
                            else:
                                m_c = GDFLIX_STRATEGY_C.search(payload)
                                if m_c: found_url = m_c.group(1)

                        if found_url:
                            unwrapped_target = unwrap_url(found_url)
                            if "gdflix.dev" in unwrapped_target.lower():
                                if (label, unwrapped_target) not in resolved_pairs:
                                    resolved_pairs.append((label, unwrapped_target))
                    except:
                        if (label, "ERROR") not in resolved_pairs: resolved_pairs.append((label, "ERROR"))
    except: pass
    return page_title, resolved_pairs

def scrape_gdflix(url: str) -> dict:
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Upgrade-Insecure-Requests": "1"
    }
    links, fastcloud_url, file_name = {}, None, "Media File"

    with requests.Session(impersonate="chrome120") as session:
        session.headers.update(headers)
        if GLOBAL_PROXIES: 
            session.proxies = GLOBAL_PROXIES
        try:
            response = session.get(url, timeout=12)
            if response.status_code != 200: return None
            soup = BeautifulSoup(response.text, "html.parser")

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
                
                href = unwrap_url(href)
                
                if "GOFILE.IO" in href.upper():
                    links["GoFile Link"] = href
                elif "GOFILE" in text or "MULTIUP" in text or "GOFLIX" in href.upper() or "MULTIUP" in href.upper():
                    links["GoFile Link"] = href
                elif "INSTANT DL" in text: links["Instant DL"] = href
                elif "CLOUD DOWNLOAD" in text: links["Cloud Download"] = href
                elif "PIXELDRAIN" in text: links["Pixeldrain DL"] = href
                elif "TELEGRAM" in text or "FILESGRAM" in href.upper():
                    if "t.me/" in href.lower() and "bot" not in href.lower() and "+" not in href.lower():
                        continue
                    links["Telegram Generate"] = href
                elif "DIRECT SERVER" in text: links["Direct Server"] = href
                elif "FAST CLOUD" in text or "ZIPDISK" in text: fastcloud_url = href

            if fastcloud_url:
                fc_res = session.get(fastcloud_url, timeout=10)
                if fc_res.status_code == 200:
                    fc_soup = BeautifulSoup(fc_res.text, "html.parser")
                    greens, reds, neutrals = [], [], []
                    for fc_anchor in fc_soup.find_all("a", href=True):
                        fc_href = fc_anchor["href"]
                        fc_text = fc_anchor.get_text(strip=True).lower()
                        if not fc_href or fc_href.startswith("#") or "javascript" in fc_href: continue
                        if any(x in fc_text for x in ["login", "register", "home", "contact", "faq"]): continue
                        full_link = urljoin(fastcloud_url, fc_href)
                        css = " ".join(fc_anchor.get("class", [])).lower()
                        style = fc_anchor.get("style", "").lower()
                        
                        if "index" in fc_text: greens.append(full_link)
                        elif "quick" in fc_text: reds.append(full_link)
                        elif "success" in css or "green" in style or "download" in fc_text or "fast" in fc_text: greens.append(full_link)
                        elif "danger" in css or "red" in style or "stream" in fc_text or "watch" in fc_text: reds.append(full_link)
                        else: neutrals.append(full_link)
                        
                    if greens: links["Index Link"] = greens[0]
                    elif neutrals: links["Index Link"] = neutrals[0]
                    if reds: links["Quick Link"] = reds[0]
                    elif len(neutrals) > 1: links["Quick Link"] = neutrals[1]
                    elif not reds and len(greens) > 1: links["Quick Link"] = greens[1]

            redirected_links = {}
            for label, raw_target in links.items():
                redirected_links[label] = resolve_redirect_url(raw_target, session)

            return {"file_name": file_name, "links": redirected_links}
        except: return None

def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"): return ""
    lines = [format_original_link(bypassed_url), "", "📁 <b>File Information</b>", format_file_name(scraped_data.get("file_name", "Media File")), "", format_mirror_header(len(scraped_data.get("links", {}))), ""]
    priority = ["GoFile Link", "Instant DL", "Index Link", "Quick Link"]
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
        "Welcome to the Master Scraper Bot. Send me your Tollyflix or GDFlix links, and I will clean/bypass them right up!\n\n"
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
        "• <b>i/p:</b> Drop a Tollyflix link directly.\n"
        "• <b>o/p:</b> Outputs copyable raw GDFlix links.\n\n"
        "2️⃣ <b>Premium Multi-Bypass</b>\n"
        "• <b>i/p:</b> Use <code>/tf</code> followed by any Tollyflix link.\n"
        "• <b>o/p:</b> Extracts the GDFlix links <b>and</b> automatically unlocks all available download mirrors.\n\n"
        "3️⃣ <b>Instant Cloud Bypass</b>\n"
        "• <b>i/p:</b> Drop a direct <b>GDFlix</b> link.\n"
        "• <b>o/p:</b> Bypasses the landing page to deliver mirror links.\n\n"
        "--- \n"
        "⏱️ <i>Note: All processed links auto-delete in 5 minutes.</i>"
    )
    await message.reply_text(guide_text)

# ============================================
# ADMIN CONTROL ENDPOINTS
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
        except: failed += 1
    await status.edit_text(f"📢 <b>Broadcast Complete!</b>\n\n✅ Delivered: <code>{success}</code>\n❌ Failed/Blocked: <code>{failed}</code>")

# ============================================
# MAIN EXCLUSIVE PARSING ROUTER
# ============================================
@app.on_message((filters.command(["scrape", "tf"]) | filters.text) & filters.private)
async def master_processing_node(client: Client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)

    is_tf_cmd = message.command and message.command[0] == "tf"
    payload = message.text.split(None, 1)[1] if message.command else message.text

    extracted_urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    urls = [unwrap_url(u) for u in extracted_urls]
    
    if not urls:
        if message.command: await message.reply_text("❌ Please provide a valid link.")
        return

    log_text = (
        f"📝 <b>User Request Dispatched</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {user.first_name}\n🆔 <b>ID:</b> <code>{user.id}</code>\n"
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

        if any(d in url_lower for d in ["tollyflix.", "tollyflix.one", "tollyflix.com", "tollyflix.pro"]):
            movie_title, resolved_pairs = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            
            if not resolved_pairs:
                result_text = f"❌ <b>Failed to parse any links from:</b> <code>{clean_url(url_node)}</code>"
            elif is_tf_cmd:
                sub_results = []
                for label, target in resolved_pairs:
                    if target == "ERROR" or "gdflix.dev" not in target.lower():
                        sub_results.append(f"🔹 <b>{html.escape(label)}</b>\n❌ *Error bypassing link*")
                    else:
                        data = await asyncio.to_thread(scrape_gdflix, target)
                        bypass_res = format_scraper_output(data, target)
                        if bypass_res:
                            sub_results.append(f"🔹 <b>{html.escape(label)}</b>\n{bypass_res}")
                result_text = "\n\n====================\n\n".join(sub_results) if sub_results else None
            else:
                lines = [f"📂 <b>Found {len(resolved_pairs)} links. Extracting targets...</b>", ""]
                for label, target in resolved_pairs:
                    if target == "ERROR" or "gdflix.dev" not in target.lower():
                        lines.append(f"🔹 {html.escape(label)}\n❌ *Error bypassing link*\n")
                    else:
                        lines.append(f"🔹 {html.escape(label)}\n🔗 {clean_url(target)}\n")
                result_text = "\n".join(lines)

        elif "gdflix" in url_lower:
            data = await asyncio.to_thread(scrape_gdflix, url_node)
            if data and data.get("links"):
                result_text = format_scraper_output(data, url_node)
            else:
                result_text = f"❌ <b>Error:</b> Could not resolve direct mirrors for this link. Check proxy validation."

        else:
            result_text = f"🔗 <b>Original:</b> <code>{clean_url(url_node)}</code>\n\n⚠️ <i>Domain not targeted by current build.</i>"

        if result_text:
            results.append(result_text)

    try: await status_msg.delete()
    except: pass

    if not results:
        await message.reply_text("❌ <b>Error extraction loop terminated empty.</b>")
        return

    for final_output in results:
        final_output += f"\n\n⏱️ *This message and your link will automatically delete in 5 minutes.*"
        out_msg = await message.reply_text(final_output, disable_web_page_preview=True)
        asyncio.create_task(auto_delete_messages(message, out_msg))

# ============================================
# SYSTEM INVOCATION
# ============================================
if __name__ == "__main__":
    print("Core Bot Engine Initialized (GDFlix / Tollyflix Mode)...")
    app.run()
