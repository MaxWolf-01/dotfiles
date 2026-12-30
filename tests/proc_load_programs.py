"""bin/proc-load and the program in blood/proc-load, each behind the same calls, for the tests that hold them to
the same behaviour. Importing it sets the zone to one that moves its clocks, so windows across the change are reached."""

import contextlib
import io
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check import bin_module

# Written out as a rule, which needs no zone database.
os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"
time.tzset()

pl = bin_module("proc-load")
TICK = pl.TICK


class ByPid(type(Path())):
    """A directory listed by number, as the kernel lists /proc, whatever file system a copy of one is on."""

    def iterdir(self):
        return iter(sorted(super().iterdir(), key=lambda p: (not p.name.isdigit(), int(p.name) if p.name.isdigit() else 0)))


class InPython:
    name = "bin/proc-load"

    def start(self, out: Path, root: Path) -> None:
        self.recorder = pl.Recorder(out, ByPid(root))

    def reading(self, now: int, uptime: float) -> None:
        self.recorder.reading(now, uptime)

    def prune(self, out: Path, keep_days: int, today: str) -> None:
        pl.prune(out, keep_days, date.fromisoformat(today))

    def top(self, out: Path, now: float, since: str, until: str = "", limit: int = 25, by: str = "process") -> str:
        class At(datetime):
            @classmethod
            def now(cls):
                return cls.fromtimestamp(now)

        printed = io.StringIO()
        real, pl.datetime = pl.datetime, At
        try:
            with contextlib.redirect_stdout(printed):
                pl.top(since=since, until=until, limit=limit, by=by, dir=out)
        finally:
            pl.datetime = real
        return printed.getvalue()


class InBlood:
    name = "blood/proc-load"

    def __init__(self, built: str) -> None:
        self.driver = subprocess.Popen([f"{built}/libexec/proc-load-replay"], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True, encoding="utf-8")

    def ask(self, **request) -> str:
        self.driver.stdin.write(json.dumps(request) + "\n")
        self.driver.stdin.flush()
        said = self.driver.stdout.readline()
        if not said:
            raise RuntimeError(f"the Blood driver ended with {self.driver.wait()} on {request}")
        return json.loads(said)

    def start(self, out: Path, root: Path) -> None:
        self.ask(op="new", dir=str(out), root=str(root))

    def reading(self, now: int, uptime: float) -> None:
        self.ask(op="reading", now=now, uptime=float(uptime))

    def prune(self, out: Path, keep_days: int, today: str) -> None:
        self.ask(op="prune", dir=str(out), keep_days=keep_days, today=today)

    def top(self, out: Path, now: float, since: str, until: str = "", limit: int = 25, by: str = "process") -> str:
        return self.ask(op="top", dir=str(out), now=round(now * 1e6) * 1000, since=since, until=until, limit=limit,
                        by_name=by == "name")

    def close(self) -> None:
        self.driver.stdin.close()
        self.driver.wait()


BUILT = os.environ.get("PROC_LOAD_IN_BLOOD")
"""The package blood/proc-load.nix builds, which the devShell `blood` names."""
NOT_BUILT = "$PROC_LOAD_IN_BLOOD is not set; `nix develop .#blood` sets it"


def recorded(out: Path) -> dict[str, str]:
    return {p.name: p.read_bytes().decode(errors="backslashreplace") for p in sorted((out / "procs").glob("*"))}
