from __future__ import annotations

import filecmp
import glob
import json
import os
import shutil
import time

from sr_common import log


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCE_ASSETS = os.path.join(SCRIPT_DIR, "assets")


def sync_assets(base_dir: str) -> str:
    assets_dir = os.path.join(base_dir, "assets")
    os.makedirs(assets_dir, exist_ok=True)
    changed = 0
    for fname in ("style.css", "script.js"):
        src = os.path.join(SOURCE_ASSETS, fname)
        dst = os.path.join(assets_dir, fname)
        if not os.path.isfile(src):
            raise FileNotFoundError(f"asset not found: {src}")
        if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
            continue
        shutil.copy2(src, dst)
        changed += 1
    if changed:
        log(f"assets synced: {changed}")
    return assets_dir


def ensure_output_dirs(base_dir: str, subreddit: str, stub: str) -> dict[str, str]:
    paths = {
        "assets": os.path.join(base_dir, "assets"),
        "img": os.path.join(base_dir, "img", subreddit, stub),
        "threads": os.path.join(base_dir, "threads", subreddit),
        "threads_md": os.path.join(base_dir, "threads_md", subreddit),
        "json": os.path.join(base_dir, "json", subreddit),
    }
    for p in paths.values():
        os.makedirs(p, exist_ok=True)
    sync_assets(base_dir)
    return paths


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
        "version": 4,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    log(f"saved json: {path}")


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def find_existing_json(base_dir: str, subreddit: str, stub: str) -> str | None:
    sub_dir = os.path.join(base_dir, "json", subreddit)
    matches = glob.glob(os.path.join(sub_dir, f"*_{stub}.json"))
    return matches[0] if matches else None


def all_json_files(base_dir: str) -> list[str]:
    return sorted(glob.glob(os.path.join(base_dir, "json", "*", "*.json")))