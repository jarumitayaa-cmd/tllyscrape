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
# 🔍 REGEX ARCHITECTURES FOR TOONWORLD
# ============================================
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:[a-zA-Z0-9\-]+\.)*(?:xpshort\.com|api\.minifyurls\.com|toonworld4all\.[a-zA-Z]+)[^\s\"'`>\\#]*)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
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

def resolve_redirect_url(target_url, session) -> str:
    target_url = unwrap_url(target_url)
    try:
        response = session.get(target_url, timeout=5, allow_redirects=True)
        return unwrap_url(response.url)
    except: return target_url

# ============================================
# 📡 EXTRACTION SCRAPING ENGINES
# ============================================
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

            # Match raw gdflix links inside layouts or transit frames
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
                    
                # Recursive tracking layer scanning episode layouts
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
app = Client("toonworld_bypasser_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

@app.on_message(filters.command("start") & filters.private)
async def start_handler(client: Client, message: Message):
    await message.reply_text("👋 <b>Welcome!</b>\nSend me Toonworld links to extract and scrape their files.")

@app.on_message((filters.command(["scrape", "tw"]) | filters.text) & (filters.private | filters.group))
async def toonworld_master_handler(client: Client, message: Message):
    payload = message.text.split(None, 1)[1] if message.command else message.text
    extracted = re.findall(r'(https?://[^\s]+)', payload)[:10]
    urls = [unwrap_url(u) for u in extracted if "toonworld" in u.lower()]
    if not urls or not client.is_connected: return

    status_msg = await message.reply_text("⚡ <b>Scraping Toonworld Layouts...</b>", quote=True)
    compiled = []

    for url_node in urls:
        inner = await asyncio.to_thread(extract_gdflix_from_toonworld, url_node)
        if inner:
            for iu in inner:
                if "gdflix.dev" in iu.lower():
                    data = await asyncio.to_thread(scrape_gdflix, iu)
                    fmt = format_scraper_output(data, iu)
                    if fmt: compiled.append(fmt)
                else: 
                    compiled.append(f"🔗 <b>Resolved Mirror:</b> <a href=\"{clean_url(iu)}\">Link Target</a>")
        else:
            compiled.append(f"❌ <b>Failed to extract valid download paths from:</b>\n<code>{url_node}</code>")

    if not compiled:
        await status_msg.edit_text("❌ <b>No targets tracked. Ensure the links are valid.</b>")
        return

    await status_msg.edit_text("\n\n---\n\n".join(compiled), disable_web_page_preview=True)

if __name__ == "__main__":
    print("Toonworld Scraper Bot started...")
    app.run()
