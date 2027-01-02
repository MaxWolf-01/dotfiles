"""Fetching a web page through yoink's chain: home (locally on pc/xmg19, else xmg19 over ssh), yapit's server, Olostep, and defuddle.md.

Each fetch validates what came back against HTTP refusals, bot checks and empty JS shells,
enforces a per-site rate limit on home across concurrent runs, and appends one JSON line to
`$XDG_STATE_HOME/yoink/fetches.jsonl`.
"""

from __future__ import annotations

import contextlib
import fcntl
import html
import http.client
import importlib.util
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from yoink import browser, download, library
from yoink.download import Failed

HOME_HOST = "xmg19"
"""Home-connection workbench where Chrome-like requests run over ssh from off-network hosts."""
HOME_HOSTS = frozenset({"pc", "xmg19"})
"""Hosts already on max's home network, where the home fetcher runs locally with no ssh."""
DEFAULT_HOME_INTERVAL = 60.0
"""Minimum seconds between home requests to the same site."""
FETCH_TIMEOUT = 60.0
# Geizhals' price history draws itself after the load: absent at 0 ms, there at 4000. Olostep took over 60 s for some pages.
RENDER_WAIT_MS = 4000
RENDER_TIMEOUT = 120.0
Renderer = Literal["auto", "home", "olostep"]
OLOSTEP_URL = "https://api.olostep.com/v1/scrapes"
DEFUDDLE_MD_URL = "https://defuddle.md/"
"""Hosted Defuddle service tried last by `yoink read` once every fetcher before it has refused."""
DEFUDDLE_PKG = "defuddle@0.19.13"
MIN_VISIBLE_CHARS = 50
"""Minimum visible body characters before an HTML page counts as an empty shell."""
SHORT_BOT_CHECK_LIMIT = 2000
"""Visible text above this length is treated as a real page rather than a bot-check interstitial."""

HOME_FETCH_SCRIPT = """
import json, sys
from curl_cffi import requests
try:
    r = requests.get(sys.argv[1], impersonate="chrome", timeout=30, allow_redirects=True)
except Exception as e:
    sys.stdout.write(json.dumps({"error": f"{type(e).__name__}: {e}"}) + "\\n")
    sys.exit(0)
meta = {"status": r.status_code, "content_type": r.headers.get("content-type", ""), "url": str(r.url)}
sys.stdout.write(json.dumps(meta) + "\\n")
sys.stdout.flush()
sys.stdout.buffer.write(r.content)
""".strip()

MARKUP_BOT_CHECKS = (
    ("/_incapsula_resource", "incapsula"),
    ("geo.captcha-delivery.com", "datadome"),
    ("/cdn-cgi/challenge-platform/", "cloudflare"),
    ('id="challenge-form"', "cloudflare"),
    ('id="px-captcha"', "perimeterx"),
    ("awswaf.com/challenge", "aws waf"),
    ("awswafcookiedomainlist", "aws waf"),
)
TITLE_BOT_CHECKS = {
    "just a moment...": "cloudflare",
    "attention required! | cloudflare": "cloudflare",
    "access denied": "access denied",
    "403 forbidden": "403 forbidden",
    "pardon our interruption": "interruption",
    "robot or human?": "bot check",
    "human verification": "human verification",
    "are you a robot?": "bot check",
    "verify you are human": "human verification",
}
PHRASE_BOT_CHECKS = (
    ("enable javascript and cookies to continue", "cloudflare"),
    ("checking if the site connection is secure", "cloudflare"),
    ("checking your browser before accessing", "cloudflare"),
    ("verify you are human", "human verification"),
    ("please verify you are a human", "human verification"),
    ("prove your humanity", "human verification"),
    ("whoa there, pardner", "reddit"),
    ("you've been blocked by network security", "reddit"),
    ("access to this page has been denied", "access denied"),
    ("pardon our interruption", "interruption"),
    ("klicke auf die schaltfläche unten, um mit dem einkauf fortzufahren", "amazon"),
)
GEIZHALS_BAN_RE = re.compile(r"too fast\W*you are temporarily banned", re.IGNORECASE)
"""What Geizhals answers an address it banned; Olostep passes that page on as HTTP 200."""
JS_REQUIRED_PHRASES = (
    "enable javascript",
    "javascript is required",
    "javascript to run",
    "turn on javascript",
)
SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
CHARSET_RE = re.compile(r"charset=([^\s;\"']+)", re.IGNORECASE)
NEXT_DATA_RE = re.compile(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>\s*\{.{200,}', re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Page:
    body: bytes
    content_type: str
    url: str
    fetcher: str


@dataclass(frozen=True)
class Refusal:
    fetcher: str
    reason: str


@dataclass(frozen=True)
class SaveResult:
    ok: bool
    doc: str = ""
    doc_path: Path | None = None
    created: bool = True
    reason: str = ""
    fatal: bool = False


Fetcher = Callable[[str], Page | Refusal]


# ---------------------------------------------------------------- chain orchestration


def _run_chain[T](
    url: str,
    steps: Sequence[Callable[[str], tuple[T, str, int | None] | Refusal]],
    *,
    state_dir: Path,
) -> T:
    """Try each step in order until one succeeds, appending one JSON log line either way."""
    started = time.monotonic()
    refused: list[Refusal] = []
    for step in steps:
        result = step(url)
        if not isinstance(result, Refusal):
            value, winner, bytes_len = result
            record_fetch(state_dir, url, winner, refused, started, bytes_len=bytes_len)
            return value
        refused.append(result)
    record_fetch(state_dir, url, None, refused, started)
    raise Failed(format_refusals(url, refused))


def fetch_chain(
    url: str,
    *,
    state_dir: Path | None = None,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    fetchers: Sequence[Fetcher] | None = None,
    country: str | None = None,
    fallback_defuddle: bool = False,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Page:
    """Fetch raw bytes (or markdown, with fallback_defuddle) through the chain without creating a yapit document."""
    root = state_dir or default_state_dir()
    if fetchers is not None:
        chain = list(fetchers)
    else:
        chain = [lambda u: fetch_home(u, state_dir=root, min_interval=min_interval, now=now, sleep=sleep)]
        if has_olostep():
            chain.append(lambda u: fetch_olostep(u, country=country))
        if fallback_defuddle:
            chain.append(fetch_defuddle_md)

    def wrap(fetcher: Fetcher) -> Callable[[str], tuple[Page, str, int | None] | Refusal]:
        def run(u: str) -> tuple[Page, str, int | None] | Refusal:
            got = fetcher(u)
            return got if isinstance(got, Refusal) else (got, got.fetcher, len(got.body))

        return run

    return _run_chain(url, [wrap(f) for f in chain], state_dir=root)


def fetch_rendered(
    url: str,
    *,
    renderer: Renderer = "auto",
    state_dir: Path | None = None,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    country: str | None = None,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Page:
    """Fetch url as a browser shows it, its scripts run.

    One renderer is asked and no other after it, so that a site which turned this address away is not asked again from
    another one."""
    root = state_dir or default_state_dir()
    fetchers: dict[str, Fetcher] = {
        "home": lambda u: fetch_browser(u, state_dir=root, min_interval=min_interval, now=now, sleep=sleep),
        "olostep": lambda u: fetch_olostep(u, country=country, wait_ms=RENDER_WAIT_MS, timeout=RENDER_TIMEOUT),
    }
    chosen = renderer if renderer != "auto" else "home" if is_home_host() else "olostep"
    return fetch_chain(url, state_dir=root, fetchers=[fetchers[chosen]])


def save_through_chain(
    url: str,
    *,
    save_file: Callable[[bytes, str, str], str],
    save_url: Callable[[str], SaveResult],
    state_dir: Path | None = None,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    home_fetch: Fetcher | None = None,
    olostep_fetch: Fetcher | None = None,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Fetch url through home -> yapit's server -> Olostep and save it into the library."""
    root = state_dir or default_state_dir()
    home = home_fetch or (lambda u: fetch_home(u, state_dir=root, min_interval=min_interval, now=now, sleep=sleep))
    olostep = olostep_fetch or fetch_olostep
    started = time.monotonic()
    refused: list[Refusal] = []

    def try_page(fetcher: Fetcher) -> tuple[bool, str]:
        got = fetcher(url)
        if isinstance(got, Refusal):
            refused.append(got)
            return False, ""
        # Record the fetch before uploading to yapit so a save failure still leaves its log line.
        record_fetch(root, url, got.fetcher, refused, started, bytes_len=len(got.body))
        return True, save_file(got.body, got.content_type, got.url)

    ok, doc = try_page(home)
    if ok:
        return doc

    saved = save_url(url)
    if saved.ok:
        bad = inspect_saved_doc(saved.doc_path)
        if bad is None:
            record_fetch(root, url, "yapit", refused, started)
            return saved.doc
        if saved.created and saved.doc_path and saved.doc_path.is_dir():
            shutil.rmtree(saved.doc_path)
        refused.append(Refusal("yapit", bad))
    else:
        refused.append(Refusal("yapit", saved.reason or "yapit failed"))
        if saved.fatal:
            record_fetch(root, url, None, refused, started)
            raise Failed(saved.reason or "yapit failed")

    ok, doc = try_page(olostep)
    if ok:
        return doc

    record_fetch(root, url, None, refused, started)
    raise Failed(format_refusals(url, refused))


def fetch_login(
    url: str,
    *,
    profile: str | None = None,
    container: str | None = None,
    state_dir: Path | None = None,
) -> tuple[Page, list[tuple]]:
    """Fetch url with the cookies max's Firefox holds for its site, logging the attempt."""
    host = urlparse(url).hostname
    if not host:
        raise Failed(f"--login fetches a link, and {url} is none")
    root = state_dir or default_state_dir()
    started = time.monotonic()
    prof = download.firefox_profile(profile)
    rows = download.cookie_rows(prof, container=container)
    jar = download.jar_for(rows, host)
    where = f"{prof.name}::{container}" if container else prof.name
    if not len(jar):
        download.say(f"warning: no cookies for {host} in {where}; fetching logged out")
    download.say(f"Fetching {url} with {len(jar)} cookies from {where}...")
    try:
        body, content_type = download.fetch(url, jar)
    except Failed as e:
        record_fetch(root, url, None, [Refusal("firefox", str(e))], started)
        raise
    page = Page(body=body, content_type=content_type, url=url, fetcher="firefox")
    record_fetch(root, url, "firefox", [], started, bytes_len=len(body))
    return page, rows


def format_refusals(url: str, refused: Sequence[Refusal]) -> str:
    details = "; ".join(f"{r.fetcher}: {r.reason}" for r in refused)
    return f"could not fetch {url} ({details})"


# ---------------------------------------------------------------- fetchers


def is_home_host(hostname: str | None = None) -> bool:
    """Whether this host sits on max's home network and runs the home fetcher locally."""
    raw = hostname if hostname is not None else (os.environ.get("YOINK_HOST") or socket.gethostname())
    return raw.split(".", 1)[0].lower() in HOME_HOSTS


def local_home_cmd(url: str, *, has_curl_cffi: bool | None = None) -> list[str]:
    """Command that runs HOME_FETCH_SCRIPT locally: current Python when curl_cffi is installed, else uv."""
    installed = (importlib.util.find_spec("curl_cffi") is not None) if has_curl_cffi is None else has_curl_cffi
    if installed:
        return [sys.executable, "-c", HOME_FETCH_SCRIPT, url]
    return ["uv", "run", "--quiet", "--with", "curl_cffi", "python3", "-c", HOME_FETCH_SCRIPT, url]


def fetch_home(
    url: str,
    *,
    state_dir: Path | None = None,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Page | Refusal:
    """Fetch url from max's home connection with curl_cffi impersonating Chrome (locally on pc/xmg19, else over ssh)."""
    root = state_dir or default_state_dir()
    use_local = is_home_host()
    where = "local" if use_local else HOME_HOST
    if use_local:
        cmd = local_home_cmd(url)
    else:
        remote_cmd = shlex.join(["uv", "run", "--quiet", "--with", "curl_cffi", "python3", "-c", HOME_FETCH_SCRIPT, url])
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", HOME_HOST, remote_cmd]
    with home_slot(site_key(url), root, min_interval=min_interval, now=now, sleep=sleep) as mark_reached:
        try:
            r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=FETCH_TIMEOUT)
        except FileNotFoundError:
            return Refusal("home", f"{cmd[0]} is not on PATH")
        except subprocess.TimeoutExpired:
            # On ssh, ConnectTimeout=5 exits 255 if xmg19 is down, so hitting FETCH_TIMEOUT means the request may
            # already have reached the target site.
            mark_reached()
            return Refusal("home", f"{where} timed out")
        if r.returncode != 0:
            err = r.stderr.decode("utf-8", "replace").strip()
            line = err.splitlines()[-1] if err else f"{cmd[0]} exited {r.returncode}"
            if not use_local and r.returncode == 255:
                return Refusal("home", f"{HOME_HOST} unreachable: {line}")
            return Refusal("home", f"{where} command failed (exit {r.returncode}): {line}")
        head, sep, body = r.stdout.partition(b"\n")
        if not sep:
            return Refusal("home", f"malformed response from {where}")
        try:
            meta = json.loads(head.decode("utf-8", "replace"))
        except ValueError:
            meta = None
        if not isinstance(meta, dict):
            return Refusal("home", f"invalid header from {where}")
        mark_reached()
        if err := meta.get("error"):
            return Refusal("home", str(err))
        status = int(meta.get("status") or 0)
        content_type = str(meta.get("content_type") or "")
        final_url = str(meta.get("url") or url)
        if reason := inspect_response(status, content_type, body):
            return Refusal("home", reason)
        return Page(body=body, content_type=content_type, url=final_url, fetcher="home")


def fetch_browser(
    url: str,
    *,
    state_dir: Path | None = None,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    draw: Callable[..., browser.Drawn] = browser.draw,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Page | Refusal:
    """Fetch url with Chromium on this host, in the same per-site pace as fetch_home.

    A page that answers with an HTTP error is not waited on, so no challenge on it gets the time to solve itself."""
    runner = browser.uv_runner()
    with home_slot(site_key(url), state_dir or default_state_dir(), min_interval=min_interval, now=now, sleep=sleep) as mark_reached:
        try:
            drawn = draw(url, settle=RENDER_WAIT_MS / 1000, timeout=RENDER_TIMEOUT, runner=runner)
        except browser.BrowserFailed as e:
            return Refusal("browser", str(e))
        finally:
            mark_reached()
    body, content_type = drawn.html.encode("utf-8"), "text/html; charset=utf-8"
    if reason := inspect_response(drawn.status, content_type, body):
        title = re.search(r"<title[^>]*>([^<]*)", drawn.html, re.IGNORECASE)
        says = " ".join(html.unescape(title.group(1)).split())[:80] if title else ""
        return Refusal("browser", f"{reason}, a page titled {says!r}" if says else reason)
    return Page(body=body, content_type=content_type, url=drawn.url, fetcher="browser")


def has_olostep() -> bool:
    """Whether Olostep credentials or `with-secrets` are available on this host."""
    return bool(os.environ.get("OLOSTEP_API_KEY") or shutil.which("with-secrets"))


def olostep_key() -> tuple[str | None, str]:
    """The Olostep API key from the environment or `with-secrets olostep`, else (None, reason)."""
    if key := os.environ.get("OLOSTEP_API_KEY"):
        return key.strip(), ""
    if not shutil.which("with-secrets"):
        return None, "OLOSTEP_API_KEY not set and with-secrets is not on PATH"
    try:
        r = subprocess.run(
            ["with-secrets", "olostep", "printenv", "OLOSTEP_API_KEY"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        return None, "with-secrets olostep timed out"
    if r.returncode != 0:
        err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"exited {r.returncode}"
        return None, f"with-secrets olostep failed: {err}"
    key = r.stdout.strip()
    if not key:
        return None, "with-secrets olostep returned no OLOSTEP_API_KEY"
    return key, ""


def fetch_olostep(
    url: str,
    *,
    endpoint: str | None = None,
    country: str | None = None,
    wait_ms: int = 0,
    timeout: float = FETCH_TIMEOUT,
) -> Page | Refusal:
    """Fetch url through Olostep's scrape API (`POST /v1/scrapes` with `formats: ["html"]`).

    wait_ms is how long Olostep's browser runs the page's scripts before it takes the HTML."""
    key, why = olostep_key()
    if not key:
        return Refusal("olostep", why)
    target = endpoint or os.environ.get("YOINK_OLOSTEP_URL") or OLOSTEP_URL
    body_obj: dict[str, object] = {"url_to_scrape": url, "formats": ["html"]}
    if country:
        body_obj["country"] = country
    if wait_ms:
        body_obj["wait_before_scraping"] = wait_ms
    payload = json.dumps(body_obj).encode("utf-8")
    req = urllib.request.Request(
        target,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        return Refusal("olostep", f"olostep HTTP {e.code} {e.reason}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return Refusal("olostep", f"olostep network error: {e}")
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return Refusal("olostep", "invalid JSON from olostep")
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        return Refusal("olostep", "empty response")
    page_meta = result.get("page_metadata") or {}
    status = int(page_meta.get("status_code") or 200) if isinstance(page_meta, dict) else 200
    html_content = result.get("html_content")
    if not isinstance(html_content, str) or not html_content.strip():
        return Refusal("olostep", f"HTTP {status}" if status >= 400 else "empty response")
    body = html_content.encode("utf-8")
    content_type = "text/html; charset=utf-8"
    final_url = str(data.get("url") or url)
    if reason := inspect_response(status, content_type, body):
        return Refusal("olostep", reason)
    return Page(body=body, content_type=content_type, url=final_url, fetcher="olostep")


def fetch_defuddle_md(
    url: str,
    *,
    endpoint: str | None = None,
) -> Page | Refusal:
    """Fetch clean markdown for url from defuddle.md's hosted service."""
    base = (endpoint or os.environ.get("YOINK_DEFUDDLE_URL") or DEFUDDLE_MD_URL).rstrip("/") + "/"
    target = base + urllib.parse.quote(url.split("#", 1)[0], safe=":/?[]@!$&'()*+,;=%-._~")
    req = urllib.request.Request(
        target,
        method="GET",
        headers={
            "User-Agent": download.USER_AGENT,
            "Accept": "text/markdown, text/plain;q=0.9, */*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            status = int(resp.status)
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        if e.fp is not None:
            try:
                payload = json.loads(e.read().decode("utf-8", "replace"))
                if isinstance(payload, dict) and payload.get("error"):
                    detail = str(payload["error"])
            except ValueError:
                pass
        return Refusal("defuddle.md", f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code} {e.reason}")
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as e:
        return Refusal("defuddle.md", f"network error: {e}")
    if not body or not body.strip():
        return Refusal("defuddle.md", "empty response")
    if is_html_response(content_type, body):
        return Refusal("defuddle.md", inspect_response(status, content_type, body) or "unexpected HTML response")
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime and mime not in ("text/markdown", "text/plain"):
        return Refusal("defuddle.md", f"unexpected content-type: {mime}")
    text = decode_body(body, content_type)
    if reason := inspect_markdown(text):
        return Refusal("defuddle.md", reason)
    return Page(body=body, content_type=content_type or "text/markdown; charset=utf-8", url=url, fetcher="defuddle.md")


# ---------------------------------------------------------------- page validation


class _VisibleText(HTMLParser):
    """Extracts title text, noscript text, and visible body text (outside script/style/noscript/template/svg)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._in_title = False
        self._in_noscript = False
        self._in_body = False
        self._saw_body = False
        self.title_parts: list[str] = []
        self.noscript_parts: list[str] = []
        self.body_parts: list[str] = []
        self.all_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "body":
            self._in_body = True
            self._saw_body = True
        elif t == "title":
            self._in_title = True
        elif t == "noscript":
            self._in_noscript = True
            self._skip += 1
        elif t in SKIP_TAGS:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "body":
            self._in_body = False
        elif t == "title":
            self._in_title = False
        elif t == "noscript":
            self._in_noscript = False
            self._skip = max(0, self._skip - 1)
        elif t in SKIP_TAGS:
            self._skip = max(0, self._skip - 1)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_noscript:
            self.noscript_parts.append(data)
            return
        if self._skip > 0:
            return
        self.all_parts.append(data)
        if self._in_body:
            self.body_parts.append(data)

    def visible(self) -> str:
        parts = self.body_parts if self._saw_body else self.all_parts
        return " ".join("".join(parts).split())

    def title(self) -> str:
        return " ".join("".join(self.title_parts).split())

    def noscript(self) -> str:
        return " ".join("".join(self.noscript_parts).split())


def decode_body(body: bytes, content_type: str) -> str:
    match = CHARSET_RE.search(content_type)
    encoding = match.group(1) if match else "utf-8"
    try:
        return body.decode(encoding, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def is_html_response(content_type: str, body: bytes) -> bool:
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime:
        return "html" in mime
    lead = body.lstrip()[:64].lower()
    return lead.startswith((b"<!doctype", b"<html", b"<head", b"<body", b"<meta", b"<script", b"<div"))


def inspect_response(status: int, content_type: str, body: bytes) -> str | None:
    """Return a refusal reason if the response is an HTTP error, bot check or empty shell, else None."""
    if status >= 400:
        return f"HTTP {status}"
    if not body or not body.strip():
        return "empty response"
    if not is_html_response(content_type, body):
        return None
    text = decode_body(body, content_type)
    parser = _VisibleText()
    parser.feed(text)
    parser.close()
    visible = parser.visible()
    title = parser.title().lower()
    noscript = parser.noscript().lower()
    if is_geizhals_ban(title, visible):
        return "temporarily banned"
    if len(visible) < SHORT_BOT_CHECK_LIMIT:
        lower = text.lower()
        for needle, label in MARKUP_BOT_CHECKS:
            if needle in lower:
                return f"bot check: {label}"
        if label := TITLE_BOT_CHECKS.get(title):
            return f"bot check: {label}"
        combined = f"{title} {visible.lower()} {noscript}"
        for phrase, label in PHRASE_BOT_CHECKS:
            if phrase in combined:
                return f"bot check: {label}"
    if not NEXT_DATA_RE.search(text):
        if len(visible) < MIN_VISIBLE_CHARS:
            return f"empty shell ({len(visible)} visible chars)"
        if len(visible) < 150 and any(p in noscript for p in JS_REQUIRED_PHRASES):
            return f"empty shell (javascript required, {len(visible)} visible chars)"
    return None


def is_geizhals_ban(*texts: str) -> bool:
    """Whether one of the texts opens with Geizhals's ban notice, however much follows it."""
    return any(GEIZHALS_BAN_RE.search(text[:200]) for text in texts)


def inspect_markdown(markdown: str) -> str | None:
    """Return a refusal reason if extracted markdown is a bot check or empty shell, else None."""
    _, body = library.split_frontmatter(markdown)
    text = " ".join(body.split())
    if not text:
        return "empty shell (0 chars)"
    if is_geizhals_ban(text):
        return "temporarily banned"
    lower = text.lower()
    if len(text) < SHORT_BOT_CHECK_LIMIT:
        for phrase, label in PHRASE_BOT_CHECKS:
            if phrase in lower:
                return f"bot check: {label}"
        if "just a moment..." in lower:
            return "bot check: cloudflare"
    if len(text) < MIN_VISIBLE_CHARS:
        return f"empty shell ({len(text)} chars)"
    return None


def inspect_saved_doc(doc_path: Path | None) -> str | None:
    if not doc_path:
        return None
    md = doc_path / f"{doc_path.name}.md"
    if not md.is_file():
        return None
    return inspect_markdown(md.read_text(encoding="utf-8", errors="replace"))


# ---------------------------------------------------------------- per-site rate limit


def site_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host.removeprefix("www.")


@contextlib.contextmanager
def home_slot(
    site: str,
    state_dir: Path,
    *,
    min_interval: float = DEFAULT_HOME_INTERVAL,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Generator[Callable[[], None]]:
    """Serialize home requests to one site and wait until min_interval has elapsed since the last one.

    Yields mark_reached(); callers invoke it once a request actually reached the site, so an
    unreachable home host consumes no rate-limit slot.
    """
    if min_interval <= 0 or not site:
        yield lambda: None
        return
    rate_dir = state_dir / "rate"
    rate_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-z0-9.-]", "_", site)
    lock_file = rate_dir / f"{safe}.lock"
    fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o644)
    f = os.fdopen(fd, "r+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        f.seek(0)
        raw = f.read().strip()
        if raw:
            try:
                last = float(raw)
            except ValueError:
                last = None
            if last is not None:
                remaining = (last + min_interval) - now()
                if remaining > 0:
                    download.say(f"waiting {remaining:.0f}s for {site} rate limit...")
                    sleep(remaining)

        def mark_reached() -> None:
            f.seek(0)
            f.truncate(0)
            f.write(f"{now():.6f}\n")
            f.flush()

        yield mark_reached
    finally:
        f.close()


# ---------------------------------------------------------------- fetch log


def default_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "yoink"


def log_path(state_dir: Path) -> Path:
    return state_dir / "fetches.jsonl"


def record_fetch(
    state_dir: Path,
    url: str,
    fetcher: str | None,
    refused: Sequence[Refusal],
    started: float,
    *,
    bytes_len: int | None = None,
) -> None:
    entry: dict[str, object] = {
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": url,
        "host": site_key(url),
        "fetcher": fetcher,
        "refused": [{"fetcher": r.fetcher, "reason": r.reason} for r in refused],
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
    if bytes_len is not None:
        entry["bytes"] = bytes_len
    path = log_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        f.write(line)
        f.flush()


# ---------------------------------------------------------------- local Defuddle extraction


def inject_base_href(html_text: str, url: str) -> str:
    """Insert `<base href="url">` so local Defuddle resolves relative links when reading from stdin."""
    if not url or re.search(r"<base\b", html_text, re.IGNORECASE):
        return html_text
    tag = f'<base href="{html.escape(url, quote=True)}">'
    if m := re.search(r"<head\b[^>]*>", html_text, re.IGNORECASE):
        return html_text[: m.end()] + tag + html_text[m.end() :]
    if m := re.search(r"<html\b[^>]*>", html_text, re.IGNORECASE):
        return html_text[: m.end()] + f"<head>{tag}</head>" + html_text[m.end() :]
    return f"<head>{tag}</head>" + html_text


def defuddle_command(frontmatter: bool = True) -> list[str]:
    args = ["parse", "-", "--md", *(["--frontmatter"] if frontmatter else [])]
    if shutil.which("defuddle"):
        return ["defuddle", *args]
    if shutil.which("bunx"):
        return ["bunx", "--silent", DEFUDDLE_PKG, *args]
    if shutil.which("npx"):
        return ["npx", "--yes", "--quiet", DEFUDDLE_PKG, *args]
    raise Failed("defuddle is not on PATH, and neither bunx nor npx is available to run it")


def defuddle_markdown(
    body: bytes,
    url: str,
    *,
    content_type: str = "text/html",
    frontmatter: bool = True,
) -> str:
    """Extract clean markdown from a fetched page using Defuddle run locally."""
    mime = content_type.split(";", 1)[0].strip().lower()
    if "pdf" in mime or body.lstrip().startswith(b"%PDF-"):
        raise Failed(f"{url} is a PDF; `yoink read` extracts web pages, and `yoink {url}` sends PDFs to yapit")
    if mime in ("text/markdown", "text/plain"):
        text = decode_body(body, content_type)
        if mime == "text/markdown" and not frontmatter:
            fm, stripped = library.split_frontmatter(text)
            if fm:
                return stripped
        return text
    prepared = inject_base_href(decode_body(body, content_type), url).encode("utf-8")
    command = defuddle_command(frontmatter=frontmatter)
    try:
        r = subprocess.run(command, input=prepared, capture_output=True, timeout=FETCH_TIMEOUT)
    except FileNotFoundError:
        raise Failed(f"defuddle extraction failed: {command[0]} is not on PATH") from None
    except subprocess.TimeoutExpired:
        raise Failed(f"defuddle timed out extracting {url}") from None
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip()
        raise Failed(f"defuddle failed (exit {r.returncode}): {err[-400:]}")
    out = r.stdout.decode("utf-8", "replace")
    if not out.strip():
        raise Failed(f"defuddle extracted no text from {url}")
    return out
