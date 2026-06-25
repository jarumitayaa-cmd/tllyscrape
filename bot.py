import os
import re
import asyncio
import html
from curl_cffi import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message
import cloudscraper

def clean_url(url: str) -> str:
    """
    Escapes spaces and invalid characters inside links to ensure
    Telegram's HTML parser renders them perfectly.
    """
    if not url:
        return ""
    return url.strip().replace(" ", "%20").replace('"', '%22').replace('<', '%3C').replace('>', '%3E')


# ----------------------------------------------------
# 1. TOLLYFLIX EXTRACTOR ENGINE
# ----------------------------------------------------
def extract_gdflix_from_tollyflix(tolly_url: str) -> list:
    """
    Bypasses TollyFlix using cloudscraper mobile fingerprinting, parses 
    text instances labeled 'GDLink', and tracks redirect history arrays.
    """
    scraper = cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "android", "desktop": False}
    )
    
    gdflix_urls = []
    try:
        response = scraper.get(tolly_url, timeout=15)
        if response.status_code != 200:
            return []

        soup = BeautifulSoup(response.text, "html.parser")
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
                if "/links/" in href and href not in items:
                    items.append(href)

        for target_url in items:
            try:
                r = scraper.get(target_url, timeout=10)
                raw_payload = r.text + r.url
                for h in r.history:
                    raw_payload += h.url

                m = re.search(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)", raw_payload)
                if m:
                    final_url = m.group(1)
                    if final_url not in gdflix_urls:
                        gdflix_urls.append(final_url)
                    continue

                m2 = re.search(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)", raw_payload)
                if m2:
                    final_url = m2.group(1).split("\\")[0]
                    if final_url not in gdflix_urls:
                        gdflix_urls.append(final_url)
            except:
                pass
    except:
        pass

    return gdflix_urls


# ----------------------------------------------------
# 2. GDFLIX DEEP SCRAPER ENGINE (NO PROXY)
# ----------------------------------------------------
def scrape_gdflix(url: str) -> dict:
    """
    Scrapes a single GDFlix landing page, follows inner FastCloud mirrors,
    and returns a structured dictionary containing the file name and all active links.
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
                return None
                
            soup = BeautifulSoup(response.text, "html.parser")

            for element in soup.find_all(string=re.compile(r'(?i)\bName\s*:\s*')):
                text_match = element.strip()
                if ":" in text_match:
                    parsed_name = text_match.split(":", 1)[1].strip()
                    if parsed_name and parsed_name.lower() != "file information":
                        file_name = parsed_name
                        break
            
            if file_name == "Premium Media File":
                for tag in soup.find_all(["p", "div", "li", "span", "td"]):
                    text = tag.get_text(strip=True)
                    if text.upper().startswith("NAME :") or text.upper().startswith("NAME:"):
                        parsed_name = text.split(":", 1)[1].strip()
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

            return {"file_name": file_name, "links": links}
        except Exception:
            return None


# ----------------------------------------------------
# 3. SHARED HTML PRESENTATION BUILDER
# ----------------------------------------------------
def format_scraper_output(scraped_data: dict, source_url: str) -> str:
    if not scraped_data or not scraped_data.get("links"): return ""
    file_name = scraped_data.get("file_name", "Premium Media File")
    links = scraped_data.get("links", {})

    lines = [
        "✨ <b> Fɪʟᴇ ᴅᴇᴛᴀɪʟs</b>",
        f"🎬 <b>File Name :</b> <code>{html.escape(file_name)}</code>\n",
        "⚡ <b>ᴀᴠᴀɪʟᴀʙʟᴇ ᴅᴏᴡɴʟᴏᴀᴅ sᴇʀᴠᴇʀs :</b>"
    ]
    if "Index Link" in links: lines.append(f"💎 <b>Index Link</b> : <a href=\"{clean_url(links['Index Link'])}\">Link</a>")
    if "Quick Link" in links: lines.append(f"🚀 <b>Quick Link</b> : <a href=\"{clean_url(links['Quick Link'])}\">Link</a>")
    
    emojis = {"Instant DL": "📥", "Cloud Download": "☁️", "Pixeldrain DL": "🌀", "Telegram Generate": "🤖", "Direct Server": "🌐"}
    for label, target_url in links.items():
        if label not in ["Index Link", "Quick Link"]:
            emoji = emojis.get(label, "🔗")
            lines.append(f"{emoji} <b>{label}</b> : <a href=\"{clean_url(target_url)}\">Link</a>")
            
    return "\n".join(lines)


# ----------------------------------------------------
# 4. UNIFIED HIGH-PRIORITY MULTI-MODE HANDLER
# ----------------------------------------------------
@Client.on_message(
    (filters.command(["start", "scrape", "scrap", "gd", "gdflix", "gdhelp"]) | filters.text) & 
    (filters.private | filters.group),
    group=-1
)
async def unified_master_handler(client: Client, message: Message):
    # Handle /start command directly
    if message.command and "start" in message.command:
        start_text = (
            "👋 <b>Welcome to TollyFlix & GDFlix Bypass Bot!</b>\n\n"
            "I am fully active and running on Railway. You can send me links directly "
            "or use commands to bypass setups.\n\n"
            "💡 <b>How to use:</b>\n"
            "• Simply paste your TollyFlix or GDFlix links here in private chat.\n"
            "• Or use <code>/gd [link]</code> inside your groups."
        )
        await message.reply_text(start_text, parse_mode=ParseMode.HTML)
        return

    # Short circuit for help commands
    if message.command and "gdhelp" in message.command:
        help_text = (
            "📚 <b>Master Link Extractor Core Help Menu</b>\n\n"
            "<b>Supported Commands:</b>\n"
            "• <code>/gd</code> or <code>/gdflix</code> - Parse GDFlix pages\n"
            "• <code>/scrape</code> - Unified Scraper tool\n\n"
            "💡 <b>Pro-Tip:</b> You don't need commands in Private Chats! Just paste the links directly."
        )
        await message.reply_text(help_text, parse_mode=ParseMode.HTML)
        return

    # Extract payloads safely
    if message.command:
        if len(message.command) < 2: return
        raw_payload = message.text.split(None, 1)[1]
    else:
        raw_payload = message.text

    urls = re.findall(r'(https?://[^\s]+)', raw_payload)[:20]
    if not urls or not client.is_connected: return

    status_msg = await message.reply_text(
        "⚡ <b>Analyzing target source elements...</b>", 
        quote=True,
        parse_mode=ParseMode.HTML
    )
    
    compiled_blocks = []
    gate = asyncio.Semaphore(3)

    async def worker(url_node: str):
        async with gate:
            if not client.is_connected: return
            url_lower = url_node.lower()

            # Route 1: TollyFlix Redirection Hops
            if any(x in url_lower for x in ["tollyflix.", "tollyflix.one", "tollyflix.com"]):
                try: await status_msg.edit_text("🔍 <b>Crawling movie elements from TollyFlix Article...</b>", parse_mode=ParseMode.HTML)
                except: pass
                inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
                if inner_urls:
                    try: await status_msg.edit_text(f"⚡ <b>Deep-scraping {len(inner_urls)} files from page targets...</b>", parse_mode=ParseMode.HTML)
                    except: pass
                    for inner_url in inner_urls:
                        if not client.is_connected: return
                        data = await asyncio.to_thread(scrape_gdflix, inner_url)
                        formatted = format_scraper_output(data, inner_url)
                        if formatted: compiled_blocks.append(formatted)

            # Route 2: Standard Direct GDFlix Links / Fallback Route
            else:
                data = await asyncio.to_thread(scrape_gdflix, url_node)
                formatted = format_scraper_output(data, url_node)
                if formatted: compiled_blocks.append(formatted)

    await asyncio.gather(*[worker(url) for url in urls])

    if not client.is_connected: return
    if not compiled_blocks:
        try: await status_msg.edit_text("❌ Download links unavailable or verification timed out.", parse_mode=ParseMode.HTML)
        except: pass
        return

    # Slices text blocks into standard message segments below Telegram limits
    chunks = []
    current_chunk = ""
    for block in compiled_blocks:
        if len(current_chunk) + len(block) + 25 > 4000:
            chunks.append(current_chunk)
            current_chunk = block
        else:
            current_chunk = f"{current_chunk}\n\n✨🚀✨\n\n{block}" if current_chunk else block
    if current_chunk: chunks.append(current_chunk)

    # Dispatch text responses cleanly
    try:
        if client.is_connected:
            if len(chunks) > 1 or len(chunks[0]) > 4096:
                await status_msg.delete()
                for chunk in chunks:
                    if client.is_connected:
                        await message.reply_text(chunk, disable_web_page_preview=True, parse_mode=ParseMode.HTML)
            else:
                await status_msg.edit_text(chunks[0], disable_web_page_preview=True, parse_mode=ParseMode.HTML)
    except:
        pass


# ----------------------------------------------------
# 5. EXECUTION & INITIALIZATION SYSTEM (RAILWAY ENV)
# ----------------------------------------------------
if __name__ == "__main__":
    # Pull variables matching your Railway environment configuration exactly
    API_ID = os.getenv("API_ID")
    API_HASH = os.getenv("API_HASH")
    BOT_TOKEN = os.getenv("BOT_TOKEN")

    # Double check that variables are present
    if not all([API_ID, API_HASH, BOT_TOKEN]):
        raise ValueError(
            "CRITICAL CONFIG ERROR: Missing keys! Ensure API_ID, API_HASH, and "
            "BOT_TOKEN are fully saved inside your Railway dashboard variables panel!"
        )

    app = Client(
        "tolly_gd_scraper_bot",
        api_id=int(API_ID),  # String to Integer conversion
        api_hash=API_HASH,
        bot_token=BOT_TOKEN
    )
    
    print("----------------------------------------")
    print("🚀 Tollyflix & GDFlix Bypass Core Online!")
    print("----------------------------------------")
    
    app.run()
