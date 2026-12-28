"""What the agents' time went on: each turn of a session max sat at, and each logged run, cut into pieces that each say what
the agent did then, from the transcript.

A transcript stamps every message, so the time between two of them is the model's, an open call's, or nobody's. An open
call is told by what it does (`acts.py`). The pieces of a span fill it, so they add up to its length.
"""

import importlib
import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from operator import itemgetter
from pathlib import Path
from typing import Any, NamedTuple

from agent_time.acts import Known, act_of
from agent_time.homes import HERE, Home, Profile, Run, epoch, front_end, parsed, transcripts

Span = tuple[float, float]
Piece = tuple[float, float, str]
"""From, to, and the key of the part in GROUPS it is."""
Reply = Any
"""One reply of a model with its tokens, as the `replies` of mx's adapters gives it (`Reply`, operation_show.py)."""


class Part(NamedTuple):
    key: str
    name: str


class Group(NamedTuple):
    key: str
    name: str
    parts: tuple[Part, ...]


GROUPS = (
    Group("tests", "Waiting for tests", (Part("tests", "Tests and checks"),)),
    Group("model", "Model at work", (Part("thinking", "Thinking and answering"), Part("calling", "Writing commands"),
                                     Part("writing", "Writing files"), Part("reading", "Reading and searching"))),
    Group("programs", "Waiting for other programs", (Part("programs", "Programs and builds"), Part("git", "Git and dispatch"))),
    Group("waiting", "Waiting for others or a clock", (Part("reviewers", "Reviewers"), Part("agents", "Other agents"), Part("user", "You, asked mid-turn"),
                                                       Part("waiting", "A clock or a condition"), Part("between", "Between two steps"))),
    Group("unseen", "No transcript to tell from", (Part("unseen", "Runs with no transcript"),)),
    Group("still", "Standing still", (Part("asleep", "Laptop asleep"), Part("held", "A quick call left open for over 5 minutes"))),
)
"""What an agent hour goes on. Time standing still counts as an agent hour and is no work."""
STILL = {part.key for part in GROUPS[-1].parts}

OF_THE_MODEL = {"thinking": "thinking", "text": "thinking", "write": "writing", "read": "reading"}
"""The model's time by what it was producing; every other act is a command being written."""
OF_A_CALL = {"read": "reading", "write": "writing", "test": "tests", "review": "reviewers", "agents": "agents", "run": "programs",
             "build": "programs", "land": "git", "sleep": "waiting", "user": "user"}
QUICK = {"read", "write"}
HELD = 300
"""Seconds past which a call that takes seconds was held up, by a prompt nobody answered or a machine that stood still."""
BRIEF = 60
"""Seconds under which a gap between two calls is the step from one to the next."""

TEMPORARY = ("/tmp/", "/var/tmp/")
BY_JOB = re.compile(r"Job \S+ (?:ended with exit|is still running)")
"""How a message `job` types into the session that started it opens, which its transcript marks as a person's."""


class Session(NamedTuple):
    id: str
    typed: list[float]
    turns: dict[Span, list[Piece]]
    cwd: str
    path: Path
    last: float
    """When its last entry was written, a turn under way included."""
    replies: list[Reply]
    """Its subagents' among them."""


class Reading(NamedTuple):
    """One transcript: the session max sat at, or None, the pieces of the logged runs whose transcript it is, and, where a
    run names its session, the replies in it."""

    session: Session | None
    runs: dict[Span, list[Piece]]
    said: list[Reply]


class Spent(NamedTuple):
    sessions: list[Session]
    runs: dict[Run, list[Piece]]
    """Every run, one that no transcript is found for as one piece that says so."""
    where: dict[str, Path]
    """The transcript of each session a run names, by the session's id."""
    said: dict[str, list[Reply]]
    """The replies in every transcript of each such session."""


def read(homes: list[Home], runs: list[Run], theirs: Profile, since: float) -> Spent:
    """What the sessions and runs did, those that ended before `since` left out of the sessions and unread in the runs."""
    ours = [h for h in homes if h.account != theirs.name]
    of_session: dict[str, list[Run]] = {}
    for run in runs:
        if run.session and run.end >= since:
            of_session.setdefault(run.session, []).append(run)
    naps = asleep(since)
    asked, longest = [], {}
    for home in ours:
        for account, path, session in transcripts(home):
            if theirs.has_transcript(account, path) or (told := path.stat()).st_mtime < since:
                continue
            if session in of_session and told.st_size > (longest[session][0] if session in longest else -1):
                longest[session] = told.st_size, path
            if home.account is None or session in of_session:
                asked.append((path, session, home.account is None, naps if home.name.startswith(f"{HERE}/") else []))
    # a run's transcript that a machine's copy holds as well is read once, the longer one
    jobs = [(path, session, may_be_his, session in of_session, [r.span for r in of_session.get(session, []) if longest[session][1] == path], away)
            for path, session, may_be_his, away in asked]
    with ProcessPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
        readings = list(pool.map(read_transcript, *zip(*jobs, strict=True), chunksize=8)) if jobs else []
    seen = {(session, span): pieces for (_, session, _, _), reading in zip(asked, readings, strict=True) for span, pieces in reading.runs.items()}
    sessions: dict[str, Session] = {}
    for session in (r.session for r in readings if r.session and not theirs.has_directory(r.session.cwd)):
        sessions[session.id] = joined(sessions[session.id], session) if session.id in sessions else session
    said: dict[str, dict[str, Reply]] = {}
    for (_, session, _, _), reading in zip(asked, readings, strict=True):
        said.setdefault(session, {}).update((r.id, r) for r in reading.said)
    return Spent(list(sessions.values()),
                 {run: seen.get((run.session, run.span)) or [(run.start, run.end, "unseen")] for run in runs},
                 {session: path for session, (_, path) in longest.items()},
                 {session: list(replies.values()) for session, replies in said.items()})


def joined(one: Session, other: Session) -> Session:
    """A session that moved to another machine left a copy behind. A turn in both is `one`'s, which this host's own
    transcripts come first as: only theirs know when it slept."""
    fuller = max(one, other, key=lambda s: len(s.turns))
    return fuller._replace(typed=one.typed + other.typed, turns=other.turns | one.turns, last=max(one.last, other.last),
                           replies=list({r.id: r for r in (*other.replies, *one.replies)}.values()))


def read_transcript(path: Path, session: str, may_be_his: bool, named: bool, runs: list[Span], naps: list[Span]) -> Reading:
    """`may_be_his`: whether it is in a home of max's own, where a session that names no model run is his. `named`: whether
    a run names its session, though its pieces may be read from another transcript of it, and `runs` be empty."""
    adapter = front_end().of(path)
    cwd, person = adapter.started_in(path)
    his = may_be_his and person  # a model run's own is told by its line in the run log
    if not his and not named:
        return Reading(None, {}, [])
    replies = adapter.replies(path)
    if not his and not runs:
        return Reading(None, {}, replies)
    entries = said_in(path)
    marked = adapter is front_end().default()  # the transcript marks who typed a prompt and when a turn ended
    turns = (marked_turns(entries) if marked else turns_between(entries)) if his else []
    model, calls = at_work(entries)
    pieces = {span: cut(span, model, calls, naps) for span in {*turns, *runs}}
    typed = [] if cwd.startswith(TEMPORARY) else [epoch(e["timestamp"]) for e in entries if by_hand(e, marked)]
    last = epoch(entries[-1]["timestamp"]) if entries else 0.0
    return Reading(Session(session, typed, {t: pieces[t] for t in turns}, cwd, path, last, replies) if his else None,
                   {r: pieces[r] for r in runs}, replies if named else [])


def said_in(path: Path) -> list[dict]:
    """The transcript's entries that have a time, its subagents' left out."""
    with path.open(errors="replace") as text:
        return [e for e in front_end().of(path).entries(filter(None, map(parsed, text)), path) if e.get("timestamp") and not e.get("isSidechain")]


def by_hand(entry: dict, marked: bool) -> bool:
    """Whether an entry is a message he typed: a prompt, or one typed while a turn ran, which is written as an
    attachment that holds its sender itself, and names none in an older transcript."""
    queued = entry.get("attachment") or {}
    if entry.get("type") == "user":
        content = (entry.get("message") or {}).get("content")
        sender = "" if marked else "human" if flat(content) else ""
    elif queued.get("type") == "queued_command" and queued.get("commandMode", "prompt") == "prompt":
        content, sender = queued.get("prompt"), "human"
    else:
        return False
    said = entry.get("origin") or queued.get("origin") or {}
    return (said.get("kind", sender) == "human" and "peers" not in entry
            and not flat(content).startswith("<task-notification") and not BY_JOB.match(flat(content)))


def flat(content: object) -> str:
    front_end()  # whose directory holds the module
    return importlib.import_module("transcripts").flat(content)


def marked_turns(entries: list[dict]) -> list[Span]:
    ends = [(epoch(e["timestamp"]), e["durationMs"] / 1000) for e in entries if e.get("subtype") == "turn_duration"]
    return [(end - long, end) for end, long in ends]


def turns_between(entries: list[dict]) -> list[Span]:
    turns: list[Span] = []
    for e in entries:
        at = epoch(e["timestamp"])
        if e.get("type") == "user" and flat((e.get("message") or {}).get("content")):
            turns.append((at, at))
        elif turns:
            turns[-1] = turns[-1][0], max(turns[-1][1], at)
    return turns


Did = tuple[float, float, str]
"""From, to, and an act of ACTS, or what the model was producing (`thinking`, `text`)."""


def at_work(entries: list[dict]) -> tuple[list[Did], list[Did]]:
    """When the model was generating, and when each call was open. The model's time runs from the last thing it was given
    to each block it finished."""
    began = {e["toolUseId"]: epoch(e["timestamp"]) for e in entries if e.get("type") == "call-started"}
    made, ended, said = {}, {}, []
    known = Known()
    for e in entries:
        at, content = epoch(e["timestamp"]), (e.get("message") or {}).get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if e.get("type") == "assistant":
            for block in blocks:
                if block.get("type") == "tool_use":
                    given = block.get("input") or {}
                    made[block["id"]] = at, block["name"], given
                    known.learn(block["name"], given)
                    said.append((at, "call", block["id"]))
                elif block.get("type") in ("text", "thinking", "redacted_thinking"):
                    said.append((at, "text" if block["type"] == "text" else "thinking", ""))
        elif e.get("type") == "user":
            ended |= {block["tool_use_id"]: at for block in blocks if block.get("type") == "tool_result"}
            said.append((at, "", ""))
        elif (e.get("attachment") or {}).get("type") == "queued_command":
            said.append((at, "", ""))
    acts = {call: act_of(tool, given, known) for call, (_, tool, given) in made.items()}
    said.sort(key=itemgetter(0))
    model = [(before, at, acts[call] if what == "call" else what)
             for (before, *_), (at, what, call) in zip(said, said[1:], strict=False) if what and at > before]
    calls = [(start, ended[call], acts[call]) for call, (at, *_) in made.items()
             if call in ended and ended[call] > (start := began.get(call, at))]
    return model, calls


def cut(span: Span, model: list[Did], calls: list[Did], naps: list[Span]) -> list[Piece]:
    """The span in pieces with one owner each: the model where it generates, else the open call that ends first, since
    calls sent together run one after another, else nobody."""
    low, high = span
    within = lambda of: sorted(x for x in of if x[1] > low and x[0] < high)
    model, calls, naps = within(model), within(calls), within(naps)
    marks = sorted({low, high, *(x for one in (*model, *calls, *naps) for x in one[:2] if low < x < high)})
    owned: list[tuple[float, float, str, str]] = []
    m = c = 0
    opened: list[Did] = []
    for a, b in zip(marks, marks[1:], strict=False):
        while m < len(model) and model[m][1] <= a:
            m += 1
        while c < len(calls) and calls[c][0] <= a:
            opened.append(calls[c])
            c += 1
        opened = [call for call in opened if call[1] > a]
        if any(x <= a < y for x, y in naps):
            owner = "asleep", ""
        elif m < len(model) and model[m][0] <= a:
            owner = "model", model[m][2]
        else:
            owner = ("call", min(opened, key=itemgetter(1))[2]) if opened else ("nobody", "")
        if owned and owned[-1][2:] == owner:
            owned[-1] = owned[-1][0], b, *owner
        else:
            owned.append((a, b, *owner))
    return [(a, b, part_of(owner, act, b - a)) for a, b, owner, act in owned]


def part_of(owner: str, act: str, seconds: float) -> str:
    if owner == "asleep":
        return "asleep"
    if owner == "nobody":
        return "between" if seconds < BRIEF else "waiting"
    if owner == "model":
        return OF_THE_MODEL.get(act, "calling")
    return "held" if act in QUICK and seconds > HELD else OF_A_CALL[act]


def journal(*args: str) -> Iterable[str]:
    """This host's journal, a line per entry that opens with its epoch time; nothing where there is none to read."""
    program = shutil.which("journalctl") or shutil.which("journalctl", path="/usr/bin:/run/current-system/sw/bin")
    if not program:
        return []
    run = subprocess.run([program, "-q", "--no-pager", "-o", "short-unix", *args], capture_output=True, text=True, check=False)
    return [line for line in run.stdout.splitlines() if line[:1].isdigit()]


def asleep(since: float) -> list[Span]:
    """When this host slept, since when an agent on it did nothing, whatever call was open."""
    naps, down = [], None
    for line in journal("-t", "systemd-sleep", "--since", f"@{int(since)}"):
        at = float(line.split()[0])
        if "Performing sleep" in line:
            down = at
        elif "returned from sleep" in line and down is not None:
            naps.append((down, at))
            down = None
    return naps


def sleep_known_since() -> float | None:
    """When this host's journal begins: a nap before that is in no log, and counts as whatever call was open."""
    return next((float(line.split()[0]) for line in journal("--lines=+1")), None)
