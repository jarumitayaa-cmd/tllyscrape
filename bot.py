# File Path: bot.py

import os
import re
import asyncio
import sys
import html
import urllib.parse
import cloudscraper
from curl_cffi import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

# --- Environment Variables & Configuration ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "your_bot_token_here")
API_ID = int(os.getenv("API_ID", "0"))      # Required by Pyrogram
API_HASH = os.getenv("API_HASH", "your_api_hash_here")  # Required by Pyrogram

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

# Initialize Standalone Pyrogram Client
app = Client("scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# --- Regex Architectures for Advanced Extraction ---
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'`>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')

# --- URL Helpers and Deep Bypassing Routines ---
def clean_url(url: str) -> str:
    if not url:
        return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')

def unwrap_url(target_link: str) -> str:
    """Strips out the fastcdn-dl gateway wrapper prefix to isolate pure destination URLs."""
    if not target_link:
        return ""
    if "fastcdn-dl.pages.dev" in target_link.lower():
        parsed = urllib.parse.urlparse(target_link)
        queries = urllib.parse.parse_qs(parsed.query)
        if "url" in queries:
            return urllib.parse.unquote(queries["url"][0])
    return target_link

def extract_gofile_from_mirror(mirror_url, session) -> str:
    """Crawls downstream target platforms to retrieve underlying GoFile targets."""
    try:
        response = session.get(mirror_url, timeout=5)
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
    """Follows location structures and catches variable redirection links in client frames."""
    try:
        response = session.get(target_url, timeout=6, allow_redirects=True)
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
    """Traces deep server architecture routes to unify destination structures."""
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
        response = session.get(target_url, timeout=5, allow_redirects=True)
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

# --- Core Scrapers ---
def scrape_gofile(gofile_url: str) -> str:
    api_url = f"https://gofileby.vercel.app/api/gofile?url={gofile_url.strip()}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "application/json, text/plain, */*"
    }
    try:
        response = requests.get(api_url, headers=headers, timeout=8, impersonate="chrome120")
        if response.status_code != 200:
            return "❌ <b>Error: Gateway node rejected validation parameters.</b>"

        data = response.json()
        if isinstance(data, dict) and "files" in data:
            file_list = data["files"]
        elif isinstance(data, list):
            file_list = data
        elif isinstance(data, dict) and "data" in data and "files" in data["data"]:
            file_list = data["data"]["files"]
        else:
            file_list = [data] if isinstance(data, dict) and ("link" in data or "directLink" in data) else []

        if not file_list:
            return "❌ <b>Error: No active files found within this GoFile index.</b>"

        lines = [
            f"🔗 <b>Original Link:</b> <a href=\"{clean_url(gofile_url)}\">Click Here</a>\n",
            "📂 <b>GoFile Index Extraction Complete</b>\n"
        ]

        for idx, item in enumerate(file_list, 1):
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("fileName") or f"File_{idx}"
            link = item.get("link") or item.get("directLink") or item.get("downloadLink")
            size = item.get("size") or item.get("fileSize") or ""

            if link:
                size_info = f" [Size: {size}]" if size else ""
                lines.append(
                    f"📄 File {idx}: <code>{html.escape(str(name))}</code>{size_info}\n"
                    f"📥 Download Target: <a href=\"{clean_url(link)}\">Click Here to Download</a>\n"
                )
        return "\n".join(lines)
    except:
        try:
            fallback_text = response.text.strip()
            if fallback_text.startswith("http"):
                return (
                    f"🔗 <b>Original Link:</b> <a href=\"{clean_url(gofile_url)}\">Click Here</a>\n\n"
                    f"📂 <b>GoFile Source Resolved</b>\n\n"
                    f"📥 Download Target: <a href=\"{clean_url(fallback_text)}\">Click Here to Download</a>"
                )
        except:
            pass
        return "❌ <b>Error: Connection timed out or unexpected data signature received.</b>"

def extract_gdflix_from_tollyflix(tolly_url: str) -> list:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    resolved_endpoints = []
    try:
        response = bot.get(tolly_url, timeout=8)
        if response.status_code != 200:
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        candidates = []

        matches = soup.find_all(string=re.compile(r"GDLink", re.I))
        for item in matches:
            parent = item.find_parent(["tr", "li", "div"])
            if not parent:
                continue
            anchors = parent.find_all("a", href=True)
            if not anchors and item.parent.name == "a":
                anchors = [item.parent]

            for a in anchors:
                href = a["href"].strip()
                if "/links/" in href:
                    if href not in candidates:
                        candidates.append(href)

        for shortcut_url in candidates:
            try:
                redirect_trace = bot.get(shortcut_url, timeout=6)
                payload = redirect_trace.text + redirect_trace.url
                for history_frame in redirect_trace.history:
                    payload += history_frame.url

                match_a = GDFLIX_STRATEGY_A.search(payload)
                if match_a:
                    target = match_a.group(1)
                    if target not in resolved_endpoints: resolved_endpoints.append(target)
                    continue

                match_raw = GDFLIX_RAW_MATCH.search(payload)
                if match_raw:
                    target = match_raw.group(1).split("\\")[0]
                    if target not in resolved_endpoints: resolved_endpoints.append(target)
                    continue

                if "url=" in payload:
                    match_b = GDFLIX_STRATEGY_B.search(payload)
                    if match_b:
                        target = urllib.parse.unquote(match_b.group(1))
                        if target not in resolved_endpoints: resolved_endpoints.append(target)
                        continue

                match_c = GDFLIX_STRATEGY_C.search(payload)
                if match_c:
                    target = match_c.group(1)
                    if target not in resolved_endpoints: resolved_endpoints.append(target)
                    continue
            except:
                pass
    except:
        pass
    return resolved_endpoints

def scrape_gdflix(url: str) -> dict:
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Upgrade-Insecure-Requests": "1"
    }
    links, fastcloud_url, file_name = {}, None, "Processed File Target"

    with requests.Session(impersonate="chrome120") as session:
        session.headers.update(headers)
        if proxies: session.proxies = proxies

        try:
            response = session.get(url, timeout=8)
            if response.status_code != 200: return None
            soup = BeautifulSoup(response.text, "html.parser")

            for element in soup.find_all(string=NAME_FIELD_MATCH):
                text_content = element.strip()
                if ":" in text_content:
                    parsed_name = text_content.split(":", 1)[1].strip()
                    if parsed_name and parsed_name.lower() != "file information":
                        file_name = parsed_name
                        break
            
            if file_name == "Processed File Target":
                for tag in soup.find_all(["p", "div", "li", "span", "td"]):
                    text = tag.get_text(strip=True)
                    if text.upper().startswith("NAME :") or text.upper().startswith("NAME:"):
                        parsed_name = text.split(":", 1)[1].strip()
                        if parsed_name and parsed_name.lower() != "file information":
                            file_name = parsed_name
                            break

            if file_name == "Processed File Target" and soup.title:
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
                elif "INSTANT DL" in text: 
                    links["Instant DL"] = href
                elif "CLOUD DOWNLOAD" in text: 
                    links["Cloud Download"] = href
                elif "PIXELDRAIN" in text: 
                    links["Pixeldrain DL"] = href
                elif "TELEGRAM" in text or "FILESGRAM" in href.upper():
                    if "t.me/" in href.lower() and "bot" not in href.lower() and "+" not in href.lower():
                        continue
                    links["Telegram Generate"] = href
                elif "DIRECT SERVER" in text: 
                    links["Direct Server"] = href
                elif "FAST CLOUD" in text or "ZIPDISK" in text: 
                    fastcloud_url = href

            if fastcloud_url:
                fc_res = session.get(fastcloud_url, timeout=8)
                if fc_res.status_code == 200:
                    fc_soup = BeautifulSoup(fc_res.text, "html.parser")
                    greens, reds, neutrals = [], [], []
                    for fc_anchor in fc_soup.find_all("a", href=True):
                        fc_href = fc_anchor["href"]
                        fc_text = fc_anchor.get_text(strip=True).lower()
                        if not fc_href or fc_href.startswith("#") or "javascript" in fc_href: continue
                        if any(x in fc_text for x in ["login", "register", "home", "contact", "faq"]): continue
                        full_link = urljoin(fastcloud_url, fc_href)
                        css_class = " ".join(fc_anchor.get("class", [])).lower()
                        inline_style = fc_anchor.get("style", "").lower()
                        
                        if "index" in fc_text: greens.append(full_link)
                        elif "quick" in fc_text: reds.append(full_link)
                        elif "success" in css_class or "green" in inline_style or "download" in fc_text or "fast" in fc_text: greens.append(full_link)
                        elif "danger" in css_class or "red" in inline_style or "stream" in fc_text or "watch" in fc_text: reds.append(full_link)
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
    file_name = scraped_data.get("file_name", "Premium Media File")
    links = scraped_data.get("links", {})
    
    lines = [
        f"🔗 <b>Original Link:</b> <a href=\"{clean_url(bypassed_url)}\">Click Here</a>\n",
        "📦 <b>File Details</b>",
        f"📝 <b>Name:</b> <code>{html.escape(file_name)}</code>\n",
        "🚀 <b>Available Links:</b>"
    ]
    if "GoFile Link" in links: lines.append(f"📂 <b>GoFile Link:</b> <a href=\"{clean_url(links['GoFile Link'])}\">Link</a>")
    if "Instant DL" in links: lines.append(f"⚡ <b>Instant DL:</b> <a href=\"{clean_url(links['Instant DL'])}\">Link</a>")
    if "Index Link" in links: lines.append(f"📁 <b>Index Link:</b> <a href=\"{clean_url(links['Index Link'])}\">Link</a>")
    if "Quick Link" in links: lines.append(f"✨ <b>Quick Link:</b> <a href=\"{clean_url(links['Quick Link'])}\">Link</a>")
    
    for label, target_url in links.items():
        if label not in ["GoFile Link", "Instant DL", "Index Link", "Quick Link"]:
            lines.append(f"🔗 <b>{label}:</b> <a href=\"{clean_url(target_url)}\">Link</a>")
    return "\n".join(lines)

# --- Background Handlers and UI Animators ---
async def progress_text_animator(msg: Message, stop_event: asyncio.Event):
    """Background animation tracker that flashes text frames sequentially."""
    frames = ["◐", "◓", "◑", "◒"]
    idx = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(f"🔍 <b>Processing links {frames[idx]} please wait...</b>", parse_mode=ParseMode.HTML)
            idx = (idx + 1) % len(frames)
            await asyncio.sleep(0.8)
        except asyncio.CancelledError:
            break
        except:
            await asyncio.sleep(0.8)

async def auto_delete_messages(user_msg: Message, bot_msgs: list):
    """Waits for specified delay and safely deletes the user input and bot outputs."""
    await asyncio.sleep(DELETE_DELAY)
    try:
        await user_msg.delete()
    except:
        pass
        
    for b_msg in bot_msgs:
        try:
            await b_msg.delete()
        except:
            pass

# --- Filters & Middlewares ---
def is_banned(_, __, message: Message):
    banned_set = load_ids(BANNED_FILE)
    return message.from_user and message.from_user.id in banned_set

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS

# --- Standard Command Handlers ---
@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    await message.reply_text(
        f"👋 **Hello {message.from_user.first_name}!**\n\n"
        "Send me supported media links (e.g., Tollyflix, GDFlix, GoFile, Multiup), and I will extract the direct download links for you."
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 **Help Menu**\n\n"
        "Just send valid links directly into the chat. You can send up to 20 links at once!\n\n"
        "⚠️ **Note:** To keep the chat clean, generated link results will automatically delete after 5 minutes!\n\n"
        "**Commands:**\n"
        "/start - Start the bot\n"
        "/help - Show this message\n"
        "/ping - Check bot latency"
    )

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 **Pong! Bot is active.**")

# --- Admin Panel Handlers ---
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

# --- Global Activity URL Handler ---
@app.on_message(filters.private & filters.text & ~filters.command(["start", "help", "ping", "restart", "ban", "unban", "users"]), group=-1)
async def URL_handler(client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)
    payload_text = message.text.strip()

    # 📝 Activity logging to administrative channels
    username_field = f"@{user.username}" if user.username else "None"
    log_text = (
        f"📝 **New User Activity Log**\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **Name:** {user.first_name} {user.last_name or ''}\n"
        f"🆔 **User ID:** `{user.id}`\n"
        f"🌐 **Username:** {username_field}\n"
        f"💬 **Message Sent:** `{payload_text}`"
    )
    try:
        await client.send_message(chat_id=LOG_GROUP_ID, text=log_text, disable_web_page_preview=True)
    except Exception as log_err:
        print(f"Log Error: Check admin permissions in group {LOG_GROUP_ID}! {log_err}")

    # Extract target URLs up to mass-limit (20 links)
    extracted_urls = re.findall(r'(https?://[^\s]+)', payload_text)[:20]
    urls = [unwrap_url(u) for u in extracted_urls]
    urls = [u for u in urls if any(x in u.lower() for x in ["gdflix", "tollyflix", "gofile.io", "goflix.sbs", "multiup"])]
    
    if not urls:
        return await message.reply_text("❌ Please send supported links (GDFlix, Tollyflix, GoFile, Multiup).")

    if not client.is_connected:
        return

    # Create status message and start animation task
    status_msg = await message.reply_text("⚡ <b>Initializing bypass parameters...</b>", quote=True, parse_mode=ParseMode.HTML)
    stop_signal = asyncio.Event()
    animation_task = asyncio.create_task(progress_text_animator(status_msg, stop_signal))
    
    compiled_blocks = []
    gate = asyncio.Semaphore(3)

    # Worker running the deep scraping logic in thread pool
    async def worker(url_node: str):
        async with gate:
            if not client.is_connected: return
            url_lower = url_node.lower()

            if "gofile.io" in url_lower:
                res = await asyncio.to_thread(scrape_gofile, url_node)
                if res: compiled_blocks.append(res)
            elif any(domain in url_lower for domain in ["tollyflix.", "tollyflix.one", "tollyflix.com"]):
                inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
                if inner_urls:
                    for inner_url in inner_urls:
                        if not client.is_connected: return
                        unwrapped_inner = unwrap_url(inner_url)
                        if "gdflix.dev" not in unwrapped_inner.lower():
                            compiled_blocks.append(
                                f"🔗 <b>Original Link:</b> <a href=\"{clean_url(unwrapped_inner)}\">Click Here</a>\n"
                                f"⚠️ <b>Alternative Shortener Target:</b> <a href=\"{clean_url(unwrapped_inner)}\">Bypass Manually</a>"
                            )
                        else:
                            data = await asyncio.to_thread(scrape_gdflix, unwrapped_inner)
                            formatted = format_scraper_output(data, unwrapped_inner)
                            if formatted: compiled_blocks.append(formatted)
            elif any(x in url_lower for x in ["gdflix", "goflix.sbs", "multiup"]):
                data = await asyncio.to_thread(scrape_gdflix, url_node)
                formatted = format_scraper_output(data, url_node)
                if formatted: compiled_blocks.append(formatted)

    try:
        await asyncio.gather(*[worker(url) for url in urls])
    finally:
        stop_signal.set()
        animation_task.cancel()
        await asyncio.gather(animation_task, return_exceptions=True)

    if not client.is_connected: 
        return
        
    if not compiled_blocks:
        try: 
            await status_msg.edit_text("❌ <b>Error: Failed to resolve the target destination links.</b>", parse_mode=ParseMode.HTML)
        except: 
            pass
        return

    # Chunking output data to stay safe under Telegram's 4096 character limit per message
    chunks = []
    current_chunk = ""
    notice_text = f"\n\n⏱️ *This message and your links will automatically delete in 5 minutes.*"
    
    for block in compiled_blocks:
        if len(current_chunk) + len(block) + len(notice_text) + 25 > 4000:
            chunks.append(current_chunk)
            current_chunk = block
        else:
            current_chunk = f"{current_chunk}\n\n---\n\n{block}" if current_chunk else block
            
    if current_chunk: 
        chunks.append(current_chunk)

    bot_messages_to_track = []
    try:
        if len(chunks) > 1:
            await status_msg.delete()
            for chunk in chunks:
                if client.is_connected: 
                    final_text = chunk + notice_text
                    out_msg = await message.reply_text(final_text, disable_web_page_preview=True, parse_mode=ParseMode.HTML)
                    bot_messages_to_track.append(out_msg)
        else:
            final_text = chunks[0] + notice_text
            await status_msg.edit_text(final_text, disable_web_page_preview=True, parse_mode=ParseMode.HTML)
            bot_messages_to_track.append(status_msg)
            
        # 🚀 Spin up the counting task to clean up conversation histories cleanly 
        asyncio.create_task(auto_delete_messages(message, bot_messages_to_track))
    except: 
        pass

if __name__ == "__main__":
    print("Bot is starting...")
    app.run()
