from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import sys
import time


_LOGGER = lambda msg: print(msg, file=sys.stderr)


def set_logger(fn):
    global _LOGGER
    _LOGGER = fn


def log(msg: str) -> None:
    _LOGGER(msg)


def normalize_path(path: str) -> str:
    p = (path or "").strip().strip('"').strip("'")
    if not p:
        return p
    p = os.path.expandvars(os.path.expanduser(p))
    return os.path.normpath(p)


def extract_stub(value: str) -> str:
    m = re.search(r"/comments/([a-z0-9]+)", value or "", re.I)
    if m:
        return m.group(1).lower()
    m2 = re.fullmatch(r"[a-z0-9]{5,12}", (value or "").strip(), re.I)
    return m2.group(0).lower() if m2 else ""


def canonical_thread_url(value: str) -> str:
    value = (value or "").strip()
    if re.fullmatch(r"[a-z0-9]{5,12}", value, re.I):
        return f"https://www.reddit.com/comments/{value.lower()}/"
    value = value.split("?")[0].split("#")[0].rstrip("/")
    value = re.sub(r"https?://(www\.|old\.|np\.)?reddit\.com", "https://www.reddit.com", value)
    return value


def sanitize(s: str) -> str:
    s = re.sub(r"[^\w\s-]", "", s or "").strip()
    s = re.sub(r"\s+", "_", s)
    return s[:80] or "thread"


def ts_utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def age(t: float) -> str:
    d = int(time.time() - (t or 0))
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
    return sum(1 + count_comments(c.get("replies", [])) for c in comments)


def iter_comments(comments: list[dict]):
    for c in comments:
        yield c
        yield from iter_comments(c.get("replies", []))