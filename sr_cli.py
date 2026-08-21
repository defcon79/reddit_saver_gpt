from __future__ import annotations

import argparse
import time

from sr_archive import SavedArchive
from sr_common import normalize_path, set_logger
from sr_dashboard import Dashboard
from sr_fetch import set_runtime
from sr_pipeline import process_from_json, process_single, resolve_targets
from sr_storage import all_json_files


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Save Reddit threads offline (no API key)")
    ap.add_argument("targets", nargs="*", help="Thread URL(s) or stub ID(s)")
    ap.add_argument("-o", "--output", help="Self-contained output file")
    ap.add_argument("--md", action="store_true", help="Markdown output")
    ap.add_argument("--no-images", action="store_true", help="Skip media downloads")
    ap.add_argument("--base-dir", default="reddit_save", help="Base output dir")
    ap.add_argument("--force", action="store_true", help="Overwrite existing save")
    ap.add_argument("--update", action="store_true", help="Re-fetch and merge new comments")
    ap.add_argument("--batch", help="File with one URL or stub per line")
    ap.add_argument("--saved-folder", "--saved-dir", dest="saved_folder", help="Folder containing old Reddit HTML/MHTML files")
    ap.add_argument("--skip-merge", action="store_true", help="Skip archive merge even when --saved-dir is provided")
    ap.add_argument("--from-json", help="Rebuild one HTML from JSON sidecar")
    ap.add_argument("--rebuild-all", action="store_true", help="Rebuild all HTML from JSON sidecars")
    ap.add_argument("--max-requests", type=int, default=60, help="Max API requests per thread")
    ap.add_argument("--delay", type=float, default=2.0, help="Delay between API requests")
    ap.add_argument("--workers", type=int, default=4, help="Parallel media workers")
    ap.add_argument("--no-dashboard", action="store_true", help="Disable Rich dashboard")
    return ap


def run_cli() -> None:
    ap = build_parser()
    args = ap.parse_args()
    args.base_dir = normalize_path(args.base_dir)
    if args.saved_folder:
        args.saved_folder = normalize_path(args.saved_folder)
    if args.batch:
        args.batch = normalize_path(args.batch)
    if args.from_json:
        args.from_json = normalize_path(args.from_json)
    if args.output:
        args.output = normalize_path(args.output)
    set_runtime(args.delay, args.max_requests)

    archive = None
    if args.saved_folder:
        archive = SavedArchive(args.saved_folder)
        archive.build_index()

    if args.rebuild_all:
        jfiles = all_json_files(args.base_dir)
        dash = Dashboard(total=len(jfiles), title="rebuild-all", enabled=not args.no_dashboard)
        set_logger(dash.emit)
        if not jfiles:
            dash.emit(f"no json sidecars found in {args.base_dir}/json")
            return
        dash.start()
        for i, jf in enumerate(jfiles, 1):
            dash.thread_start(i, len(jfiles), jf)
            try:
                process_from_json(jf, args)
                dash.thread_done(True, "rebuilt")
            except Exception as exc:
                dash.thread_done(False, f"error: {exc}")
        dash.stop()
        return

    if args.from_json:
        dash = Dashboard(total=1, title="from-json", enabled=not args.no_dashboard)
        set_logger(dash.emit)
        dash.start()
        dash.thread_start(1, 1, args.from_json)
        try:
            process_from_json(args.from_json, args)
            dash.thread_done(True, "rebuilt")
        except Exception as exc:
            dash.thread_done(False, f"error: {exc}")
        dash.stop()
        return

    targets = resolve_targets(args, archive)
    if not targets:
        ap.error("provide targets/batch or use --saved-dir for discover mode")
    if args.output and len(targets) > 1:
        ap.error("--output supports a single target only")

    dash = Dashboard(total=len(targets), title=f"save_reddit | base={args.base_dir}", enabled=not args.no_dashboard)
    set_logger(dash.emit)
    dash.start()
    for i, target in enumerate(targets, 1):
        dash.thread_start(i, len(targets), target)
        try:
            process_single(target, args, archive)
            dash.thread_done(True, "saved")
        except Exception as exc:
            dash.thread_done(False, f"error: {exc}")
        if i < len(targets):
            time.sleep(5)
    dash.stop()
