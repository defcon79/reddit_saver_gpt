from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from html import unescape
import os
import random
import re
import time
from urllib.parse import urlparse

import requests

from sr_common import iter_comments, log


UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
MEDIA_EXT_RE = re.compile(r"\.(jpe?g|png|gif|webp|avif|bmp|svg|mp4|webm|mov|m4v)(\?|$)", re.I)
URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
GIPHY_HOST_RE = re.compile(r"(^|\.)giphy\.com$", re.I)


def find_media_urls_in_html(html: str) -> set[str]:
    if not html:
        return set()
    urls = set()
    for u in re.findall(r'<img[^>]+?src=["\']([^"\']+)["\']', html, re.I):
        urls.add(unescape(u))
    for href in re.findall(r'href=["\']([^"\']+)["\']', html, re.I):
        u = unescape(href)
        if is_media_url(u):
            urls.add(u)
    for u in URL_RE.findall(html):
        nu = unescape(u)
        if is_media_url(nu):
            urls.add(nu)
    return urls


def is_media_url(url: str) -> bool:
    if not url:
        return False
    u = url.lower()
    if u.startswith("data:"):
        return False
    if MEDIA_EXT_RE.search(u):
        return True
    if "preview.redd.it/" in u or "i.redd.it/" in u:
        return True
    if "v.redd.it/" in u and ("dash_" in u or "hls" in u):
        return True
    host = (urlparse(url).hostname or "").lower()
    if host and GIPHY_HOST_RE.search(host):
        return True
    return False


def media_kind(url: str) -> str:
    u = (url or "").lower()
    if re.search(r"\.(mp4|webm|mov|m4v)(\?|$)", u) or "v.redd.it/" in u:
        return "video"
    return "image"


def collect_all_media_urls(post: dict, comments: list[dict]) -> set[str]:
    urls = set(post.get("images", []))
    v = post.get("video")
    if v and v.get("poster"):
        urls.add(v["poster"])
    if v and v.get("fallback_url"):
        urls.add(v["fallback_url"])
    urls.update(find_media_urls_in_html(post.get("self_html", "")))
    for c in iter_comments(comments):
        urls.update(find_media_urls_in_html(c.get("html", "")))
    return {u for u in urls if is_media_url(u)}


def extract_linked_media(html: str) -> list[str]:
    if not html:
        return []
    out = []
    seen = set()
    for href in re.findall(r'href=["\']([^"\']+)["\']', html, re.I):
        u = unescape(href)
        if not is_media_url(u) or u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


def inject_inline_media(html: str) -> str:
    linked = extract_linked_media(html)
    if not linked:
        return html
    blocks = []
    for u in linked[:8]:
        if media_kind(u) == "video":
            blocks.append(
                f'<div class="inline-media"><a href="{u}" target="_blank">&lt;video&gt;</a>'
                f'<video controls preload="metadata"><source src="{u}" type="video/mp4"></video></div>'
            )
        else:
            blocks.append(
                f'<div class="inline-media"><a href="{u}" target="_blank">&lt;image&gt;</a>'
                f'<img src="{u}" loading="lazy"></div>'
            )
    return html + "".join(blocks)


def inject_inline_media_everywhere(post: dict, comments: list[dict]) -> None:
    if post.get("self_html"):
        post["self_html"] = inject_inline_media(post["self_html"])
    for c in iter_comments(comments):
        if c.get("html"):
            c["html"] = inject_inline_media(c["html"])


def _extract_giphy_media_url(page_html: str) -> str | None:
    patterns = [
        r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'"mp4"\s*:\s*"(https?:\\/\\/[^"\\]+)"',
        r'"gif"\s*:\s*"(https?:\\/\\/[^"\\]+)"',
    ]
    for pat in patterns:
        m = re.search(pat, page_html or "", re.I)
        if not m:
            continue
        return unescape(m.group(1).replace("\\/", "/"))
    return None


def resolve_media_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not host or not GIPHY_HOST_RE.search(host) or MEDIA_EXT_RE.search(url.lower()):
        return url
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": UA})
        r.raise_for_status()
        return _extract_giphy_media_url(r.text) or url
    except Exception:
        return url


def url_to_filename(url: str, content_type: str = "") -> str:
    parsed = urlparse(url)
    basename = os.path.basename(parsed.path) or "media"
    name, ext = os.path.splitext(basename)
    c = (content_type or "").lower()
    if "video/" in c and ext.lower() not in (".mp4", ".webm", ".mov", ".m4v"):
        ext = ".mp4"
    elif "image/png" in c and ext.lower() != ".png":
        ext = ".png"
    elif "image/webp" in c and ext.lower() != ".webp":
        ext = ".webp"
    elif "image/gif" in c and ext.lower() != ".gif":
        ext = ".gif"
    elif ext.lower() not in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp", ".avif", ".mp4", ".webm", ".mov", ".m4v"):
        ext = ".jpg"
    h = hashlib.sha1(url.encode()).hexdigest()[:10]
    name = re.sub(r"[^\w.-]", "", name)[:48] or "media"
    return f"{name}_{h}{ext}"


def _download_one(task: tuple[str, str]) -> tuple[str, str | None, str]:
    orig_url, media_dir = task
    resolved_url = resolve_media_url(orig_url)
    for attempt in range(3):
        try:
            r = requests.get(resolved_url, timeout=30, stream=True, headers={"User-Agent": UA})
            if r.status_code == 429:
                time.sleep(2**attempt + random.random())
                continue
            r.raise_for_status()
            ct = r.headers.get("content-type", "")
            if "text/html" in ct:
                return orig_url, None, resolved_url
            fname = url_to_filename(resolved_url, ct)
            fpath = os.path.join(media_dir, fname)
            if os.path.exists(fpath) and os.path.getsize(fpath) > 0:
                return orig_url, fname, resolved_url
            with open(fpath, "wb") as f:
                for chunk in r.iter_content(8192):
                    f.write(chunk)
            return orig_url, fname, resolved_url
        except requests.exceptions.ConnectionError:
            if attempt < 2:
                time.sleep(1)
                continue
            return orig_url, None, resolved_url
        except Exception:
            return orig_url, None, resolved_url
    return orig_url, None, resolved_url


def download_media(urls: set[str], media_dir: str, workers: int = 4) -> dict[str, str]:
    os.makedirs(media_dir, exist_ok=True)
    url_map = {}
    tasks = [(u, media_dir) for u in sorted(urls)]
    if not tasks:
        return url_map
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_download_one, t): t[0] for t in tasks}
        for i, fut in enumerate(as_completed(futures), 1):
            url, fname, resolved = fut.result()
            if fname:
                url_map[url] = fname
                if resolved and resolved != url:
                    url_map[resolved] = fname
            log(f"  media [{i}/{len(tasks)}] {'ok' if fname else 'skip'}")
    log(f"  media downloaded: {len(url_map)}/{len(tasks)}")
    return url_map


def rewrite_media_urls(html: str, url_map: dict[str, str], rel_prefix: str) -> str:
    for orig_url, fname in url_map.items():
        local = f"{rel_prefix}/{fname}"
        encoded = orig_url.replace("&", "&amp;")
        if encoded != orig_url:
            html = html.replace(encoded, local)
        html = html.replace(orig_url, local)
    return html