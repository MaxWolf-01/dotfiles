"""What every step of scribe shares: failures, the log, progress on stderr, Claude, and small helpers."""

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path


def data_dir() -> Path:
    """$XDG_DATA_HOME/scribe: the transcriptions paid for and the people known, kept between projects."""
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "scribe"


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_input(arg: str):
    """A step's JSON input: the file named, or stdin for -."""
    try:
        return json.loads(sys.stdin.read() if arg == "-" else Path(arg).expanduser().read_text())
    except (OSError, ValueError) as exc:
        raise Failed(f"cannot read {'stdin' if arg == '-' else arg} as JSON ({exc}). It is the output of the step before.")


def print_json(data) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")


class Failed(Exception):
    """A failure the user can act on; its message says what failed and what to do."""


def recording_date(audio: Path) -> str:
    tag = run_cmd(
        ["ffprobe", "-v", "error", "-show_entries", "format_tags=creation_time", "-of", "csv=p=0", str(audio)],
        "reading the recording's date",
    ).strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", tag):
        return tag[:10]
    return dt.date.fromtimestamp(audio.stat().st_mtime).isoformat()


def duration_of(audio: Path) -> float:
    out = run_cmd(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio)],
        f"reading the length of {audio.name}",
    ).strip()
    try:
        return float(out)
    except ValueError:
        raise Failed(f"ffprobe gives no length for {audio}. Check that it is an audio file ffmpeg can read.")


def claude(system: str, prompt: str, schema: dict, model: str, progress: "Progress", what: str, effort: str = "") -> dict:
    """One bare `claude -p` call (mx's `model-runs run --bare`) returning structured output."""
    cmd = [
        "model-runs", "run", "--site", "scribe", "--json", "--bare", "--",
        "claude", "-p", "--model", model, *(["--effort", effort] if effort else []),
        "--json-schema", json.dumps(schema), "--system-prompt", system,
    ]
    LOG.write(f"claude: {what}, model {model}, prompt {len(prompt)} characters")
    started = time.monotonic()
    try:
        r = in_background(lambda: subprocess.run(cmd, input=prompt, capture_output=True, text=True),
                          lambda: progress.update(f"{what}, {hms(time.monotonic() - started)}"))
    except FileNotFoundError:
        raise Failed("`model-runs` is not on PATH. Claude Code names the speakers and writes the notes through it; put the mx plugin's bin/ on PATH.")
    again = "The transcription stays kept, so running again costs only the Claude calls."
    if r.returncode:
        raise Failed(f"claude -p ({what}) exited {r.returncode}: {(r.stderr or r.stdout).strip()[-1500:]}. {again}")
    try:
        res = json.loads(r.stdout)
    except ValueError:
        raise Failed(f"claude -p ({what}) answered with something other than JSON: {r.stdout[-800:]}. {again}")
    if res.get("is_error") or "structured_output" not in res:
        raise Failed(f"claude -p ({what}) returned no structured output: {json.dumps(res)[:1500]}. {again}")
    LOG.write(f"claude: {what} done in {time.monotonic() - started:.1f} s, session {res.get('session_id', '?')}")
    progress.used(res)
    return res["structured_output"]


def transcript_lines(turns: list[dict], label: Callable[[dict], str]) -> str:
    """The transcript as Claude reads it: "<turn id> [<time>] <speaker>: <text>" per turn."""
    return "\n".join(f"{t['id']} [{hms(t['s'])}] {label(t)}: {t['text']}" for t in turns)


class Log:
    """scribe.log in the conversation's folder, appended by every command. Lines written before
    the folder is known wait until it is."""

    def __init__(self):
        self.path: Path | None = None
        self.pending: list[str] = []

    def move(self, folder: Path) -> None:
        self.path = folder / "scribe.log"
        for line in self.pending:
            self.write(line)
        self.pending = []

    def write(self, line: str) -> None:
        if not self.path:
            self.pending.append(line)
            return
        with self.path.open("a") as f:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')}  {line}\n")


LOG = Log()


class Progress:
    """One line per stage on stderr, with the stages listed first. A running stage rewrites its
    line in place on a terminal. Shows only what is measured: bytes, elapsed time, reported costs."""

    def __init__(self, stages: list[str]):
        self.stages = stages
        self.tty = sys.stderr.isatty()
        self.live = False
        self.charges: list[tuple[float | None, str]] = []
        self.kept = False
        """Whether audio was asked for that had all been transcribed before."""
        self.calls: list[dict] = []
        if stages:
            self.say(f"stages: {', '.join(stages)}")

    def say(self, text: str) -> None:
        if self.live:
            print(file=sys.stderr)
            self.live = False
        print(text, file=sys.stderr, flush=True)

    def start(self, stage: str) -> None:
        self.n, self.stage, self.started = self.stages.index(stage) + 1, stage, time.monotonic()
        LOG.write(f"stage {stage}: start")
        self.update("")

    def prefix(self) -> str:
        return f"[{self.n}/{len(self.stages)}] {self.stage}"

    def update(self, detail: str) -> None:
        """Rewrite the running stage's line; only on a terminal, where it costs no lines."""
        if not self.tty:
            return
        print(f"\r\033[K{self.prefix()}{': ' + detail if detail else ' ...'}", end="", file=sys.stderr, flush=True)
        self.live = True

    def done(self, outcome: str) -> None:
        took = time.monotonic() - self.started
        LOG.write(f"stage {self.stage}: done in {took:.1f} s, {outcome}")
        if self.live:
            print("\r\033[K", end="", file=sys.stderr)
            self.live = False
        print(f"{self.prefix()}: {outcome} ({took:.1f} s)", file=sys.stderr, flush=True)

    def paid(self, usd: float | None, how: str) -> None:
        """What a transcription request cost; the only charges a run makes."""
        self.charges.append((usd, how))
        LOG.write(f"paid for the transcription: {'' if usd is None else f'${usd:.4f}, '}{how}")

    def used(self, result: dict) -> None:
        """A Claude call's models and tokens, from the result claude -p reports."""
        self.calls.append(result)
        LOG.write(f"claude used {json.dumps(result.get('modelUsage', {}))}, list price ${result.get('total_cost_usd', 0):.4f}")

    def summary(self) -> None:
        lines = []
        for usd, how in self.charges:
            lines.append(f"paid:   {'' if usd is None else f'${usd:.2f} to ElevenLabs, '}{how}")
        if self.kept and not self.charges:
            lines.append("paid:   nothing, every second was transcribed before")
        if self.calls:
            models: dict[str, list[int]] = {}
            for r in self.calls:
                for model, u in r.get("modelUsage", {}).items():
                    t = models.setdefault(u.get("canonicalModel", model), [0, 0])
                    t[0] += u["inputTokens"] + u["cacheReadInputTokens"] + u["cacheCreationInputTokens"]
                    t[1] += u["outputTokens"]
            used = "; ".join(f"{m}, {i:,} tokens in, {o:,} out" for m, (i, o) in models.items())
            listed = sum(r.get("total_cost_usd") or 0 for r in self.calls)
            lines.append(f"claude: {len(self.calls)} call{'' if len(self.calls) == 1 else 's'}" + (f", {used}" if used else ""))
            lines.append(f"        ${listed:.2f} at API list price, which a subscription does not pay")
        if lines:
            self.say("\n".join(lines))


def in_background[T](work: Callable[[], T], tick: Callable[[], None]) -> T:
    """work() in a thread, with tick() twice a second until it ends; its result, or its exception."""
    out: dict = {}

    def target():
        try:
            out["value"] = work()
        except BaseException as exc:  # handed to the caller's thread
            out["error"] = exc

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    while worker.is_alive():
        tick()
        worker.join(0.5)
    if "error" in out:
        raise out["error"]
    return out["value"]


def run_cmd(cmd: list[str], what: str) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise Failed(f"{what} failed: {cmd[0]} is not on PATH.")
    if r.returncode:
        raise Failed(f"{what} failed ({cmd[0]} exited {r.returncode}): {r.stderr.strip()[-800:]}")
    return r.stdout


def hms(t: float) -> str:
    """Seconds as m:ss or h:mm:ss, rounded down as a player's clock is."""
    t = int(t)
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def slug(text: str, most: int = 60) -> str:
    """text as lowercase words joined by hyphens, cut after the last whole word that fits in most characters."""
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    out = ""
    for w in words:
        if out and len(out) + 1 + len(w) > most:
            break
        out = f"{out}-{w}" if out else w[:most]
    return out or "conversation"


def read_json(p: Path):
    return json.loads(p.read_text())


def write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")  # the index is shared by every scribe running on this machine
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(p)
