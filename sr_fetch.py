from __future__ import annotations

import random
import re
import time

import requests

from sr_common import canonical_thread_url, count_comments, extract_stub, iter_comments, log


UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
session = requests.Session()
session.headers["User-Agent"] = UA

REQ_COUNT = 0
DELAY = 2.0
MAX_REQ = 60


def set_runtime(delay: float, max_requests: int) -> None:
    global DELAY, MAX_REQ
    DELAY = delay
    MAX_REQ = max_requests


def reset_req_count() -> None:
    global REQ_COUNT
    REQ_COUNT = 0


def get_req_count() -> int:
    return REQ_COUNT


def api(url: str, **params):
    global REQ_COUNT
    if REQ_COUNT:
        time.sleep(DELAY)
    REQ_COUNT += 1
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


def extract_images(post_data: dict) -> list[str]:
    imgs = []
    if post_data.get("is_gallery"):
        for item in post_data.get("gallery_data", {}).get("items", []):
            m = post_data.get("media_metadata", {}).get(item.get("media_id", ""), {})
            u = (m.get("s") or {}).get("u") or (m.get("s") or {}).get("gif")
            if u:
                imgs.append(u.replace("&amp;", "&"))
    u = post_data.get("url", "")
    if re.search(r"\.(jpe?g|png|gif|webp)(\?|$)", u, re.I) or "i.redd.it" in u:
        if u not in imgs:
            imgs.append(u)
    if not imgs:
        for p in post_data.get("preview", {}).get("images", []):
            s = p.get("source", {}).get("url", "")
            if s:
                imgs.append(s.replace("&amp;", "&"))
    return imgs


def extract_video(post_data: dict) -> dict | None:
    media = post_data.get("media") or post_data.get("secure_media") or {}
    rv = media.get("reddit_video", {})
    if rv.get("fallback_url"):
        return {
            "fallback_url": rv["fallback_url"],
            "poster": post_data.get("thumbnail", ""),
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
    for c in nodes.values():
        if c["parent"] in nodes:
            nodes[c["parent"]]["replies"].append(c)
        else:
            roots.append(c)
    return roots


def fetch_more(link_id: str, ids: list[str]) -> list[dict]:
    things = []
    for i in range(0, len(ids), 100):
        if REQ_COUNT >= MAX_REQ:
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
            if ids and d.get("count", 0) > 0 and REQ_COUNT < MAX_REQ:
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
    log(f"fetched comments: {count_comments(comments)} / ~{post['total']} ({REQ_COUNT} requests)")
    return post, comments


def fetch_subreddit_posts(subreddit: str, mode: str, limit: int, after: str | None) -> tuple[list[dict], str | None]:
    mode = (mode or "new").lower().strip()
    if mode not in {"new", "top"}:
        raise ValueError(f"invalid mode for r/{subreddit}: {mode}")
    endpoint = f"https://www.reddit.com/r/{subreddit}/{mode}.json"
    params = {"limit": max(1, min(int(limit), 100))}
    if mode == "top":
        params["t"] = "all"
    if after:
        params["after"] = after

    data = api(endpoint, **params)
    listing = data.get("data", {})
    children = listing.get("children", [])
    out = []
    for row in children:
        if row.get("kind") != "t3":
            continue
        pd = row.get("data", {})
        permalink = pd.get("permalink", "")
        url = canonical_thread_url(f"https://www.reddit.com{permalink}") if permalink else canonical_thread_url(pd.get("url", ""))
        stub = extract_stub(url)
        if not stub:
            continue
        out.append(
            {
                "stub": stub,
                "url": url,
                "title": pd.get("title", ""),
                "subreddit": pd.get("subreddit", subreddit),
            }
        )
    return out, listing.get("after")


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
    for c in merged.values():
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