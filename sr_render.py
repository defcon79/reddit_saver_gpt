from __future__ import annotations

from datetime import datetime, timezone
from html import escape as esc
import os

from sr_common import age, count_comments, fmt_score, ts_utc


def _read_asset(name: str) -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "assets", name)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def to_html(post: dict, comments: list[dict], self_contained: bool = False, asset_prefix: str = "../../assets") -> str:
    if self_contained:
        head_extra = f"<style>{_read_asset('style.css')}</style>"
        body_end = f"<script>{_read_asset('script.js')}</script>"
    else:
        head_extra = f'<link rel="stylesheet" href="{asset_prefix}/style.css">'
        body_end = f'<script src="{asset_prefix}/script.js"></script>'

    def chtml(c: dict) -> str:
        acls = "author"
        if c.get("is_op"):
            acls += " op"
        if c.get("distinguished") == "moderator":
            acls += " mod"
        ed = ' <span class="dot">·</span><span class="edited">edited</span>' if c.get("edited") else ""
        sticky = ' <span class="sticky-tag">pinned</span>' if c.get("stickied") else ""
        scls = " sticky" if c.get("stickied") else ""
        body = c.get("html") or esc(c.get("body", "")).replace("\n", "<br>")
        kids = "".join(chtml(r) for r in c.get("replies", []))
        return (
            f'<article class="comment{scls}" id="c_{c.get("id", "")}">'
            '<div class="comment-inner">'
            '<div class="collapse-bar" onclick="toggleComment(this)"><div class="bar"></div></div>'
            '<div class="comment-content">'
            '<div class="comment-head">'
            '<button class="collapse-toggle" onclick="toggleComment(this)">[–]</button>'
            f'<span class="{acls}">{esc(c.get("author", "[deleted]"))}</span>'
            '<span class="dot">·</span>'
            f'<span class="score">{fmt_score(c.get("score", 0))} pts</span>'
            '<span class="dot">·</span>'
            f'<span title="{ts_utc(c.get("created", 0))}">{age(c.get("created", 0))} ago</span>'
            f"{ed}{sticky}</div>"
            f'<div class="comment-body">{body}</div>'
            f'<div class="children">{kids}</div>'
            '</div></div></article>\n'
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
            f'<p class="post-meta"><a href="{esc(v["fallback_url"])}">Direct link</a>{dur}</p>'
            '</div>'
        )

    link = ""
    if not post.get("is_self") and post.get("url"):
        link = f'<a class="post-link" href="{esc(post["url"])}">{esc(post["url"][:120])}</a>'

    ratio = f" · {int(post['upvote_ratio'] * 100)}% upvoted" if post.get("upvote_ratio") else ""
    n = count_comments(comments)
    cc = "".join(chtml(c) for c in comments)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    back = "" if self_contained else '<div class="back-link"><a href="../../index.html">← Index</a></div>'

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
<section class="post-card">
  <div class="post-meta">
    <span class="sub">r/{esc(post.get("subreddit", ""))}</span>
    <span class="dot">·</span>
    <span>u/{esc(post.get("author", "[deleted]"))}</span>
    <span class="dot">·</span>
    <span title="{ts_utc(post.get("created", 0))}">{age(post.get("created", 0))} ago</span>
  </div>
  <h1 class="post-title">{esc(post.get("title", ""))}{flair}</h1>
  {sbody}{imgs}{video}{link}
  <div class="post-stats">
    <span class="score">▲ {fmt_score(post.get("score", 0))}</span>
    <span>💬 {post.get("total", 0)} comments{ratio}</span>
    <span>saved {n} comments</span>
    <span><a href="https://www.reddit.com{post.get("permalink", "")}" target="_blank">original ↗</a></span>
  </div>
</section>
<div class="comments-header">
  <span>Total comments in file: {n}</span>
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
        lines = [f"{pre}- **u/{c.get('author', '[deleted]')}** | {c.get('score', 0)} pts | {ts_utc(c.get('created', 0))}{ed}", ""]
        for ln in c.get("body", "").split("\n"):
            lines.append(f"{pre}  {ln}")
        lines.append("")
        for r in c.get("replies", []):
            lines.extend(cmd(r, d + 1))
        return lines

    lines = [
        f"# {post.get('title', '')}",
        "",
        f"**r/{post.get('subreddit', '')}** · u/{post.get('author', '[deleted]')} · {post.get('score', 0)} pts · {ts_utc(post.get('created', 0))}",
        f"[Original](https://www.reddit.com{post.get('permalink', '')})",
        "",
    ]
    if not post.get("is_self"):
        lines += [f"Link: {post.get('url', '')}", ""]
    for u in post.get("images", []):
        lines.append(f"![img]({u})")
    if post.get("selftext"):
        lines += ["", post["selftext"], ""]
    lines += ["---", ""]
    for c in comments:
        lines.extend(cmd(c))
    return "\n".join(lines)


def build_index(base_dir: str, threads: list[dict]) -> None:
    grouped = {}
    for t in threads:
        grouped.setdefault(t["sub"], []).append(t)

    groups_html = []
    for sub in sorted(grouped):
        entries = sorted(grouped[sub], key=lambda x: x.get("saved", 0), reverse=True)
        rows = []
        for t in entries:
            rows.append(
                "<tr>"
                f'<td><a href="{esc(t["href"])}">{esc(t["title"][:120])}</a></td>'
                f"<td>{esc(t['author'])}</td>"
                f'<td class="score" data-sort="{int(t["score"])}">{fmt_score(t["score"])}</td>'
                f"<td data-sort=\"{int(t['comments'])}\">{int(t['comments'])}</td>"
                f"<td class=\"saved-local\" data-ts=\"{int(t.get('saved', 0))}\"></td>"
                "</tr>"
            )
        groups_html.append(
            f'<section class="index-group" data-sub="{esc(sub).lower()}">' 
            f'<button class="group-toggle" type="button">r/{esc(sub)} ({len(entries)})</button>'
            '<table class="index-table sortable">'
            '<thead><tr>'
            '<th data-key="title">Title</th><th data-key="author">Author</th>'
            '<th data-key="score">Score</th><th data-key="comments">Comments</th><th data-key="saved">Saved</th>'
            '</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></section>'
        )

    body = "".join(groups_html) if groups_html else '<p class="index-empty">No saved threads yet.</p>'
    html = (
        "<!DOCTYPE html><html lang=\"en\"><head>"
        "<meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Saved Reddit Threads</title>"
        "<link rel=\"stylesheet\" href=\"assets/style.css\">"
        "</head><body class=\"index-page\">"
        f"<h1 class=\"index-header\">Saved Threads ({len(threads)})</h1>"
        "<div class=\"index-controls\"><input id=\"index-search\" type=\"text\" placeholder=\"Search titles\"></div>"
        f"{body}"
        "<script src=\"assets/script.js\"></script>"
        "</body></html>"
    )
    path = os.path.join(base_dir, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)