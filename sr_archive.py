from __future__ import annotations

from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html import escape as esc
import os
import re

from sr_common import canonical_thread_url, extract_stub, iter_comments, log

try:
    from lxml import html as lxml_html
except Exception:  # pragma: no cover
    lxml_html = None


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
                if os.path.splitext(name)[1].lower() not in exts:
                    continue
                path = os.path.join(root, name)
                try:
                    text = self._read_saved_file(path)
                except Exception as exc:
                    log(f"archive skip {path}: {exc}")
                    continue
                url = self._extract_thread_url(text) or ""
                stub = extract_stub(url) or self._stub_from_filename(name)
                if not stub:
                    continue
                mtime = os.path.getmtime(path)
                prev = self.by_stub.get(stub)
                if not prev or mtime > prev[2]:
                    self.by_stub[stub] = (path, url, mtime)
        log(f"archive indexed: {len(self.by_stub)} threads")

    def targets_from_archive(self) -> list[str]:
        out = []
        for stub, (_, url, _) in sorted(self.by_stub.items()):
            out.append(url or f"https://www.reddit.com/comments/{stub}/")
        return out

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
            raise RuntimeError("lxml is required for --saved-dir parsing. Install with: pip install lxml")
        text = self._read_saved_file(path)
        if not text:
            return None
        doc = lxml_html.fromstring(text)
        thing_nodes = doc.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' thing ') and @data-fullname]")

        post = {"title": "", "author": "", "selftext": "", "self_html": "", "permalink": ""}
        stub = stub_hint
        url = url_hint

        for n in thing_nodes:
            fullname = (n.get("data-fullname") or "").strip()
            if not fullname.startswith("t3_"):
                continue
            stub = fullname[3:].lower() or stub
            t = n.xpath(".//a[contains(@class, 'title')][1]/text()")
            post["title"] = (t[0].strip() if t else "")
            a = n.xpath(".//a[contains(@class, 'author')][1]/text()")
            post["author"] = (a[0].strip() if a else "")
            p = n.xpath(".//a[contains(@class,'comments')][1]/@href")
            post["permalink"] = p[0].strip() if p else ""
            if not url and post["permalink"]:
                url = canonical_thread_url(post["permalink"])
            md_nodes = n.xpath(".//div[contains(@class, 'entry')]//div[contains(@class, 'md')][1]")
            if md_nodes:
                post["self_html"] = self._inner_html(md_nodes[0])
                post["selftext"] = md_nodes[0].text_content().strip()
            break

        comments = {}
        nodes = doc.xpath("//div[contains(concat(' ', normalize-space(@class), ' '), ' thing ') and contains(concat(' ', normalize-space(@class), ' '), ' comment ') and @data-fullname]")
        for node in nodes:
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
    return (
        body in {"[deleted]", "[removed]"}
        or "removed by reddit" in body
        or "[deleted]" in html
        or "[removed]" in html
        or "removed by reddit" in html
        or (author == "[deleted]" and not body)
    )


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
        if not old or is_deleted_text(old.get("body", "")):
            continue
        c["author"] = old.get("author") or c.get("author", "[deleted]")
        c["body"] = old.get("body") or c.get("body", "")
        if old.get("html"):
            c["html"] = old["html"]
        stats["comments_restored"] += 1
    return stats