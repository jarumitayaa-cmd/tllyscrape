import os
import re
import asyncio
import sys
import html
import time
import urllib.parse
import cloudscraper
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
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
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix[^\s\"'&>]+/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://[^&"\'\\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://[a-z0-9.]+gdflix[a-z0-9.]*/file/[^\s\"'>\#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')
KEY_MATCH         = re.compile(r'"key"\s*,\s*"(.*?)"')
WORKER_URL_MATCH  = re.compile(r"(?:let\s+)?worker_url\s*=\s*['\"]([^'\"]+)['\"]")
INSTANT_CDN_MATCH = re.compile(r"https://[a-z0-9.\-]+(?:zencloud|xtrocdn|fastdl)[a-z0-9.\-]*/(?:api|dl)[^\s\"'<>]*")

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
    return f"📥 <b>Available Download Mirrors ({count}):</b>"

def format_download_link(label: str, url: str) -> str:
    emoji_map = {
        "Instant DL":       "⚡",
        "Direct DL":        "⚡",
        "Index Link":       "📑",
        "Quick Link":       "🚀",
        "Cloud Download":   "☁️",
        "Pixeldrain DL":    "📦",
        "Telegram Generate":"✈️",
        "Gofile / Multiup": "🔄",
        "Direct Server":    "💾",
        "FSL Server":       "🔹",
        "ZipDisk Server":   "💿",
        "PixelServer":      "🖼️",
        "Buzz Server":      "🐝",
        "Telegram File":    "📱",
        "Direct File":      "📎",
        "Download Mirror":  "📥",
    }
    emoji = emoji_map.get(label, "📎")
    return f"{emoji} {html.escape(label)}: <a href=\"{clean_url(url)}\">Link</a>"

# ============================================
# GDFLIX BYPASS ENGINE
# ============================================
def _gdflix_fetch_html(url: str) -> tuple:
    """
    Returns (html_text, response_object, session) using cloudscraper first,
    falling back to curl_cffi. Also resolves any redirect on the URL.
    """
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies   = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    base_headers = {
        "Accept":                  "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language":         "en-US,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
    }

    # ── Engine 1: cloudscraper ──────────────────────────────────────────────
    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )
    if proxies:
        scraper.proxies = proxies
    try:
        resp = scraper.get(url, headers=base_headers, timeout=15, allow_redirects=True)
        if resp.status_code == 200 and len(resp.text) > 500:
            return resp.text, resp, scraper, "cloudscraper"
    except Exception:
        pass

    # ── Engine 2: curl_cffi TLS impersonation ───────────────────────────────
    try:
        session = cffi_requests.Session(impersonate="chrome120")
        session.headers.update(base_headers)
        if proxies:
            session.proxies = proxies
        resp = session.get(url, timeout=15, allow_redirects=True)
        if resp.status_code == 200:
            return resp.text, resp, session, "cffi"
    except Exception:
        pass

    return None, None, None, None


def _gdflix_instant_dl_bypass(inst_href: str, page_url: str, session, engine: str) -> str:
    """
    Follow the 'Instant DL' button to the CDN API and return the direct file URL.
    Strategy:
      1. GET the instant-dl page  →  look for ?keys= or /api POST endpoint
      2. POST to the CDN /api with the extracted key
      3. Return the JSON['url'] field
    """
    try:
        raw = urlparse(inst_href)

        # Some pages embed the CDN endpoint directly in the href query
        # e.g. https://xtrocdn.zencloud.lol/api?keys=XXXXX
        cdn_api_match = INSTANT_CDN_MATCH.search(inst_href)
        if cdn_api_match:
            api_endpoint = cdn_api_match.group(0)
            if engine == "cloudscraper":
                r = session.get(api_endpoint, timeout=10)
            else:
                r = session.get(api_endpoint, timeout=10)
            data = r.json()
            return data.get("url") or data.get("link") or ""

        # Navigate the instant-dl page to get the CDN key
        if engine == "cloudscraper":
            r = session.get(inst_href, headers={"Referer": page_url}, timeout=12)
        else:
            r = session.get(inst_href, timeout=12)

        if r.status_code != 200:
            return ""

        # Extract key from URL query string
        parsed = urlparse(r.url)
        qs = urllib.parse.parse_qs(parsed.query)
        key = qs.get("keys", qs.get("key", [None]))[0]

        # Extract key from page JS if not in URL
        if not key:
            key_m = re.search(r'["\']keys["\']\s*[,:]?\s*["\']([A-Za-z0-9+/=_\-]{10,})["\']', r.text)
            if key_m:
                key = key_m.group(1)

        if not key:
            # Last resort: find any CDN POST API in the page HTML
            api_m = INSTANT_CDN_MATCH.search(r.text)
            if api_m:
                direct_r = session.get(api_m.group(0), timeout=10)
                data = direct_r.json()
                return data.get("url") or data.get("link") or ""
            return ""

        # Derive the CDN API base from what's in the page or use known endpoint
        cdn_base = None
        cdn_m = re.search(r'(https://[a-z0-9.\-]+(?:zencloud|xtrocdn|fastdl)[a-z0-9.\-]*/api)', r.text)
        if cdn_m:
            cdn_base = cdn_m.group(1)
        else:
            cdn_base = "https://xtrocdn.zencloud.lol/api"

        post_r = session.post(cdn_base, data={"keys": key}, timeout=10)
        data   = post_r.json()
        return data.get("url") or data.get("link") or ""

    except Exception:
        return ""


def _gdflix_direct_dl_bypass(page_url: str, page_html: str, page_resp, session, engine: str) -> str:
    """
    Use the 'Direct Download' button (action=direct POST) strategy.
    Extracts the hidden `key` from page JS, POSTs multipart form data,
    then follows the worker_url to get the final CDN link.
    """
    try:
        # ── Step 1: extract hidden key ──────────────────────────────────────
        key = None
        key_m = KEY_MATCH.search(page_html)
        if key_m:
            key = key_m.group(1)
        if not key:
            # Broader fallback patterns used by different GDFlix versions
            for pattern in [
                r'var\s+key\s*=\s*["\']([^"\']{8,})["\']',
                r'name=["\']key["\']\s+value=["\']([^"\']{8,})["\']',
                r'"action"\s*,\s*"direct".*?"key"\s*,\s*"([^"]{8,})"',
            ]:
                m = re.search(pattern, page_html, re.DOTALL)
                if m:
                    key = m.group(1)
                    break

        if not key:
            return ""

        parsed = urlparse(page_url)
        host   = parsed.hostname  # used as x-token header

        # ── Step 2: POST action=direct ──────────────────────────────────────
        boundary = "----WebKitFormBoundaryi3pOrWU7hGYfwwL4"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="action"\r\n\r\ndirect\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="key"\r\n\r\n{key}\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="action_token"\r\n\r\n\r\n'
            f"--{boundary}--\r\n"
        )
        post_headers = {
            "Content-Type":  f"multipart/form-data; boundary={boundary}",
            "User-Agent":    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "x-token":       host,
            "Referer":       page_url,
            "Origin":        f"{parsed.scheme}://{host}",
        }

        cookies = page_resp.cookies if page_resp else {}

        if engine == "cloudscraper":
            post_r = session.post(page_url, headers=post_headers, data=body, cookies=cookies, timeout=15)
        else:
            post_r = session.post(page_url, headers=post_headers, data=body, timeout=15)

        try:
            json_data = post_r.json()
        except Exception:
            return ""

        redirect_url = json_data.get("url") or json_data.get("link") or ""
        if not redirect_url:
            return ""

        # ── Step 3: follow redirect to worker/CDN page ──────────────────────
        if engine == "cloudscraper":
            worker_r = session.get(redirect_url, timeout=12)
        else:
            worker_r = session.get(redirect_url, timeout=12)

        # Direct file URL returned immediately
        final_ct = worker_r.headers.get("Content-Type", "")
        if any(x in final_ct for x in ["video", "octet-stream", "application/zip", "application/x-rar"]):
            return worker_r.url

        # Extract worker_url JS variable from page
        wm = WORKER_URL_MATCH.search(worker_r.text)
        if wm:
            return wm.group(1)

        # Fallback: any media file link in the page
        media_m = re.search(
            r'(https?://[^\s<"\']+\.(?:mkv|mp4|avi|zip|rar|7z)(?:[^\s<"\']*)?)',
            worker_r.text
        )
        if media_m:
            return media_m.group(1)

        return ""

    except Exception:
        return ""


def scrape_gdflix(url: str) -> dict:
    """
    Full GDFlix bypass. Returns dict with file_name and links{}.
    Priority chain:
      1. Instant DL → CDN /api POST
      2. Direct DL  → action=direct multipart POST → worker_url
      3. All other anchor mirrors (Cloud, Pixeldrain, etc.)
    """
    html_text, resp, session, engine = _gdflix_fetch_html(url)
    if not html_text:
        return None

    soup      = BeautifulSoup(html_text, "html.parser")
    file_name = "Media File"
    links     = {}
    fastcloud_url = None

    # ── Extract file name ───────────────────────────────────────────────────
    for element in soup.find_all(string=NAME_FIELD_MATCH):
        text_content = element.strip()
        if ":" in text_content:
            parsed_name = text_content.split(":", 1)[1].strip()
            if parsed_name and parsed_name.lower() not in ("file information", ""):
                file_name = parsed_name
                break
    if file_name == "Media File":
        for tag in soup.find_all(["p", "div", "li", "span", "td"]):
            text = tag.get_text(strip=True)
            if re.match(r'(?i)name\s*:', text):
                file_name = text.split(":", 1)[1].strip()
                break
    if file_name == "Media File" and soup.title:
        file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

    # ── Collect all anchor links ────────────────────────────────────────────
    for anchor in soup.find_all("a", href=True):
        raw_href = anchor["href"].strip()
        if not raw_href or raw_href.startswith("#") or "javascript" in raw_href.lower():
            continue
        href = urljoin(url, raw_href)
        text = anchor.get_text(strip=True).upper()

        if "INSTANT" in text:
            links["Instant DL"] = href
        elif "CLOUD" in text or "DRIVE" in text:
            links["Cloud Download"] = href
        elif "PIXELDRAIN" in text:
            links["Pixeldrain DL"] = href
        elif "TELEGRAM" in text:
            links["Telegram Generate"] = href
        elif "GOFILE" in text or "MULTIUP" in text:
            links["Gofile / Multiup"] = href
        elif "DIRECT SERVER" in text or "DIRECT LINK" in text or "DIRECT" in text:
            if "Direct Server" not in links:
                links["Direct Server"] = href
        elif "FAST CLOUD" in text or "ZIPDISK" in text or "FASTCLOUD" in text:
            fastcloud_url = href
        elif "DOWNLOAD" in text or "MIRROR" in text:
            if "Download Mirror" not in links:
                links["Download Mirror"] = href

    # ── BYPASS 1: Instant DL → CDN API direct URL ───────────────────────────
    if "Instant DL" in links:
        direct = _gdflix_instant_dl_bypass(links["Instant DL"], url, session, engine)
        if direct:
            links["Direct DL"] = direct
            # Keep Instant DL as fallback, promote Direct DL to top

    # ── BYPASS 2: Direct Download POST → worker_url ─────────────────────────
    # Only attempt if button exists on page (drc button)
    if soup.find(id="drc") or soup.find("button", {"id": "drc"}):
        worker_direct = _gdflix_direct_dl_bypass(url, html_text, resp, session, engine)
        if worker_direct and worker_direct not in links.values():
            links["Direct DL"] = worker_direct

    # ── FastCloud/ZipDisk sub-page scrape ───────────────────────────────────
    if fastcloud_url:
        try:
            if engine == "cloudscraper":
                fc_res = session.get(fastcloud_url, timeout=10)
            else:
                fc_res = session.get(fastcloud_url, timeout=10)

            if fc_res.status_code == 200:
                fc_soup = BeautifulSoup(fc_res.text, "html.parser")
                greens, reds, neutrals = [], [], []
                for fc_anchor in fc_soup.find_all("a", href=True):
                    fc_href = fc_anchor["href"]
                    fc_text = fc_anchor.get_text(strip=True).lower()
                    if not fc_href or fc_href.startswith("#") or "javascript" in fc_href:
                        continue
                    if any(x in fc_text for x in ["login", "register", "home"]):
                        continue
                    full_link = urljoin(fastcloud_url, fc_href)
                    css   = " ".join(fc_anchor.get("class", [])).lower()
                    style = fc_anchor.get("style", "").lower()
                    if "index" in fc_text or "success" in css or "green" in style:
                        greens.append(full_link)
                    elif "quick" in fc_text or "danger" in css or "red" in style:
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
        except Exception:
            pass

    return {"file_name": file_name, "links": links}


def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"):
        return ""
    lines = [
        format_original_link(bypassed_url), "",
        "📁 <b>File Information</b>",
        format_file_name(scraped_data.get("file_name", "Media File")),
        "",
        format_mirror_header(len(scraped_data.get("links", {}))),
        "",
    ]
    # Priority order — Direct DL first so users get the real link upfront
    priority = ["Direct DL", "Instant DL", "Index Link", "Quick Link", "Download Mirror"]
    for key in priority:
        if key in scraped_data["links"]:
            lines.append(format_download_link(key, scraped_data["links"][key]))
    for label, target_url in scraped_data["links"].items():
        if label not in priority:
            lines.append(format_download_link(label, target_url))
    return "\n".join(lines)

# ============================================
# TOLLYFLIX CRAWLER
# ============================================
def extract_gdflix_from_tollyflix(tolly_url: str) -> tuple:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    resolved_endpoints = []
    page_title = "Media File"
    try:
        response = bot.get(tolly_url, timeout=12)
        if response.status_code != 200:
            return page_title, []
        soup = BeautifulSoup(response.text, "html.parser")

        if soup.title:
            page_title = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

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
                if "/links/" in href and href not in candidates:
                    candidates.append(href)

        for shortcut_url in candidates:
            try:
                redirect_trace = bot.get(shortcut_url, timeout=8)
                payload = redirect_trace.text + redirect_trace.url
                for history_frame in redirect_trace.history:
                    payload += history_frame.url

                found = False
                for strat in [GDFLIX_STRATEGY_A, GDFLIX_RAW_MATCH]:
                    m = strat.search(payload)
                    if m:
                        target = m.group(1).split("\\")[0]
                        if target not in resolved_endpoints:
                            resolved_endpoints.append(target)
                        found = True
                        break
                if not found:
                    m_b = GDFLIX_STRATEGY_B.search(payload)
                    if m_b:
                        target = urllib.parse.unquote(m_b.group(1))
                        if target not in resolved_endpoints:
                            resolved_endpoints.append(target)
                        continue
                    m_c = GDFLIX_STRATEGY_C.search(payload)
                    if m_c:
                        target = m_c.group(1)
                        if target not in resolved_endpoints:
                            resolved_endpoints.append(target)
            except Exception:
                pass
    except Exception:
        pass
    return page_title, resolved_endpoints

# ============================================
# BACKGROUND DISPATCH SYSTEM
# ============================================
async def auto_delete_messages(user_msg: Message, bot_msg: Message):
    await asyncio.sleep(DELETE_DELAY)
    try:
        await user_msg.delete()
    except Exception:
        pass
    try:
        await bot_msg.delete()
    except Exception:
        pass

# ============================================
# BOT INIT
# ============================================
app = Client("master_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

def is_banned(_, __, message: Message):
    return message.from_user and message.from_user.id in load_ids(BANNED_FILE)

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS

# ============================================
# GENERAL HANDLERS
# ============================================
@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    welcome_text = (
        f"👋 <b>Hello {message.from_user.first_name}!</b>\n\n"
        "Welcome to the Master Scraper Bot. Send me your Tollyflix or GDFlix links "
        "and I will bypass them for direct download links!\n\n"
        "📢 <b>Stay Updated:</b>\n"
        "👉 @S95Hub\n"
        "👉 @Nachannel4"
    )
    await message.reply_text(welcome_text)

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    guide_text = (
        "📖 <b>Bot Usage Guide</b>\n\n"
        "1️⃣ <b>Direct Scrape</b>\n"
        "• Drop a Tollyflix link or use <code>/scrape</code>.\n"
        "• Extracts raw GDFlix destination links.\n\n"
        "2️⃣ <b>Premium Multi-Bypass</b>\n"
        "• Use <code>/tf</code> + Tollyflix link.\n"
        "• Extracts GDFlix links <b>and</b> bypasses each one to direct download mirrors.\n\n"
        "3️⃣ <b>Instant GDFlix Bypass</b>\n"
        "• Drop a direct <b>GDFlix</b> link.\n"
        "• Returns the file name + all clickable direct download links.\n\n"
        "⏱️ <i>All processed links auto-delete in 5 minutes.</i>"
    )
    await message.reply_text(guide_text)

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 <b>Pong! System is running at optimal speeds.</b>")

# ============================================
# ADMIN COMMANDS
# ============================================
@app.on_message(filters.command("restart") & filters.private & filters.create(is_admin))
async def restart_cmd(client, message: Message):
    await message.reply_text("🔄 <b>Rebooting core engines...</b>")
    os.execl(sys.executable, sys.executable, *sys.argv)

@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/ban user_id</code>")
    try:
        uid = int(message.command[1])
        save_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> blacklisted.")
    except Exception:
        await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/unban user_id</code>")
    try:
        uid = int(message.command[1])
        remove_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> whitelisted.")
    except Exception:
        await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    users, banned = load_ids(USERS_FILE), load_ids(BANNED_FILE)
    if not users:
        return await message.reply_text("📊 <b>Database is empty.</b>")
    res = (
        f"📊 <b>System Overview</b>\n"
        f"👥 Total Users: <code>{len(users)}</code>\n"
        f"🚫 Total Banned: <code>{len(banned)}</code>\n\n"
        f"📋 <b>User List:</b>\n"
    )
    for idx, uid in enumerate(users, 1):
        res += f"{idx}. <code>{uid}</code>{' [BANNED]' if uid in banned else ''}\n"
    await message.reply_text(res)

@app.on_message(filters.command("broadcast") & filters.private & filters.create(is_admin))
async def broadcast_cmd(client: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("❌ Please reply to a message to broadcast.")
    all_users = load_ids(USERS_FILE)
    status = await message.reply_text(f"📢 <b>Broadcasting to {len(all_users)} users...</b>")
    success, failed = 0, 0
    for uid in all_users:
        try:
            await message.reply_to_message.copy(chat_id=uid)
            success += 1
            await asyncio.sleep(0.2)
        except Exception:
            failed += 1
    await status.edit_text(
        f"📢 <b>Broadcast Complete!</b>\n\n"
        f"✅ Delivered: <code>{success}</code>\n"
        f"❌ Failed/Blocked: <code>{failed}</code>"
    )

# ============================================
# MASTER PROCESSING HANDLER
# ============================================
@app.on_message((filters.command(["scrape", "tf"]) | filters.text) & filters.private)
async def master_processing_node(client: Client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)

    is_tf_cmd = message.command and message.command[0] == "tf"
    payload   = message.text.split(None, 1)[1] if message.command else message.text

    urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    if not urls:
        if message.command:
            await message.reply_text("❌ Please provide a valid link.")
        return

    log_text = (
        f"📝 <b>User Request</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {user.first_name}\n"
        f"🆔 <b>ID:</b> <code>{user.id}</code>\n"
        f"🌐 <b>Username:</b> @{user.username if user.username else 'None'}\n"
        f"⚙️ <b>Mode:</b> {'/tf premium' if is_tf_cmd else 'Direct/Scrape'}\n"
        f"💬 <b>Payload:</b>\n<code>{payload}</code>"
    )
    try:
        await client.send_message(chat_id=LOG_GROUP_ID, text=log_text, disable_web_page_preview=True)
    except Exception:
        pass

    status_msg = await message.reply_text("🔍 <b>Processing links, please hold...</b>")
    results = []

    for url_node in urls:
        url_lower   = url_node.lower()
        result_text = None

        # ── Tollyflix ──────────────────────────────────────────────────────
        if any(d in url_lower for d in ["tollyflix.", "tollyflix.one", "tollyflix.com", "tollyflix.pro"]):
            movie_title, inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)

            if not inner_urls:
                result_text = f"❌ <b>No GDLinks found in:</b> <code>{clean_url(url_node)}</code>"
            elif is_tf_cmd:
                sub_results = []
                for inner_url in inner_urls:
                    data       = await asyncio.to_thread(scrape_gdflix, inner_url)
                    bypass_res = format_scraper_output(data, inner_url)
                    if bypass_res:
                        sub_results.append(bypass_res)
                    else:
                        sub_results.append(
                            f"🔗 <b>GDFlix:</b> <code>{clean_url(inner_url)}</code>\n"
                            f"❌ <i>Could not extract mirrors.</i>"
                        )
                result_text = "\n\n====================\n\n".join(sub_results) if sub_results else None
            else:
                lines = [f"🎬 <b>{html.escape(movie_title)}</b>", "", "📂 <b>Extracted GDFlix Links:</b>"]
                for i_url in inner_urls:
                    lines.append(f"🔹 <code>{clean_url(i_url)}</code>")
                result_text = "\n".join(lines)

        # ── GDFlix direct bypass ───────────────────────────────────────────
        elif "gdflix" in url_lower:
            data        = await asyncio.to_thread(scrape_gdflix, url_node)
            result_text = format_scraper_output(data, url_node)
            if not result_text:
                result_text = (
                    f"{format_original_link(url_node)}\n\n"
                    f"❌ <i>Could not bypass this GDFlix link. It may be expired or region-locked.</i>"
                )

        # ── Unsupported ────────────────────────────────────────────────────
        else:
            result_text = (
                f"{format_original_link(url_node)}\n\n"
                f"⚠️ <i>Unsupported domain. Only Tollyflix and GDFlix links are processed.</i>"
            )

        if result_text:
            results.append(result_text)

    try:
        await status_msg.delete()
    except Exception:
        pass

    if not results:
        await message.reply_text("❌ <b>No results could be extracted.</b>")
        return

    for final_output in results:
        final_output += "\n\n⏱️ <i>This message will auto-delete in 5 minutes.</i>"
        if len(final_output) > 4096:
            chunks = [final_output[i:i + 4096] for i in range(0, len(final_output), 4096)]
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
