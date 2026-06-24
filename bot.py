# File: bot.py

import os
import re
import asyncio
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
# API CREDENTIALS CONFIGURATION
# ============================================
# Set these environment variables or replace directly with your credentials
API_ID = int(os.getenv("API_ID", "12345"))
API_HASH = os.getenv("API_HASH", "your_api_hash_here")
BOT_TOKEN = os.getenv("BOT_TOKEN", "your_bot_token_here")

# Initialize the Pyrogram Client
app = Client("master_scraper_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

# ============================================
# COMPILED REGULAR EXPRESSIONS
# ============================================
GDFLIX_STRATEGY_A = re.compile(r"url=(https?://gdflix\.dev/file/[^\s\"'&>]+)")
GDFLIX_STRATEGY_B = re.compile(r'(?i)[?&]url=(https?://(?:xpshort\.com|api\.minifyurls\.com)[^&"\'\s>]+)')
GDFLIX_STRATEGY_C = re.compile(r"(https?://(?:xpshort\.com|api\.minifyurls\.com)[^\s\"'`>\\#]+)")
GDFLIX_RAW_MATCH  = re.compile(r"(https?://gdflix\.dev/file/[^\s\"'`>\\#]+)")
NAME_FIELD_MATCH  = re.compile(r'(?i)\bName\s*:\s*')
TITLE_CLEAN_MATCH = re.compile(r'(?i)\b(gdflix|download|watch online)\b.*')
MEDIA_EXT_MATCH   = re.compile(r'(https?://[^\s<"\' ]+\.(?:mkv|mp4|avi|zip|rar|7z))')

# ============================================
# UTILITY FUNCTIONS & FORMATTERS
# ============================================
def clean_url(url: str) -> str:
    """Clean URL for Telegram HTML compatibility."""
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

def format_original_link(url: str) -> str:
    return f"🔗 <b>Original Link:</b> <code>{clean_url(url)}</code>"

def format_file_name(name: str) -> str:
    return f"📄 <b>File:</b> <code>{html.escape(name)}</code>"

def format_mirror_header(count: int) -> str:
    return f"📥 <b>Available Mirrors ({count}):</b>"

def format_download_link(label: str, url: str) -> str:
    emoji_map = {
        "Instant DL": "⚡",
        "Index Link": "📑",
        "Quick Link": "🚀",
        "Cloud Download": "☁️",
        "Pixeldrain DL": "📦",
        "Telegram Generate": "✈️",
        "Gofile / Multiup": "🔄",
        "GoFile Link": "🔄",
        "Direct Server": "💾",
        "FSL Server": "🔹",
        "ZipDisk Server": "💿",
        "PixelServer": "🖼️",
        "Buzz Server": "🐝",
        "Telegram File": "📱",
        "Direct File": "📎",
    }
    emoji = emoji_map.get(label, "📎")
    return f"{emoji} <b>{html.escape(label)}:</b> <code>{clean_url(url)}</code>"

# ============================================
# DEEP DE-ROUTING ROUTINES
# ============================================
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

# ============================================
# TARGET BYPASS RESOLVERS
# ============================================
def scrape_gofile(gofile_url: str) -> str:
    """Resolve GoFile share folders to direct download links."""
    api_url = f"https://gofileby.vercel.app/api/gofile?url={gofile_url.strip()}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "application/json, text/plain, */*"
    }
    try:
        response = requests.get(api_url, headers=headers, timeout=10, impersonate="chrome120")
        if response.status_code != 200:
            return "❌ Error: Gateway request rejected."

        try:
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
                return "❌ Error: No downloadable files found."

            lines = [format_original_link(gofile_url), "", "📁 <b>GoFile Mirrors</b>", ""]
            for idx, item in enumerate(file_list, 1):
                if not isinstance(item, dict):
                    continue
                name = item.get("name") or item.get("fileName") or f"File_{idx}"
                link = item.get("link") or item.get("directLink") or item.get("downloadLink")
                size = item.get("size") or item.get("fileSize") or ""

                if link:
                    size_info = f" ({size})" if size else ""
                    lines.append(f"📎 <b>File {idx}:</b> <code>{html.escape(str(name))}</code>{size_info}")
                    lines.append(f"   ⬇️ <code>{clean_url(link)}</code>\n")

            return "\n".join(lines)
        except ValueError:
            fallback_text = response.text.strip()
            if fallback_text.startswith("http"):
                return (
                    f"{format_original_link(gofile_url)}\n\n"
                    f"📁 <b>GoFile Mirror</b>\n\n"
                    f"⬇️ <code>{clean_url(fallback_text)}</code>"
                )
            return "❌ Error: Unparseable response from gateway."
    except Exception as error:
        return f"❌ GoFile Error: {str(error)}"

def extract_gdflix_from_tollyflix(tolly_url: str) -> list:
    """Extract GDFlix links from TollyFlix pages."""
    bot = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "android", "desktop": False})
    resolved_endpoints = []
    try:
        response = bot.get(tolly_url, timeout=12)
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
                redirect_trace = bot.get(shortcut_url, timeout=8)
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
    """Extract file details and download links from GDFlix."""
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Upgrade-Insecure-Requests": "1"
    }
    links, fastcloud_url, file_name = {}, None, "Media File"

    with requests.Session(impersonate="chrome120") as session:
        session.headers.update(headers)
        if proxies: session.proxies = proxies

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
                        parsed_name = text.split(":", 1)[1].strip()
                        if parsed_name and parsed_name.lower() != "file information":
                            file_name = parsed_name
                            break

            if file_name == "Media File" and soup.title:
                file_name = TITLE_CLEAN_MATCH.sub('', soup.title.get_text(strip=True)).strip(" -|")

            for anchor in soup.find_all("a", href=True):
                href = urljoin(url, anchor["href"])
                text = anchor.get_text(strip=True).upper()
                if not anchor["href"] or anchor["href"].startswith("#") or "javascript" in anchor["href"]: continue
                
                href = unwrap_url(href)
                
                if "GOFILE.IO" in href.upper() or "GOFILE" in text or "MULTIUP" in text or "GOFLIX" in href.upper() or "MULTIUP" in href.upper():
                    links["Gofile / Multiup"] = href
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

def extract_hub_links(html_content: str, base_url: str) -> dict:
    """Extract download links from HubCloud HTML."""
    soup = BeautifulSoup(html_content, "html.parser")
    server_links, seen_urls = {}, set()

    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href", "").strip()
        text = anchor.get_text(strip=True).upper()
        href_lower = href.lower()

        if not href or href.startswith("#") or "javascript" in href_lower: continue
        if any(x in text for x in ["LOGIN", "ACCOUNT", "SIGN", "TUTORIAL", "REFRESH", "HOME", "CLICK HERE", "CREATE", "ADMIN"]): continue

        is_download = False
        label = anchor.get_text(strip=True) or "Download Link"

        if any(x in text for x in ["DOWNLOAD", "GET", "LINK", "FILE", "MIRROR", "SERVER", "FSL", "ZIPDISK", "PIXEL", "BUZZ", "TELEGRAM"]):
            is_download = True
        if any(x in href_lower for x in ["download", "file", "get", "mirror", "fsl", "zipdisk", "pixel", "buzz"]):
            is_download = True

        if is_download:
            full_url = urljoin(base_url, href)
            if full_url not in seen_urls:
                seen_urls.add(full_url)
                label = re.sub(r'[\-_:]', '', label).strip()
                if not label or len(label) < 2:
                    if "fsl" in href_lower: label = "FSL Server"
                    elif "zipdisk" in href_lower: label = "ZipDisk Server"
                    elif "pixel" in href_lower: label = "PixelServer"
                    elif "buzz" in href_lower: label = "Buzz Server"
                    elif "telegram" in href_lower: label = "Telegram File"
                    else: label = "Download Link"
                label = re.sub(r'^Download\s+', '', label, flags=re.IGNORECASE)
                label = re.sub(r'\s+Download$', '', label, flags=re.IGNORECASE)
                server_links[label] = full_url
    return server_links

def scrape_hubcloud(url: str) -> str:
    """Scrape HubCloud for download links."""
    raw_proxy = os.getenv("SCRAPER_PROXY", "").strip()
    proxy_url = raw_proxy.replace("socks5://", "socks5h://") if raw_proxy.startswith("socks5://") else raw_proxy
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }
    cleaned_links = {}

    try:
        response = requests.get(url, proxies=proxies, headers=headers, timeout=15, impersonate="chrome120")
        if response.status_code != 200: return ""

        soup = BeautifulSoup(response.text, "html.parser")
        file_name = "Media File"
        title_tag = soup.find("title")
        if title_tag:
            file_name = re.sub(r'\s*[|•-].*$', '', title_tag.get_text(strip=True))

        all_links = extract_hub_links(response.text, url)
        generate_url = None
        for anchor in soup.find_all("a", href=True):
            if "Generate Direct Download Link" in anchor.get_text(strip=True) or "Generate" in anchor.get_text(strip=True):
                generate_url = anchor["href"]
                break

        if generate_url:
            time.sleep(3)
            try:
                gen_res = requests.get(
                    generate_url,
                    proxies=proxies,
                    headers={"Referer": url, "User-Agent": headers["User-Agent"]},
                    timeout=15,
                    impersonate="chrome120"
                )
                if gen_res.status_code == 200:
                    all_links.update(extract_hub_links(gen_res.text, generate_url))
            except:
                pass

        seen = set()
        for label, link in all_links.items():
            if link not in seen and link.startswith(("http://", "https://")):
                seen.add(link)
                clean_label = re.sub(r'[\-_:]', '', label).strip()
                if "fsl" in link.lower(): clean_label = "FSL Server"
                elif "zipdisk" in link.lower(): clean_label = "ZipDisk Server"
                elif "pixel" in link.lower(): clean_label = "PixelServer"
                elif "buzz" in link.lower(): clean_label = "Buzz Server"
                elif "telegram" in link.lower(): clean_label = "Telegram File"
                cleaned_links[clean_label] = link

        if not cleaned_links:
            match_file = MEDIA_EXT_MATCH.search(response.text)
            if match_file: cleaned_links["Direct File"] = match_file.group(1)

        if not cleaned_links: return ""

        lines = [
            format_original_link(url),
            "",
            "📁 <b>File Information</b>",
            format_file_name(file_name),
            "",
            format_mirror_header(len(cleaned_links)),
            ""
        ]
        for lbl, lnk in sorted(cleaned_links.items()):
            lines.append(format_download_link(lbl, lnk))

        return "\n".join(lines)
    except:
        return ""

def format_scraper_output(scraped_data: dict, bypassed_url: str) -> str:
    """Format scraped data into clean output with monospace links."""
    if not scraped_data or not scraped_data.get("links"): return ""
    file_name = scraped_data.get("file_name", "Media File")
    links = scraped_data.get("links", {})
    
    lines = [
        format_original_link(bypassed_url),
        "",
        "📁 <b>File Information</b>",
        format_file_name(file_name),
        "",
        format_mirror_header(len(links)),
        ""
    ]
    priority_order = ["Instant DL", "Index Link", "Quick Link"]
    for key in priority_order:
        if key in links:
            lines.append(format_download_link(key, links[key]))
            
    for label, target_url in links.items():
        if label not in priority_order:
            lines.append(format_download_link(label, target_url))
            
    return "\n".join(lines)

# ============================================
# ASYNC STATUS TRAFFIC ANIMATOR
# ============================================
async def progress_text_animator(msg: Message, stop_event: asyncio.Event):
    """Background animation tracker that flashes text frames sequentially."""
    frames = ["◐", "◓", "◑", "◒"]
    idx = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(f"⏳ <b>Resolving target destinations...</b> {frames[idx]}", parse_mode=ParseMode.HTML)
            idx = (idx + 1) % len(frames)
            await asyncio.sleep(0.8)
        except asyncio.CancelledError:
            break
        except:
            await asyncio.sleep(0.8)

# ============================================
# TELEGRAM CONCURRENT BULK HANDLER
# ============================================
@Client.on_message(
    (filters.command(["scrape", "scrap", "gd", "gdflix", "hubc", "hc", "hubhelp", "gdhelp"]) | filters.text) & 
    (filters.private | filters.group), 
    group=-1
)
async def unified_master_handler(client: Client, message: Message):
    if message.command and any(cmd in message.command for cmd in ["hubhelp", "gdhelp"]):
        help_text = (
            "🤖 <b>Master Scraper Help</b>\n\n"
            "📌 <b>Commands:</b>\n"
            "• <code>/gd</code> or <code>/gdflix</code> - Scrape GDFlix pages\n"
            "• <code>/hc</code> or <code>/hubc</code> - Scrape HubCloud mirrors\n"
            "• <code>/scrape</code> - Auto-detect and scrape links\n\n"
            "💡 <b>Usage:</b>\n"
            "Send a URL with any command or just paste a link directly.\n"
            "You can send multiple links at once (Up to 20 bulk targets) - processed in parallel."
        )
        await message.reply_text(help_text, parse_mode=ParseMode.HTML)
        return

    if message.command:
        if len(message.command) < 2: return
        payload = message.text.split(None, 1)[1]
    else:
        payload = message.text

    extracted_urls = re.findall(r'(https?://[^\s]+)', payload)[:20]
    urls = [unwrap_url(u) for u in extracted_urls]
    if not urls or not client.is_connected: return

    status_msg = await message.reply_text("⚡ <b>Initializing parallel bypass routes...</b>", quote=True, parse_mode=ParseMode.HTML)
    
    stop_signal = asyncio.Event()
    animation_task = asyncio.create_task(progress_text_animator(status_msg, stop_signal))
    
    compiled_blocks = []
    gate = asyncio.Semaphore(3)

    async def worker(url_node: str):
        async with gate:
            if not client.is_connected: return
            url_lower = url_node.lower()

            if "gofile.io" in url_lower:
                res = await asyncio.to_thread(scrape_gofile, url_node)
                if res: compiled_blocks.append(res)
            elif "hubcloud" in url_lower:
                res = await asyncio.to_thread(scrape_hubcloud, url_node)
                if res: compiled_blocks.append(res)
            elif any(domain in url_lower for domain in ["tollyflix.", "tollyflix.one", "tollyflix.com"]):
                inner_urls = await asyncio.to_thread(extract_gdflix_from_tollyflix, url_node)
                if inner_urls:
                    for inner_url in inner_urls:
                        if not client.is_connected: return
                        unwrapped_inner = unwrap_url(inner_url)
                        if "gdflix.dev" not in unwrapped_inner.lower():
                            compiled_blocks.append(
                                f"{format_original_link(unwrapped_inner)}\n\n"
                                f"🔄 <b>Alternative Shortener Target:</b> <code>{clean_url(unwrapped_inner)}</code>"
                            )
                        else:
                            data = await asyncio.to_thread(scrape_gdflix, unwrapped_inner)
                            formatted = format_scraper_output(data, unwrapped_inner)
                            if formatted: compiled_blocks.append(formatted)
            elif any(domain in url_lower for domain in ["gdflix", "goflix.sbs", "multiup"]):
                data = await asyncio.to_thread(scrape_gdflix, url_node)
                formatted = format_scraper_output(data, url_node)
                if formatted: compiled_blocks.append(formatted)
            else:
                compiled_blocks.append(f"{format_original_link(url_node)}\n\nℹ️ <b>Unknown unsupported asset footprint signature.</b>")

    try:
        await asyncio.gather(*[worker(url) for url in urls])
    finally:
        stop_signal.set()
        animation_task.cancel()
        await asyncio.gather(animation_task, return_exceptions=True)

    try: await status_msg.delete()
    except: pass

    if not client.is_connected: return
    if not compiled_blocks:
        await message.reply_text("❌ <b>Error: Failed to extract structural data targets.</b>", parse_mode=ParseMode.HTML)
        return

    # Deliver output chunks respecting maximum Telegram limits 
    for block in compiled_blocks:
        if not client.is_connected: break
        if len(block) > 4096:
            chunks = [block[i:i+4096] for i in range(0, len(block), 4096)]
            for chunk in chunks:
                if client.is_connected:
                    await message.reply_text(chunk, disable_web_page_preview=True, parse_mode=ParseMode.HTML)
        else:
            await message.reply_text(block, disable_web_page_preview=True, parse_mode=ParseMode.HTML)

# ============================================
# APPLICATION RUNNER
# ============================================
if __name__ == "__main__":
    print("🚀 Master Scraper Bot Starting...")
    app.run()
