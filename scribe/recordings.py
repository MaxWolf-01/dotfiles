"""What became of each recording: `scribe recordings`, which lists the latest, and `scribe new`, which makes a project of some."""

import datetime as dt
import json
import sys
from pathlib import Path

from scribe.common import LOG, Failed, read_json, run_cmd
from scribe.project import STRETCH, is_making, read_project, title_of
from scribe.share import run_share


def new(ids: list[str], place: Path, me: str) -> Path:
    """The project of these recordings below place, made unless it is there already."""
    start = {r["id"]: r["start"] for r in every()}
    if missing := [i for i in ids if i not in start]:
        raise Failed(f"no recording {', '.join(missing)}; `rec ls` lists them")
    ids = sorted(set(ids), key=lambda i: dt.datetime.fromisoformat(start[i]))
    folder = place.expanduser().resolve() / ids[0]
    toml = folder / "project.toml"
    if toml.exists():
        if (has := read_project(folder).get("recordings")) != ids:
            raise Failed(f"{toml} exists already and lists {', '.join(has or ['no recordings'])}. Edit its `recordings` and run `scribe make {folder}`.")
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    LOG.move(folder)
    says = {"recordings": ids, **({"me": me} if me else {})}
    part = folder / "project.toml.part"
    part.write_text("".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in says.items()))
    part.replace(toml)
    return folder


def latest(place: Path, last: int) -> list[dict]:
    """The latest recordings, newest first, each with the project below place that holds it."""
    of: dict[str, tuple[Path, dict]] = {}
    for toml in sorted(place.expanduser().resolve().glob("*/project.toml"), key=lambda t: t.stat().st_mtime):
        try:
            p = read_project(toml.parent)
        except Failed as exc:
            print(f"scribe: {toml.parent} is left out: {exc}", file=sys.stderr)
            continue
        of |= {m["id"]: (toml.parent, p) for line in p.get("recordings", []) if (m := STRETCH.match(line.strip()))}
    recordings = sorted(every(), key=lambda r: dt.datetime.fromisoformat(r["start"]), reverse=True)[:last]
    links = online({of[r["id"]][0] for r in recordings if r["id"] in of})
    return [{"id": r["id"], "start": r["start"], "end": r["end"], "seconds": round(sum(f["seconds"] for f in r["files"]), 3),
             "project": became(*of[r["id"]], links) if r["id"] in of else None} for r in recordings]


def became(folder: Path, p: dict, links: dict[Path, str]) -> dict:
    report = folder / "report.html"
    return {"folder": str(folder), "recordings": p["recordings"], "making": is_making(folder),
            "title": title_of(folder),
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


def spoken_length(seconds: float) -> str:
    m = round(seconds / 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"
