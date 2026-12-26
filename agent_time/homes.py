"""Whose sessions and runs count as max's agents' work, and where they are: this host's own, and those of every machine
in its session copies (`session-copies --help`), his employer's left out."""

import importlib
import json
import os
import subprocess
import sys
from datetime import datetime
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

TOKENS = ("input", "cache_read", "cache_write", "output")
ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
HERE = os.uname().nodename
COPIES = HOME / ".local/share/session-copies"
EMPLOYER = "helferline"
"""The profile that is his employer's, as profiles.json and machines.json name it."""
STUDIES = {"role-study"}
"""The sites whose runs are a study's."""


class NoAdapters(Exception):
    pass


class Home(NamedTuple):
    """One user's home on one machine, as it is there or as its copy holds it."""

    name: str
    accounts: tuple[Path, ...]
    """The directories its base harnesses keep its sessions under."""
    log: Path
    account: str | None
    """The profile the whole user is, for a worker user."""


class Run(NamedTuple):
    id: str
    """Its line's own: calls sent together can be alike in all the rest."""
    start: float
    end: float
    site: str
    repo: str
    ticket: str
    session: str
    """The id its transcript is found by, empty where its line names none."""
    cost: float | None = None
    """Dollars its line says it cost alone."""
    tokens: tuple[int, ...] = ()
    """As its line counts them, in the order of TOKENS."""
    ran: tuple[str, ...] = ()
    """The models that answered."""
    model: str = ""
    """The one asked for, which may be a short name."""

    @property
    def span(self) -> tuple[float, float]:
        return self.start, self.end


def every() -> list[Home]:
    return [Home(f"{HERE}/{HOME.name}", tuple(front_end().homes()), run_log(), None), *copied()]


class Profile:
    """What belongs to one profile: an account directory, and the directories its projects are in."""

    def __init__(self, name: str):
        self.name = name
        said = read_json(HOME / ".config/container-hub/profiles.json", {}).get("profiles", {}).get(name, {})
        self.account = Path(said.get("dir", "")).name
        paths = [Path(p).expanduser() for p in said.get("paths", [])]
        self.repos = {d.name for p in paths if p.is_dir() for d in [p, *p.iterdir()] if (d / ".git").exists()}

    def has_transcript(self, account: Path, transcript: Path) -> bool:
        """Whether a transcript is of its work by where it is: under its account, or in a directory a base harness named
        by the path the session runs in."""
        return (account.name == self.account or front_end().at(account).label(account) == self.name
                or self.has_directory(transcript.parent.name))

    def has_directory(self, path: str) -> bool:
        return self.name in path.lower()

    def has_repo(self, repo: str) -> bool:
        return repo in self.repos or self.has_directory(repo)


def run_log() -> Path:
    return Path(os.environ.get("MODEL_RUNS_LOG") or HOME / "logs/agent/runs.jsonl")


def copied() -> list[Home]:
    workers = {(m["name"], w["user"]): w.get("account")
               for m in read_json(HOME / ".config/machines.json", []) for w in m.get("workers", [])}
    return [Home(f"{d.parent.name}/{d.name}", tuple(front_end().homes_in(d)), d / "logs/agent/runs.jsonl",
                 workers.get((d.parent.name, d.name)))
            for d in sorted(COPIES.glob("*/*")) if d.is_dir()]


def transcripts(home: Home) -> list[tuple[Path, Path, str]]:
    """Every transcript with the account it is under and its session's id."""
    return [(account, f, session) for account in home.accounts if not account.is_symlink()
            for session, files in front_end().at(account).transcripts(account).items() for f in files]


@cache
def front_end() -> ModuleType:
    """mx's interface to the base harnesses."""
    found = subprocess.run([ROOT / "bin/mx-adapters"], stdout=subprocess.PIPE, text=True, check=False)
    if found.returncode != 0:
        raise NoAdapters("sessions are read through mx's adapters, and none are here")
    sys.dont_write_bytecode = True  # its cache would land in mx's directory
    sys.path.insert(0, found.stdout.strip())
    return importlib.import_module("front_end")


def read_runs(homes: list[Home], theirs: Profile) -> list[Run]:
    """Every logged run, once, though a dispatcher's log holds its workers' lines too."""
    lines = {h: [d for d in map(parsed, h.log.open(errors="replace")) if d and d.get("id")] for h in homes if h.log.is_file()}
    left_out = {d["id"] for h, ds in lines.items() if h.account == theirs.name for d in ds}
    sessions = {session for h in homes for account, f, session in transcripts(h)
                if h.account == theirs.name or theirs.has_transcript(account, f)}
    by_id = {d["id"]: d for ds in lines.values() for d in ds}
    log = importlib.import_module("model_runs")  # beside front_end, which `transcripts` has loaded
    costs = {d["id"]: d["cost_usd"] for d in log.own_costs([log.BLANK | d for d in by_id.values()])}
    runs = []
    for d in by_id.values():
        repo, seconds = d.get("repo") or "", d.get("duration_s")
        if (d["id"] in left_out or d.get("session") in sessions or theirs.has_repo(repo) or d.get("site") in STUDIES
                or not seconds or not d.get("at")):
            continue
        start = epoch(d["at"])
        runs.append(Run(d["id"], start, start + seconds, d.get("site") or "", repo, d.get("ticket") or "", d.get("session") or "", costs[d["id"]],
                        tuple((d.get("tokens") or {}).get(kind) or 0 for kind in TOKENS), tuple(filter(None, d.get("ran") or ())), d.get("model") or ""))
    return runs


def parsed(line: str) -> dict | None:
    """The line's object; None for one cut off, as a file still written to ends."""
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()
