#!/usr/bin/env python3
"""One-off: make every conversation and talk folder that `scribe run` made into a project for `scribe make`.

For each folder given, or each folder below a directory given, that holds cache/source.json:

- writes project.toml, from what cache/source.json recorded the run was asked for
- keeps cache/scribe.json, the transcription paid for, in $XDG_DATA_HOME/scribe/transcriptions/,
  so that `scribe make` finds it instead of paying again
- for a conversation, hands the recording copied into the folder to `rec add`, and leaves the file where it is;
  a talk, one whose source names a url, is a project of that url

and changes nothing else in the folder. A folder that has a project.toml is left alone, so a
second run does nothing. Run `scribe make` on a folder afterwards: it finds everything made
and pays for nothing. Delete this file once the folders are moved over.

    scribe/projects-from-folders.py ~/Documents/library ~/Documents/scribe
    scribe/projects-from-folders.py ~/Documents/scribe/2026-09-20-agent-swarms --from zephylux
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=Path, help="conversation or talk folders, or directories holding them")
    ap.add_argument("--from", dest="machine", default="phone", help="the machine a conversation was recorded on, for rec add (default: phone)")
    args = ap.parse_args()
    folders = []
    for p in args.paths:
        p = p.expanduser().resolve()
        folders += [p] if (p / "cache" / "source.json").exists() else sorted(f.parent.parent for f in p.glob("*/cache/source.json"))
    failed = 0
    for folder in folders:
        try:
            print(f"{folder.name}: {convert(folder, args.machine)}")
        except Exception as exc:  # one folder's trouble leaves the others to go on
            failed += 1
            print(f"{folder.name}: not converted, {exc}", file=sys.stderr)
    sys.exit(1 if failed else 0)


def convert(folder: Path, machine: str) -> str:
    if (folder / "project.toml").exists():
        return "a project already"
    src = json.loads((folder / "cache" / "source.json").read_text())
    keep_transcription(folder, src)
    talk = json.loads((folder / "cache" / "talk.json").read_text()) if (folder / "cache" / "talk.json").exists() else {}
    an = json.loads((folder / "analysis.json").read_text()) if (folder / "analysis.json").exists() else {}
    project = {"title": talk.get("title") or an.get("title") or folder.name}
    if src.get("url"):
        project["url"], project["service"] = src["url"], "elevenlabs"
    else:
        recording = folder / src["name"]
        if not recording.is_file():
            raise RuntimeError(f"its recording, {src['name']}, is not in the folder for rec add to take")
        r = subprocess.run(["rec", "add", str(recording), "--from", machine], capture_output=True, text=True)
        found = re.search(r"\b(\d{4}-\d{2}-\d{2}-\d{6}-\S+?)\b(?: already)?\s*$", r.stdout.strip())
        if r.returncode or not found:
            raise RuntimeError(f"rec add failed: {(r.stderr or r.stdout).strip()[-300:]}")
        project["recordings"] = [found[1]]
    project["date"] = src.get("date") or ""
    for key in ("names", "keyterms", "me", "context"):
        if src.get(key):
            project["people" if key == "names" else key] = src[key]
    if src.get("language", "auto") != "auto":
        project["language"] = src["language"]
    project["want"] = ["transcript", "notes", "page", *(["slides"] if (folder / "figures.json").exists() else [])]
    tmp = folder / "project.toml.part"
    tmp.write_text("".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in project.items() if v))
    tmp.replace(folder / "project.toml")
    return f"a project of {project.get('url') or project['recordings'][0]}"


def keep_transcription(folder: Path, src: dict) -> None:
    """cache/scribe.json in the store, as `scribe words` keeps what it pays for, unless the store has that audio."""
    store = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "scribe" / "transcriptions"
    response = folder / "cache" / "scribe.json"
    if not response.exists() or any(store.glob(f"{src['sha256']}-*.json")):
        return
    request = folder / "cache" / "scribe-request.json"
    paid = request if request.exists() else response
    store.mkdir(parents=True, exist_ok=True)
    record = {"files": [{"sha256": src["sha256"], "seconds": src["duration"]}], "start": 0.0, "end": src["duration"],
              "at": dt.datetime.fromtimestamp(paid.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
              "request": {"model": "ElevenLabs Scribe v2", "headers": {}, "keyterms": src.get("keyterms", []),
                          **(json.loads(request.read_text()) if request.exists() else {})},
              "response": json.loads(response.read_text())}
    part = store / f".{src['sha256']}.part"
    part.write_text(json.dumps(record, ensure_ascii=False))
    part.replace(store / f"{src['sha256']}-0.000-{int(paid.stat().st_mtime * 1000)}.json")


if __name__ == "__main__":
    main()
