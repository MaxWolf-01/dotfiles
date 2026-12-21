"""The people `scribe` knows by voice: one file each in $XDG_DATA_HOME/scribe/people/<id>.json.

    {"id": "alex-ortner", "name": "Alex", "fingerprint": [256 floats], "from": "where it was heard first", "made": "ISO 8601",
     "samples": [the stretches the fingerprint is made from, once a verdict by ear touched it (`scribe/ear.py`)]}

The id is never reused and never overwritten; the name is what every page shows, so two people
called Alex are two ids with one name. A person without a fingerprint is only a name.
"""

import datetime as dt
import json
import os
from pathlib import Path

from scribe.common import Failed, data_dir, read_json, slug, write_json


def folder() -> Path:
    return data_dir() / "people"


def known(person_id: str) -> dict | None:
    p = folder() / f"{person_id}.json"
    return read_json(p) if p.exists() else None


def every() -> list[dict]:
    return [read_json(p) for p in sorted(folder().glob("*.json"))] if folder().is_dir() else []


def keep(name: str, fingerprint: list[float] | None, heard: str, person_id: str = "") -> dict:
    """A new person, under the id given or the first free one made from the name: alex, alex-2, ..."""
    folder().mkdir(parents=True, exist_ok=True)
    base = person_id or slug(name, 40)
    for n in range(1, 1000):
        pid = base if n == 1 else f"{base}-{n}"
        record = {"id": pid, "name": name, "fingerprint": fingerprint, "from": heard,
                  "made": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
        try:
            fd = os.open(folder() / f"{pid}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        except FileExistsError:
            if person_id:
                raise Failed(f"a person {person_id} exists already; `scribe people` lists everyone")
            continue
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(record, ensure_ascii=False))
        return record
    raise Failed(f"no free id for {name}")


def rename(person_id: str, name: str) -> dict:
    record = known(person_id)
    if not record:
        raise Failed(f"nobody has the id {person_id}; `scribe people` lists everyone")
    record["name"] = name
    write(record)
    return record


def write(record: dict) -> None:
    write_json(folder() / f"{record['id']}.json", record)
