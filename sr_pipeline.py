from __future__ import annotations

import os

from sr_archive import SavedArchive, restore_deleted_from_archive
from sr_common import extract_stub, log, sanitize, canonical_thread_url
from sr_fetch import fetch_thread, get_req_count, merge_comments, reset_req_count
from sr_media import collect_all_media_urls, download_media, inject_inline_media_everywhere, rewrite_media_urls
from sr_render import build_index, to_html, to_md
from sr_storage import all_json_files, ensure_output_dirs, find_existing_json, load_json, save_json


def parse_batch(path: str) -> list[str]:
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                out.append(s)
    return out


def normalize_targets(tokens: list[str]) -> list[str]:
    out = []
    seen = set()
    for t in tokens:
        url = canonical_thread_url(t)
        stub = extract_stub(url)
        if not stub or stub in seen:
            continue
        seen.add(stub)
        out.append(url)
    return out


def resolve_targets(args, archive: SavedArchive | None) -> list[str]:
    tokens = list(args.targets)
    if args.batch:
        tokens.extend(parse_batch(args.batch))
    if not tokens and archive:
        tokens = archive.targets_from_archive()
    return normalize_targets(tokens)


def _collect_threads_for_index(base_dir: str) -> list[dict]:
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
        except Exception as exc:
            log(f"index skip {jf}: {exc}")
    return threads


def refresh_index(base_dir: str) -> None:
    build_index(base_dir, _collect_threads_for_index(base_dir))


def process_from_json(json_path: str, args) -> dict:
    data = load_json(json_path)
    post = data["post"]
    comments = data["comments"]
    url_map = data.get("image_map", {})
    stub = post.get("stub") or extract_stub(post.get("permalink", ""))
    stub = stub or "unknown"
    sub = post.get("subreddit", "unknown")

    paths = ensure_output_dirs(args.base_dir, sub, stub)
    name = f"{sanitize(post.get('title', 'thread'))}_{stub}"
    outfile = os.path.join(paths["threads"], f"{name}.html")
    content = to_html(post, comments, self_contained=False)
    if url_map:
        content = rewrite_media_urls(content, url_map, f"../../img/{sub}/{stub}")
    with open(outfile, "w", encoding="utf-8") as f:
        f.write(content)
    log(f"rebuilt: {outfile}")
    if not getattr(args, "no_index", False):
        refresh_index(args.base_dir)
    return {"status": "rebuilt", "path": outfile}


def process_single(target: str, args, archive: SavedArchive | None) -> dict:
    reset_req_count()
    post, comments = fetch_thread(target)
    log(f"requests used: {get_req_count()}")

    stub = post["stub"]
    sub = post["subreddit"]
    use_md = args.md or (args.output or "").endswith(".md")

    if archive and not args.skip_merge:
        hit = archive.get(stub)
        if hit:
            stats = restore_deleted_from_archive(post, comments, hit)
            log(f"archive merge: post={stats['post_restored']}, comments={stats['comments_restored']}")
        else:
            log("archive merge: no match")
    elif archive and args.skip_merge:
        log("archive merge: skipped (--skip-merge)")

    inject_inline_media_everywhere(post, comments)

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        content = to_md(post, comments) if use_md else to_html(post, comments, self_contained=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(content)
        log(f"saved: {args.output}")
        return {"status": "saved", "path": args.output, "stub": stub, "subreddit": sub}

    paths = ensure_output_dirs(args.base_dir, sub, stub)
    name = f"{sanitize(post['title'])}_{stub}"
    html_path = os.path.join(paths["threads"], f"{name}.html")
    md_path = os.path.join(paths["threads_md"], f"{name}.md")
    json_path = os.path.join(paths["json"], f"{name}.json")

    existing = find_existing_json(args.base_dir, sub, stub)
    if existing and not args.force and not args.update:
        log(f"already saved: {existing}")
        log("use --force or --update")
        return {"status": "skipped", "reason": "exists", "path": existing, "stub": stub, "subreddit": sub}

    if args.update and existing:
        old_data = load_json(existing)
        comments = merge_comments(old_data.get("comments", []), comments)

    url_map = {}
    if not use_md and not args.no_images:
        urls = collect_all_media_urls(post, comments)
        if urls:
            log(f"downloading media: {len(urls)}")
            url_map = download_media(urls, paths["img"], args.workers)
        else:
            log("no media found")

    if use_md:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(to_md(post, comments))
        log(f"saved: {md_path}")
    else:
        content = to_html(post, comments, self_contained=False)
        if url_map:
            content = rewrite_media_urls(content, url_map, f"../../img/{sub}/{stub}")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(content)
        log(f"saved: {html_path}")

    save_json(post, comments, url_map, json_path)
    if not getattr(args, "no_index", False):
        refresh_index(args.base_dir)
    out_path = md_path if use_md else html_path
    return {"status": "saved", "path": out_path, "stub": stub, "subreddit": sub}