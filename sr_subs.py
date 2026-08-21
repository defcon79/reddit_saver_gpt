from __future__ import annotations

from datetime import datetime
from html import escape as esc
import json
import os
import time
from types import SimpleNamespace

from sr_common import log, normalize_path
from sr_fetch import fetch_subreddit_posts, set_runtime
from sr_pipeline import process_single
from sr_render import build_index
from sr_storage import all_json_files, load_json, sync_assets


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_subs_config(path: str) -> dict:
    p = normalize_path(path)
    if not os.path.isfile(p):
        raise FileNotFoundError(f"config not found: {p}")
    with open(p, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    global_cfg = cfg.get("global", {})
    if "count" in cfg and "count" not in global_cfg:
        global_cfg["count"] = cfg["count"]
    cfg["global"] = {
        "count": int(global_cfg.get("count", 5)),
        "base_dir": normalize_path(global_cfg.get("base_dir", "reddit_save")),
        "delay": float(global_cfg.get("delay", 3.0)),
        "max_requests": int(global_cfg.get("max_requests", 60)),
        "workers": int(global_cfg.get("workers", 4)),
    }
    cfg["subs"] = cfg.get("subs", {})
    return cfg


def save_subs_config(path: str, cfg: dict) -> None:
    p = normalize_path(path)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def append_subs_log(base_dir: str, msg: str) -> None:
    os.makedirs(base_dir, exist_ok=True)
    path = os.path.join(base_dir, "save_subs_log.txt")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"[{_now_iso()}] {msg}\n")


def _refresh_main_index(base_dir: str) -> None:
    threads = []
    for jf in all_json_files(base_dir):
        try:
            data = load_json(jf)
            p = data["post"]
            sub = p.get("subreddit", "unknown")
            name = os.path.splitext(os.path.basename(jf))[0]
            threads.append(
                {
                    "sub": sub,
                    "title": p.get("title", "Untitled"),
                    "author": p.get("author", ""),
                    "score": p.get("score", 0),
                    "comments": p.get("total", 0),
                    "saved": data.get("saved_at", 0),
                    "href": f"threads/{sub}/{name}.html",
                }
            )
        except Exception:
            continue
    build_index(base_dir, threads)


def build_sub_index(base_dir: str, cfg: dict) -> None:
    sync_assets(base_dir)
    subs = cfg.get("subs", {})
    sections = []
    total_downloaded = 0
    for sub in sorted(subs):
        st = subs[sub]
        downloaded = int(st.get("downloaded", 0))
        total_downloaded += downloaded
        last_run = int(st.get("last_run", 0))
        last_run_text = datetime.fromtimestamp(last_run).strftime("%Y-%m-%d %H:%M") if last_run else "-"
        mode = st.get("mode", "new")
        rows = (
            "<tr>"
            f"<td>{esc(mode)}</td>"
            f"<td>{downloaded}</td>"
            f"<td>{int(st.get('success', 0))}</td>"
            f"<td>{int(st.get('skipped', 0))}</td>"
            f"<td>{int(st.get('failed', 0))}</td>"
            f"<td>{esc(last_run_text)}</td>"
            f"<td>{esc(st.get('after', '') or '-')}</td>"
            "</tr>"
        )
        sections.append(
            f'<section class="index-group" data-sub="{esc(sub).lower()}">'
            f'<button class="group-toggle" type="button">r/{esc(sub)} ({downloaded})</button>'
            '<table class="index-table">'
            '<thead><tr><th>Mode</th><th>Downloaded</th><th>Saved</th><th>Skipped</th><th>Failed</th><th>Last Run</th><th>After</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></section>"
        )

    body = "".join(sections) if sections else '<p class="index-empty">No subreddit state yet.</p>'
    html = (
        "<!DOCTYPE html><html lang=\"en\"><head>"
        "<meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Subreddit Download State</title>"
        "<link rel=\"stylesheet\" href=\"assets/style.css\">"
        "</head><body class=\"index-page\">"
        f"<h1 class=\"index-header\">Subreddit State ({len(subs)})</h1>"
        f"<p class=\"saved-notice\">Total downloaded: {total_downloaded} · Updated {_now_iso()}</p>"
        f"{body}"
        "<script src=\"assets/script.js\"></script>"
        "</body></html>"
    )
    with open(os.path.join(base_dir, "sub_index.html"), "w", encoding="utf-8") as f:
        f.write(html)


def run_subs_download(cfg: dict, dashboard, conservative_sleep: float = 2.0, dry_run: bool = False) -> dict:
    g = cfg["global"]
    base_dir = g["base_dir"]
    count = max(1, int(g["count"]))
    workers = max(1, int(g.get("workers", 4)))
    set_runtime(float(g.get("delay", 3.0)), int(g.get("max_requests", 60)))

    total_subs = len(cfg.get("subs", {}))
    summary = {"saved": 0, "skipped": 0, "failed": 0, "planned": 0, "subs": total_subs}
    for i, sub in enumerate(sorted(cfg.get("subs", {})), 1):
        st = cfg["subs"][sub]
        mode = (st.get("mode") or "new").lower().strip()
        after = st.get("after")
        dashboard.thread_start(i, total_subs, f"r/{sub} [{mode}]")
        try:
            posts, next_after = fetch_subreddit_posts(sub, mode, count, after)
        except Exception as exc:
            if not dry_run:
                st["failed"] = int(st.get("failed", 0)) + count
                st["last_error"] = str(exc)
                st["last_run"] = int(time.time())
            summary["failed"] += count
            dashboard.thread_done(False, f"listing error r/{sub}: {exc}")
            if not dry_run:
                append_subs_log(base_dir, f"r/{sub} listing failed: {exc}")
            continue

        summary["planned"] += len(posts)
        if dry_run:
            msg = (
                f"dry-run r/{sub}: would process {len(posts)} post(s), "
                f"after {after or '-'} -> {next_after or '-'}"
            )
            dashboard.thread_done(True, msg)
            continue

        saved = 0
        skipped = 0
        failed = 0
        for post in posts:
            job_args = SimpleNamespace(
                md=False,
                output=None,
                no_images=False,
                base_dir=base_dir,
                force=False,
                update=False,
                workers=workers,
                skip_merge=True,
                no_index=True,
            )
            try:
                result = process_single(post["url"], job_args, archive=None)
                if result.get("status") == "saved":
                    saved += 1
                elif result.get("status") == "skipped":
                    skipped += 1
                else:
                    failed += 1
            except Exception as exc:
                failed += 1
                dashboard.emit(f"r/{sub} post failed: {post.get('stub')} ({exc})")
            time.sleep(conservative_sleep)

        st["mode"] = mode
        st["after"] = next_after
        st["downloaded"] = int(st.get("downloaded", 0)) + saved
        st["success"] = int(st.get("success", 0)) + saved
        st["skipped"] = int(st.get("skipped", 0)) + skipped
        st["failed"] = int(st.get("failed", 0)) + failed
        st["last_run"] = int(time.time())
        st["last_error"] = "" if failed == 0 else st.get("last_error", "")

        summary["saved"] += saved
        summary["skipped"] += skipped
        summary["failed"] += failed
        msg = f"downloaded {saved} {mode} posts from r/{sub}, skipped {skipped}, failed {failed}"
        append_subs_log(base_dir, msg)
        dashboard.thread_done(failed == 0, msg)

    if not dry_run:
        _refresh_main_index(base_dir)
        build_sub_index(base_dir, cfg)
    return summary