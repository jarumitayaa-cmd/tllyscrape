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

# ============================================
# CONFIGURATION & CONSTANTS
# ============================================
BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH")

ADMIN_IDS = {2126626977, 1856765089}
LOG_GROUP_ID = -1003846600411
DELETE_DELAY = 300  # 5 minutes

USERS_FILE = "users.txt"
BANNED_FILE = "banned.txt"

# -------------------------------------------------------
# GDFlix domains — updated to cover all active variants
# -------------------------------------------------------
GDFLIX_DOMAINS = [
    "gdflix.dev", "gdflix.ink", "gdflix.dad", "gdflix.cfd",
    "gdflix.pro", "gdflix.top", "gdflix.one", "gdflix.sbs",
    "goflix.sbs", "multiup",
]

def is_gdflix_url(url: str) -> bool:
    return any(d in url.lower() for d in GDFLIX_DOMAINS)

# Regex patterns — broadened to cover all gdflix TLDs
GDFLIX_DOMAIN_PATTERN = r"gdflix\.[a-z0-9\-]{2,10}"
GDFLIX_STRATEGY_A = re.compile(
    r"url=(https?://(?:" + GDFLIX_DOMAIN_PATTERN + r")/file/[^\s\"'&>]+)"
)
GDFLIX_STRATEGY_B = re.compile(
    r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)'
)
GDFLIX_STRATEGY_C = re.compile(
    r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'`>\\#]+)"
)
GDFLIX_RAW_MATCH = re.compile(
    r"(https?://(?:" + GDFLIX_DOMAIN_PATTERN + r")/file/[^\s\"'`>\\#]+)"
)
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')

# CDN API endpoint used by the instant-DL bypass path
INSTANT_CDN_API = "https://xtrocdn.zencloud.lol/api"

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
# URL & FORMATTING UTILITIES
# ============================================
def clean_url(url: str) -> str:
    if not url:
        return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')

def unwrap_url(target_link: str) -> str:
    if not target_link:
        return ""
    if "fastcdn-dl.pages.dev" in target_link.lower():
        parsed = urllib.parse.urlparse(target_link)
        queries = urllib.parse.parse_qs(parsed.query)
        if "url" in queries:
            return urllib.parse.unquote(queries["url"][0])
    return target_link

def trace_busycdn_chain(target_url, session) -> str:
    try:
        response = session.get(target_url, timeout=6, allow_redirects=True)
        final_url = unwrap_url(response.url)
        if response.status_code == 200 and "busycdn" in target_url.lower():
            script_match = re.search(
                r'(?i)(?:window\.location\.href|const\s+downloadUrl|let\s+link)\s*=\s*[\'"]([^\'"]+)[\'"]',
                response.text
            )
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
    if "filesgram.xyz" in target_url.lower():
        parsed = urllib.parse.urlparse(target_url)
        queries = urllib.parse.parse_qs(parsed.query)
        bot_id   = queries.get("bot",   [""])[0]
        start_id = queries.get("start", [""])[0]
        if bot_id and start_id:
            return f"https://t.me/{bot_id}?start={start_id}"

    if "busycdn" in target_url.lower():
        return trace_busycdn_chain(target_url, session)

    try:
        response  = session.get(target_url, timeout=5, allow_redirects=True)
        final_url = unwrap_url(response.url)
        if "filesgram.xyz" in final_url.lower():
            parsed = urllib.parse.urlparse(final_url)
            queries = urllib.parse.parse_qs(parsed.query)
            bot_id   = queries.get("bot",   [""])[0]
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
def extract_gdflix_from_tollyflix(tolly_url: str) -> list:
    bot = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "android", "desktop": False}
    )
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
                if "/links/" in href and href not in candidates:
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
                    if target not in resolved_endpoints:
                        resolved_endpoints.append(target)
                    continue
                match_raw = GDFLIX_RAW_MATCH.search(payload)
                if match_raw:
                    target = match_raw.group(1).split("\\")[0]
                    if target not in resolved_endpoints:
                        resolved_endpoints.append(target)
                    continue
                if "url=" in payload:
                    match_b = GDFLIX_STRATEGY_B.search(payload)
                    if match_b:
                        target = urllib.parse.unquote(match_b.group(1))
                        if target not in resolved_endpoints:
                            resolved_endpoints.append(target)
                        continue
                match_c = GDFLIX_STRATEGY_C.search(payload)
                if match_c:
                    target = match_c.group(1)
                    if target not in resolved_endpoints:
                        resolved_endpoints.append(target)
                        continue
            except:
                pass
    except:
        pass
    return resolved_endpoints


def extract_gdflix_from_toonworld(tw_url: str) -> list:
    bot = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )
    resolved_endpoints = []
    try:
        response = bot.get(tw_url, timeout=10)
        if response.status_code != 200:
            return []
        soup = BeautifulSoup(response.text, "html.parser")

        for anchor in soup.find_all("a", href=True):
            href = anchor["href"].strip()
            text = anchor.get_text(strip=True).upper()

            if not href or any(x in href.lower() for x in [
                "javascript:", "#", "telegram.me", "telegram.org", "t.me",
                "twitter.com", "facebook.com", "/category/", "/tag/",
                "contact-us", "dmca", "privacy-policy", "wp-content"
            ]):
                continue

            if (
                any(x in text for x in ["DOWNLOAD", "GD", "DRIVE", "LINK", "MIRROR", "EPISODE", "SERVER", "CLICK"])
                or any(x in href.lower() for x in ["/links/", "/episode/", "gdflix", "redirect", "go.", "target", "link"])
                or text.isdigit()
            ):
                unwrapped = unwrap_url(urljoin(tw_url, href))
                if unwrapped not in resolved_endpoints:
                    resolved_endpoints.append(unwrapped)
    except:
        pass
    return resolved_endpoints


# ============================================
# CORE GDFLIX BYPASS ENGINE  (rewritten)
# ============================================
def _bypass_instant_dl(instant_href: str, page_url: str, session) -> str:
    """
    Path 1 — 'Instant DL' button:
    Extract the query key and POST it to the CDN API to get the real URL.
    """
    try:
        full = urljoin(page_url, instant_href)
        parsed = urllib.parse.urlparse(full)
        # key is the first query value, e.g. ?key=XXXXX or the raw query string
        qs = urllib.parse.parse_qs(parsed.query)
        key = (
            qs.get("key", [None])[0]
            or qs.get("id",  [None])[0]
            or (parsed.query.split("=")[1] if "=" in parsed.query else parsed.query)
        )
        if not key:
            return ""
        resp = session.post(INSTANT_CDN_API, data={"keys": key}, timeout=8)
        if resp.status_code == 200:
            data = resp.json()
            return data.get("url", "")
    except:
        pass
    return ""


def _bypass_direct_button(page_url: str, page_html: str, page_cookies, session) -> str:
    """
    Path 2 — hidden 'key' field + multipart POST with x-token header:
    Used when the page has a #drc direct-download button.
    """
    try:
        from lxml import etree
        tree = etree.HTML(page_html.encode())
        if not tree.xpath("//button[@id='drc']"):
            return ""

        key_match = re.findall(r'"key",\s+"(.*?)"', page_html)
        if not key_match:
            # also try JS assignment patterns
            key_match = re.findall(r"['\"]key['\"]\s*:\s*['\"]([^'\"]+)['\"]", page_html)
        if not key_match:
            return ""
        key = key_match[0]

        hostname = urllib.parse.urlparse(page_url).hostname
        headers = {
            "Content-Type": (
                "multipart/form-data; boundary=----WebKitFormBoundaryi3pOrWU7hGYfwwL4"
            ),
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "x-token": hostname,
        }
        body = (
            "------WebKitFormBoundaryi3pOrWU7hGYfwwL4\r\n"
            "Content-Disposition: form-data; name=\"action\"\r\n\r\ndirect\r\n"
            f"------WebKitFormBoundaryi3pOrWU7hGYfwwL4\r\n"
            f"Content-Disposition: form-data; name=\"key\"\r\n\r\n{key}\r\n"
            "------WebKitFormBoundaryi3pOrWU7hGYfwwL4\r\n"
            "Content-Disposition: form-data; name=\"action_token\"\r\n\r\n\r\n"
            "------WebKitFormBoundaryi3pOrWU7hGYfwwL4--\r\n"
        )
        resp = session.post(
            page_url, cookies=page_cookies, headers=headers, data=body, timeout=10
        )
        if resp.status_code != 200:
            return ""
        data = resp.json()
        worker_redirect = data.get("url", "")
        if not worker_redirect:
            return ""

        # Follow to the worker page and extract the real worker_url from JS
        wk_resp = session.get(worker_redirect, timeout=8)
        pattern = re.compile(r"let worker_url\s*=\s*['\"]([^'\"]+)['\"]")
        m = pattern.search(wk_resp.text)
        if m:
            return m.group(1)
        return worker_redirect
    except:
        return ""


def scrape_gdflix(url: str) -> dict:
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = (
        raw_proxy.replace("socks5://", "socks5h://")
        if raw_proxy.startswith("socks5://")
        else raw_proxy
    )
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
    }

    links        = {}
    fastcloud_url = None
    file_name    = "Processed File Target"
    instant_href = None   # raw href of Instant DL anchor (needed for bypass)

    with requests.Session(impersonate="chrome120") as session:
        session.headers.update(headers)
        if proxies:
            session.proxies = proxies

        try:
            response = session.get(url, timeout=10)
            # Follow any redirect (GDFlix domain may redirect to another TLD)
            url = response.url
            if response.status_code != 200:
                return None

            page_html    = response.text
            page_cookies = response.cookies
            soup         = BeautifulSoup(page_html, "html.parser")

            # ── Extract file name ──────────────────────────────────────────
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
                file_name = TITLE_CLEAN_MATCH.sub(
                    '', soup.title.get_text(strip=True)
                ).strip(" -|")

            # ── Collect anchor links ───────────────────────────────────────
            for anchor in soup.find_all("a", href=True):
                href = anchor["href"]
                if not href or href.startswith("#") or "javascript" in href:
                    continue

                full_href = urljoin(url, href)
                text      = anchor.get_text(strip=True).upper()
                full_href = unwrap_url(full_href)

                if "INSTANT DL" in text:
                    instant_href = href          # keep raw href for bypass
                    links["Instant DL"] = full_href
                elif "CLOUD DOWNLOAD" in text:
                    links["Cloud Download"] = full_href
                elif "PIXELDRAIN" in text:
                    links["Pixeldrain DL"] = full_href
                elif "TELEGRAM" in text or "FILESGRAM" in full_href.upper():
                    if "t.me/" in full_href.lower() and "bot" not in full_href.lower() and "+" not in full_href.lower():
                        continue
                    links["Telegram Generate"] = full_href
                elif "DIRECT SERVER" in text:
                    links["Direct Server"] = full_href
                elif "FAST CLOUD" in text or "ZIPDISK" in text:
                    fastcloud_url = full_href

            # ── FastCloud / ZipDisk sub-page ───────────────────────────────
            if fastcloud_url:
                fc_res = session.get(fastcloud_url, timeout=8)
                if fc_res.status_code == 200:
                    fc_soup  = BeautifulSoup(fc_res.text, "html.parser")
                    greens, reds, neutrals = [], [], []
                    for fc_anchor in fc_soup.find_all("a", href=True):
                        fc_href = fc_anchor["href"]
                        fc_text = fc_anchor.get_text(strip=True).lower()
                        if not fc_href or fc_href.startswith("#") or "javascript" in fc_href:
                            continue
                        if any(x in fc_text for x in ["login", "register", "home"]):
                            continue
                        full_link  = urljoin(fastcloud_url, fc_href)
                        css_class  = " ".join(fc_anchor.get("class", [])).lower()
                        inline_style = fc_anchor.get("style", "").lower()

                        if "index" in fc_text:
                            greens.append(full_link)
                        elif "quick" in fc_text:
                            reds.append(full_link)
                        elif "success" in css_class or "green" in inline_style or "download" in fc_text:
                            greens.append(full_link)
                        elif "danger" in css_class or "red" in inline_style or "stream" in fc_text:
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

            # ── BYPASS: attempt real direct URL extraction ─────────────────
            bypassed_direct = ""

            # Try Instant DL CDN path first (fastest)
            if instant_href:
                bypassed_direct = _bypass_instant_dl(instant_href, url, session)

            # Fall back to direct-button multipart POST path
            if not bypassed_direct:
                bypassed_direct = _bypass_direct_button(url, page_html, page_cookies, session)

            if bypassed_direct:
                links["Direct Download"] = bypassed_direct

            # ── Resolve remaining redirects ────────────────────────────────
            redirected_links = {}
            for label, raw_target in links.items():
                # Don't re-resolve the already-bypassed direct link
                if label == "Direct Download":
                    redirected_links[label] = raw_target
                else:
                    redirected_links[label] = resolve_redirect_url(raw_target, session)

            if not redirected_links:
                redirected_links["Direct Link"] = url

            return {"file_name": file_name, "links": redirected_links}

        except Exception as e:
            return {"file_name": file_name, "links": {"Direct Link": url}}


def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"):
        return ""
    file_name = scraped_data.get("file_name", "Premium Media File")
    links     = scraped_data.get("links", {})

    # Priority order for display
    PRIORITY = ["Direct Download", "Instant DL", "Index Link", "Quick Link"]

    lines = [
        f"🔗 <b>Original Link:</b> <code>{clean_url(bypassed_url)}</code>",
        f"📝 <b>Name:</b> <code>{html.escape(file_name)}</code>\n",
        "🚀 <b>Available Mirrors:</b>",
    ]

    icon_map = {
        "Direct Download": "💾",
        "Instant DL":      "⚡",
        "Index Link":      "📁",
        "Quick Link":      "✨",
        "Cloud Download":  "☁️",
        "Pixeldrain DL":   "💧",
        "Direct Server":   "🖥️",
        "Telegram Generate": "📲",
    }

    shown = set()
    for label in PRIORITY:
        if label in links:
            icon = icon_map.get(label, "🔗")
            lines.append(f'{icon} <b>{label}:</b> <a href="{clean_url(links[label])}">Link</a>')
            shown.add(label)

    for label, target_url in links.items():
        if label not in shown:
            icon = icon_map.get(label, "🔗")
            lines.append(f'{icon} <b>{label}:</b> <a href="{clean_url(target_url)}">Link</a>')

    return "\n".join(lines)


# ============================================
# BACKGROUND DISPATCH SYSTEM
# ============================================
async def auto_delete_messages(user_msg: Message, bot_msg: Message):
    await asyncio.sleep(DELETE_DELAY)
    try:
        await user_msg.delete()
    except:
        pass
    try:
        await bot_msg.delete()
    except:
        pass


async def progress_text_animator(msg: Message, stop_event: asyncio.Event):
    frames = ["◐", "◓", "◑", "◒"]
    idx = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(
                f"⚡ <b>Processing Parameters {frames[idx]}</b>",
                parse_mode=ParseMode.HTML
            )
            idx = (idx + 1) % len(frames)
            await asyncio.sleep(0.8)
        except asyncio.CancelledError:
            break
        except:
            await asyncio.sleep(0.8)


# Initialize Client
app = Client("gdflix_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)


# ============================================
# INTERCEPT FILTERS
# ============================================
def is_banned(_, __, message: Message):
    return message.from_user and message.from_user.id in load_ids(BANNED_FILE)

def is_admin(_, __, message: Message):
    return message.from_user and message.from_user.id in ADMIN_IDS


# ============================================
# SYSTEM COMMAND HANDLERS
# ============================================
@app.on_message(filters.private & filters.create(is_banned))
async def banned_user_fallback(client, message: Message):
    await message.reply_text("🚫 You are banned from using this bot.")


@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    await message.reply_text(
        f"👋 <b>Hello {message.from_user.first_name}!</b>\n\n"
        "Send me your Tollyflix, Toonworld4all, or GDFlix links to begin extraction."
    )


@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/ban user_id</code>")
    try:
        uid = int(message.command[1])
        save_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> blacklisted.")
    except:
        await message.reply_text("❌ Invalid ID.")


@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("❌ Usage: <code>/unban user_id</code>")
    try:
        uid = int(message.command[1])
        remove_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ User <code>{uid}</code> whitelisted.")
    except:
        await message.reply_text("❌ Invalid ID.")


@app.on_message(filters.command("banned") & filters.private & filters.create(is_admin))
async def banned_list_cmd(client, message: Message):
    banned = load_ids(BANNED_FILE)
    if not banned:
        return await message.reply_text("🚫 <b>No users are currently banned.</b>")
    res = f"🚫 <b>Banned Users List ({len(banned)}):</b>\n\n"
    for idx, uid in enumerate(banned, 1):
        res += f"{idx}. <code>{uid}</code>\n"
    await message.reply_text(res)


@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    users  = load_ids(USERS_FILE)
    banned = load_ids(BANNED_FILE)
    await message.reply_text(
        f"📊 <b>System Overview</b>\n"
        f"👥 Total Users: <code>{len(users)}</code>\n"
        f"🚫 Total Banned: <code>{len(banned)}</code>"
    )


# ============================================
# CORE WORKFLOW PROCESSING NODE
# ============================================
@app.on_message(
    (filters.command(["scrape", "tf"]) | filters.text) & filters.private
)
async def master_processing_node(client: Client, message: Message):
    user = message.from_user
    save_id(USERS_FILE, user.id)

    is_tf_cmd = message.command and message.command[0] == "tf"
    payload   = message.text.split(None, 1)[1] if message.command else message.text

    urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    urls = [unwrap_url(u) for u in urls]
    if not urls:
        if message.command:
            await message.reply_text("❌ Please provide a valid link.")
        return

    log_text = (
        f"📝 <b>Request Log</b>\n"
        f"👤 <b>User:</b> {user.first_name} (<code>{user.id}</code>)\n"
        f"⚙️ <b>Premium Mode:</b> {is_tf_cmd}\n"
        f"💬 <b>Payload:</b> <code>{payload}</code>"
    )
    try:
        await client.send_message(
            chat_id=LOG_GROUP_ID, text=log_text, disable_web_page_preview=True
        )
    except:
        pass

    status_msg    = await message.reply_text(
        "⚡ <b>Initializing bypass parameters...</b>", quote=True
    )
    stop_signal   = asyncio.Event()
    animation_task = asyncio.create_task(progress_text_animator(status_msg, stop_signal))

    compiled_blocks = []

    async def worker(url_node):
        url_lower = url_node.lower()

        # 1. Tollyflix
        if any(d in url_lower for d in ["tollyflix.", "tollyflix.one", "tollyflix.com"]):
            inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            if not inner_urls:
                compiled_blocks.append(
                    f"❌ <b>Failed to scrape links from Tollyflix:</b> <code>{clean_url(url_node)}</code>"
                )
            elif is_tf_cmd:
                for inner_url in inner_urls:
                    unwrapped_inner = unwrap_url(inner_url)
                    data      = await asyncio.to_thread(scrape_gdflix, unwrapped_inner)
                    formatted = format_scraper_output(data, unwrapped_inner)
                    if formatted:
                        compiled_blocks.append(formatted)
            else:
                lines = ["📂 <b>Scraped GDFlix Targets:</b>\n"]
                for inner_url in inner_urls:
                    lines.append(f"🔗 <code>{clean_url(unwrap_url(inner_url))}</code>")
                compiled_blocks.append("\n".join(lines))

        # 2. Toonworld4all
        elif "toonworld4all" in url_lower:
            inner_urls = await asyncio.to_thread(extract_gdflix_from_toonworld, url_node)
            if not inner_urls:
                compiled_blocks.append(
                    f"❌ <b>Failed to scrape links from Toonworld4all:</b> <code>{clean_url(url_node)}</code>"
                )
            else:
                lines = ["📂 <b>Scraped targets from Toonworld4all:</b>\n"]
                for inner_url in inner_urls:
                    lines.append(f"🔗 <code>{clean_url(inner_url)}</code>")
                compiled_blocks.append("\n".join(lines))

        # 3. Direct GDFlix / goflix / multiup
        elif is_gdflix_url(url_node) or "multiup" in url_lower:
            data      = await asyncio.to_thread(scrape_gdflix, url_node)
            formatted = format_scraper_output(data, url_node)
            if formatted:
                compiled_blocks.append(formatted)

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
            await status_msg.edit_text(
                "❌ <b>Error: Failed to resolve target destinations.</b>",
                parse_mode=ParseMode.HTML
            )
        except:
            pass
        return

    await status_msg.delete()

    for block in compiled_blocks:
        block   += "\n\n⏱️ <i>This message will automatically delete in 5 minutes.</i>"
        out_msg  = await message.reply_text(block, disable_web_page_preview=True)
        asyncio.create_task(auto_delete_messages(message, out_msg))


# ============================================
# SYSTEM INVOCATION
# ============================================
if __name__ == "__main__":
    print("Core Bot Engine Running...")
    app.run()
