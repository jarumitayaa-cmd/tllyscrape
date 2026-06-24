import os
import re
import asyncio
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
# ⚙️ CONFIGURATION & VARIABLES
# ============================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
API_ID = int(os.getenv("API_ID", "0"))  
API_HASH = os.getenv("API_HASH", "YOUR_API_HASH_HERE")

# ============================================
# 🔍 REGEX ARCHITECTURES FOR EXTRACTION
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:[a-zA-Z0-9\-]+\.)*(?:xpshort\.com|api\.minifyurls\.com|toonworld4all\.[a-zA-Z]+)[^\s\"'`>\\#]*)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')

# ============================================
# 🛠️ UTILITY & HELPER FUNCTIONS
# ============================================
def clean_url(url: str) -> str:
    if not url: return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')

def unwrap_url(target_link: str) -> str:
    if not target_link: return ""
    if "fastcdn-dl.pages.dev" in target_link.lower():
        parsed = urllib.parse.urlparse(target_link)
        queries = urllib.parse.parse_qs(parsed.query)
        if "url" in queries:
            return urllib.parse.unquote(queries["url"][0])
    return target_link

def extract_gofile_from_mirror(mirror_url, session) -> str:
    try:
        response = session.get(mirror_url, timeout=5)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = urllib.parse.urljoin(mirror_url, anchor["href"])
                unwrapped = unwrap_url(href)
                if "gofile.io" in unwrapped.lower(): return unwrapped
    except: pass
    return ""

def trace_busycdn_chain(target_url, session) -> str:
    try:
        response = session.get(target_url, timeout=6, allow_redirects=True)
        final_url = unwrap_url(response.url)
        if response.status_code == 200 and "busycdn" in target_url.lower():
            script_match = re.search(r'(?i)(?:window\.location\.href|const\s+downloadUrl|let\s+link)\s*=\s*[\'"]([^\'"]+)[\'"]', response.text)
            if script_match: return script_match.group(1)
            soup = BeautifulSoup(response.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = urllib.parse.urljoin(final_url, anchor["href"])
                text = anchor.get_text(strip=True).upper()
                if "DOWNLOAD" in text or "CLICK HERE" in text or "FSL" in href.upper():
                    if not any(x in href.lower() for x in ["login", "register", "telegram"]): return href
        return final_url
    except: return target_url

def resolve_redirect_url(target_url, session) -> str:
    target_url = unwrap_url(target_url)
    if "goflix.sbs" in target_url.lower() or "multiup" in target_url.lower():
        gofile_target = extract_gofile_from_mirror(target_url, session)
        if gofile_target: return gofile_target

    if "busycdn" in target_url.lower():
        return trace_busycdn_chain(target_url, session)

    try:
        response = session.get(target_url, timeout=5, allow_redirects=True)
        return unwrap_url(response.url)
    except: return target_url

# ============================================
# 📡 EXTRACTION SCRAPING ENGINES
# ============================================
def scrape_gofile(gofile_url: str) -> str:
    api_url = f"https://gofileby.vercel.app/api/gofile?url={gofile_url.strip()}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "application/json, text/plain, */*"
    }
    try:
        response = requests.get(api_url, headers=headers, timeout=10, impersonate="chrome120")
        if response.status_code != 200:
            return f"❌ <b>Error: GoFile engine returned code ({response.status_code}).</b>"
        data = response.json()
        file_list = []
        if isinstance(data, dict):
            if "files" in data: file_list = data["files"]
            elif "data" in data and "files" in data["data"]: file_list = data["data"]["files"]
            elif "link" in data or "directLink" in data: file_list = [data]
        elif isinstance(data, list): file_list = data

        if not file_list: return "❌ <b>Error: Empty GoFile response signature.</b>"

        lines = [f"🔗 <b>Original Link:</b> <a href=\"{clean_url(gofile_url)}\">Click Here</a>\n", "📂 <b>GoFile Content:</b>\n"]
        for idx, item in enumerate(file_list, 1):
            if not isinstance(item, dict): continue
            name = item.get("name") or item.get("fileName") or f"File_{idx}"
            link = item.get("link") or item.get("directLink") or item.get("downloadLink")
            size = item.get("size") or item.get("fileSize") or ""
            size_info = f" [Size: {size}]" if size else ""
            if link:
                lines.append(f"📄 File {idx}: <code>{html.escape(str(name))}</code>{size_info}\n📥 Target: <a href=\"{clean_url(link)}\">Download File</a>\n")
        return "\n".join(lines)
    except Exception as e:
        return f"❌ <b>Error resolving GoFile:</b> <code>{str(e)}</code>"

def extract_gdflix_from_tollyflix(tolly_url: str) -> list:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    resolved_endpoints = []
    try:
        response = bot.get(tolly_url, timeout=8)
        if response.status_code != 200: return []
        soup = BeautifulSoup(response.text, "html.parser")
        candidates = []
        for item in soup.find_all(string=re.compile(r"GDLink", re.I)):
            parent = item.find_parent(["tr", "li", "div"])
            if not parent: continue
            anchors = parent.find_all("a", href=True)
            if not anchors and item.parent.name == "a": anchors = [item.parent]
            for a in anchors:
                href = a["href"].strip()
                if "/links/" in href and href not in candidates: candidates.append(href)

        for shortcut_url in candidates:
            try:
                redirect_trace = bot.get(shortcut_url, timeout=6)
                payload = redirect_trace.text + redirect_trace.url
                for frame in redirect_trace.history: payload += frame.url

                match_raw = GDFLIX_RAW_MATCH.search(payload)
                if match_raw:
                    target = match_raw.group(1).split("\\")[0]
                    if target not in resolved_endpoints: resolved_endpoints.append(target)
            except: pass
    except: pass
    return resolved_endpoints

def extract_gdflix_from_toonworld(tw_url: str) -> list:
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})
    resolved_endpoints = []
    visited_pool = set()

    def deep_crawl(current_url):
        if current_url in visited_pool or len(visited_pool) > 15: return
        visited_pool.add(current_url)
        try:
            res = bot.get(current_url, timeout=8)
            if res.status_code != 200: return
            payload = res.text + res.url
            for h in res.history: payload += h.url

            # Match raw gdflix links anywhere inside scripts or landing texts
            gdflix_match = GDFLIX_RAW_MATCH.search(payload)
            if gdflix_match:
                found = gdflix_match.group(1).split("\\")[0].split('"')[0].split("'")[0]
                if found not in resolved_endpoints: 
                    resolved_endpoints.append(found)

            soup = BeautifulSoup(res.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                href = urljoin(current_url, anchor["href"].strip())
                text = anchor.get_text(strip=True).upper()
                
                if any(x in href.lower() for x in ["telegram.me", "t.me", "wp-content", "javascript:", "#", "twitter.com", "facebook.com"]): 
                    continue
                
                if "gdflix.dev" in href.lower():
                    if href not in resolved_endpoints: resolved_endpoints.append(href)
                    continue
                    
                # Crawl inside alternative redirects and numeric episode buttons
                if any(x in href.lower() for x in ["/episode/", "/redirect/", "go.toonworld", "links.toonworld", "toonworld4all"]) or text.isdigit() or "DOWNLOAD" in text or "GDLINK" in text:
                    deep_crawl(href)
        except: pass

    deep_crawl(tw_url)
    return list(set(resolved_endpoints))

def scrape_gdflix(url: str) -> dict:
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxies = {"http": raw_proxy, "https": raw_proxy} if raw_proxy else None
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
    }
    links, fastcloud_url, file_name = {}, None, "Premium Media File"

    try:
        with requests.Session(impersonate="chrome120") as session:
            if proxies: session.proxies = proxies
            session.headers.update(headers)
            response = session.get(url, timeout=10)
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, "html.parser")
                if soup.title: file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

                for anchor in soup.find_all("a", href=True):
                    href = unwrap_url(urljoin(url, anchor["href"]))
                    text = anchor.get_text(strip=True).upper()
                    
                    # Enhanced string-checking filters supporting new layout variant formats
                    if "gofile.io" in href.lower() or "GOFILE" in text: 
                        links["GoFile Link"] = href
                    elif any(x in text for x in ["INSTANT", "SPEED", "HIGH SPEED", "RE-DL"]): 
                        links["Instant DL"] = href
                    elif "fastcloud" in href.lower() or "FAST CLOUD" in text or "ZIPDISK" in text: 
                        fastcloud_url = href
                    elif any(x in text for x in ["DOWNLOAD", "MIRROR", "SERVER", "DRIVE"]): 
                        links[f"Mirror ({text[:14].strip()})"] = href

                if fastcloud_url:
                    fc_res = session.get(fastcloud_url, timeout=8)
                    if fc_res.status_code == 200:
                        fc_soup = BeautifulSoup(fc_res.text, "html.parser")
                        for fc_a in fc_soup.find_all("a", href=True):
                            fc_text = fc_a.get_text(strip=True).lower()
                            if "index" in fc_text or "download" in fc_text or "direct" in fc_text:
                                links["Index Link"] = urljoin(fastcloud_url, fc_a["href"])
                                break

                redirected = {}
                for label, target in links.items(): 
                    redirected[label] = resolve_redirect_url(target, session)
                return {"file_name": file_name, "links": redirected}
    except: pass
    return {"file_name": "Premium Media File", "links": {"Direct Link": url}}

def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"): return ""
    file_name = scraped_data.get("file_name", "Premium Media File")
    links = scraped_data.get("links", {})
    lines = [
        f"🔗 <b>Original Link:</b> <a href=\"{clean_url(bypassed_url)}\">Click Here</a>\n",
        f"📝 <b>Name:</b> <code>{html.escape(file_name)}</code>\n",
        "🚀 <b>Mirrors Found:</b>"
    ]
    for label, target_url in links.items():
        lines.append(f"🔹 <b>{label}:</b> <a href=\"{clean_url(target_url)}\">Link</a>")
    return "\n".join(lines)

# ============================================
# 🤖 BOT INVOCATION INTERFACE & HANDLERS
# ============================================
app = Client("link_bypasser_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

@app.on_message(filters.command("start") & filters.private)
async def start_handler(client: Client, message: Message):
    await message.reply_text("👋 <b>Welcome!</b>\nSend me any GDFlix, Tollyflix, GoFile, or Toonworld4all links to extract components.")

@app.on_message((filters.command(["scrape", "tf", "gd", "gdflix"]) | filters.text) & (filters.private | filters.group))
async def gdflix_master_handler(client: Client, message: Message):
    payload = message.text.split(None, 1)[1] if message.command else message.text
    extracted = re.findall(r'(https?://[^\s]+)', payload)[:10]
    urls = [unwrap_url(u) for u in extracted]
    urls = [u for u in urls if any(x in u.lower() for x in ["gdflix", "tollyflix", "gofile.io", "goflix.sbs", "multiup", "toonworld"])]
    if not urls or not client.is_connected: return

    status_msg = await message.reply_text("⚡ <b>Bypassing and Scraping Layouts...</b>", quote=True)
    compiled = []

    for url_node in urls:
        url_lower = url_node.lower()
        if "gofile.io" in url_lower:
            res = await asyncio.to_thread(scrape_gofile, url_node)
            if res: compiled.append(res)
        elif "toonworld" in url_lower:
            inner = await asyncio.to_thread(extract_gdflix_from_toonworld, url_node)
            if inner:
                for iu in inner:
                    if "gdflix.dev" in iu.lower():
                        data = await asyncio.to_thread(scrape_gdflix, iu)
                        fmt = format_scraper_output(data, iu)
                        if fmt: compiled.append(fmt)
                    else: 
                        compiled.append(f"🔗 <b>Resolved Toonworld Mirror:</b> <a href=\"{clean_url(iu)}\">Link Target</a>")
            else:
                compiled.append(f"❌ <b>Failed to extract valid download paths from Toonworld URL.</b>")
        elif any(d in url_lower for d in ["tollyflix.", "tollyflix.one"]):
            inner = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            for iu in inner:
                data = await asyncio.to_thread(scrape_gdflix, iu)
                fmt = format_scraper_output(data, iu)
                if fmt: compiled.append(fmt)
        elif any(x in url_lower for x in ["gdflix", "goflix.sbs", "multiup"]):
            data = await asyncio.to_thread(scrape_gdflix, url_node)
            fmt = format_scraper_output(data, url_node)
            if fmt: compiled.append(fmt)

    if not compiled:
        await status_msg.edit_text("❌ <b>Could not trace elements across targets. Ensure links are alive.</b>")
        return

    await status_msg.edit_text("\n\n---\n\n".join(compiled), disable_web_page_preview=True)

if __name__ == "__main__":
    print("Bot is starting up smoothly...")
    app.run()
