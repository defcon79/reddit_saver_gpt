from __future__ import annotations

import argparse

from sr_common import normalize_path, set_logger
from sr_dashboard import Dashboard
from sr_subs import load_subs_config, run_subs_download, save_subs_config


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Download posts from multiple subreddits using config state")
    ap.add_argument("--config", required=True, help="Path to subreddit config JSON")
    ap.add_argument("--count", type=int, help="Override global count K for this run")
    ap.add_argument("--base-dir", help="Override base output directory")
    ap.add_argument("--delay", type=float, help="Override API delay seconds")
    ap.add_argument("--max-requests", type=int, help="Override max API requests per thread")
    ap.add_argument("--workers", type=int, help="Override media workers")
    ap.add_argument("--dry-run", action="store_true", help="Fetch listings only; do not download posts or write state")
    ap.add_argument("--no-dashboard", action="store_true", help="Disable Rich dashboard")
    return ap


def run_subs_cli() -> None:
    ap = build_parser()
    args = ap.parse_args()
    cfg_path = normalize_path(args.config)
    cfg = load_subs_config(cfg_path)

    if args.count is not None:
        cfg["global"]["count"] = max(1, int(args.count))
    if args.base_dir:
        cfg["global"]["base_dir"] = normalize_path(args.base_dir)
    if args.delay is not None:
        cfg["global"]["delay"] = max(0.5, float(args.delay))
    if args.max_requests is not None:
        cfg["global"]["max_requests"] = max(10, int(args.max_requests))
    if args.workers is not None:
        cfg["global"]["workers"] = max(1, int(args.workers))

    title = "save_subs (dry-run)" if args.dry_run else "save_subs"
    dash = Dashboard(total=len(cfg.get("subs", {})), title=title, enabled=not args.no_dashboard)
    set_logger(dash.emit)
    dash.start()
    summary = run_subs_download(cfg, dash, dry_run=args.dry_run)
    dash.emit(
        "run summary: "
        f"subs={summary['subs']}, saved={summary['saved']}, skipped={summary['skipped']}, "
        f"failed={summary['failed']}, planned={summary.get('planned', 0)}"
    )
    if args.dry_run:
        dash.emit("dry-run: config/state files were not written")
    dash.stop()
    if not args.dry_run:
        save_subs_config(cfg_path, cfg)