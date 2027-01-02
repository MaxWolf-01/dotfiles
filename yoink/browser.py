"""A page drawn by this host's Chromium, in a sandbox that ends with the fetch that started it.

The browser says what it is: it sends Chromium's own headless user agent, and clicks nothing.
It runs in a PID namespace with its profile on a tmpfs, both of which the kernel takes away once the process that
started it is gone, so a fetch killed outright leaves neither a browser nor a file.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

UV_NAMES = ("uv", ".uv-wrapped")
"""uv's process name, and the one Nix's wrapper of it leaves."""
LAST_WORDS = 300
"""Characters of Chromium's own output that a failure to start repeats."""


class BrowserFailed(Exception):
    """No page came out of the browser, its message saying why."""


@dataclass(frozen=True)
class Drawn:
    status: int
    url: str
    """Where the page ended up after its redirects."""
    html: str


def uv_runner() -> int | None:
    """A pidfd of the `uv run` this process is the child of, None under any other parent.

    uv stays between the caller and the script, and a SIGKILL it takes reaches no child of it."""
    parent = os.getppid()
    try:
        fd = os.pidfd_open(parent)
        return fd if Path(f"/proc/{parent}/comm").read_text().strip() in UV_NAMES else None
    except OSError:
        return None


def draw(url: str, *, settle: float, timeout: float, runner: int | None = None) -> Drawn:
    """Load url and return its DOM `settle` seconds after its load event, or at that event for an HTTP error.

    `timeout` bounds the whole of it. `runner` is what uv_runner() returned when the fetch began."""
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as output, _chromium(output) as (browser, commands, answers):
        tab = _Tab(browser, output, commands, answers, deadline, runner)
        target = tab.call("Target.createTarget", url="about:blank")["targetId"]
        tab.session = tab.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        tab.call("Page.enable")
        tab.call("Network.enable")
        tab.frame = target
        if failed := tab.call("Page.navigate", url=url).get("errorText"):
            raise BrowserFailed(failed)
        tab.read_until(lambda: tab.loaded and tab.document)
        if "html" not in tab.document["mimeType"]:
            raise BrowserFailed(f"no page to draw, its type is {tab.document['mimeType']}")
        if tab.document["status"] < 400:
            tab.read_for(settle)
        root = tab.call("DOM.getDocument", depth=0)["root"]["nodeId"]
        html = tab.call("DOM.getOuterHTML", nodeId=root)["outerHTML"]
        return Drawn(status=int(tab.document["status"]), url=tab.document["url"], html=html)


class _Tab:
    """One tab over Chromium's DevTools pipe: JSON messages, each ended by a NUL byte."""

    def __init__(
        self, browser: subprocess.Popen, output: IO[bytes], commands: int, answers: int, deadline: float, runner: int | None
    ) -> None:
        self.browser, self.output, self.commands, self.answers = browser, output, commands, answers
        self.deadline, self.runner = deadline, runner
        self.session = ""
        self.frame = ""
        self.document: dict = {}
        """The response the page on show came with."""
        self.loaded = False
        self._last_id = 0
        self._results: dict[int, dict] = {}
        self._unread = b""

    def call(self, method: str, **params: object) -> dict:
        self._last_id += 1
        this = self._last_id
        message = {"id": this, "method": method, "params": params, **({"sessionId": self.session} if self.session else {})}
        try:
            os.write(self.commands, json.dumps(message).encode() + b"\0")
        except BrokenPipeError:
            self._ended()
        self.read_until(lambda: this in self._results)
        answer = self._results.pop(this)
        if "error" in answer:
            raise BrowserFailed(f"{method}: {answer['error'].get('message')}")
        return answer["result"]

    def read_until(self, done: Callable[[], object]) -> None:
        while not done():
            if not self._read(self.deadline):
                raise BrowserFailed("the page did not finish loading in time")

    def read_for(self, seconds: float) -> None:
        end = min(time.monotonic() + seconds, self.deadline)
        while self._read(end):
            pass

    def _read(self, until: float) -> bool:
        """Take in what the browser says next; False once `until` has passed."""
        watched = [self.answers, *([self.runner] if self.runner is not None else [])]
        ready, _, _ = select.select(watched, [], [], max(0.0, until - time.monotonic()))
        if self.runner in ready:
            sys.exit("the uv that ran this was killed, so nobody reads the page any more")
        if not ready:
            return False
        chunk = os.read(self.answers, 1 << 20)
        if not chunk:
            self._ended()
        *messages, self._unread = (self._unread + chunk).split(b"\0")
        for message in messages:
            self._take(json.loads(message))
        return True

    def _take(self, message: dict) -> None:
        if "id" in message:
            self._results[message["id"]] = message
            return
        params = message["params"]
        if message["method"] == "Page.loadEventFired":
            self.loaded = True
        elif message["method"] == "Network.responseReceived" and params["type"] == "Document" and params.get("frameId") == self.frame:
            # A refusal stands, whatever its challenge page goes on to load.
            if self.document.get("status", 0) < 400:
                self.document = params["response"]

    def _ended(self) -> None:
        self.browser.wait()
        self.output.seek(0)
        words = " ".join(self.output.read().decode("utf-8", "replace").split())
        raise BrowserFailed(f"Chromium ended by itself (exit {self.browser.returncode}): {words[-LAST_WORDS:]}")


@contextlib.contextmanager
def _chromium(output: IO[bytes]) -> Generator[tuple[subprocess.Popen, int, int]]:
    """A running Chromium with the pipe ends to write commands to and read answers from."""
    command = _command()
    theirs_in, commands = os.pipe()
    answers, theirs_out = os.pipe()
    try:
        browser = subprocess.Popen(
            # Chromium reads its commands on fd 3 and answers on fd 4.
            ["bash", "-c", f'exec "$@" 3<&{theirs_in} 4>&{theirs_out}', "bash", *command],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=output,
            pass_fds=(theirs_in, theirs_out),
        )
    finally:
        os.close(theirs_in)
        os.close(theirs_out)
    try:
        with browser:
            try:
                yield browser, commands, answers
            finally:
                browser.kill()
    finally:
        os.close(commands)
        os.close(answers)


def _command() -> list[str]:
    found = {tool: shutil.which(tool) for tool in ("bwrap", "chromium", "bash")}
    if missing := [tool for tool, path in found.items() if path is None]:
        raise BrowserFailed(f"{' and '.join(missing)} not on PATH")
    empty = ["/tmp", str(Path.home()), *(["/run/user"] if Path("/run/user").is_dir() else [])]
    return [
        found["bwrap"], "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        *(arg for path in empty for arg in ("--tmpfs", path)),
        "--setenv", "TMPDIR", "/tmp", "--unsetenv", "DBUS_SESSION_BUS_ADDRESS",
        os.path.realpath(found["chromium"]), "--headless", "--remote-debugging-pipe", "--user-data-dir=/tmp/profile",
        "--no-first-run", "about:blank",
    ]
