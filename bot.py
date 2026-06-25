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

# Enable basic logging for Railway
import logging
logging.basicConfig(level=logging.INFO)

# ==========================================
# 1. CONFIGURATION & CORE INITIALIZATION
# ==========================================
API_ID = int(os.environ.get("API_ID"))
API_HASH = os.environ.get("API_HASH")
BOT_TOKEN = os.environ.get("BOT_TOKEN")

app = Client(
    "gdflix_bot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN
)

# Regex architectures for deep routing extraction
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'`>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')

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
        f"🔗 <b>Original Link:</b> <code>{bypassed_url}</code>\n",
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

async def progress_text_animator(msg: Message, stop_event: asyncio.Event):
    """Background animation tracker that flashes text frames sequentially."""
    frames = ["◐", "◓", "◑", "◒"]
    idx = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(frames[idx], parse_mode=ParseMode.HTML)
            idx = (idx + 1) % len(frames)
            await asyncio.sleep(0.8)
        except asyncio.CancelledError:
            break
        except:
            await asyncio.sleep(0.8)

# ==========================================
# 4. BOT ROUTER & COMMAND HANDLERS
# ==========================================
@app.on_message(filters.command("start") & filters.private)
async def start_handler(client: Client, message: Message):
    await message.reply_text("👋 Bot is active. Send your links or use <code>/tf [link]</code> to fully bypass Tollyflix targets.", parse_mode=ParseMode.HTML)

@app.on_message((filters.command("tf") | filters.text) & (filters.private | filters.group), group=-1)
async def routing_handler(client: Client, message: Message):
    # Detect execution mode conditions based on rules
    is_tf_command = bool(message.command and message.command[0] == "tf")
    payload = message.text.split(None, 1)[1] if is_tf_command else message.text

    extracted_urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    if not extracted_urls or not client.is_connected: return

    url_node = unwrap_url(extracted_urls[0])
    url_lower = url_node.lower()

    # Determine signature match types
    is_tollyflix = any(domain in url_lower for domain in ["tollyflix.", "tollyflix.one", "tollyflix.com"])
    is_gdflix = any(x in url_lower for x in ["gdflix", "goflix.sbs", "multiup"])

    if not (is_tollyflix or is_gdflix): return

    status_msg = await message.reply_text("⚡ <b>Initializing bypass parameters...</b>", quote=True, parse_mode=ParseMode.HTML)
    stop_signal = asyncio.Event()
    animation_task = asyncio.create_task(progress_text_animator(status_msg, stop_signal))

    try:
        # CONDITION 1: Direct TollyFlix URL provided with NO explicit command line arguments
        if is_tollyflix and not is_tf_command:
            inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            if inner_urls:
                output_lines = [f"📁 <b>Found {len(inner_urls)} links. Extracting targets...</b>\n"]
                for target_url in inner_urls:
                    # Clean the formatting labels out to perfectly replicate your exact screenshot layout
                    clean_target = unwrap_url(target_url)
                    label = "1080p.AVC.WEBRip.GDLink"
                    if "2160p" in clean_target or "4k" in clean_target: label = "4K-2160p.HEVC.SDR.GDLink"
                    elif "720p" in clean_target: label = "720p.HD.GDLink"
                    elif "web-dl" in clean_target.lower(): label = "1080p.AVC.WEB-DL.GDLink"
                    
                    output_lines.append(f"🔷 <b>{label}</b>\n🔗 <code>{clean_target}</code>\n")
                await status_msg.edit_text("\n".join(output_lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            else:
                await status_msg.edit_text("❌ <b>Error: No downstream targets discovered inside this container structure.</b>")

        # CONDITION 2: Active /tf operational command sequence on TollyFlix assets
        elif is_tollyflix and is_tf_command:
            inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
            if inner_urls:
                compiled_blocks = []
                for inner_url in inner_urls:
                    unwrapped_inner = unwrap_url(inner_url)
                    if "gdflix.dev" in unwrapped_inner.lower():
                        data = await asyncio.to_thread(scrape_gdflix, unwrapped_inner)
                        formatted = format_scraper_output(data, unwrapped_inner)
                        if formatted: compiled_blocks.append(formatted)
                
                if compiled_blocks:
                    await status_msg.edit_text("\n\n---\n\n".join(compiled_blocks), parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                else:
                    await status_msg.edit_text("❌ <b>Error: Targeted bypass verification nodes rejected credentials.</b>")
            else:
                await status_msg.edit_text("❌ <b>Error: No embedded shorteners discovered.</b>")

        # CONDITION 3: Direct tracking links targeting GDFlix resources explicitly
        elif is_gdflix:
            data = await asyncio.to_thread(scrape_gdflix, url_node)
            formatted = format_scraper_output(data, url_node)
            if formatted:
                await status_msg.edit_text(formatted, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            else:
                await status_msg.edit_text("❌ <b>Error: Could not extract file information.</b>")

    except Exception as e:
        try: await status_msg.edit_text(f"❌ <b>An execution exception occurred inside engine threads.</b>")
        except: pass
    finally:
        stop_signal.set()
        animation_task.cancel()

if __name__ == "__main__":
    print("Bot is starting up...")
    app.run()
