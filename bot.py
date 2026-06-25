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
from lxml import etree
from pyrogram import Client, filters
from pyrogram.types import Message

# ============================================
# CONFIGURATION & SECURITY CONSTANTS
# ============================================
BOT_TOKEN   = os.getenv("BOT_TOKEN")
API_ID      = int(os.getenv("API_ID", "0"))
API_HASH    = os.getenv("API_HASH")

ADMIN_IDS   = {2126626977, 1856765089}
LOG_GROUP_ID = -1003846600411
DELETE_DELAY = 300  # 5 minutes

USERS_FILE  = "users.txt"
BANNED_FILE = "banned.txt"

# ============================================
# COMPILED REGULAR EXPRESSIONS
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://[^\s\"'&>]*gdflix[^\s\"'&>]*)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://[^&"\'\\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://[^\s\"'>#]*gdflix[^\s\"'>#]*/file/[^\s\"'>#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\s*[-|]\s*(gdflix|download|watch online).*$')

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
        "⚡ Direct DL":       "⚡",
        "Instant DL":         "⚡",
        "Direct DL":          "⚡",
        "Index Link":         "📑",
        "Quick Link":         "🚀",
        "Cloud Download":     "☁️",
        "Pixeldrain DL":      "📦",
        "Telegram Generate":  "✈️",
        "Gofile / Multiup":   "🔄",
        "Direct Server":      "💾",
        "FSL Server":         "🔹",
        "ZipDisk Server":     "💿",
        "PixelServer":        "🖼️",
        "Buzz Server":        "🐝",
        "Telegram File":      "📱",
        "Direct File":        "📎",
        "Download Mirror":    "📥",
    }
    emoji = emoji_map.get(label, "📎")
    return f"{emoji} {html.escape(label)}: <a href=\"{clean_url(url)}\">Link</a>"

# ============================================
# GDFLIX BYPASS ENGINE
# ============================================

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

def _make_scraper():
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )

def _fetch_page(url: str):
    """
    Returns (html_text, response, session) or (None, None, None).
    Tries cloudscraper first, falls back to curl_cffi.
    """
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies   = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    # ── Engine 1: cloudscraper ──────────────────────────────────────────────
    try:
        s = _make_scraper()
        if proxies:
            s.proxies = proxies
        r = s.get(url, timeout=15, allow_redirects=True)
        if r.status_code == 200 and len(r.text) > 200:
            return r.text, r, s
    except Exception:
        pass

    # ── Engine 2: curl_cffi ─────────────────────────────────────────────────
    try:
        s = cffi_requests.Session(impersonate="chrome124")
        s.headers.update({"User-Agent": UA})
        if proxies:
            s.proxies = proxies
        r = s.get(url, timeout=15, allow_redirects=True)
        if r.status_code == 200 and len(r.text) > 200:
            return r.text, r, s
    except Exception:
        pass

    return None, None, None


def _instant_dl_bypass(inst_url: str, session) -> str:
    """
    Bypass the Instant DL button:
      GET instant-dl page → extract ?keys= param → POST to CDN /api → return json['url']
    """
    try:
        r = session.get(inst_url, headers={"User-Agent": UA, "Referer": inst_url}, timeout=12, allow_redirects=True)
        if r.status_code != 200:
            return ""

        # The CDN API URL is embedded in the page or in the redirect chain
        # Pattern: href like https://xtrocdn.zencloud.lol/api  or similar
        cdn_api_re = re.search(
            r'(https?://[a-z0-9.\-]+/api)["\s]',
            r.text
        )
        # Also check query string for ?keys=
        parsed = urlparse(r.url)
        qs     = urllib.parse.parse_qs(parsed.query)
        key    = (qs.get("keys") or qs.get("key") or [None])[0]

        if not key:
            key_m = re.search(r'["\']keys["\']\s*[,:]?\s*["\']([^"\']{6,})["\']', r.text)
            if key_m:
                key = key_m.group(1)

        if key:
            # Determine CDN endpoint
            cdn_base = "https://xtrocdn.zencloud.lol/api"
            if cdn_api_re:
                cdn_base = cdn_api_re.group(1)
            post_r = session.post(cdn_base, data={"keys": key},
                                  headers={"User-Agent": UA, "Referer": inst_url},
                                  timeout=10)
            data = post_r.json()
            return data.get("url") or data.get("link") or ""

        # Fallback: maybe the page itself IS the CDN endpoint that returns JSON
        try:
            data = r.json()
            return data.get("url") or data.get("link") or ""
        except Exception:
            pass

    except Exception:
        pass
    return ""


def _direct_dl_bypass(page_url: str, page_html: str, page_resp, session) -> str:
    """
    Bypass the 'Direct Download' button (action=direct multipart POST).
    Extracts hidden `key` from page JS, POSTs with correct headers,
    follows the response URL, extracts worker_url.
    """
    try:
        # ── Step 1: check button exists ─────────────────────────────────────
        tree = etree.HTML(page_html.encode())
        has_drc = bool(tree.xpath("//button[@id='drc']")) if tree is not None else False
        # Also accept if the page simply has the key (some GDFlix variants skip the button check)

        # ── Step 2: extract key ─────────────────────────────────────────────
        key = None
        # Primary: JS array format   "key", "VALUE"
        m = re.search(r'"key"\s*,\s*"([^"]+)"', page_html)
        if m:
            key = m.group(1)
        # Secondary: var key = "VALUE"
        if not key:
            m = re.search(r"var\s+key\s*=\s*['\"]([^'\"]{6,})['\"]", page_html)
            if m:
                key = m.group(1)
        # Tertiary: hidden input
        if not key:
            m = re.search(r'name=["\']key["\']\s+value=["\']([^"\']{6,})["\']', page_html)
            if m:
                key = m.group(1)

        if not key:
            return ""

        parsed = urlparse(page_url)
        host   = parsed.hostname

        # ── Step 3: POST action=direct ──────────────────────────────────────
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
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent":   UA,
            "x-token":      host,
            "Referer":      page_url,
            "Origin":       f"{parsed.scheme}://{host}",
        }

        cookies = page_resp.cookies if page_resp else {}
        post_r  = session.post(page_url, headers=post_headers, data=body, cookies=cookies, timeout=15)

        try:
            json_data = post_r.json()
        except Exception:
            return ""

        redirect_url = json_data.get("url") or json_data.get("link") or ""
        if not redirect_url:
            return ""

        # ── Step 4: follow → worker_url ─────────────────────────────────────
        worker_r = session.get(redirect_url, headers={"User-Agent": UA, "Referer": page_url}, timeout=12)

        # Direct binary file returned
        ct = worker_r.headers.get("Content-Type", "")
        if any(x in ct for x in ["video/", "octet-stream", "application/zip", "application/x-rar"]):
            return worker_r.url

        # Extract   let worker_url = '...'   or   var worker_url = "..."
        wm = re.search(r"""(?:let|var|const)\s+worker_url\s*=\s*['"]([^'"]+)['"]""", worker_r.text)
        if wm:
            return wm.group(1)

        # Fallback: any direct media link in response
        mm = re.search(r"(https?://[^\s<\"']+\.(?:mkv|mp4|avi|zip|rar|7z)[^\s<\"']*)", worker_r.text)
        if mm:
            return mm.group(1)

        return ""

    except Exception:
        return ""


def scrape_gdflix(url: str) -> dict:
    """
    Full GDFlix scraper + bypass.
    Returns {"file_name": str, "links": dict} or None.
    """
    html_text, resp, session = _fetch_page(url)
    if not html_text:
        return None

    soup      = BeautifulSoup(html_text, "html.parser")
    file_name = "Media File"
    links     = {}
    fastcloud_url = None

    # ── Extract file name ───────────────────────────────────────────────────
    for el in soup.find_all(string=NAME_FIELD_MATCH):
        raw = el.strip()
        if ":" in raw:
            candidate = raw.split(":", 1)[1].strip()
            if candidate and candidate.lower() not in ("file information", ""):
                file_name = candidate
                break
    if file_name == "Media File":
        for tag in soup.find_all(["p", "div", "li", "span", "td"]):
            t = tag.get_text(strip=True)
            if re.match(r'(?i)name\s*:', t):
                file_name = t.split(":", 1)[1].strip()
                break
    if file_name == "Media File" and soup.title:
        file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

    # ── Collect anchor links from landing page ──────────────────────────────
    for a in soup.find_all("a", href=True):
        raw_href = a["href"].strip()
        if not raw_href or raw_href.startswith("#") or "javascript" in raw_href.lower():
            continue
        href = urljoin(url, raw_href)
        text = a.get_text(strip=True).upper()

        if "INSTANT" in text:
            links["Instant DL"] = href
        elif "CLOUD" in text or "DRIVE" in text:
            links.setdefault("Cloud Download", href)
        elif "PIXELDRAIN" in text:
            links["Pixeldrain DL"] = href
        elif "TELEGRAM" in text:
            links["Telegram Generate"] = href
        elif "GOFILE" in text or "MULTIUP" in text:
            links["Gofile / Multiup"] = href
        elif "DIRECT" in text and "SERVER" in text:
            links.setdefault("Direct Server", href)
        elif "FAST CLOUD" in text or "ZIPDISK" in text or "FASTCLOUD" in text or "XFILE" in text:
            fastcloud_url = href
        elif "DOWNLOAD" in text or "MIRROR" in text:
            links.setdefault("Download Mirror", href)

    # ── BYPASS 1: Instant DL → CDN API ─────────────────────────────────────
    if "Instant DL" in links:
        direct = _instant_dl_bypass(links["Instant DL"], session)
        if direct:
            links["Direct DL"] = direct

    # ── BYPASS 2: action=direct POST → worker_url ───────────────────────────
    if "Direct DL" not in links:
        worker_link = _direct_dl_bypass(url, html_text, resp, session)
        if worker_link:
            links["Direct DL"] = worker_link

    # ── FastCloud/ZipDisk sub-page ──────────────────────────────────────────
    if fastcloud_url:
        try:
            fc_r = session.get(fastcloud_url, headers={"User-Agent": UA, "Referer": url}, timeout=10)
            if fc_r.status_code == 200:
                fc_soup = BeautifulSoup(fc_r.text, "html.parser")
                greens, reds, neutrals = [], [], []
                for fa in fc_soup.find_all("a", href=True):
                    fh   = fa["href"]
                    ft   = fa.get_text(strip=True).lower()
                    if not fh or fh.startswith("#") or "javascript" in fh:
                        continue
                    if any(x in ft for x in ["login", "register", "home"]):
                        continue
                    full  = urljoin(fastcloud_url, fh)
                    css   = " ".join(fa.get("class", [])).lower()
                    style = fa.get("style", "").lower()
                    if "index" in ft or "success" in css or "green" in style:
                        greens.append(full)
                    elif "quick" in ft or "danger" in css or "red" in style:
                        reds.append(full)
                    else:
                        neutrals.append(full)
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
    file_name = scraped_data.get("file_name", "Media File")
    lnks      = scraped_data["links"]
    lines = [
        format_original_link(bypassed_url), "",
        "📁 <b>File Information</b>",
        format_file_name(file_name),
        "",
        format_mirror_header(len(lnks)),
        "",
    ]
    # Direct DL always first
    priority = ["Direct DL", "Instant DL", "Index Link", "Quick Link",
                "Cloud Download", "Pixeldrain DL", "Gofile / Multiup",
                "Telegram Generate", "Direct Server", "Download Mirror"]
    for key in priority:
        if key in lnks:
            lines.append(format_download_link(key, lnks[key]))
    for label, target_url in lnks.items():
        if label not in priority:
            lines.append(format_download_link(label, target_url))
    return "\n".join(lines)

# ============================================
# TOLLYFLIX CRAWLER
# ============================================
def extract_gdflix_from_tollyflix(tolly_url: str) -> tuple:
    bot = _make_scraper()
    resolved = []
    title    = "Media File"
    try:
        r = bot.get(tolly_url, timeout=12)
        if r.status_code != 200:
            return title, []
        soup = BeautifulSoup(r.text, "html.parser")
        if soup.title:
            title = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

        candidates = []
        for item in soup.find_all(string=re.compile(r"GDLink", re.I)):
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

        for shortcut in candidates:
            try:
                rt = bot.get(shortcut, timeout=8)
                payload = rt.text + rt.url
                for h in rt.history:
                    payload += h.url

                found = False
                for pat in [GDFLIX_STRATEGY_A, GDFLIX_RAW_MATCH]:
                    m = pat.search(payload)
                    if m:
                        target = m.group(1).split("\\")[0]
                        if target not in resolved:
                            resolved.append(target)
                        found = True
                        break
                if not found:
                    m = GDFLIX_STRATEGY_B.search(payload)
                    if m:
                        target = urllib.parse.unquote(m.group(1))
                        if target not in resolved:
                            resolved.append(target)
                        continue
                    m = GDFLIX_STRATEGY_C.search(payload)
                    if m and m.group(1) not in resolved:
                        resolved.append(m.group(1))
            except Exception:
                pass
    except Exception:
        pass
    return title, resolved

# ============================================
# AUTO-DELETE
# ============================================
async def auto_delete_messages(user_msg: Message, bot_msg: Message):
    await asyncio.sleep(DELETE_DELAY)
    for msg in (user_msg, bot_msg):
        try:
            await msg.delete()
        except Exception:
            pass

# ============================================
# BOT INIT
# ============================================
app = Client("master_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

def is_banned(_, __, m: Message):
    return m.from_user and m.from_user.id in load_ids(BANNED_FILE)

def is_admin(_, __, m: Message):
    return m.from_user and m.from_user.id in ADMIN_IDS

# ============================================
# GENERAL HANDLERS
# ============================================
@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    await message.reply_text(
        f"👋 <b>Hello {message.from_user.first_name}!</b>\n\n"
        "Welcome to the Master Scraper Bot.\n"
        "Send me Tollyflix or GDFlix links and I'll bypass them to direct download links!\n\n"
        "📢 <b>Stay Updated:</b>\n👉 @S95Hub\n👉 @Nachannel4"
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 <b>Bot Usage Guide</b>\n\n"
        "1️⃣ <b>Direct Scrape</b>\n"
        "• Drop a Tollyflix link or use <code>/scrape</code>.\n"
        "• Returns raw extracted GDFlix links.\n\n"
        "2️⃣ <b>Premium Multi-Bypass</b>\n"
        "• Use <code>/tf</code> + Tollyflix link.\n"
        "• Extracts GDFlix links <b>and</b> bypasses each to direct mirrors.\n\n"
        "3️⃣ <b>Direct GDFlix Bypass</b>\n"
        "• Drop any GDFlix link directly.\n"
        "• Returns file name + all direct download links.\n\n"
        "⏱️ <i>All messages auto-delete in 5 minutes.</i>"
    )

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 <b>Pong! Bot is online.</b>")

# ============================================
# ADMIN COMMANDS
# ============================================
@app.on_message(filters.command("restart") & filters.private & filters.create(is_admin))
async def restart_cmd(client, message: Message):
    await message.reply_text("🔄 <b>Restarting...</b>")
    os.execl(sys.executable, sys.executable, *sys.argv)

@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/ban user_id</code>")
    try:
        uid = int(message.command[1])
        save_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> banned.")
    except Exception:
        await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/unban user_id</code>")
    try:
        uid = int(message.command[1])
        remove_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> unbanned.")
    except Exception:
        await message.reply_text("❌ Invalid ID.")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    users  = load_ids(USERS_FILE)
    banned = load_ids(BANNED_FILE)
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
        return await message.reply_text("❌ Reply to a message to broadcast it.")
    all_users = load_ids(USERS_FILE)
    status    = await message.reply_text(f"📢 <b>Broadcasting to {len(all_users)} users...</b>")
    ok = fail  = 0
    for uid in all_users:
        try:
            await message.reply_to_message.copy(chat_id=uid)
            ok += 1
            await asyncio.sleep(0.2)
        except Exception:
            fail += 1
    await status.edit_text(
        f"📢 <b>Broadcast Complete!</b>\n\n"
        f"✅ Delivered: <code>{ok}</code>\n"
        f"❌ Failed: <code>{fail}</code>"
    )

# ============================================
# MASTER PROCESSING HANDLER
# ============================================
@app.on_message((filters.command(["scrape", "tf"]) | filters.text) & filters.private)
async def master_processing_node(client: Client, message: Message):
    user      = message.from_user
    save_id(USERS_FILE, user.id)

    is_tf_cmd = bool(message.command and message.command[0] == "tf")
    payload   = message.text.split(None, 1)[1] if message.command else message.text

    urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    if not urls:
        if message.command:
            await message.reply_text("❌ Please provide a valid link.")
        return

    log_text = (
        f"📝 <b>Request</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 {user.first_name} | 🆔 <code>{user.id}</code>\n"
        f"🌐 @{user.username or 'None'}\n"
        f"⚙️ Mode: {'/tf' if is_tf_cmd else 'Direct'}\n"
        f"💬 <code>{html.escape(payload[:400])}</code>"
    )
    try:
        await client.send_message(LOG_GROUP_ID, log_text, disable_web_page_preview=True)
    except Exception:
        pass

    status_msg = await message.reply_text("🔍 <b>Processing, please wait...</b>")
    results    = []

    for url_node in urls:
        url_lower   = url_node.lower()
        result_text = None

        # ── Tollyflix ──────────────────────────────────────────────────────
        if any(d in url_lower for d in ["tollyflix.", "tollyflix.one", "tollyflix.com", "tollyflix.pro"]):
            movie_title, inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)

            if not inner_urls:
                result_text = f"❌ <b>No GDLinks found in:</b>\n<code>{clean_url(url_node)}</code>"
            elif is_tf_cmd:
                sub_results = []
                for inner_url in inner_urls:
                    data       = await asyncio.to_thread(scrape_gdflix, inner_url)
                    bypass_res = format_scraper_output(data, inner_url)
                    if bypass_res:
                        sub_results.append(bypass_res)
                    else:
                        sub_results.append(
                            f"🔗 <code>{clean_url(inner_url)}</code>\n❌ <i>Could not extract mirrors.</i>"
                        )
                result_text = "\n\n━━━━━━━━━━━━━━━━━━━━\n\n".join(sub_results) if sub_results else None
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
                    f"❌ <i>Could not bypass this GDFlix link.\n"
                    f"It may have expired or requires a proxy (set SCRAPER_PROXY env var).</i>"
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
        chunks = [final_output[i:i + 4096] for i in range(0, len(final_output), 4096)]
        for chunk in chunks:
            out_msg = await message.reply_text(chunk, disable_web_page_preview=True)
            asyncio.create_task(auto_delete_messages(message, out_msg))

# ============================================
# SYSTEM INVOCATION
# ============================================
if __name__ == "__main__":
    print("Core Bot Engine Initialized Successfully...")
    app.run()
