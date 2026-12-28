"""What scribe and yoink tell whoever waits for them, on stderr: a line per step, which on a terminal runs live
and ends as a tick with what came of it, and in a pipe or a log is plain text."""

import contextlib
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LABEL = 9
"""Columns a step's name or a fact's label takes, so what follows them lines up."""
TIME = 7
"""Columns a step's time takes, up to 9:59:59."""


def styled(stream) -> bool:
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def sgr(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if text else ""


def error(program: str, text: str) -> str:
    """A failure's message, as sys.exit prints it."""
    return f"{sgr('1;31', program + ':') if styled(sys.stderr) else program + ':'} {text}"


def clock(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02}:{s:02}" if m >= 60 else f"{m}:{s:02}"


def home(path: Path) -> str:
    return re.sub(rf"^{re.escape(str(Path.home()))}(?=/|$)", "~", str(path))


class Steps:
    def __init__(self):
        self.live = styled(sys.stderr)
        self.lock = threading.RLock()
        self.drawn = False
        self.name = self.about = ""
        """The running step's name, and what it is about where one name covers several steps: "words" and a recording."""
        self.outcome = ""
        """What came of the running step, for its last line; the step's work sets it."""
        self.detail: str | Callable[[], str] = ""
        self.then: Sequence[str] = ()
        self.began = 0.0

    # ------------------------------------------------------------ lines that stay

    def say(self, text: str) -> None:
        with self.lock:
            self.erase()
            print(text, file=sys.stderr, flush=True)

    def heading(self, title: str, about: str) -> None:
        self.say(f"\n{sgr('1', title)}\n{sgr('2', about)}\n" if self.live else f"{title} ({about})")

    def fact(self, label: str, text: str, under: str = "") -> None:
        """A labelled line, and one under it that belongs to it."""
        if self.live:
            self.say(f"    {sgr('2', label.ljust(LABEL))}{text}" + (f"\n    {' ' * LABEL}{sgr('2', under)}" if under else ""))
        else:
            self.say(f"{label + ':':<8}{text}" + (f"\n        {under}" if under else ""))

    def command(self, about: str, names: str, command: str | None) -> None:
        """Something left to know or do, and the command that does it."""
        if self.live:
            self.say(f"\n    {sgr('2', about)}\n    {sgr('1', names)}" + (f"\n    {sgr('32', command)}" if command else ""))
        else:
            self.say(f"{about}: {names}" + (f"\n  {command}" if command else ""))

    def unchanged(self, name: str) -> None:
        if self.live:
            label, _, about = name.partition(" ")
            self.say(f"  {sgr('2', f'· {label.ljust(LABEL)}{" " * TIME}  {about}{"  " if about else ""}unchanged')}")

    # ------------------------------------------------------------ the running step

    @contextlib.contextmanager
    def step(self, name: str, then: Sequence[str] = (), lasting: bool = True) -> Iterator[None]:
        """What runs inside is one step. `then` are the steps sure to follow. A step that is not lasting shows only while it runs."""
        self.then, self.detail, self.outcome, self.began = then, "", "", time.monotonic()
        self.name, _, self.about = name.partition(" ")
        if not self.live and lasting:
            self.say(f"{name} ...")
        over = threading.Event()
        ticker = threading.Thread(target=self.tick, args=(over,), daemon=True)
        ticker.start()
        ended = False
        try:
            yield
            ended = True
        finally:
            over.set()
            ticker.join()
            took = clock(time.monotonic() - self.began)
            label, about = self.name.ljust(LABEL), self.about + "  " if self.about else ""
            with self.lock:
                self.erase()
                self.name = ""
                if self.live and (lasting or not ended):
                    mark, text = (sgr("32", "✓"), self.outcome) if ended else (sgr("31", "✗"), sgr("31", "failed"))
                    self.say(f"  {mark} {label}{sgr('2', took.rjust(TIME))}  {about}{text}")
                elif lasting and ended:
                    self.say(f"{name}: {self.outcome + ', ' if self.outcome else ''}took {took}")

    def doing(self, what: str | Callable[[], str]) -> None:
        """What the running step is at; a function is asked again each time the line is drawn, and only on a terminal."""
        self.detail = what
        if self.live:
            self.draw()
        elif isinstance(what, str):
            self.say(what)

    def tick(self, over: threading.Event) -> None:
        while self.live and not over.is_set():
            self.draw()
            over.wait(0.12)  # an animation: its clock is what it shows

    def draw(self) -> None:
        with self.lock:
            if not self.name:
                return
            passed = time.monotonic() - self.began
            detail = "  ".join(x for x in (self.about, self.detail() if callable(self.detail) else self.detail) if x)
            took, then = clock(passed), f"then {', '.join(self.then)}" if self.then else ""
            room = shutil.get_terminal_size().columns - 1  # a line that wraps cannot be erased
            label = self.name.ljust(LABEL)
            left = room - len(f"  x {label}") - TIME - 2
            detail = detail[: max(0, left)]
            then = then if len(detail) + len(then) + 4 <= left else ""
            line = (f"  {sgr('33', SPINNER[int(passed / 0.12) % len(SPINNER)])} {sgr('1', label)}{sgr('2', took.rjust(TIME))}  {detail}"
                    f"{'    ' if detail and then else ''}{sgr('2', then)}")
            print(f"\r\033[K{line}", end="", file=sys.stderr, flush=True)
            self.drawn = True

    def erase(self) -> None:
        if self.drawn:
            print("\r\033[K", end="", file=sys.stderr, flush=True)
            self.drawn = False
