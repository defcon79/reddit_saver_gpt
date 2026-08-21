from __future__ import annotations

import argparse
import glob
import os
import time

from sr_dashboard import Dashboard


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Save Reddit threads offline (no API key)")
    ap.add_argument("targets", nargs="*", help="Thread URL(s) or stub ID(s)")
    ap.add_argument("-o", "--output", help="Self-contained output file")
    ap.add_argument("--md", action="store_true", help="Markdown output")
    ap.add_argument("--no-images", action="store_true", help="Skip image downloads")
    ap.add_argument("--base-dir", default="reddit_save", help="Base output dir")
    ap.add_argument("--force", action="store_true", help="Overwrite existing save")
    ap.add_argument("--update", action="store_true", help="Re-fetch and merge new comments")
    ap.add_argument("--batch", help="File with one URL or stub per line")
    ap.add_argument("--saved-folder", help="Folder containing old Reddit HTML/MHTML files")
    ap.add_argument("--from-json", help="Rebuild one HTML from JSON sidecar")
    ap.add_argument("--rebuild-all", action="store_true", help="Rebuild all HTML from JSON sidecars")
    ap.add_argument("--max-requests", type=int, default=60, help="Max API requests per thread")
    ap.add_argument("--delay", type=float, default=2.0, help="Delay between API requests")
    ap.add_argument("--workers", type=int, default=4, help="Parallel image workers")
    ap.add_argument("--no-dashboard", action="store_true", help="Disable Rich dashboard")
    return ap


def _run_rebuild_all(core, args, dashboard: Dashboard) -> None:
    jfiles = glob.glob(os.path.join(args.base_dir, "*", "*.json"))
    if not jfiles:
        core.log(f"no json sidecars found in {args.base_dir}/")
        return

    dashboard.total = len(jfiles)
    dashboard.start()
    for i, jf in enumerate(jfiles, 1):
        dashboard.thread_start(i, len(jfiles), jf)
        try:
            core.process_from_json(jf, args)
            dashboard.thread_done(True, "rebuilt")
        except Exception as exc:
            dashboard.thread_done(False, f"error: {exc}")
    dashboard.stop()


def run_cli(core_module) -> None:
    ap = build_parser()
    args = ap.parse_args()

    core_module.DELAY = args.delay
    core_module.MAX_REQ = args.max_requests

    archive = None
    if args.saved_folder:
        archive = core_module.SavedArchive(args.saved_folder)
        archive.build_index()

    if args.rebuild_all:
        dash = Dashboard(total=0, title="rebuild-all", enabled=not args.no_dashboard)
        core_module.log = dash.emit
        _run_rebuild_all(core_module, args, dash)
        return

    if args.from_json:
        dash = Dashboard(total=1, title="from-json", enabled=not args.no_dashboard)
        core_module.log = dash.emit
        dash.start()
        dash.thread_start(1, 1, args.from_json)
        try:
            core_module.process_from_json(args.from_json, args)
            dash.thread_done(True, "rebuilt")
        except Exception as exc:
            dash.thread_done(False, f"error: {exc}")
        dash.stop()
        return

    targets = core_module.resolve_targets(args, archive)
    if not targets:
        ap.error("provide targets/batch or use --saved-folder with discover mode")
    if args.output and len(targets) > 1:
        ap.error("--output supports a single target only")

    title = f"save_reddit | base={args.base_dir} | workers={args.workers}"
    dash = Dashboard(total=len(targets), title=title, enabled=not args.no_dashboard)
    core_module.log = dash.emit
    dash.start()

    for i, target in enumerate(targets, 1):
        dash.thread_start(i, len(targets), target)
        try:
            core_module.process_single(target, args, archive)
            dash.thread_done(True, "saved")
        except Exception as exc:
            dash.thread_done(False, f"error: {exc}")
        if i < len(targets):
            time.sleep(5)

    dash.stop()
