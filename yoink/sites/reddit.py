"""Reddit thread extractor for yoink (`yoink read` and `yoink`).

Olostep's rendered shreddit pages mix `<shreddit-post>` and `<shreddit-comment>` web components with
`<shreddit-ad-post>` promoted posts; generic readability (including Defuddle run on stdin without a
URL) frequently picks a promoted post as the main content. This site file extracts the actual post
and its comment tree from shreddit HTML, old.reddit HTML, or Reddit JSON, ignoring promoted posts.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from yoink import chain, site

HOSTS = ("reddit.com",)
PATTERNS = (r"/comments/[a-z0-9]+",)
MODES = ("save", "read")

VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
AD_TAGS = frozenset({"shreddit-ad-post", "shreddit-comments-page-ad", "shreddit-dynamic-ad-link"})
SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
SUBREDDIT_RE = re.compile(r"/r/([^/?#]+)", re.IGNORECASE)
POST_ID_RE = re.compile(r"/comments/([a-z0-9]+)", re.IGNORECASE)


@dataclass(frozen=True)
class Comment:
    author: str
    body: str
    body_is_markdown: bool = False
    depth: int = 0
    score: str = ""
    date: str = ""
    permalink: str = ""


@dataclass(frozen=True)
class Thread:
    title: str
    subreddit: str
    author: str
    url: str
    score: str = ""
    date: str = ""
    link_url: str = ""
    body: str = ""
    body_is_markdown: bool = False
    comments: tuple[Comment, ...] = ()


def handle(url: str, ctx: site.SiteContext) -> site.SiteResult | str:
    page = ctx.fetch(url)
    thread = parse_thread(page.body, page.url or url, page.content_type)
    if thread is None:
        return ctx.article(url, html=page.body, content_type=page.content_type)
    if ctx.mode == "read":
        return render_markdown(thread, frontmatter=ctx.frontmatter)
    return ctx.article(url, html=render_html(thread))


# ---------------------------------------------------------------- parsing


def parse_thread(body: bytes, url: str, content_type: str = "") -> Thread | None:
    """Extract a Reddit thread from JSON, shreddit HTML, or old.reddit HTML; None if unrecognized."""
    text = chain.decode_body(body, content_type)
    mime = content_type.split(";", 1)[0].strip().lower()
    if "json" in mime or text.lstrip().startswith("["):
        if thread := _parse_json_thread(text, url):
            return thread
    if thread := _parse_shreddit(text, url):
        return thread
    if thread := _parse_old_reddit(text, url):
        return thread
    return None


def _iso_date(raw: str | int | float | None) -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(float(raw), UTC).strftime("%Y-%m-%d")
    s = str(raw).strip()
    if m := re.match(r"(\d{4}-\d{2}-\d{2})", s):
        return m.group(1)
    return ""


def _subreddit_from_url(url: str) -> str:
    if m := SUBREDDIT_RE.search(url):
        return m.group(1)
    return ""


def _is_external_link(link_url: str, thread_url: str) -> bool:
    if not link_url:
        return False
    link_p = urlparse(link_url)
    thread_p = urlparse(thread_url)
    if link_p.scheme not in ("http", "https"):
        return False
    if (link_p.hostname or "").lower().removeprefix("www.") == "reddit.com":
        post_id = POST_ID_RE.search(thread_p.path)
        if post_id and f"/comments/{post_id.group(1)}" in link_p.path:
            return False
    return True


def _serialize_start(tag: str, attrs: list[tuple[str, str | None]]) -> str:
    parts = [tag]
    for k, v in attrs:
        if v is None:
            parts.append(k)
        else:
            parts.append(f'{k}="{html.escape(v, quote=True)}"')
    return "<" + " ".join(parts) + ">"


def _truthy_attr(attrs: dict[str, str | None], *names: str) -> bool:
    for name in names:
        if name in attrs:
            val = (attrs[name] or "").strip().lower()
            if val not in ("false", "0", "no"):
                return True
    return False


# --- JSON parser


def _parse_json_thread(text: str, url: str) -> Thread | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, list) or not data:
        return None
    first = data[0]
    if not isinstance(first, dict):
        return None
    children = (first.get("data") or {}).get("children") or []
    post_data = next((c.get("data") for c in children if isinstance(c, dict) and c.get("kind") == "t3"), None)
    if not isinstance(post_data, dict):
        return None

    subreddit = str(post_data.get("subreddit") or _subreddit_from_url(url))
    permalink = str(post_data.get("permalink") or "")
    canonical = f"https://www.reddit.com{permalink}" if permalink else url
    raw_link = str(post_data.get("url") or "")
    link_url = "" if post_data.get("is_self") or not _is_external_link(raw_link, canonical) else raw_link

    comments: list[Comment] = []
    if len(data) > 1 and isinstance(data[1], dict):
        _walk_json_comments((data[1].get("data") or {}).get("children") or [], comments, depth=0)

    score = post_data.get("score")
    return Thread(
        title=html.unescape(str(post_data.get("title") or "")).strip(),
        subreddit=subreddit,
        author=str(post_data.get("author") or ""),
        url=canonical,
        score=f"{score} points" if score is not None else "",
        date=_iso_date(post_data.get("created_utc")),
        link_url=link_url,
        body=html.unescape(str(post_data.get("selftext") or "")).strip(),
        body_is_markdown=True,
        comments=tuple(comments),
    )


def _walk_json_comments(children: list, out: list[Comment], depth: int) -> None:
    for child in children:
        if not isinstance(child, dict) or child.get("kind") != "t1":
            continue
        d = child.get("data") or {}
        body = html.unescape(str(d.get("body") or "")).strip()
        author = str(d.get("author") or "")
        if author or body:
            score = d.get("score")
            permalink = str(d.get("permalink") or "")
            out.append(Comment(
                author=author,
                body=body,
                body_is_markdown=True,
                depth=depth,
                score=f"{score} points" if score is not None else "",
                date=_iso_date(d.get("created_utc")),
                permalink=f"https://www.reddit.com{permalink}" if permalink else "",
            ))
        replies = d.get("replies")
        if isinstance(replies, dict):
            _walk_json_comments((replies.get("data") or {}).get("children") or [], out, depth + 1)


# --- shreddit HTML parser


class _ShredditCommentState:
    def __init__(self, author: str, depth: int, score: str, date: str, permalink: str) -> None:
        self.author = author
        self.depth = depth
        self.score = score
        self.date = date
        self.permalink = permalink
        self.body_parts: list[str] = []


class _ShredditParser(HTMLParser):
    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = url
        self._skip_depth = 0
        self._ad_depth = 0

        self.found_post = False
        self._in_post = False
        self._post_depth = 0
        self.post_title = ""
        self.post_author = ""
        self.post_subreddit = ""
        self.post_score = ""
        self.post_date = ""
        self.post_link = ""
        self.post_permalink = ""
        self.post_image = ""
        self._post_body_parts: list[str] = []

        self._capturing_h1 = False
        self._h1_parts: list[str] = []

        # Active HTML fragment capture: (target_list, tag_depth)
        self._capture_target: list[str] | None = None
        self._capture_depth = 0

        self._comment_stack: list[_ShredditCommentState] = []
        self.comments: list[_ShredditCommentState] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): v for k, v in attrs}
        is_void = t in VOID_TAGS

        if self._ad_depth > 0:
            if not is_void:
                self._ad_depth += 1
            return
        if t in AD_TAGS:
            if not is_void:
                self._ad_depth = 1
            return

        if self._skip_depth > 0:
            if not is_void:
                self._skip_depth += 1
            return
        if t in SKIP_TAGS:
            if not is_void:
                self._skip_depth = 1
            return

        if self._capture_target is not None:
            if not is_void:
                self._capture_depth += 1
            self._capture_target.append(_serialize_start(t, attrs))
            return

        if t == "shreddit-post":
            if _truthy_attr(amap, "promoted", "is-promoted", "ad-events"):
                if not is_void:
                    self._ad_depth = 1
                return
            if not self.found_post:
                self.found_post = True
                self._in_post = True
                self._post_depth = 1
                self.post_title = (amap.get("post-title") or "").strip()
                self.post_author = (amap.get("author") or "").strip()
                sub = (amap.get("subreddit-prefixed-name") or amap.get("subreddit-name") or "").strip()
                self.post_subreddit = sub.removeprefix("r/")
                score = (amap.get("score") or "").strip()
                self.post_score = f"{score} points" if score else ""
                self.post_date = _iso_date(amap.get("created-timestamp") or amap.get("created"))
                self.post_link = (amap.get("content-href") or "").strip()
                self.post_permalink = (amap.get("permalink") or "").strip()
            return

        if self._in_post:
            if (amap.get("slot") == "text-body" or (amap.get("id") or "").endswith("-post-rtjson-content")) and not is_void:
                self._capture_target = self._post_body_parts
                self._capture_depth = 1
                return
            if not is_void:
                self._post_depth += 1
            if t == "h1" and not self.post_title:
                self._capturing_h1 = True
                self._h1_parts = []
            elif t == "time" and not self.post_date:
                self.post_date = _iso_date(amap.get("datetime"))
            elif t == "img" and not self.post_image and amap.get("id") == "post-image" and amap.get("src"):
                self.post_image = amap["src"] or ""
            return

        if t == "shreddit-comment":
            if _truthy_attr(amap, "promoted", "is-promoted"):
                if not is_void:
                    self._ad_depth = 1
                return
            raw_depth = amap.get("depth")
            try:
                depth = int(raw_depth) if raw_depth is not None else len(self._comment_stack)
            except ValueError:
                depth = len(self._comment_stack)
            score = (amap.get("score") or "").strip()
            permalink = (amap.get("permalink") or "").strip()
            state = _ShredditCommentState(
                author=(amap.get("author") or "").strip(),
                depth=max(0, depth),
                score=f"{score} points" if score else "",
                date=_iso_date(amap.get("created")),
                permalink=f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink,
            )
            self.comments.append(state)
            if not is_void:
                self._comment_stack.append(state)
            return

        if self._comment_stack:
            cur = self._comment_stack[-1]
            if t == "time" and not cur.date:
                cur.date = _iso_date(amap.get("datetime"))
            elif amap.get("slot") == "comment" or (amap.get("id") or "").endswith("-comment-rtjson-content"):
                if not is_void:
                    self._capture_target = cur.body_parts
                    self._capture_depth = 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in VOID_TAGS:
            return
        if self._ad_depth > 0:
            self._ad_depth -= 1
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._capture_target is not None:
            self._capture_depth -= 1
            if self._capture_depth <= 0:
                self._capture_target = None
                self._capture_depth = 0
            else:
                self._capture_target.append(f"</{t}>")
            return
        if self._in_post:
            if t == "h1" and self._capturing_h1:
                self._capturing_h1 = False
                if not self.post_title:
                    self.post_title = " ".join("".join(self._h1_parts).split())
            self._post_depth -= 1
            if self._post_depth <= 0:
                self._in_post = False
            return
        if t == "shreddit-comment" and self._comment_stack:
            self._comment_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._ad_depth > 0 or self._skip_depth > 0:
            return
        if self._capture_target is not None:
            self._capture_target.append(html.escape(data, quote=False))
            return
        if self._capturing_h1:
            self._h1_parts.append(data)


def _parse_shreddit(text: str, url: str) -> Thread | None:
    parser = _ShredditParser(url)
    parser.feed(text)
    parser.close()
    if not parser.found_post:
        return None
    canonical = urljoin("https://www.reddit.com", parser.post_permalink) if parser.post_permalink else url
    body_html = "".join(parser._post_body_parts).strip()
    if parser.post_image and parser.post_image not in body_html:
        img_tag = f'<p><img src="{html.escape(parser.post_image, quote=True)}" alt=""></p>'
        body_html = f"{body_html}\n{img_tag}".strip()
    link_url = parser.post_link if _is_external_link(parser.post_link, canonical) else ""
    comments = tuple(
        Comment(
            author=c.author,
            body="".join(c.body_parts).strip(),
            body_is_markdown=False,
            depth=c.depth,
            score=c.score,
            date=c.date,
            permalink=c.permalink,
        )
        for c in parser.comments
        if c.author or "".join(c.body_parts).strip()
    )
    return Thread(
        title=parser.post_title,
        subreddit=parser.post_subreddit or _subreddit_from_url(canonical),
        author=parser.post_author,
        url=canonical,
        score=parser.post_score,
        date=parser.post_date,
        link_url=link_url,
        body=body_html,
        body_is_markdown=False,
        comments=comments,
    )


# --- old.reddit HTML parser


class _OldRedditParser(HTMLParser):
    def __init__(self, url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.url = url
        self._skip_depth = 0
        self._promoted_depth = 0

        self.found_post = False
        self._post_depth = 0
        self.post_title = ""
        self.post_author = ""
        self.post_subreddit = ""
        self.post_score = ""
        self.post_date = ""
        self.post_link = ""
        self._post_body_parts: list[str] = []

        self._in_commentarea = False
        self._commentarea_depth = 0
        # Stack of (CommentState, div_depth_of_thing)
        self._comment_stack: list[tuple[_ShredditCommentState, int]] = []
        self.comments: list[_ShredditCommentState] = []

        self._capturing_title = False
        self._title_parts: list[str] = []
        self._capturing_score = False
        self._score_parts: list[str] = []
        self._capture_target: list[str] | None = None
        self._capture_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): v for k, v in attrs}
        classes = set((amap.get("class") or "").split())
        is_void = t in VOID_TAGS

        if self._promoted_depth > 0:
            if not is_void:
                self._promoted_depth += 1
            return
        if self._skip_depth > 0:
            if not is_void:
                self._skip_depth += 1
            return
        if t in SKIP_TAGS:
            if not is_void:
                self._skip_depth = 1
            return

        if self._capture_target is not None:
            if not is_void:
                self._capture_depth += 1
            self._capture_target.append(_serialize_start(t, attrs))
            return

        if "thing" in classes and ("promoted" in classes or "promotedlink" in classes):
            if not is_void:
                self._promoted_depth = 1
            return

        if not self.found_post and "thing" in classes and "link" in classes:
            self.found_post = True
            self._post_depth = 1
            self.post_author = (amap.get("data-author") or "").strip()
            self.post_subreddit = (amap.get("data-subreddit") or "").strip()
            score = (amap.get("data-score") or "").strip()
            self.post_score = f"{score} points" if score else ""
            self.post_link = (amap.get("data-url") or "").strip()
            return

        if self._post_depth > 0:
            if "md" in classes and not self._post_body_parts and not is_void:
                self._capture_target = self._post_body_parts
                self._capture_depth = 1
                return
            if not is_void:
                self._post_depth += 1
            if t == "a" and "title" in classes and not self.post_title:
                self._capturing_title = True
                self._title_parts = []
            elif t == "time" and not self.post_date:
                self.post_date = _iso_date(amap.get("datetime"))
            return

        if not self._in_commentarea and "commentarea" in classes:
            self._in_commentarea = True
            self._commentarea_depth = 1
            return

        if self._in_commentarea:
            if self._comment_stack and "md" in classes and not self._comment_stack[-1][0].body_parts and not is_void:
                self._capture_target = self._comment_stack[-1][0].body_parts
                self._capture_depth = 1
                return
            if not is_void:
                self._commentarea_depth += 1
            if "thing" in classes and "comment" in classes:
                permalink = (amap.get("data-permalink") or "").strip()
                state = _ShredditCommentState(
                    author=(amap.get("data-author") or "").strip(),
                    depth=len(self._comment_stack),
                    score="",
                    date="",
                    permalink=f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink,
                )
                self.comments.append(state)
                if not is_void:
                    self._comment_stack.append((state, 1))
                return
            if self._comment_stack:
                cur, depth = self._comment_stack[-1]
                if not is_void:
                    self._comment_stack[-1] = (cur, depth + 1)
                if "score" in classes and ("unvoted" in classes or not cur.score):
                    self._capturing_score = True
                    self._score_parts = []
                elif t == "time" and not cur.date:
                    cur.date = _iso_date(amap.get("datetime"))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in VOID_TAGS:
            return
        if self._promoted_depth > 0:
            self._promoted_depth -= 1
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._capture_target is not None:
            self._capture_depth -= 1
            if self._capture_depth <= 0:
                self._capture_target = None
                self._capture_depth = 0
            else:
                self._capture_target.append(f"</{t}>")
            return
        if self._post_depth > 0:
            if t == "a" and self._capturing_title:
                self._capturing_title = False
                self.post_title = " ".join("".join(self._title_parts).split())
            self._post_depth -= 1
            return
        if self._in_commentarea:
            if self._capturing_score and t == "span":
                self._capturing_score = False
                if self._comment_stack:
                    self._comment_stack[-1][0].score = " ".join("".join(self._score_parts).split())
            if self._comment_stack:
                cur, depth = self._comment_stack[-1]
                depth -= 1
                if depth <= 0:
                    self._comment_stack.pop()
                else:
                    self._comment_stack[-1] = (cur, depth)
            self._commentarea_depth -= 1
            if self._commentarea_depth <= 0:
                self._in_commentarea = False

    def handle_data(self, data: str) -> None:
        if self._promoted_depth > 0 or self._skip_depth > 0:
            return
        if self._capture_target is not None:
            self._capture_target.append(html.escape(data, quote=False))
            return
        if self._capturing_title:
            self._title_parts.append(data)
        elif self._capturing_score:
            self._score_parts.append(data)


def _parse_old_reddit(text: str, url: str) -> Thread | None:
    parser = _OldRedditParser(url)
    parser.feed(text)
    parser.close()
    if not parser.found_post:
        return None
    link_url = parser.post_link if _is_external_link(parser.post_link, url) else ""
    comments = tuple(
        Comment(
            author=c.author,
            body="".join(c.body_parts).strip(),
            body_is_markdown=False,
            depth=c.depth,
            score=c.score,
            date=c.date,
            permalink=c.permalink,
        )
        for c in parser.comments
        if c.author or "".join(c.body_parts).strip()
    )
    return Thread(
        title=parser.post_title,
        subreddit=parser.post_subreddit or _subreddit_from_url(url),
        author=parser.post_author,
        url=url,
        score=parser.post_score,
        date=parser.post_date,
        link_url=link_url,
        body="".join(parser._post_body_parts).strip(),
        body_is_markdown=False,
        comments=comments,
    )


# ---------------------------------------------------------------- HTML fragment -> Markdown


class _MarkdownConverter(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._out: list[str] = []
        self._skip_depth = 0
        self._in_pre = False
        self._in_code = False
        self._quote_depth = 0
        self._list_stack: list[tuple[str, int]] = []
        self._link_stack: list[tuple[str, int]] = []

    def _emit(self, text: str) -> None:
        self._out.append(text)

    def _newline(self, count: int = 1) -> None:
        cur = "".join(self._out)
        trailing = len(cur) - len(cur.rstrip("\n"))
        if trailing < count:
            self._emit("\n" * (count - trailing))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): v for k, v in attrs}
        if self._skip_depth > 0:
            if t not in VOID_TAGS:
                self._skip_depth += 1
            return
        if t in SKIP_TAGS or t == "button":
            if t not in VOID_TAGS:
                self._skip_depth = 1
            return

        if t == "p":
            self._newline(2)
        elif t == "br":
            self._emit("\n")
        elif t == "hr":
            self._newline(2)
            self._emit("---\n\n")
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._newline(2)
            self._emit("#" * int(t[1]) + " ")
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t in ("del", "s"):
            self._emit("~~")
        elif t == "pre":
            self._newline(2)
            self._in_pre = True
            self._emit("```\n")
        elif t == "code":
            if not self._in_pre:
                self._in_code = True
                self._emit("`")
        elif t == "blockquote":
            self._newline(2)
            self._quote_depth += 1
            self._emit("> " * self._quote_depth)
        elif t == "ul":
            self._newline(2 if not self._list_stack else 1)
            self._list_stack.append(("ul", 0))
        elif t == "ol":
            self._newline(2 if not self._list_stack else 1)
            self._list_stack.append(("ol", 0))
        elif t == "li":
            self._newline(1)
            indent = "  " * max(0, len(self._list_stack) - 1)
            if self._list_stack and self._list_stack[-1][0] == "ol":
                kind, n = self._list_stack[-1]
                n += 1
                self._list_stack[-1] = (kind, n)
                self._emit(f"{indent}{n}. ")
            else:
                self._emit(f"{indent}- ")
        elif t == "a":
            href = (amap.get("href") or "").strip()
            if href:
                href = urljoin(self.base_url, href)
            self._link_stack.append((href, len(self._out)))
            self._emit("[")
        elif t == "img":
            src = (amap.get("src") or "").strip()
            alt = (amap.get("alt") or "").strip()
            if src:
                self._emit(f"![{alt}]({urljoin(self.base_url, src)})")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in VOID_TAGS:
            return
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if t in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
            self._newline(2)
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t in ("del", "s"):
            self._emit("~~")
        elif t == "pre":
            self._newline(1)
            self._emit("```\n\n")
            self._in_pre = False
        elif t == "code":
            if not self._in_pre and self._in_code:
                self._emit("`")
                self._in_code = False
        elif t == "blockquote":
            self._quote_depth = max(0, self._quote_depth - 1)
            self._newline(2)
        elif t in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            self._newline(2 if not self._list_stack else 1)
        elif t == "li":
            self._newline(1)
        elif t == "a" and self._link_stack:
            href, start_idx = self._link_stack.pop()
            label = "".join(self._out[start_idx + 1 :]).strip()
            if not href or label == href:
                self._out[start_idx:] = [href or label]
            else:
                self._emit(f"]({href})")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_pre or self._in_code:
            self._emit(data)
            return
        text = re.sub(r"[ \t\r\n]+", " ", data)
        if not text:
            return
        if self._quote_depth and self._out and self._out[-1].endswith("\n"):
            self._emit("> " * self._quote_depth)
        self._emit(text)


def html_to_markdown(fragment: str, base_url: str = "https://www.reddit.com") -> str:
    conv = _MarkdownConverter(base_url)
    conv.feed(fragment)
    conv.close()
    lines = [line.rstrip() for line in "".join(conv._out).splitlines()]
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return cleaned.strip()


# ---------------------------------------------------------------- rendering


def _meta_parts(author: str, score: str, date: str, subreddit: str = "") -> str:
    parts: list[str] = []
    if subreddit:
        parts.append(f"**r/{subreddit}**")
    if author:
        parts.append(f"u/{author}" if not author.startswith("u/") else author)
    if score:
        parts.append(score)
    if date:
        parts.append(date)
    return " · ".join(parts)


def render_markdown(thread: Thread, *, frontmatter: bool = True) -> str:
    sections: list[str] = []
    if frontmatter:
        fm = ["---"]
        if thread.title:
            fm.append(f"title: {json.dumps(thread.title, ensure_ascii=False)}")
        if thread.author:
            fm.append(f"author: {json.dumps(f'u/{thread.author}', ensure_ascii=False)}")
        if thread.subreddit:
            fm.append(f"site: {json.dumps(f'r/{thread.subreddit}', ensure_ascii=False)}")
        if thread.date:
            fm.append(f"date: {json.dumps(thread.date, ensure_ascii=False)}")
        fm.append(f"url: {json.dumps(thread.url, ensure_ascii=False)}")
        fm.append("---")
        sections.append("\n".join(fm))

    header_lines: list[str] = []
    if thread.title:
        header_lines.append(f"# {thread.title}")
    meta = _meta_parts(thread.author, thread.score, thread.date, subreddit=thread.subreddit)
    if meta:
        header_lines.append(meta)
    if header_lines:
        sections.append("\n\n".join(header_lines))

    if thread.link_url:
        sections.append(f"Link: {thread.link_url}")

    post_md = thread.body if thread.body_is_markdown else html_to_markdown(thread.body, thread.url)
    if post_md:
        sections.append(post_md)

    if thread.comments:
        rendered_comments: list[str] = ["## Comments"]
        for c in thread.comments:
            c_md = c.body if c.body_is_markdown else html_to_markdown(c.body, thread.url)
            author_label = f"**u/{c.author}**" if c.author else "**[deleted]**"
            c_meta_parts = [author_label]
            if c.score:
                c_meta_parts.append(c.score)
            if c.date:
                c_meta_parts.append(c.date)
            block = " · ".join(c_meta_parts) + (f"\n\n{c_md}" if c_md else "")
            if c.depth > 0:
                prefix = "> " * c.depth
                block = "\n".join(f"{prefix}{line}" if line else prefix.rstrip() for line in block.splitlines())
            rendered_comments.append(block)
        sections.append("\n\n".join(rendered_comments))

    return "\n\n".join(sections).strip() + "\n"


def render_html(thread: Thread) -> str:
    """Clean semantic HTML of the post and comments (with promoted posts stripped) for yapit."""
    esc = html.escape
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{esc(thread.title or 'Reddit thread')}</title>",
        f'<base href="{esc(thread.url, quote=True)}">',
        "</head><body><article>",
        f"<h1>{esc(thread.title)}</h1>" if thread.title else "",
        f"<p>{esc(_meta_parts(thread.author, thread.score, thread.date, subreddit=thread.subreddit).replace('**', ''))}</p>",
        f'<p><a href="{esc(thread.link_url, quote=True)}">{esc(thread.link_url)}</a></p>' if thread.link_url else "",
    ]
    if thread.body:
        body_html = f"<p>{esc(thread.body)}</p>" if thread.body_is_markdown else thread.body
        parts.append(f'<div class="post-body">{body_html}</div>')
    if thread.comments:
        parts.append("<section><h2>Comments</h2>")
        for c in thread.comments:
            c_html = f"<p>{esc(c.body)}</p>" if c.body_is_markdown else c.body
            meta = esc(" · ".join(p for p in (f"u/{c.author}" if c.author else "[deleted]", c.score, c.date) if p))
            item = f"<p><strong>{meta}</strong></p>{c_html}"
            for _ in range(c.depth):
                item = f"<blockquote>{item}</blockquote>"
            parts.append(f"<div>{item}</div>")
        parts.append("</section>")
    parts.append("</article></body></html>")
    return "\n".join(p for p in parts if p)
