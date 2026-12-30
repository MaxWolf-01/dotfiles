"""What became of each recording: `scribe recordings`, which lists the latest, `scribe new`, which makes a project of some,
and `scribe paid-again`, which says what that would pay for a second time."""

import datetime as dt
import json
import sys
from itertools import count
from pathlib import Path

from scribe.common import LOG, Failed, read_json, run_cmd
from scribe.project import STRETCH, clock_of, entry, is_making, read_project, sides_of, title_of, words_file
from scribe.services import DEFAULT
from scribe.share import run_share
from scribe.words import kept, unheard


def new(lines: list[str], place: Path, me: str) -> Path:
    """The project of these recordings, or stretches of them, below place, made unless it is there already."""
    start = {r["id"]: dt.datetime.fromisoformat(r["start"]) for r in every()}
    lines = together(lines, start)
    first = STRETCH.match(lines[0])["id"]
    for n in count(1):
        folder = place.expanduser().resolve() / (first if n == 1 else f"{first}-{n}")
        toml = folder / "project.toml"
        if not toml.exists():
            break
        if read_project(folder).get("recordings") == lines:
            return folder
    folder.mkdir(parents=True, exist_ok=True)
    LOG.move(folder)
    says = {"recordings": lines, **({"me": me} if me else {}), "any_service": True}
    part = folder / "project.toml.part"
    part.write_text("".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in says.items()))
    part.replace(toml)
    return folder


def paid_again(folders: list[Path]) -> float:
    """Seconds these projects had transcribed that a project `new` makes of their recordings would pay for a second time,
    since no transcription of them is kept; each side of a call counted, and what two projects share once."""
    gaps: dict[tuple, list[dict]] = {}
    for folder in (f.expanduser().resolve() for f in folders):
        for e in (side for line in read_project(folder).get("recordings", []) for side in sides_of(entry(line))):
            words = words_file(folder, e.name)
            if not words.exists():
                continue
            a, b = (read_json(words)[k] for k in ("from", "to"))
            known = gaps.setdefault((e.id, e.side), [])
            known += [{"s": lo, "e": hi} for lo, hi in unheard([*kept(e.audio, a, b, DEFAULT, True), *known], a, b)]
    return sum(g["e"] - g["s"] for of in gaps.values() for g in of)


def together(lines: list[str], start: dict[str, dt.datetime]) -> list[str]:
    """The lines as one project lists them, in the order they were made, no moment of a recording twice: one that is there whole
    takes the place of its stretches, and stretches that meet are one."""
    of: dict[str, list] = {}
    for line in lines:
        m = STRETCH.match(line.strip())
        if not m or m["id"] not in start:
            raise Failed(f"no recording {line}; `rec ls` lists them")
        of.setdefault(m["id"], []).append(clock_of(m, start[m["id"]]) if m["a"] else None)
    out = []
    for i, clocks in of.items():
        if None in clocks:
            out.append((start[i], i))
            continue
        runs: list[list[dt.datetime]] = []
        for frm, to in sorted(clocks):
            if runs and frm <= runs[-1][1]:
                runs[-1][1] = max(runs[-1][1], to)
            else:
                runs.append([frm, to])
        out += [(frm, f"{i}#{frm:%H:%M}-{to:%H:%M}") for frm, to in runs]
    return [line for _, line in sorted(out)]


def latest(place: Path, last: int) -> list[dict]:
    """The latest recordings, newest first, each with the projects below place that hold it, the one changed last first."""
    of: dict[str, dict[Path, dict]] = {}
    for toml in sorted(place.expanduser().resolve().glob("*/project.toml"), key=lambda t: t.stat().st_mtime, reverse=True):
        try:
            p = read_project(toml.parent)
        except Failed as exc:
            print(f"scribe: {toml.parent} is left out: {exc}", file=sys.stderr)
            continue
        for line in p.get("recordings", []):
            if m := STRETCH.match(line.strip()):
                of.setdefault(m["id"], {})[toml.parent] = p
    recordings = sorted(every(), key=lambda r: dt.datetime.fromisoformat(r["start"]), reverse=True)[:last]
    links = online({folder for r in recordings for folder in of.get(r["id"], {})})
    return [{"id": r["id"], "start": r["start"], "end": r["end"], "seconds": round(sum(f["seconds"] for f in r["files"]), 3),
             "projects": [became(folder, p, links) for folder, p in of.get(r["id"], {}).items()]} for r in recordings]


def became(folder: Path, p: dict, links: dict[Path, str]) -> dict:
    report = folder / "report.html"
    return {"folder": str(folder), "recordings": p["recordings"], "making": is_making(folder), "title": title_of(folder),
            "report": str(report) if report.exists() else None, "link": links.get(folder)}


def online(folders: set[Path]) -> dict[Path, str]:
    """The link of each folder's report that is online still: a share can have been taken down, or run out, since."""
    shared = {f: read_json(f / "cache" / "share.json") for f in folders if (f / "cache" / "share.json").exists()}
    if not shared:
        return {}
    try:
        shares = json.loads(run_share(["list", "--json"], "listing the shares"))
    except Failed as exc:
        print(f"scribe: no link is listed: {exc}", file=sys.stderr)
        return {}
    now = dt.datetime.now(dt.UTC)
    live = {s["id"] for s in shares if not s.get("expires") or dt.datetime.fromisoformat(s["expires"]) > now}
    return {f: s["url"] for f, s in shared.items() if s.get("id") in live}


def every() -> list[dict]:
    return json.loads(run_cmd(["rec", "ls", "--json"], "listing the recordings"))
