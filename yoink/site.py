"""Site files for yoink: discovery, matching, shared HTTP/cookie/pacing context, and built-in tools.

Each site file is a `.py` module in a site folder (`yoink/sites/` in dotfiles, `secrets/yoink-sites/` for
private ones) naming the hosts or link patterns it claims (`HOSTS`, `PATTERNS`) and one function
`handle(url, ctx)` that handles a matching link.
"""

from __future__ import annotations

import contextlib
import gzip
import html
import http.cookiejar
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from yoink import chain, download
from yoink.download import Failed

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_VIDEO_FORMAT = "bv*+ba/b"
"""yt-dlp's best video+audio merge, falling back to best single format."""
MAX_DISPATCH_DEPTH = 5
OG_TITLE_RE = re.compile(
    r"""<meta\b[^>]*?\bproperty=["']og:title["'][^>]*?\bcontent=["']([^"']+)["']"""
    r"""|<meta\b[^>]*?\bcontent=["']([^"']+)["'][^>]*?\bproperty=["']og:title["']""",
    re.IGNORECASE,
)


class ToolError(Failed):
    """A built-in media tool failed, carrying its combined output for callers that inspect it."""

    def __init__(self, message: str, output: str = "") -> None:
        super().__init__(message)
        self.output = output


@dataclass(frozen=True)
class SiteResult:
    """Outcome returned by a site handler or built-in tool in save mode."""

    status: Literal["ok", "exists"]
    detail: str


@dataclass(frozen=True)
class SiteSpec:
    """One loaded site module and the URL rules it declared."""

    name: str
    path: Path
    hosts: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]
    modes: frozenset[str]
    order: float
    handle: Callable[[str, SiteContext], SiteResult | str | None]


# ---------------------------------------------------------------- discovery and matching


def default_site_dirs() -> tuple[Path, ...]:
    """Folders yoink loads site files from: `$YOINK_SITE_DIRS` when set, else `yoink/sites` and `secrets/yoink-sites`."""
    override = os.environ.get("YOINK_SITE_DIRS")
    if override is not None:
        return tuple(Path(p).expanduser() for p in override.split(os.pathsep) if p)
    return (
        REPO_ROOT / "yoink" / "sites",
        REPO_ROOT / "secrets" / "yoink-sites",
    )


def extractor_dirs(site_dirs: Sequence[Path]) -> tuple[Path, ...]:
    """Every `gallery-dl-extractors` directory sitting inside a configured site folder."""
    found: list[Path] = []
    for folder in site_dirs:
        candidate = folder / "gallery-dl-extractors"
        if candidate.is_dir():
            found.append(candidate)
    return tuple(found)


def load_sites(site_dirs: Sequence[Path] | None = None) -> tuple[SiteSpec, ...]:
    """Load every site module from `site_dirs` in deterministic `(order, folder, name)` order.

    Missing directories and files starting with `_` are skipped.
    """
    dirs = default_site_dirs() if site_dirs is None else tuple(site_dirs)
    loaded: list[tuple[float, int, str, SiteSpec]] = []
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        for dir_index, folder in enumerate(dirs):
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.py")):
                if path.name.startswith("_"):
                    continue
                spec = _load_site_file(path, dir_index)
                loaded.append((spec.order, dir_index, path.name, spec))
    finally:
        sys.dont_write_bytecode = prev_dont_write
    loaded.sort(key=lambda item: (item[0], item[1], item[2]))
    return tuple(item[3] for item in loaded)


def _load_site_file(path: Path, dir_index: int) -> SiteSpec:
    mod_name = f"yoink_site_{dir_index}_{re.sub(r'[^a-zA-Z0-9_]', '_', path.stem)}"
    file_spec = importlib.util.spec_from_file_location(mod_name, path)
    if file_spec is None or file_spec.loader is None:
        raise Failed(f"could not load site file {path}")
    module = importlib.util.module_from_spec(file_spec)
    sys.modules[mod_name] = module
    try:
        file_spec.loader.exec_module(module)
    except Exception as e:
        sys.modules.pop(mod_name, None)
        raise Failed(f"error loading site file {path}: {e}") from e

    handle = getattr(module, "handle", None)
    if not callable(handle):
        raise Failed(f"invalid site file {path}: missing callable handle(url, ctx)")

    raw_hosts = getattr(module, "HOSTS", ())
    if isinstance(raw_hosts, str):
        raw_hosts = (raw_hosts,)
    hosts = tuple(h.lower().lstrip(".") for h in raw_hosts if h)

    raw_patterns = getattr(module, "PATTERNS", ())
    if isinstance(raw_patterns, (str, re.Pattern)):
        raw_patterns = (raw_patterns,)
    patterns = tuple(
        p if isinstance(p, re.Pattern) else re.compile(p, re.IGNORECASE)
        for p in raw_patterns
    )
    if not hosts and not patterns:
        raise Failed(f"invalid site file {path}: define HOSTS and/or PATTERNS")

    raw_modes = getattr(module, "MODES", ("save",))
    if isinstance(raw_modes, str):
        raw_modes = (raw_modes,)
    modes = frozenset(raw_modes)
    if not modes or not modes.issubset({"save", "read"}):
        raise Failed(f"invalid site file {path}: MODES must be a subset of {{'save', 'read'}}")

    order = float(getattr(module, "ORDER", 100))
    return SiteSpec(
        name=path.stem,
        path=path,
        hosts=hosts,
        patterns=patterns,
        modes=modes,
        order=order,
        handle=handle,
    )


def match_site(sites: Sequence[SiteSpec], url: str, *, mode: Literal["save", "read"] = "save") -> SiteSpec | None:
    """First site in `sites` that claims `url` for `mode`, or None."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    for site in sites:
        if mode not in site.modes:
            continue
        if site.hosts and not any(host == h or host.endswith("." + h) for h in site.hosts):
            continue
        if site.patterns and not any(p.search(url) for p in site.patterns):
            continue
        return site
    return None


# ---------------------------------------------------------------- helpers


def safe_name(text: str) -> str:
    """Turn title text into a single-component filename: path separators become _, whitespace collapses."""
    return re.sub(r"\s+", " ", text.replace("/", "_").replace("\\", "_")).strip()


def og_title(html_text: str) -> str:
    """First og:title content attribute in an HTML page, HTML-unescaped, or empty string."""
    match = OG_TITLE_RE.search(html_text)
    if not match:
        return ""
    return html.unescape(match.group(1) or match.group(2) or "")


def origin(url: str) -> str:
    """Scheme and authority (`https://host[:port]`) of an HTTP(S) URL."""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def cookie_spec(*, container: str | None = None, profile: str | None = None) -> str:
    """Firefox `--cookies-from-browser` spec (`firefox[:PROFILE][::CONTAINER]`) for yt-dlp and gallery-dl."""
    spec = "firefox"
    if profile:
        spec += f":{profile}"
    if container:
        spec += f"::{container}"
    return spec


# ---------------------------------------------------------------- HTTP session


@dataclass(frozen=True)
class HttpResponse:
    status: int
    url: str
    headers: Mapping[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return chain.decode_body(self.body, self.headers.get("content-type", ""))

    def json(self):
        return json.loads(self.text)


class HttpSession:
    """Stateful HTTP client with a CookieJar, redirect tracking, and streaming downloads."""

    def __init__(
        self,
        jar: http.cookiejar.CookieJar | None = None,
        *,
        user_agent: str = download.USER_AGENT,
        extra_handlers: Sequence[urllib.request.BaseHandler] = (),
    ) -> None:
        self.jar = jar if jar is not None else http.cookiejar.CookieJar()
        self.user_agent = user_agent
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar),
            *extra_handlers,
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        referer: str | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        req_headers = {"User-Agent": self.user_agent}
        if referer:
            req_headers["Referer"] = referer
        if headers:
            req_headers.update(headers)
        payload: bytes | None = None
        if isinstance(data, Mapping):
            payload = urllib.parse.urlencode(data).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif isinstance(data, bytes):
            payload = data

        req = urllib.request.Request(url, data=payload, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                body = _maybe_gunzip(resp.read())
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return HttpResponse(status=int(resp.status), url=resp.url or url, headers=resp_headers, body=body)
        except urllib.error.HTTPError as e:
            body = _maybe_gunzip(e.read()) if e.fp is not None else b""
            resp_headers = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
            return HttpResponse(status=int(e.code), url=e.url or url, headers=resp_headers, body=body)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Failed(f"could not reach {url}: {e}") from None

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        referer: str | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        return self.request("GET", url, headers=headers, referer=referer, timeout=timeout)

    def post(
        self,
        url: str,
        *,
        data: bytes | Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        referer: str | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        return self.request("POST", url, data=data, headers=headers, referer=referer, timeout=timeout)

    def download(
        self,
        url: str,
        dest: Path,
        *,
        headers: Mapping[str, str] | None = None,
        referer: str | None = None,
        resume: bool = False,
        timeout: float = 300.0,
    ) -> Path:
        """Stream `url` to `dest`, optionally resuming a partial file with HTTP Range."""
        dest = dest.expanduser()
        dest.parent.mkdir(parents=True, exist_ok=True)
        req_headers = {"User-Agent": self.user_agent}
        if referer:
            req_headers["Referer"] = referer
        if headers:
            req_headers.update(headers)
        existing = dest.stat().st_size if resume and dest.is_file() else 0
        if existing > 0:
            req_headers["Range"] = f"bytes={existing}-"

        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                status = int(resp.status)
                write_mode = "ab" if existing > 0 and status == 206 else "wb"
                expected_hdr = resp.headers.get("Content-Length") if resp.headers else None
                expected = int(expected_hdr) if expected_hdr and expected_hdr.strip().isdigit() else None
                received = 0
                with dest.open(write_mode) as out:
                    while chunk := resp.read(65536):
                        out.write(chunk)
                        received += len(chunk)
                if expected is not None and received < expected:
                    raise Failed(f"download truncated for {url}: got {received} of {expected} bytes")
                return dest
        except urllib.error.HTTPError as e:
            if existing > 0 and e.code == 416:
                return dest
            raise Failed(f"download failed for {url}: HTTP {e.code} {e.reason}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise Failed(f"download failed for {url}: {e}") from None


def _maybe_gunzip(body: bytes) -> bytes:
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


# ---------------------------------------------------------------- streaming command runner


def run_streaming(cmd: Sequence[str]) -> tuple[int, str]:
    """Run a command, streaming combined output live to stderr while returning `(returncode, output)`."""
    try:
        proc = subprocess.Popen(
            list(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
    except FileNotFoundError:
        raise Failed(f"{cmd[0]} is not on PATH") from None
    chunks: list[str] = []
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            sys.stderr.write(line)
            sys.stderr.flush()
            chunks.append(line)
    finally:
        proc.stdout.close()
        rc = proc.wait()
    return rc, "".join(chunks)


# ---------------------------------------------------------------- SiteContext


@dataclass
class SiteContext:
    """Everything yoink hands to a site file's `handle(url, ctx)`."""

    mode: Literal["save", "read"]
    output_dir: Path
    name: str = ""
    render: bool = False
    renderer: chain.Renderer = "auto"
    login: bool = False
    profile: str | None = None
    container: str | None = None
    home_interval: float = chain.DEFAULT_HOME_INTERVAL
    frontmatter: bool = True
    state_dir: Path = field(default_factory=chain.default_state_dir)
    extractor_dirs: tuple[Path, ...] = ()
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    http_handlers: tuple[urllib.request.BaseHandler, ...] = ()
    talk_fn: Callable[[str], str] | None = None
    article_save_fn: Callable[[str], SiteResult] | None = None
    article_upload_fn: Callable[[str, bytes, str], SiteResult] | None = None
    dispatch_fn: Callable[[str], SiteResult | str] | None = None
    run_streaming_fn: Callable[[Sequence[str]], tuple[int, str]] = run_streaming
    _cookie_cache: dict[tuple[str | None, str | None], list[tuple]] = field(default_factory=dict, repr=False)
    _dispatch_depth: int = field(default=0, repr=False)

    def say(self, text: str) -> None:
        download.say(text)

    # --- fetching, pacing, cookies

    def fetch(
        self,
        url: str,
        *,
        render: bool | None = None,
        login: bool | None = None,
        container: str | None = None,
        min_interval: float | None = None,
        country: str | None = None,
    ) -> chain.Page:
        """Fetch `url` through yoink's chain (or a browser when `render`, or Firefox cookies when `login`/`container`)."""
        use_render = self.render if render is None else render
        use_login = self.login if login is None else login
        eff_container = container if container is not None else self.container
        if container is not None:
            use_login = True
        if use_render and use_login:
            raise Failed("--render and --login cannot be combined")
        interval = self.home_interval if min_interval is None else min_interval
        if use_login:
            page, _ = chain.fetch_login(url, profile=self.profile, container=eff_container, state_dir=self.state_dir)
            return page
        if use_render:
            return chain.fetch_rendered(
                url,
                renderer=self.renderer,
                state_dir=self.state_dir,
                min_interval=interval,
                country=country,
                now=self.now,
                sleep=self.sleep,
            )
        return chain.fetch_chain(
            url,
            state_dir=self.state_dir,
            min_interval=interval,
            country=country,
            fallback_defuddle=(self.mode == "read"),
            now=self.now,
            sleep=self.sleep,
        )

    @contextlib.contextmanager
    def pace(self, site_or_url: str, *, min_interval: float | None = None) -> Generator[Callable[[], None]]:
        """Acquire yoink's cross-process per-site rate-limit slot and yield `mark_reached()`."""
        key = chain.site_key(site_or_url) if "://" in site_or_url else site_or_url.lower().removeprefix("www.")
        interval = self.home_interval if min_interval is None else min_interval
        with chain.home_slot(key, self.state_dir, min_interval=interval, now=self.now, sleep=self.sleep) as mark:
            yield mark

    def cookies(
        self,
        host_or_url: str,
        *,
        container: str | None = None,
        profile: str | None = None,
    ) -> http.cookiejar.CookieJar:
        """A CookieJar holding Firefox's cookies for `host_or_url`, optionally limited to one container."""
        host = urlparse(host_or_url).hostname if "://" in host_or_url else host_or_url
        if not host:
            raise Failed(f"cannot read cookies for invalid host {host_or_url!r}")
        eff_profile = profile if profile is not None else self.profile
        eff_container = container if container is not None else self.container
        cache_key = (eff_profile, eff_container)
        if cache_key not in self._cookie_cache:
            prof = download.firefox_profile(eff_profile)
            self._cookie_cache[cache_key] = download.cookie_rows(prof, container=eff_container)
        return download.jar_for(self._cookie_cache[cache_key], host.lower())

    def cookie_spec(self, *, container: str | None = None, profile: str | None = None) -> str:
        """The `--cookies-from-browser` spec for Firefox, honoring this context's profile and container."""
        eff_profile = profile if profile is not None else self.profile
        eff_container = container if container is not None else self.container
        return cookie_spec(container=eff_container, profile=eff_profile)

    def session(
        self,
        *,
        host: str | None = None,
        container: str | None = None,
        cookies: http.cookiejar.CookieJar | None = None,
    ) -> HttpSession:
        """Create an HttpSession, optionally preloaded with Firefox cookies for `host`."""
        jar = cookies
        if jar is None and host is not None:
            jar = self.cookies(host, container=container)
        return HttpSession(jar, extra_handlers=self.http_handlers)

    # --- built-in tools

    def talk(self, url: str) -> str:
        """Built-in talk tool (scribe)."""
        if self.talk_fn is None:
            raise Failed("talk tool is not available in this mode")
        return self.talk_fn(url)

    def article(
        self,
        url: str,
        *,
        html: bytes | str | None = None,
        content_type: str = "text/html; charset=utf-8",
    ) -> SiteResult | str:
        """Built-in article tool: yapit in `save` mode, local Defuddle in `read` mode."""
        raw = html.encode("utf-8") if isinstance(html, str) else html
        if self.mode == "read":
            if raw is None:
                page = self.fetch(url)
                raw, content_type, url = page.body, page.content_type, page.url
            return chain.defuddle_markdown(raw, url, content_type=content_type, frontmatter=self.frontmatter)
        if raw is not None:
            if self.article_upload_fn is None:
                raise Failed("article upload tool is not available in this mode")
            return self.article_upload_fn(url, raw, content_type)
        if self.article_save_fn is None:
            raise Failed("article tool is not available in this mode")
        return self.article_save_fn(url)

    def video(
        self,
        url: str,
        *,
        container: str | None = None,
        output_dir: Path | None = None,
        format: str | None = None,
        cookies: bool = True,
    ) -> str:
        """Built-in video tool: yt-dlp with curl_cffi, pycryptodomex, and optional Firefox container cookies."""
        out_dir = (output_dir or self.output_dir).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        template = f"{out_dir}/{self.name}.%(ext)s" if self.name and output_dir is None else f"{out_dir}/%(title)s.%(ext)s"
        cmd = [
            "uvx",
            "--with", "curl_cffi",
            "--with", "pycryptodomex",
            "yt-dlp@latest",
        ]
        if cookies:
            cmd.extend(["--cookies-from-browser", self.cookie_spec(container=container)])
        cmd.extend(["-f", format or DEFAULT_VIDEO_FORMAT, "-o", template, url])
        rc, output = self.run_streaming_fn(cmd)
        if rc != 0:
            raise ToolError(f"yt-dlp failed for {url} (exited {rc})", output=output)
        return str(out_dir)

    def gallery(
        self,
        url: str,
        *,
        container: str | None = None,
        output_dir: Path | None = None,
        options: Sequence[str] = (),
        cookies: bool = True,
        require_output: bool = True,
    ) -> str:
        """Built-in gallery tool: gallery-dl with discovered external extractors and Firefox container cookies."""
        out_dir = (output_dir or self.output_dir).expanduser()
        if self.name and output_dir is None:
            out_dir = out_dir / self.name
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = ["uvx", "gallery-dl@latest"]
        for ext_dir in self.extractor_dirs:
            cmd.extend(["--extractors", str(ext_dir)])
        if cookies:
            cmd.extend(["--cookies-from-browser", self.cookie_spec(container=container)])
        for opt in options:
            cmd.extend(["-o", opt])
        cmd.extend(["-d", str(out_dir), url])
        rc, output = self.run_streaming_fn(cmd)
        if rc != 0:
            raise ToolError(f"gallery-dl failed for {url} (exited {rc})", output=output)
        if require_output and f"{out_dir}/" not in output:
            raise ToolError(f"gallery-dl downloaded nothing for {url}", output=output)
        return str(out_dir)

    def dispatch(self, url: str) -> SiteResult | str:
        """Re-dispatch an unwrapped target URL through yoink's normal site matching and defaults."""
        if self.dispatch_fn is None:
            raise Failed("re-dispatch is not available in this context")
        if self._dispatch_depth >= MAX_DISPATCH_DEPTH:
            raise Failed(f"too many redirects between site handlers at {url}")
        self._dispatch_depth += 1
        try:
            return self.dispatch_fn(url)
        finally:
            self._dispatch_depth -= 1


def normalize_result(result: SiteResult | str | None, fallback_detail: str = "") -> tuple[str, str]:
    """Turn a site handler's return value into yoink's `(status, detail)` tuple."""
    if isinstance(result, SiteResult):
        return result.status, result.detail
    if result is None:
        return "ok", fallback_detail
    return "ok", str(result)
