import os
import re
import asyncio
import sys
import html
import urllib.parse
import cloudscraper
from curl_cffi import requests as cffi_requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from pyrogram import Client, filters
from pyrogram.types import Message

# ============================================
# CONFIGURATION
# ============================================
BOT_TOKEN    = os.getenv("BOT_TOKEN")
API_ID       = int(os.getenv("API_ID", "0"))
API_HASH     = os.getenv("API_HASH")
ADMIN_IDS    = {2126626977, 1856765089}
LOG_GROUP_ID = -1003846600411
DELETE_DELAY = 300

USERS_FILE   = "users.txt"
BANNED_FILE  = "banned.txt"

# ============================================
# REGEX PATTERNS
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://[^\s\"'&>]*gdflix[^\s\"'&>]*)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://[^&"\'\\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://[^\s\"'>#]*gdflix[^\s\"'>#]*/file/[^\s\"'>#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\s*[-|]\s*(gdflix|download|watch online).*$')

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

# ============================================
# STORAGE HELPERS
# ============================================
def load_ids(fp):
    if not os.path.exists(fp): return set()
    with open(fp) as f: return {int(l.strip()) for l in f if l.strip().isdigit()}

def save_id(fp, uid):
    if uid not in load_ids(fp):
        with open(fp, "a") as f: f.write(f"{uid}\n")

def remove_id(fp, uid):
    ids = load_ids(fp) - {uid}
    with open(fp, "w") as f: [f.write(f"{i}\n") for i in ids]

# ============================================
# FORMAT HELPERS
# ============================================
def clean_url(u):
    return (u or "").strip().replace(" ","%20").replace('"','%22').replace('<','%3C').replace('>','%3E')

def fmt_orig(u):   return f"🔗 <b>Original Link:</b> <code>{clean_url(u)}</code>"
def fmt_fname(n):  return f"📄 <b>File:</b> <code>{html.escape(n)}</code>"
def fmt_header(c): return f"📥 <b>Download Mirrors ({c}):</b>"

def fmt_link(label, url):
    em = {"Direct DL":"⚡","Instant DL":"⚡","Index Link":"📑","Quick Link":"🚀",
          "Cloud Download":"☁️","Pixeldrain DL":"📦","Telegram Generate":"✈️",
          "Gofile / Multiup":"🔄","Direct Server":"💾","FSL Server":"🔹",
          "ZipDisk Server":"💿","PixelServer":"🖼️","Download Mirror":"📥"}
    return f"{em.get(label,'📎')} {html.escape(label)}: <a href=\"{clean_url(url)}\">Link</a>"

# ============================================
# PROXY + SESSION FACTORY
# ============================================
def get_proxies():
    raw = os.getenv("SCRAPER_PROXY", "").strip()
    if not raw: return None
    # socks5:// → socks5h:// so DNS resolves through proxy too
    if raw.startswith("socks5://"):
        raw = "socks5h://" + raw[9:]
    return {"http": raw, "https": raw}

def make_cloudscraper(proxies=None):
    s = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )
    if proxies:
        s.proxies.update(proxies)
    return s

def make_cffi_session(proxies=None):
    s = cffi_requests.Session(impersonate="chrome124")
    s.headers.update({"User-Agent": UA})
    if proxies:
        # curl_cffi uses proxy= (single string) not proxies dict
        s.proxies = proxies
    return s

# ============================================
# GDFLIX BYPASS ENGINE
# ============================================

def _fetch_gdflix_page(url: str):
    """
    Fetch GDFlix page. Returns (html_text, response, session_obj, engine_name).
    Tries cloudscraper with proxy → cffi with proxy → cloudscraper without proxy.
    """
    proxies = get_proxies()

    attempts = []
    if proxies:
        attempts.append(("cloudscraper_proxy", proxies))
        attempts.append(("cffi_proxy", proxies))
    attempts.append(("cloudscraper_noproxy", None))
    attempts.append(("cffi_noproxy", None))

    for engine, px in attempts:
        try:
            if engine.startswith("cloudscraper"):
                s = make_cloudscraper(px)
                r = s.get(url, timeout=20, allow_redirects=True)
            else:
                s = make_cffi_session(px)
                r = s.get(url, timeout=20, allow_redirects=True)

            if r.status_code == 200 and len(r.text) > 300:
                return r.text, r, s, engine
        except Exception:
            continue

    return None, None, None, None


def _extract_key(html_text: str):
    """Extract the hidden bypass key from GDFlix page JS."""
    patterns = [
        r'"key"\s*,\s*"([^"]{6,})"',            # JS array:  "key", "VALUE"
        r"'key'\s*,\s*'([^']{6,})'",             # JS array single-quote
        r'var\s+key\s*=\s*["\']([^"\']{6,})["\']',  # var key = "VALUE"
        r'const\s+key\s*=\s*["\']([^"\']{6,})["\']',
        r'let\s+key\s*=\s*["\']([^"\']{6,})["\']',
        r'name=["\']key["\']\s+value=["\']([^"\']{6,})["\']',  # hidden input
        r'value=["\']([^"\']{20,})["\'][^>]*name=["\']key["\']',
    ]
    for pat in patterns:
        m = re.search(pat, html_text)
        if m:
            return m.group(1)
    return None


def _do_direct_post(page_url: str, key: str, cookies, session) -> str:
    """POST action=direct multipart form → get redirect URL from JSON."""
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
    parsed = urlparse(page_url)
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent":   UA,
        "x-token":      parsed.hostname,
        "Referer":      page_url,
        "Origin":       f"{parsed.scheme}://{parsed.hostname}",
        "Accept":       "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    }
    r = session.post(page_url, data=body, headers=headers, cookies=cookies, timeout=15)
    try:
        j = r.json()
        return j.get("url") or j.get("link") or ""
    except Exception:
        return ""


def _follow_to_worker(redirect_url: str, referer: str, session) -> str:
    """Follow the redirect URL and extract the final worker_url / media link."""
    try:
        r = session.get(redirect_url, headers={"User-Agent": UA, "Referer": referer}, timeout=15)
        # Returned a binary file directly
        ct = r.headers.get("Content-Type", "")
        if any(x in ct for x in ["video/", "octet-stream", "zip", "rar"]):
            return r.url
        # JS variable:  let/var/const worker_url = 'URL'
        m = re.search(r"""(?:let|var|const)\s+worker_url\s*=\s*['"]([^'"]+)['"]""", r.text)
        if m: return m.group(1)
        # Any media file URL
        m = re.search(r"(https?://[^\s<\"']+\.(?:mkv|mp4|avi|zip|rar|7z)[^\s<\"']*)", r.text)
        if m: return m.group(1)
    except Exception:
        pass
    return ""


def _instant_dl_bypass(inst_url: str, session) -> str:
    """
    Instant DL flow:
      GET instant page → find CDN /api endpoint + key → POST → return direct URL
    """
    try:
        r = session.get(inst_url, headers={"User-Agent": UA, "Referer": inst_url},
                        timeout=15, allow_redirects=True)
        if r.status_code != 200:
            return ""

        # Key from URL query string
        qs  = urllib.parse.parse_qs(urlparse(r.url).query)
        key = (qs.get("keys") or qs.get("key") or [None])[0]

        # Key from page JS
        if not key:
            m = re.search(r'["\']keys["\']\s*[,:]?\s*["\']([^"\']{6,})["\']', r.text)
            if m: key = m.group(1)

        if key:
            # Find CDN API endpoint in page source
            cdn = "https://xtrocdn.zencloud.lol/api"
            m = re.search(r'(https?://[a-zA-Z0-9.\-]+/api)\b', r.text)
            if m: cdn = m.group(1)

            pr = session.post(cdn, data={"keys": key},
                              headers={"User-Agent": UA, "Referer": inst_url}, timeout=10)
            j  = pr.json()
            return j.get("url") or j.get("link") or ""

        # Maybe page itself returned JSON
        try:
            j = r.json()
            return j.get("url") or j.get("link") or ""
        except Exception:
            pass
    except Exception:
        pass
    return ""


def scrape_gdflix(url: str) -> dict:
    """
    Main GDFlix scraper. Returns {"file_name": str, "links": dict} or None.
    """
    html_text, resp, session, engine = _fetch_gdflix_page(url)
    if not html_text:
        return None

    soup          = BeautifulSoup(html_text, "html.parser")
    file_name     = "Media File"
    links         = {}
    fastcloud_url = None

    # ── File name ────────────────────────────────────────────────────────────
    for el in soup.find_all(string=NAME_FIELD_MATCH):
        raw = el.strip()
        if ":" in raw:
            cand = raw.split(":", 1)[1].strip()
            if cand and cand.lower() not in ("file information", ""):
                file_name = cand; break
    if file_name == "Media File":
        for tag in soup.find_all(["p","div","li","span","td"]):
            t = tag.get_text(strip=True)
            if re.match(r'(?i)name\s*:', t):
                file_name = t.split(":", 1)[1].strip(); break
    if file_name == "Media File" and soup.title:
        file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

    # ── Collect all anchor links ──────────────────────────────────────────────
    for a in soup.find_all("a", href=True):
        rh = a["href"].strip()
        if not rh or rh.startswith("#") or "javascript" in rh.lower(): continue
        href = urljoin(url, rh)
        text = a.get_text(strip=True).upper()

        if "INSTANT"  in text:                          links["Instant DL"]       = href
        elif "PIXELDRAIN" in text:                      links["Pixeldrain DL"]    = href
        elif "TELEGRAM" in text:                        links["Telegram Generate"]= href
        elif "GOFILE" in text or "MULTIUP" in text:    links["Gofile / Multiup"] = href
        elif "CLOUD" in text or "DRIVE" in text:       links.setdefault("Cloud Download", href)
        elif "DIRECT" in text:                         links.setdefault("Direct Server", href)
        elif any(x in text for x in ["FAST CLOUD","ZIPDISK","FASTCLOUD","XFILE"]):
            fastcloud_url = href
        elif "DOWNLOAD" in text or "MIRROR" in text:  links.setdefault("Download Mirror", href)

    # ── BYPASS A: Instant DL → CDN API ───────────────────────────────────────
    if "Instant DL" in links:
        direct = _instant_dl_bypass(links["Instant DL"], session)
        if direct:
            links["Direct DL"] = direct

    # ── BYPASS B: action=direct POST → worker_url ─────────────────────────────
    if "Direct DL" not in links:
        key = _extract_key(html_text)
        if key:
            redirect = _do_direct_post(url, key, resp.cookies if resp else {}, session)
            if redirect:
                final = _follow_to_worker(redirect, url, session)
                if final:
                    links["Direct DL"] = final
                else:
                    # redirect itself might be the usable link
                    links["Direct DL"] = redirect

    # ── FastCloud / ZipDisk sub-page ──────────────────────────────────────────
    if fastcloud_url:
        try:
            fc = session.get(fastcloud_url, headers={"User-Agent": UA, "Referer": url}, timeout=12)
            if fc.status_code == 200:
                fc_soup = BeautifulSoup(fc.text, "html.parser")
                greens, reds, neutrals = [], [], []
                for fa in fc_soup.find_all("a", href=True):
                    fh = fa["href"]
                    ft = fa.get_text(strip=True).lower()
                    if not fh or fh.startswith("#") or "javascript" in fh: continue
                    if any(x in ft for x in ["login","register","home"]): continue
                    full  = urljoin(fastcloud_url, fh)
                    css   = " ".join(fa.get("class",[])).lower()
                    style = fa.get("style","").lower()
                    if "index" in ft or "success" in css or "green" in style: greens.append(full)
                    elif "quick" in ft or "danger" in css or "red" in style:  reds.append(full)
                    else: neutrals.append(full)
                if greens:               links["Index Link"] = greens[0]
                elif neutrals:           links["Index Link"] = neutrals[0]
                if reds:                 links["Quick Link"] = reds[0]
                elif len(neutrals) > 1:  links["Quick Link"] = neutrals[1]
        except Exception:
            pass

    return {"file_name": file_name, "links": links}


def format_scraper_output(data: dict, url: str) -> str:
    if not data or not data.get("links"): return ""
    lnks = data["links"]
    lines = [fmt_orig(url), "", "📁 <b>File Information</b>",
             fmt_fname(data.get("file_name","Media File")), "",
             fmt_header(len(lnks)), ""]
    priority = ["Direct DL","Instant DL","Index Link","Quick Link",
                "Cloud Download","Pixeldrain DL","Gofile / Multiup",
                "Telegram Generate","Direct Server","Download Mirror"]
    for k in priority:
        if k in lnks: lines.append(fmt_link(k, lnks[k]))
    for k, v in lnks.items():
        if k not in priority: lines.append(fmt_link(k, v))
    return "\n".join(lines)

# ============================================
# TOLLYFLIX CRAWLER
# ============================================
def extract_gdflix_from_tollyflix(tolly_url: str) -> tuple:
    proxies = get_proxies()
    bot     = make_cloudscraper(proxies)
    resolved, title = [], "Media File"
    try:
        r = bot.get(tolly_url, timeout=15)
        if r.status_code != 200: return title, []
        soup = BeautifulSoup(r.text, "html.parser")
        if soup.title:
            title = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

        candidates = []
        for item in soup.find_all(string=re.compile(r"GDLink", re.I)):
            parent = item.find_parent(["tr","li","div"])
            if not parent: continue
            anchors = parent.find_all("a", href=True)
            if not anchors and item.parent.name == "a": anchors = [item.parent]
            for a in anchors:
                href = a["href"].strip()
                if "/links/" in href and href not in candidates:
                    candidates.append(href)

        for shortcut in candidates:
            try:
                rt = bot.get(shortcut, timeout=10)
                payload = rt.text + rt.url + "".join(h.url for h in rt.history)
                found = False
                for pat in [GDFLIX_STRATEGY_A, GDFLIX_RAW_MATCH]:
                    m = pat.search(payload)
                    if m:
                        t = m.group(1).split("\\")[0]
                        if t not in resolved: resolved.append(t)
                        found = True; break
                if not found:
                    m = GDFLIX_STRATEGY_B.search(payload)
                    if m:
                        t = urllib.parse.unquote(m.group(1))
                        if t not in resolved: resolved.append(t)
                        continue
                    m = GDFLIX_STRATEGY_C.search(payload)
                    if m and m.group(1) not in resolved: resolved.append(m.group(1))
            except Exception:
                pass
    except Exception:
        pass
    return title, resolved

# ============================================
# AUTO-DELETE
# ============================================
async def auto_delete_messages(user_msg, bot_msg):
    await asyncio.sleep(DELETE_DELAY)
    for m in (user_msg, bot_msg):
        try: await m.delete()
        except: pass

# ============================================
# BOT
# ============================================
app = Client("master_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

def is_banned(_, __, m): return m.from_user and m.from_user.id in load_ids(BANNED_FILE)
def is_admin(_, __, m):  return m.from_user and m.from_user.id in ADMIN_IDS

@app.on_message(filters.private & filters.create(is_banned))
async def banned_handler(client, message): await message.reply_text("🚫 You are banned.")

@app.on_message(filters.command("start") & filters.private)
async def start_cmd(client, message: Message):
    save_id(USERS_FILE, message.from_user.id)
    await message.reply_text(
        f"👋 <b>Hello {message.from_user.first_name}!</b>\n\n"
        "Send me Tollyflix or GDFlix links to bypass them!\n\n"
        "📢 👉 @S95Hub | @Nachannel4"
    )

@app.on_message(filters.command("help") & filters.private)
async def help_cmd(client, message: Message):
    await message.reply_text(
        "📖 <b>Usage Guide</b>\n\n"
        "1️⃣ <b>Paste Tollyflix link</b> — extracts raw GDFlix links\n"
        "2️⃣ <b>/tf + Tollyflix link</b> — extracts + bypasses to direct mirrors\n"
        "3️⃣ <b>Paste GDFlix link</b> — bypasses directly\n\n"
        "⏱️ <i>Messages auto-delete in 5 minutes.</i>"
    )

@app.on_message(filters.command("ping") & filters.private)
async def ping_cmd(client, message: Message):
    await message.reply_text("🏓 <b>Pong! Bot is online.</b>")

@app.on_message(filters.command("restart") & filters.private & filters.create(is_admin))
async def restart_cmd(client, message: Message):
    await message.reply_text("🔄 Restarting...")
    os.execl(sys.executable, sys.executable, *sys.argv)

@app.on_message(filters.command("ban") & filters.private & filters.create(is_admin))
async def ban_cmd(client, message: Message):
    if len(message.command) < 2: return await message.reply_text("❌ /ban user_id")
    try:
        uid = int(message.command[1]); save_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ Banned <code>{uid}</code>")
    except: await message.reply_text("❌ Invalid ID")

@app.on_message(filters.command("unban") & filters.private & filters.create(is_admin))
async def unban_cmd(client, message: Message):
    if len(message.command) < 2: return await message.reply_text("❌ /unban user_id")
    try:
        uid = int(message.command[1]); remove_id(BANNED_FILE, uid)
        await message.reply_text(f"✅ Unbanned <code>{uid}</code>")
    except: await message.reply_text("❌ Invalid ID")

@app.on_message(filters.command("users") & filters.private & filters.create(is_admin))
async def users_cmd(client, message: Message):
    users  = load_ids(USERS_FILE)
    banned = load_ids(BANNED_FILE)
    if not users: return await message.reply_text("📊 Empty database.")
    txt = f"📊 Users: <code>{len(users)}</code> | Banned: <code>{len(banned)}</code>\n\n"
    for i, uid in enumerate(users, 1):
        txt += f"{i}. <code>{uid}</code>{' [BANNED]' if uid in banned else ''}\n"
    await message.reply_text(txt)

@app.on_message(filters.command("broadcast") & filters.private & filters.create(is_admin))
async def broadcast_cmd(client: Client, message: Message):
    if not message.reply_to_message: return await message.reply_text("❌ Reply to a message.")
    users  = load_ids(USERS_FILE)
    status = await message.reply_text(f"📢 Broadcasting to {len(users)} users...")
    ok = fail = 0
    for uid in users:
        try: await message.reply_to_message.copy(uid); ok += 1; await asyncio.sleep(0.2)
        except: fail += 1
    await status.edit_text(f"📢 Done! ✅ {ok} | ❌ {fail}")

# ============================================
# MAIN HANDLER
# ============================================
@app.on_message((filters.command(["scrape","tf"]) | filters.text) & filters.private)
async def main_handler(client: Client, message: Message):
    user      = message.from_user
    save_id(USERS_FILE, user.id)
    is_tf     = bool(message.command and message.command[0] == "tf")
    payload   = message.text.split(None, 1)[1] if message.command else message.text
    urls      = re.findall(r'https?://[^\s]+', payload)[:20]

    if not urls:
        if message.command: await message.reply_text("❌ Provide a valid link.")
        return

    try:
        await client.send_message(
            LOG_GROUP_ID,
            f"📝 <b>Request</b>\n👤 {user.first_name} | <code>{user.id}</code>\n"
            f"@{user.username or 'None'} | {'TF' if is_tf else 'Direct'}\n"
            f"<code>{html.escape(payload[:300])}</code>",
            disable_web_page_preview=True
        )
    except Exception:
        pass

    status = await message.reply_text("🔍 <b>Processing...</b>")
    results = []

    for url in urls:
        ul = url.lower()
        result = None

        if any(d in ul for d in ["tollyflix.", "tollyflix.one", "tollyflix.com", "tollyflix.pro"]):
            title, inner = await asyncio.to_thread(extract_gdflix_from_tollyflix, url)
            if not inner:
                result = f"❌ No GDLinks found in:\n<code>{clean_url(url)}</code>"
            elif is_tf:
                parts = []
                for iu in inner:
                    data = await asyncio.to_thread(scrape_gdflix, iu)
                    out  = format_scraper_output(data, iu)
                    parts.append(out if out else f"🔗 <code>{clean_url(iu)}</code>\n❌ Could not bypass.")
                result = "\n\n━━━━━━━━━━━━━━━━━━━━\n\n".join(parts) if parts else None
            else:
                lines = [f"🎬 <b>{html.escape(title)}</b>", "", "📂 <b>GDFlix Links:</b>"]
                for iu in inner: lines.append(f"🔹 <code>{clean_url(iu)}</code>")
                result = "\n".join(lines)

        elif "gdflix" in ul:
            data   = await asyncio.to_thread(scrape_gdflix, url)
            result = format_scraper_output(data, url)
            if not result:
                result = (
                    f"{fmt_orig(url)}\n\n"
                    f"❌ <i>Bypass failed. The link may be expired, or the server IP\n"
                    f"is blocked by GDFlix. Ensure SCRAPER_PROXY is set correctly.</i>"
                )

        else:
            result = f"{fmt_orig(url)}\n\n⚠️ <i>Unsupported domain.</i>"

        if result:
            results.append(result)

    try: await status.delete()
    except: pass

    if not results:
        await message.reply_text("❌ No results extracted.")
        return

    for out in results:
        out += "\n\n⏱️ <i>Auto-deletes in 5 minutes.</i>"
        for chunk in [out[i:i+4096] for i in range(0, len(out), 4096)]:
            msg = await message.reply_text(chunk, disable_web_page_preview=True)
            asyncio.create_task(auto_delete_messages(message, msg))

if __name__ == "__main__":
    print("Bot started.")
    app.run()
