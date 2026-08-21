#!/usr/bin/env python3
"""
Save Reddit threads for offline reading.

Key features:
- Reddit JSON fetch with retry/backoff
- HTML + JSON sidecar output
- Batch mode and update/merge mode
- Parallel image downloads
- Index page generation
- Optional restore of deleted post/comments from old saved files (Old Reddit HTML/MHTML)
"""

from __future__ import annotations

import argparse
import filecmp
import glob
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from html import escape as esc
from urllib.parse import urlparse

import requests

try:
    from lxml import html as lxml_html
except Exception:  # pragma: no cover
    lxml_html = None


UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_ASSETS = os.path.join(SCRIPT_DIR, "assets")

session = requests.Session()
session.headers["User-Agent"] = UA

req_count = 0
DELAY = 2.0
MAX_REQ = 60


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def api(url: str, **params):
    global req_count
    if req_count:
        time.sleep(DELAY)
    req_count += 1
    params["raw_json"] = 1

    for attempt in range(4):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code == 429:
                wait = 2**attempt + random.random()
                log(f"  rate-limited, waiting {wait:.1f}s")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        except requests.exceptions.ConnectionError:
            if attempt < 3:
                time.sleep(2**attempt)
                continue
            raise

    raise RuntimeError(f"failed after 4 attempts: {url}")


def extract_stub(value: str) -> str:
    m = re.search(r"/comments/([a-z0-9]+)", value, re.I)
    return m.group(1).lower() if m else ""


def canonical_thread_url(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"[a-z0-9]{5,12}", value, re.I):
        return f"https://www.reddit.com/comments/{value.lower()}/"
    value = value.split("?")[0].split("#")[0].rstrip("/")
    value = re.sub(r"https?://(www\.|old\.|np\.)?reddit\.com", "https://www.reddit.com", value)
    return value


def sanitize(s: str) -> str:
    s = re.sub(r"[^\w\s-]", "", s).strip()
    s = re.sub(r"\s+", "_", s)
    return s[:80] or "thread"


def ts(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def age(t: float) -> str:
    d = int(time.time() - t)
    if d < 60:
        return f"{d}s"
    if d < 3600:
        return f"{d // 60}m"
    if d < 86400:
        return f"{d // 3600}h"
    if d < 2592000:
        return f"{d // 86400}d"
    if d < 31536000:
        return f"{d // 2592000}mo"
    return f"{d // 31536000}y"


def fmt_score(n: int) -> str:
    if abs(n) >= 10000:
        return f"{n / 1000:.1f}k"
    return str(n)


def count_comments(comments: list[dict]) -> int:
    return sum(1 + count_comments(c["replies"]) for c in comments)


def iter_comments(comments: list[dict]):
    for c in comments:
        yield c
        yield from iter_comments(c.get("replies", []))


def extract_images(d: dict) -> list[str]:
    imgs = []
    if d.get("is_gallery"):
        for item in d.get("gallery_data", {}).get("items", []):
            m = d.get("media_metadata", {}).get(item.get("media_id", ""), {})
            u = (m.get("s") or {}).get("u") or (m.get("s") or {}).get("gif")
            if u:
                imgs.append(u.replace("&amp;", "&"))
    u = d.get("url", "")
    if re.search(r"\.(jpe?g|png|gif|webp)(\?|$)", u, re.I) or "i.redd.it" in u:
        if u not in imgs:
            imgs.append(u)
    if not imgs:
        for p in d.get("preview", {}).get("images", []):
            s = p.get("source", {}).get("url", "")
            if s:
                imgs.append(s.replace("&amp;", "&"))
    return imgs


def extract_video(d: dict) -> dict | None:
    media = d.get("media") or d.get("secure_media") or {}
    rv = media.get("reddit_video", {})
    if rv.get("fallback_url"):
        return {
            "fallback_url": rv["fallback_url"],
            "poster": d.get("thumbnail", ""),
            "duration": rv.get("duration"),
        }
    return None


def mkcomment(d: dict) -> dict:
    return {
        "id": d.get("id", ""),
        "author": d.get("author", "[deleted]"),
        "body": d.get("body", ""),
        "html": d.get("body_html", ""),
        "score": d.get("score", 0),
        "created": d.get("created_utc", 0),
        "edited": bool(d.get("edited")),
        "stickied": d.get("stickied", False),
        "is_op": d.get("is_submitter", False),
        "distinguished": d.get("distinguished", ""),
        "parent": d.get("parent_id", ""),
        "replies": [],
    }


def tree(things: list[dict]) -> list[dict]:
    nodes = {}
    for t in things:
        if t.get("kind") != "t1":
            continue
        c = mkcomment(t["data"])
        nodes[f"t1_{c['id']}"] = c
    roots = []
    for _, c in nodes.items():
        if c["parent"] in nodes:
            nodes[c["parent"]]["replies"].append(c)
        else:
            roots.append(c)
    return roots


def fetch_more(link_id: str, ids: list[str]) -> list[dict]:
    things = []
    for i in range(0, len(ids), 100):
        if req_count >= MAX_REQ:
            break
        try:
            r = api(
                "https://www.reddit.com/api/morechildren.json",
                link_id=link_id,
                children=",".join(ids[i:i + 100]),
                api_type="json",
                limit_children="false",
            )
            things.extend(r.get("json", {}).get("data", {}).get("things", []))
        except Exception as exc:
            log(f"  morechildren error: {exc}")
            break
    return things


def walk(children: list[dict], link_id: str) -> list[dict]:
    out = []
    for child in children:
        kind, d = child.get("kind"), child.get("data", {})
        if kind == "more":
            ids = d.get("children", [])
            if ids and d.get("count", 0) > 0 and req_count < MAX_REQ:
                out.extend(tree(fetch_more(link_id, ids)))
            continue
        if kind != "t1":
            continue
        c = mkcomment(d)
        rr = d.get("replies")
        if isinstance(rr, dict):
            c["replies"] = walk(rr["data"]["children"], link_id)
        out.append(c)
    return out


def fetch_thread(target: str) -> tuple[dict, list[dict]]:
    url = canonical_thread_url(target)
    stub = extract_stub(url)
    if not stub:
        raise ValueError(f"cannot resolve thread stub from: {target}")

    log(f"fetch: {url}")
    data = api(url + ".json", limit=500, depth=50, sort="confidence")

    pd = data[0]["data"]["children"][0]["data"]
    post = {
        "title": pd.get("title", ""),
        "author": pd.get("author", "[deleted]"),
        "subreddit": pd.get("subreddit", "unknown"),
        "score": pd.get("score", 0),
        "selftext": pd.get("selftext", ""),
        "self_html": pd.get("selftext_html", ""),
        "url": pd.get("url", ""),
        "permalink": pd.get("permalink", ""),
        "created": pd.get("created_utc", 0),
        "is_self": pd.get("is_self", False),
        "total": pd.get("num_comments", 0),
        "images": extract_images(pd),
        "video": extract_video(pd),
        "flair": pd.get("link_flair_text", ""),
        "upvote_ratio": pd.get("upvote_ratio", 0),
        "stub": stub,
    }
    comments = walk(data[1]["data"]["children"], pd["name"])
    log(f"fetched comments: {count_comments(comments)} / ~{post['total']} ({req_count} requests)")
    return post, comments


def find_img_urls_in_html(html: str) -> set[str]:
    if not html:
        return set()
    urls = set()
    for u in re.findall(r'<img[^>]+?src=["\']([^"\']+)["\']', html, re.I):
        urls.add(u.replace("&amp;", "&"))
    for m in re.findall(r'href=["\']([^"\']+\.(jpe?g|png|gif|webp))["\']', html, re.I):
        urls.add(m[0].replace("&amp;", "&"))
    return urls


def collect_all_image_urls(post: dict, comments: list[dict]) -> set[str]:
    urls = set(post.get("images", []))
    v = post.get("video")
    if v and v.get("poster"):
        urls.add(v["poster"])
    urls.update(find_img_urls_in_html(post.get("self_html", "")))
    for c in iter_comments(comments):
        urls.update(find_img_urls_in_html(c.get("html", "")))
    return {u for u in urls if u and not u.startswith("data:")}


def url_to_filename(url: str) -> str:
    parsed = urlparse(url)
    basename = os.path.basename(parsed.path) or "image"
    name, ext = os.path.splitext(basename)
    if ext.lower() not in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp", ".avif"):
        ext = ".jpg"
    h = hashlib.sha1(url.encode()).hexdigest()[:10]
    name = re.sub(r"[^\w.-]", "", name)[:40] or "img"
    return f"{name}_{h}{ext}"


def _download_one(task: tuple[str, str]) -> tuple[str, str | None, str]:
    url, img_dir = task
    fname = url_to_filename(url)
    fpath = os.path.join(img_dir, fname)
    if os.path.exists(fpath) and os.path.getsize(fpath) > 0:
        return url, fname, "cached"
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=30, stream=True, headers={"User-Agent": UA})
            if r.status_code == 429:
                time.sleep(2**attempt + random.random())
                continue
            r.raise_for_status()
            if "text/html" in r.headers.get("content-type", ""):
                return url, None, "got html"
            with open(fpath, "wb") as f:
                for chunk in r.iter_content(8192):
                    f.write(chunk)
            return url, fname, "ok"
        except requests.exceptions.ConnectionError:
            if attempt < 2:
                time.sleep(1)
                continue
            return url, None, "connection error"
        except Exception as exc:
            return url, None, str(exc)
    return url, None, "max retries"


def download_images(urls: set[str], img_dir: str, workers: int = 4) -> dict[str, str]:
    url_map = {}
    tasks = [(u, img_dir) for u in sorted(urls)]
    total = len(tasks)
    if not total:
        return url_map
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_download_one, t): t[0] for t in tasks}
        for i, fut in enumerate(as_completed(futures), 1):
            url, fname, _ = fut.result()
            if fname:
                url_map[url] = fname
            log(f"  image [{i}/{total}] {'ok' if fname else 'skip'}")
    log(f"  images downloaded: {len(url_map)}/{total}")
    return url_map


def rewrite_image_urls(html: str, url_map: dict[str, str], rel_prefix: str) -> str:
    for orig_url, fname in url_map.items():
        local = f"{rel_prefix}/{fname}"
        encoded = orig_url.replace("&", "&amp;")
        if encoded != orig_url:
            html = html.replace(encoded, local)
        html = html.replace(orig_url, local)
    return html


def save_json(post: dict, comments: list[dict], url_map: dict[str, str], path: str) -> None:
    first_saved = time.time()
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                old = json.load(f)
            first_saved = old.get("first_saved_at", old.get("saved_at", first_saved))
        except Exception:
            pass
    data = {
        "post": post,
        "comments": comments,
        "image_map": url_map,
        "saved_at": time.time(),
        "first_saved_at": first_saved,
        "version": 3,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    log(f"saved json: {path}")


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def flatten_comments(comments: list[dict]) -> dict[str, dict]:
    flat = {}
    for c in iter_comments(comments):
        flat[c["id"]] = {k: v for k, v in c.items() if k != "replies"}
    return flat


def merge_comments(old_comments: list[dict], new_comments: list[dict]) -> list[dict]:
    old_flat = flatten_comments(old_comments)
    new_flat = flatten_comments(new_comments)
    merged = {**old_flat, **new_flat}

    for c in merged.values():
        c["replies"] = []
    roots = []
    for _, c in merged.items():
        parent = c.get("parent", "")
        pid = parent[3:] if parent.startswith("t1_") else None
        if pid and pid in merged:
            merged[pid]["replies"].append(c)
        else:
            roots.append(c)

    def _sort(cc):
        cc.sort(key=lambda x: (not x.get("stickied", False), -x.get("score", 0)))
        for x in cc:
            _sort(x["replies"])

    _sort(roots)
    return roots


def sync_assets(target_dir: str) -> None:
    os.makedirs(target_dir, exist_ok=True)
    changed = 0
    for fname in ("style.css", "script.js"):
        src = os.path.join(SOURCE_ASSETS, fname)
        dst = os.path.join(target_dir, fname)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"asset not found: {src}")
        if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
            continue
        shutil.copy2(src, dst)
        changed += 1
    if changed:
        log(f"assets synced: {changed}")


def setup_dirs(base: str, subreddit: str, stub: str) -> tuple[str, str, str]:
    assets_dir = os.path.join(base, "assets")
    img_dir = os.path.join(base, "img", subreddit, stub)
    sub_dir = os.path.join(base, subreddit)
    for d in (assets_dir, img_dir, sub_dir):
        os.makedirs(d, exist_ok=True)
    sync_assets(assets_dir)
    return assets_dir, img_dir, sub_dir


def find_existing_json(sub_dir: str, stub: str) -> str | None:
    matches = glob.glob(os.path.join(sub_dir, f"*_{stub}.json"))
    return matches[0] if matches else None


def build_index(base: str) -> None:
    threads = []
    if not os.path.isdir(base):
        return
    for sub in sorted(os.listdir(base)):
        sub_path = os.path.join(base, sub)
        if not os.path.isdir(sub_path) or sub in ("assets", "img"):
            continue
        for fname in sorted(os.listdir(sub_path)):
            if not fname.endswith(".json"):
                continue
            try:
                data = load_json(os.path.join(sub_path, fname))
                p = data["post"]
                threads.append(
                    {
                        "sub": p.get("subreddit", sub),
                        "title": p.get("title", "Untitled"),
                        "author": p.get("author", ""),
                        "score": p.get("score", 0),
                        "comments": p.get("total", 0),
                        "saved": data.get("saved_at", 0),
                        "href": f"{sub}/{fname[:-5]}.html",
                    }
                )
            except Exception as exc:
                log(f"index skip {fname}: {exc}")

    threads.sort(key=lambda t: t["saved"], reverse=True)
    if threads:
        rows = ""
        for t in threads:
            rows += (
                "<tr>"
                f'<td><a href="{esc(t["href"])}">{esc(t["title"][:90])}</a></td>'
                f"<td>r/{esc(t['sub'])}</td>"
                f"<td>{esc(t['author'])}</td>"
                f'<td class="score">{fmt_score(t["score"])}</td>'
                f"<td>{t['comments']}</td>"
                f"<td>{ts(t['saved']) if t['saved'] else ''}</td>"
                "</tr>\n"
            )
        body = (
            '<table class="index-table">'
            "<thead><tr><th>Title</th><th>Subreddit</th><th>Author</th><th>Score</th><th>Comments</th><th>Saved</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
        )
    else:
        body = '<p class="index-empty">No saved threads yet.</p>'

    html = (
        "<!DOCTYPE html>\n<html lang=\"en\"><head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>Saved Reddit Threads</title>\n"
        "<link rel=\"stylesheet\" href=\"assets/style.css\">\n"
        "</head><body>\n"
        f"<h1 class=\"index-header\">Saved Threads ({len(threads)})</h1>\n"
        f"{body}\n"
        "</body></html>"
    )
    path = os.path.join(base, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    log(f"index: {path}")


def read_asset(name: str) -> str:
    path = os.path.join(SOURCE_ASSETS, name)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def to_html(post: dict, comments: list[dict], self_contained: bool = False) -> str:
    if self_contained:
        head_extra = f"<style>\n{read_asset('style.css')}\n</style>"
        body_end = f"<script>\n{read_asset('script.js')}\n</script>"
    else:
        head_extra = '<link rel="stylesheet" href="../assets/style.css">'
        body_end = '<script src="../assets/script.js"></script>'

    def chtml(c: dict) -> str:
        acls = "author"
        if c.get("is_op"):
            acls += " op"
        if c.get("distinguished") == "moderator":
            acls += " mod"
        ed = ' <span class="dot">·</span> <span class="edited">edited</span>' if c.get("edited") else ""
        sticky = ' <span class="sticky-tag">pinned</span>' if c.get("stickied") else ""
        scls = " sticky" if c.get("stickied") else ""
        body = c.get("html") or esc(c.get("body", "")).replace("\n", "<br>")
        kids = "".join(chtml(r) for r in c.get("replies", []))
        return (
            f'<div class="comment{scls}" id="c_{c.get("id", "")}">'
            '<div class="comment-inner">'
            '<div class="collapse-bar" onclick="toggleComment(this)"><div class="bar"></div></div>'
            '<div class="comment-content">'
            '<div class="comment-head">'
            '<button class="collapse-toggle" onclick="toggleComment(this)">[–]</button>'
            f'<span class="{acls}">{esc(c.get("author", "[deleted]"))}</span>'
            ' <span class="dot">·</span>'
            f' <span class="score">{fmt_score(c.get("score", 0))} pts</span>'
            ' <span class="dot">·</span>'
            f' <span title="{ts(c.get("created", 0))}">{age(c.get("created", 0))} ago</span>'
            f"{ed}{sticky}</div>"
            f'<div class="comment-body">{body}</div>'
            f'<div class="children">{kids}</div>'
            '</div></div></div>\n'
        )

    flair = f'<span class="post-flair">{esc(post.get("flair", ""))}</span>' if post.get("flair") else ""
    sbody = f'<div class="post-body">{post.get("self_html", "")}</div>' if post.get("self_html") else ""
    imgs = ""
    if post.get("images"):
        ii = "".join(f'<img src="{esc(u)}" loading="lazy">' for u in post["images"])
        imgs = f'<div class="post-images">{ii}</div>'

    video = ""
    v = post.get("video")
    if v and v.get("fallback_url"):
        poster = f' poster="{esc(v["poster"])}"' if v.get("poster") else ""
        dur = f" · {v['duration']}s" if v.get("duration") else ""
        video = (
            '<div class="post-video">'
            f'<video controls preload="metadata"{poster}><source src="{esc(v["fallback_url"])}" type="video/mp4"></video>'
            f'<p class="post-meta"><a href="{esc(v["fallback_url"])}">Direct link</a>{dur} · may require network</p>'
            '</div>'
        )

    link = ""
    if not post.get("is_self") and post.get("url"):
        link = f'<a class="post-link" href="{esc(post["url"])}">{esc(post["url"][:100])}</a>'

    ratio = f" · {int(post['upvote_ratio'] * 100)}% upvoted" if post.get("upvote_ratio") else ""
    n = count_comments(comments)
    cc = "".join(chtml(c) for c in comments)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    back = "" if self_contained else '<div class="back-link"><a href="../index.html">← Index</a></div>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(post.get("title", ""))} : {esc(post.get("subreddit", ""))}</title>
{head_extra}
</head>
<body>
{back}
<div class="post-card">
  <div class="post-meta">
    <span class="sub">r/{esc(post.get("subreddit", ""))}</span>
    <span class="dot">·</span>
    <span>u/{esc(post.get("author", "[deleted]"))}</span>
    <span class="dot">·</span>
    <span title="{ts(post.get("created", 0))}">{age(post.get("created", 0))} ago</span>
  </div>
  <div class="post-title">{esc(post.get("title", ""))}{flair}</div>
  {sbody}{imgs}{video}{link}
  <div class="post-stats">
    <span class="score">▲ {fmt_score(post.get("score", 0))}</span>
    <span>💬 {post.get("total", 0)} comments{ratio}</span>
    <span><a href="https://www.reddit.com{post.get("permalink", "")}" target="_blank">original ↗</a></span>
  </div>
</div>
<div class="comments-header">
  <span>{n} comments saved</span>
  <span class="toolbar">
    <button onclick="collapseAll()">Collapse all</button>
    <button onclick="expandAll()">Expand all</button>
  </span>
</div>
{cc}
<div class="saved-notice">Saved {now}</div>
{body_end}
</body>
</html>"""


def to_md(post: dict, comments: list[dict]) -> str:
    def cmd(c: dict, d: int = 0) -> list[str]:
        pre = "  " * d
        ed = " *(edited)*" if c.get("edited") else ""
        lines = [f"{pre}- **u/{c.get('author', '[deleted]')}** | {c.get('score', 0)} pts | {ts(c.get('created', 0))}{ed}", ""]
        for ln in c.get("body", "").split("\n"):
            lines.append(f"{pre}  {ln}")
        lines.append("")
        for r in c.get("replies", []):
            lines.extend(cmd(r, d + 1))
        return lines

    lines = [
        f"# {post.get('title', '')}",
        "",
        f"**r/{post.get('subreddit', '')}** · u/{post.get('author', '[deleted]')} · {post.get('score', 0)} pts · {ts(post.get('created', 0))}",
        f"[Original](https://www.reddit.com{post.get('permalink', '')})",
        "",
    ]
    if not post.get("is_self"):
        lines += [f"Link: {post.get('url', '')}", ""]
    for u in post.get("images", []):
        lines.append(f"![img]({u})")
    if post.get("images"):
        lines.append("")
    if post.get("selftext"):
        lines += [post["selftext"], ""]
    lines += ["---", ""]
    for c in comments:
        lines.extend(cmd(c))
    return "\n".join(lines)


@dataclass
class ArchivedThread:
    stub: str
    url: str
    path: str
    post: dict
    comments: dict[str, dict]


class SavedArchive:
    def __init__(self, folder: str):
        self.folder = folder
        self.by_stub: dict[str, tuple[str, str, float]] = {}
        self.cache: dict[str, ArchivedThread | None] = {}

    def build_index(self) -> None:
        if not os.path.isdir(self.folder):
            raise FileNotFoundError(f"saved folder not found: {self.folder}")

        exts = {".html", ".htm", ".mhtml", ".mht"}
        for root, _, files in os.walk(self.folder):
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if ext not in exts:
                    continue
                path = os.path.join(root, name)
                try:
                    text = self._read_saved_file(path)
                except Exception as exc:
                    log(f"archive skip {path}: {exc}")
                    continue
                if not text:
                    continue
                url = self._extract_thread_url(text) or ""
                stub = extract_stub(url) or self._stub_from_filename(name)
                if not stub:
                    continue
                mtime = os.path.getmtime(path)
                prev = self.by_stub.get(stub)
                # Keep the newest file for each stub to maximize restore chances.
                if not prev or mtime > prev[2]:
                    self.by_stub[stub] = (path, url, mtime)

        log(f"archive indexed: {len(self.by_stub)} threads")

    def targets_from_archive(self) -> list[str]:
        targets = []
        for stub, (_, url, _) in sorted(self.by_stub.items()):
            targets.append(url or f"https://www.reddit.com/comments/{stub}/")
        return targets

    def get(self, stub: str) -> ArchivedThread | None:
        stub = stub.lower()
        if stub in self.cache:
            return self.cache[stub]
        row = self.by_stub.get(stub)
        if not row:
            self.cache[stub] = None
            return None
        path, url, _ = row
        parsed = self._parse_saved_thread(path, stub, url)
        self.cache[stub] = parsed
        return parsed

    @staticmethod
    def _stub_from_filename(name: str) -> str:
        m = re.search(r"([a-z0-9]{5,12})", name, re.I)
        return m.group(1).lower() if m else ""

    @staticmethod
    def _extract_thread_url(text: str) -> str | None:
        m = re.search(r"https?://(?:old\.|www\.)?reddit\.com/r/[^\s\"'<>]+/comments/[a-z0-9]+/[^\s\"'<>]*", text, re.I)
        if m:
            return canonical_thread_url(m.group(0))
        m2 = re.search(r"https?://(?:old\.|www\.)?reddit\.com/comments/[a-z0-9]+/?", text, re.I)
        if m2:
            return canonical_thread_url(m2.group(0))
        return None

    @staticmethod
    def _read_saved_file(path: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        if ext in {".html", ".htm"}:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        if ext in {".mhtml", ".mht"}:
            with open(path, "rb") as f:
                msg = BytesParser(policy=policy.default).parse(f)
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/html":
                        payload = part.get_payload(decode=True) or b""
                        charset = part.get_content_charset() or "utf-8"
                        return payload.decode(charset, errors="replace")
            payload = msg.get_payload(decode=True) or b""
            charset = msg.get_content_charset() or "utf-8"
            return payload.decode(charset, errors="replace")
        return ""

    @staticmethod
    def _inner_html(node) -> str:
        parts = [lxml_html.tostring(ch, encoding="unicode") for ch in node]
        if parts:
            return "".join(parts)
        return esc(node.text or "")

    def _parse_saved_thread(self, path: str, stub_hint: str, url_hint: str) -> ArchivedThread | None:
        if lxml_html is None:
            raise RuntimeError("lxml is required for --saved-folder parsing. Install with: pip install lxml")

        text = self._read_saved_file(path)
        if not text:
            return None

        doc = lxml_html.fromstring(text)
        thing_nodes = doc.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' thing ') and @data-fullname]")

        post_node = None
        for n in thing_nodes:
            fullname = (n.get("data-fullname") or "").strip()
            if fullname.startswith("t3_"):
                post_node = n
                break

        post = {"title": "", "author": "", "selftext": "", "self_html": "", "permalink": ""}
        stub = stub_hint
        url = url_hint

        if post_node is not None:
            fullname = post_node.get("data-fullname") or ""
            if fullname.startswith("t3_"):
                stub = fullname[3:].lower() or stub

            t = post_node.xpath(".//a[contains(@class, 'title')][1]/text()")
            post["title"] = (t[0].strip() if t else "")
            a = post_node.xpath(".//a[contains(@class, 'author')][1]/text()")
            post["author"] = (a[0].strip() if a else "")

            p = post_node.xpath(".//a[contains(@class,'comments')][1]/@href")
            post["permalink"] = p[0].strip() if p else ""
            if not url and post["permalink"]:
                url = canonical_thread_url(post["permalink"])

            md_nodes = post_node.xpath(".//div[contains(@class, 'entry')]//div[contains(@class, 'md')][1]")
            if md_nodes:
                post["self_html"] = self._inner_html(md_nodes[0])
                post["selftext"] = md_nodes[0].text_content().strip()

        comments = {}
        comment_nodes = doc.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' thing ') and contains(concat(' ', normalize-space(@class), ' '), ' comment ') and @data-fullname]")
        for node in comment_nodes:
            fullname = (node.get("data-fullname") or "").strip()
            if not fullname.startswith("t1_"):
                continue
            cid = fullname[3:]

            a = node.xpath("./div[contains(@class, 'entry')]//a[contains(@class, 'author')][1]/text()")
            author = a[0].strip() if a else "[deleted]"

            md = node.xpath("./div[contains(@class, 'entry')]//div[contains(@class, 'md')][1]")
            body_html = ""
            body_text = ""
            if md:
                body_html = self._inner_html(md[0])
                body_text = md[0].text_content().strip()

            comments[cid] = {"author": author, "body": body_text, "html": body_html}

        return ArchivedThread(stub=stub, url=url, path=path, post=post, comments=comments)


def is_deleted_text(value: str) -> bool:
    v = (value or "").strip().lower()
    return v in {
        "[deleted]",
        "[removed]",
        "removed",
        "deleted",
        "[removed by reddit]",
        "[ removed by reddit ]",
    }


def is_deleted_comment(comment: dict) -> bool:
    body = (comment.get("body") or "").strip().lower()
    html = (comment.get("html") or "").lower()
    author = (comment.get("author") or "").strip().lower()
    if body in {"[deleted]", "[removed]"}:
        return True
    if "removed by reddit" in body:
        return True
    if "[deleted]" in html or "[removed]" in html:
        return True
    if "removed by reddit" in html:
        return True
    if author == "[deleted]" and not body:
        return True
    return False


def restore_deleted_from_archive(post: dict, comments: list[dict], archived: ArchivedThread | None) -> dict:
    stats = {"post_restored": False, "comments_restored": 0}
    if not archived:
        return stats

    ap = archived.post
    if is_deleted_text(post.get("author", "")) and ap.get("author") and not is_deleted_text(ap.get("author", "")):
        post["author"] = ap["author"]
        stats["post_restored"] = True

    if post.get("is_self"):
        deleted_self = is_deleted_text(post.get("selftext", "")) or "[removed]" in (post.get("self_html") or "").lower()
        if deleted_self and (ap.get("self_html") or ap.get("selftext")):
            post["self_html"] = ap.get("self_html") or post.get("self_html", "")
            post["selftext"] = ap.get("selftext") or post.get("selftext", "")
            stats["post_restored"] = True

    if is_deleted_text(post.get("title", "")) and ap.get("title"):
        post["title"] = ap["title"]
        stats["post_restored"] = True

    for c in iter_comments(comments):
        if not is_deleted_comment(c):
            continue
        old = archived.comments.get(c.get("id", ""))
        if not old:
            continue
        if is_deleted_text(old.get("body", "")):
            continue
        c["author"] = old.get("author") or c.get("author", "[deleted]")
        c["body"] = old.get("body") or c.get("body", "")
        if old.get("html"):
            c["html"] = old["html"]
        stats["comments_restored"] += 1

    return stats


def process_from_json(json_path: str, args: argparse.Namespace) -> None:
    data = load_json(json_path)
    post = data["post"]
    comments = data["comments"]
    url_map = data.get("image_map", {})
    stub = post.get("stub") or extract_stub(post.get("permalink", ""))
    sub = post.get("subreddit", "unknown")

    _, _, sub_dir = setup_dirs(args.base_dir, sub, stub)
    content = to_html(post, comments, self_contained=False)
    if url_map:
        content = rewrite_image_urls(content, url_map, f"../img/{sub}/{stub}")
    outfile = os.path.join(sub_dir, f"{sanitize(post.get('title', 'thread'))}_{stub}.html")
    with open(outfile, "w", encoding="utf-8") as f:
        f.write(content)
    log(f"rebuilt: {outfile}")
    build_index(args.base_dir)


def process_single(target: str, args: argparse.Namespace, archive: SavedArchive | None) -> None:
    global req_count
    req_count = 0

    post, comments = fetch_thread(target)
    stub = post["stub"]
    sub = post["subreddit"]
    use_md = args.md or (args.output or "").endswith(".md")

    archive_hit = archive.get(stub) if archive else None
    if archive_hit:
        stats = restore_deleted_from_archive(post, comments, archive_hit)
        log(
            f"archive merge: {'post-restored' if stats['post_restored'] else 'post-unchanged'}, "
            f"comments-restored={stats['comments_restored']}"
        )
    elif archive:
        log("archive merge: no matching saved thread")

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        content = to_md(post, comments) if use_md else to_html(post, comments, self_contained=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(content)
        log(f"saved: {args.output}")
        return

    base = args.base_dir
    _, img_dir, sub_dir = setup_dirs(base, sub, stub)
    basename = f"{sanitize(post['title'])}_{stub}"
    outfile = os.path.join(sub_dir, basename + (".md" if use_md else ".html"))
    json_file = os.path.join(sub_dir, basename + ".json")

    existing = find_existing_json(sub_dir, stub)
    if existing and not args.force and not args.update:
        log(f"already saved: {existing}")
        log("use --force to overwrite or --update to merge")
        return

    if args.update and existing:
        old_data = load_json(existing)
        comments = merge_comments(old_data.get("comments", []), comments)

    url_map = {}
    if not use_md and not args.no_images:
        img_urls = collect_all_image_urls(post, comments)
        if img_urls:
            log(f"downloading images: {len(img_urls)}")
            url_map = download_images(img_urls, img_dir, args.workers)
        else:
            log("no images found")

    if use_md:
        content = to_md(post, comments)
    else:
        content = to_html(post, comments, self_contained=False)
        if url_map:
            content = rewrite_image_urls(content, url_map, f"../img/{sub}/{stub}")

    with open(outfile, "w", encoding="utf-8") as f:
        f.write(content)
    log(f"saved: {outfile}")

    save_json(post, comments, url_map, json_file)
    build_index(base)


def parse_batch(path: str) -> list[str]:
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            out.append(s)
    return out


def normalize_targets(tokens: list[str]) -> list[str]:
    out = []
    seen = set()
    for t in tokens:
        if not t:
            continue
        url = canonical_thread_url(t)
        stub = extract_stub(url)
        if not stub:
            continue
        if stub in seen:
            continue
        seen.add(stub)
        out.append(url)
    return out


def resolve_targets(args: argparse.Namespace, archive: SavedArchive | None) -> list[str]:
    tokens = list(args.targets)
    if args.batch:
        tokens.extend(parse_batch(args.batch))

    if not tokens and archive:
        tokens = archive.targets_from_archive()

    return normalize_targets(tokens)


if __name__ == "__main__":
    from sr_cli import run_cli

    run_cli(sys.modules[__name__])