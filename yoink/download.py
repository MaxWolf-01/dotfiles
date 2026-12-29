"""Getting bytes from outside: a video's streams and a playlist's listing through yt-dlp, tried on pc when YouTube
refuses this machine, and a page fetched with the cookies of max's Firefox."""

import gzip
import http.cookiejar
import json
import re
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.error
import urllib.request
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

from scribe.terminal import Steps

REMOTE_HOST = "pc"
"""Leaves through the home connection, which YouTube does not refuse as it does some VPN addresses."""


class Failed(Exception):
    """A download that failed for a reason worth showing verbatim."""


OUT = Steps()
say = OUT.say


# ---------------------------------------------------------------- videos


def video_meta(url: str, via: str) -> tuple[dict, str]:
    """The video's title, upload date, duration, channel, description and canonical URL, and the host it
    answered on: here, unless via says pc or YouTube refuses this machine."""
    cmd = ["yt-dlp", "-J", "--no-warnings", url]
    if via != "pc":
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return pick_meta(r.stdout), "here"
        why = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else f"yt-dlp exited {r.returncode}"
        if via == "here":
            raise Failed(f"reading the video's details failed: {why}")
        say(f"YouTube refused this machine ({why}); downloading on {REMOTE_HOST}")
    return pick_meta(run(["ssh", REMOTE_HOST, shlex.join(cmd)], f"reading the video's details on {REMOTE_HOST}")), REMOTE_HOST


def pick_meta(info: str) -> dict:
    try:
        data = json.loads(info)
    except ValueError:
        raise Failed(f"yt-dlp gave no video's details: {info[:200]!r}") from None
    return {k: data.get(k) or "" for k in ("id", "title", "upload_date", "duration", "channel", "description", "webpage_url")}


def cached(into: Path, stem: str) -> Path | None:
    """The stream an earlier run downloaded as into/stem.<ext>; an interrupted download does not count."""
    return next((p for p in into.glob(f"{stem}.*") if p.suffix not in (".part", ".ytdl")), None)


def stream(meta: dict, fmt: str, into: Path, stem: str, where: str, via: str) -> Path:
    """One stream of the video, saved as into/stem.<ext>; downloaded on `where` and copied here.
    YouTube can refuse a download here after answering for the video's details, so auto tries pc then too."""
    into.mkdir(parents=True, exist_ok=True)
    cmd = ["yt-dlp", "-q", "--no-warnings", "--no-simulate", "--print", "after_move:filepath", "-f", fmt]
    if where == "here":
        r = subprocess.run([*cmd, "-o", f"{into / stem}.%(ext)s", meta["webpage_url"]], capture_output=True, text=True)
        if r.returncode == 0:
            return Path(r.stdout.strip().splitlines()[-1])
        why = r.stderr.strip()[-800:] or f"yt-dlp exited {r.returncode}"
        if via == "here":
            raise Failed(f"downloading {fmt} failed: {why}")
        say(f"YouTube refused this machine ({why.splitlines()[-1]}); downloading on {REMOTE_HOST}")
        where = REMOTE_HOST
    # The id is the site's to choose, and may hold slashes and dots; the directory is removed below.
    remote_dir = f"/var/tmp/yoink-{re.sub(r'[^A-Za-z0-9_-]', '_', meta['id'])}"
    out = run(["ssh", where, shlex.join([*cmd, "-o", f"{remote_dir}/{stem}.%(ext)s", meta["webpage_url"]])],
              f"downloading {fmt} on {where}")
    remote = out.strip().splitlines()[-1]
    local = into / Path(remote).name
    part = local.with_name(local.name + ".part")
    run(["scp", "-q", f"{where}:{remote}", str(part)], f"copying {local.name} from {where}")
    part.replace(local)
    run(["ssh", where, shlex.join(["rm", "-r", remote_dir])], f"removing {remote_dir} on {where}")
    return local


def playlist_entries(url: str) -> list[dict]:
    """The playlist's videos as yt-dlp lists them flat, each with id, title and duration; listed on pc when
    YouTube refuses this machine. No cookies are sent, so the playlist has to be public or unlisted."""
    cmd = ["yt-dlp", "--flat-playlist", "-J", "--no-warnings", url]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        say(f"YouTube refused to list {url} here; listing it on {REMOTE_HOST}")
        r = subprocess.run(["ssh", REMOTE_HOST, shlex.join(cmd)], capture_output=True, text=True)
    if r.returncode:
        raise Failed(f"listing {url} failed: {r.stderr.strip()[-300:]}")
    try:
        return json.loads(r.stdout)["entries"]
    except (ValueError, KeyError):
        raise Failed(f"{url} did not list as a playlist: {r.stdout[:200]}") from None


def run(cmd: list[str], what: str) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise Failed(f"{what} failed: {cmd[0]} is not on PATH.") from None
    if r.returncode:
        raise Failed(f"{what} failed ({cmd[0]} exited {r.returncode}): {r.stderr.strip()[-800:]}")
    return r.stdout


# ---------------------------------------------------------------- pages behind a login

FIREFOX_ROOTS = [
    Path.home() / ".mozilla" / "firefox",
    Path.home() / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
    Path.home() / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
]
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
AUDIO_SUFFIXES = (".mp3", ".m4a", ".aac", ".ogg", ".opus")
AUDIO_URL = re.compile(rb"""https?://[^\s"'<>\\]+?\.(?:mp3|m4a|aac|ogg|opus)(?:\?[^\s"'<>\\]*)?""", re.IGNORECASE)


def firefox_profile(explicit: str | None) -> Path:
    """A Firefox profile directory holding a cookie database: the one named, else the one with the newest cookies."""
    if explicit:
        candidates = [Path(explicit).expanduser()] if "/" in explicit else [r / explicit for r in FIREFOX_ROOTS]
        for path in candidates:
            if (path / "cookies.sqlite").exists():
                return path
        raise Failed(f"no cookies.sqlite in Firefox profile {explicit!r}")
    profiles = [p.parent for root in FIREFOX_ROOTS for p in root.glob("*/cookies.sqlite")]
    if not profiles:
        raise Failed(f"no Firefox profile with cookies found under {', '.join(str(r) for r in FIREFOX_ROOTS)}")
    return max(profiles, key=lambda p: (p / "cookies.sqlite").stat().st_mtime)


CONTAINER_LABELS = {
    "userContextPersonal.label": "Personal",
    "userContextWork.label": "Work",
    "userContextBanking.label": "Banking",
    "userContextShopping.label": "Shopping",
}


def firefox_container_id(profile: Path, container: str) -> int:
    """The numeric userContextId for a named Firefox container in profile/containers.json."""
    path = profile / "containers.json"
    if not path.is_file():
        raise Failed(f"no containers.json in Firefox profile {profile.name}")
    try:
        identities = json.loads(path.read_text(encoding="utf-8")).get("identities", [])
    except (OSError, ValueError) as e:
        raise Failed(f"could not read {path}: {e}") from None
    by_lower: dict[str, int] = {}
    for item in identities:
        if not isinstance(item, dict) or "userContextId" not in item:
            continue
        name = item.get("name") or CONTAINER_LABELS.get(item.get("l10nId") or item.get("l10nID") or "", "")
        if not name:
            continue
        cid = int(item["userContextId"])
        if name == container:
            return cid
        by_lower.setdefault(name.lower(), cid)
    if container.lower() in by_lower:
        return by_lower[container.lower()]
    raise Failed(f"no Firefox container named {container!r} in {profile.name}")


def cookie_rows(profile: Path, *, container: str | None = None) -> list[tuple]:
    """Every cookie Firefox has stored (optionally limited to one container), read from a copy of its database.

    Firefox keeps the original open, and the most recent writes sit in the write-ahead log rather than the database file.
    """
    container_id = firefox_container_id(profile, container) if container else None
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "cookies.sqlite"
        for suffix in ("", "-wal", "-shm"):
            src = profile / f"cookies.sqlite{suffix}"
            if src.exists():
                shutil.copy2(src, f"{copy}{suffix}")
        db = sqlite3.connect(copy)
        try:
            if container_id is None:
                rows = db.execute("SELECT host, name, value, path, expiry, isSecure FROM moz_cookies").fetchall()
            else:
                cols = {r[1] for r in db.execute("PRAGMA table_info(moz_cookies)").fetchall()}
                if "originAttributes" not in cols:
                    rows = []
                else:
                    pat = re.compile(rf"(?:^|\^|&)userContextId={container_id}(?:&|$)")
                    raw = db.execute("SELECT host, name, value, path, expiry, isSecure, originAttributes FROM moz_cookies").fetchall()
                    rows = [r[:6] for r in raw if pat.search(r[6] or "")]
        finally:
            db.close()
    return rows


def jar_for(rows: list[tuple], host: str) -> http.cookiejar.CookieJar:
    """The cookies for host, in a jar that decides for itself where they may go.

    The filter here only keeps the jar small. The jar's own policy, applied per request and per redirect hop,
    is what keeps a session cookie from following a link off its own domain.
    """
    jar = http.cookiejar.CookieJar()
    for cookie_host, name, value, path, expiry, secure in rows:
        domain_wide = cookie_host.startswith(".")
        if not (host == cookie_host or (domain_wide and (host == cookie_host[1:] or host.endswith(cookie_host)))):
            continue
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=cookie_host, domain_specified=domain_wide, domain_initial_dot=domain_wide,
            path=path, path_specified=True, secure=bool(secure), expires=expiry or None, discard=not expiry,
            comment=None, comment_url=None, rest={},
        ))
    return jar


def fetch(url: str, jar: http.cookiejar.CookieJar) -> tuple[bytes, str]:
    """url as the logged-in browser would get it: its body and content type."""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Upgrade-Insecure-Requests": "1",
    })
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        with opener.open(request, timeout=60) as response:
            body = response.read()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        hint = (": bot protection. Fetching a site repeatedly trips it; open the page in Firefox, then wait a minute."
                if e.code in (403, 429) else "")
        raise Failed(f"{url} returned HTTP {e.code} {e.reason}{hint}") from e
    except urllib.error.URLError as e:
        raise Failed(f"could not reach {url}: {e.reason}") from e
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    if b"geo.captcha-delivery.com" in body or b"/_Incapsula_Resource" in body:
        raise Failed("the site served a bot check instead of the page; open it in Firefox once, then retry")
    return body, content_type


def suffix_for(content_type: str, url: str, body: bytes = b"") -> str:
    """The file extension a fetched body is saved under, which is what yapit routes an upload to its extractor by."""
    ct = content_type.lower()
    if "pdf" in ct or body.lstrip().startswith(b"%PDF-"):
        return ".pdf"
    if "html" in ct or "xml" in ct:
        return ".html"
    if "markdown" in ct:
        return ".md"
    if "text/plain" in ct:
        return ".txt"
    url_suffix = Path(urlparse(url).path).suffix.lower()
    if url_suffix in (".pdf", ".html", ".htm", ".md", ".txt"):
        return url_suffix
    lead = body.lstrip()[:64].lower()
    if lead.startswith((b"<!doctype", b"<html", b"<head", b"<body")):
        return ".html"
    raise Failed(f"don't know what to do with content type {content_type!r}")


class AudioSources(HTMLParser):
    """The src of every audio element in a page, in document order."""

    def __init__(self) -> None:
        super().__init__()
        self.sources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ("audio", "source"):
            return
        attributes = dict(attrs)
        src, kind = attributes.get("src"), attributes.get("type") or ""
        if src and (Path(urlparse(src).path).suffix.lower() in AUDIO_SUFFIXES or kind.startswith("audio/")):
            self.sources.append(src)


def page_audio(page: bytes, page_url: str) -> str | None:
    """The page's audio file: its audio element if it has one, else any audio URL in the markup.

    Sites that build their own player leave no audio element to find, so the fallback reads the raw markup,
    where the URL may also be JSON-escaped.
    """
    parser = AudioSources()
    parser.feed(page.decode("utf-8", "replace"))
    if parser.sources:
        return urljoin(page_url, parser.sources[0])
    match = AUDIO_URL.search(page.replace(rb"\/", b"/"))
    return urljoin(page_url, unescape(match.group().decode())) if match else None
