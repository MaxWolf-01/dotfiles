"""`scribe clips` and `scribe verdicts`: the voices of people known by voice, confirmed by ear.

`clips` writes short audio clips into a folder, each a stretch of one project asking "Is this
<name>?": the stretches a person's fingerprint is made from, and the stretches of any project
that sit nearest the line between that person and another voice. Beside them, .clips.json says
where each comes from. `ratings serve FOLDER --scale swipe` plays them and logs each verdict.

`verdicts` reads that log back. Each verdict goes into the project's verdicts.json, which the
voices step follows: a confirmed stretch is that person's in its project, a rejected one goes into
nobody's fingerprint. Every person a verdict touches has their fingerprint remade from the
stretches it is made from now, which their record lists as its samples:

    {"project": folder, "key": piece key, "a": seconds, "b": seconds, "fingerprint": [256 floats]}

A person made before samples were kept has them worked out the way the voices step chose them, in
the project they were named in, once a verdict touches them.
"""

import json
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from scribe import people as people_store
from scribe.common import Failed, read_json, run_cmd, write_json
from scribe.project import read_verdicts
from scribe.voices import CLEAR, GROUP_FEWEST, MARGIN, SAMPLE_SHORTEST, SAMPLES, SAMPLES_MOST, piece_key, pieces_of, samples, unit

AMBIGUOUS = 3
"""Clips per person of the stretches nearest the line between them and another voice."""
MANIFEST = ".clips.json"
"""Hidden, so that `ratings` shows only the clips."""
RATINGS = "ratings.jsonl"


def clips(out: Path, person_ids: list[str], places: list[Path]) -> list[str]:
    """Writes the clips into out, which must be empty; each line says what one person got."""
    out = out.expanduser().resolve()
    if out.exists() and any(out.iterdir()):
        raise Failed(f"{out} is not empty; clips go into a new folder, after `scribe verdicts` read the last one")
    persons = [p for p in chosen(person_ids) if p.get("fingerprint")]
    everyone = [p for p in people_store.every() if p.get("fingerprint")]
    projects = Projects()
    for place in places:
        projects.find(place.expanduser())
    for p in everyone:
        projects.find(source(p))
        for s in p.get("samples", []):
            projects.find(Path(s["project"]))
    made, said = [], []
    # a stretch a fingerprint is made from is asked about as its own person only
    taken = {(s["project"], s["key"]) for p in everyone for s in base_samples(p, projects)}
    for p in persons:
        unsure = nearest_the_line(p, projects, taken)
        sure = [s for s in base_samples(p, projects) if s["key"] not in read_verdicts(Path(s["project"]))][: SAMPLES_MOST - len(unsure)]
        mine = [{**s, "kind": "clean"} for s in sure] + unsure
        taken |= {(c["project"], c["key"]) for c in unsure}
        for c in mine:
            if not (Path(c["project"]) / "audio.opus").exists():
                continue
            name = f"Is this {p['name'].replace('/', '-')}? {p['id']}, {Path(c['project']).name} at {int(c['a'] // 60)}m{c['a'] % 60:04.1f}s.opus"
            made.append({"file": name, "person": p["id"], "kind": c["kind"], "project": c["project"], "key": c["key"], "a": c["a"], "b": c["b"]})
        n = sum(1 for m in made if m["person"] == p["id"])
        said.append(f"{p['name']} ({p['id']}): {n} clips, {sum(1 for m in made if m['person'] == p['id'] and m['kind'] == 'clean')} of them "
                    "from the fingerprint" + ("" if n else "; nothing left to ask, or the projects it comes from are not here"))
    out.mkdir(parents=True, exist_ok=True)
    for m in made:
        cut(Path(m["project"]) / "audio.opus", m["a"], m["b"], out / m["file"])
    write_json(out / MANIFEST, made)
    return said


def verdicts(folder: Path) -> list[str]:
    """Reads the verdicts `ratings` logged on the clips in folder; each line says what changed."""
    folder = folder.expanduser().resolve()
    if not (folder / MANIFEST).exists():
        raise Failed(f"{folder} holds no clips: `scribe clips` writes them, with {MANIFEST}")
    made = {m["file"]: m for m in read_json(folder / MANIFEST)}
    heard = read_ratings(folder / RATINGS)
    said = []
    by_project: dict[str, dict] = {}
    changed: set[str] = set()
    for path, (rating, note) in heard.items():
        m = made.get(Path(path).name)
        if m is None or rating is None:
            continue
        v = by_project.setdefault(m["project"], read_verdicts(Path(m["project"])))
        entry = {"person": m["person"], "confirmed": rating == 1, "a": m["a"], "b": m["b"], **({"note": note} if note else {})}
        if v.get(m["key"]) != entry:
            v[m["key"]] = entry
            changed.add(m["project"])
    for project in sorted(changed):
        write_json(Path(project) / "verdicts.json", by_project[project])
        said.append(f"{Path(project).name}: `scribe make {project}` hears its voices again by the verdicts")
    projects = Projects()
    for project in {m["project"] for m in made.values()}:
        projects.find(Path(project))
    asked = {m["person"] for path, m in made.items() if heard.get(path, (None,))[0] is not None}
    for p in people_store.every():
        if not p.get("fingerprint") and p["id"] not in asked:
            continue
        line = remake(p, projects, p["id"] in asked)
        if line:
            said.append(line)
    return said or ["nothing changed: every verdict was read before"]


def remake(p: dict, projects: "Projects", asked: bool) -> str:
    """The person's samples with the verdicts applied, their fingerprint remade where that changed them."""
    base = base_samples(p, projects)
    for s in base:
        projects.find(Path(s["project"]))
    kept = [s for s in base if (v := read_verdicts(Path(s["project"])).get(s["key"])) is None or (v["confirmed"] and v["person"] == p["id"])]
    for project in projects.folders():
        for key, v in sorted(read_verdicts(project).items(), key=lambda kv: kv[1]["a"]):
            if v["confirmed"] and v["person"] == p["id"] and not any(s["project"] == str(project) and s["key"] == key for s in kept):
                vec = projects.vector(project, key)
                if vec is not None:
                    kept.append({"project": str(project), "key": key, "a": v["a"], "b": v["b"], "fingerprint": vec})
    if kept == p.get("samples") or (kept == base and not asked):
        return ""
    import numpy as np

    fp = [round(float(x), 5) for x in unit(np.mean([s["fingerprint"] for s in kept], axis=0))] if kept else None
    people_store.write({**p, "samples": kept, "fingerprint": fp})
    dropped = sum(1 for s in base if s not in kept)
    return (f"{p['name']} ({p['id']}): fingerprint remade from {len(kept)} stretches, {dropped} rejected, {len(kept) - len(base) + dropped} added"
            + (", needs more clips" if len(kept) < SAMPLES else ""))


def base_samples(p: dict, projects: "Projects") -> list[dict]:
    """The stretches a person's fingerprint is made from: as their record lists them, else as the voices step chose them where they were named."""
    if "samples" in p:
        return p["samples"]
    folder = source(p)
    got = projects.get(folder)
    if not got:
        return []
    mine = [i for i, o in enumerate(got["owner"]) if got["speakers"].get(o, {}).get("person") == p["id"]]
    return [{"project": str(folder), "key": got["keys"][i], "a": got["pieces"][i]["a"], "b": got["pieces"][i]["b"],
             "fingerprint": [round(float(x), 5) for x in got["vectors"][i]]} for i in samples(mine, got["pieces"], got["vectors"])]


def nearest_the_line(p: dict, projects: "Projects", taken: set) -> list[dict]:
    """The stretches no verdict was given of where this person and the next voice are nearest alike, the person
    being one of the two likest: the other people known by voice, and each project's voices nobody knows.
    A stretch that clearly sounds like one voice, as the voices step reckons it, is never asked about."""
    import numpy as np

    known = {o["id"]: unit(np.array(o["fingerprint"])) for o in people_store.every() if o.get("fingerprint")}
    found = []
    for folder in projects.folders():
        got = projects.get(folder)
        v = read_verdicts(folder)
        voices = dict(known)
        for sid, sp in got["speakers"].items():
            vecs = [x for x, o in zip(got["vectors"], got["owner"]) if o == sid and x is not None]
            if not sp.get("person") and sp.get("kind") == "person" and len(vecs) >= GROUP_FEWEST:
                voices[f"speaker {sid}"] = unit(np.mean(vecs, axis=0))
        names, centres = list(voices), np.array(list(voices.values()))
        if p["id"] not in voices or len(names) < 2:
            continue
        for i, (piece, x) in enumerate(zip(got["pieces"], got["vectors"])):
            key = got["keys"][i]
            if x is None or piece["b"] - piece["a"] < SAMPLE_SHORTEST or key in v or (str(folder), key) in taken:
                continue
            sims = centres @ x
            top = np.argsort(-sims)[:2]
            clear = sims[top[0]] > CLEAR and sims[top[0]] - sims[top[1]] > MARGIN
            if p["id"] in (names[top[0]], names[top[1]]) and not clear:
                found.append((float(sims[top[0]] - sims[top[1]]), {"project": str(folder), "key": key, "a": piece["a"], "b": piece["b"], "kind": "ambiguous"}))
    return [c for _, c in sorted(found, key=lambda t: t[0])[:AMBIGUOUS]]


class Projects:
    """The projects whose voices were heard, each read once: its pieces, their keys, fingerprints and speakers."""

    def __init__(self):
        self.seen: dict[Path, dict | None] = {}

    def find(self, place: Path | None) -> None:
        """A project, or every project in a folder of them."""
        if place is None or not place.is_dir():
            return
        for folder in [place] if (place / "project.toml").exists() else sorted(f for f in place.iterdir() if (f / "project.toml").exists()):
            self.get(folder.resolve())

    def folders(self) -> list[Path]:
        return [f for f, got in self.seen.items() if got]

    def vector(self, folder: Path, key: str) -> list | None:
        got = self.get(folder)
        if not got or key not in got["keys"]:
            return None
        x = got["vectors"][got["keys"].index(key)]
        return None if x is None else [round(float(y), 5) for y in x]

    def get(self, folder: Path | None) -> dict | None:
        if folder is None:
            return None
        folder = folder.resolve()
        if folder not in self.seen:
            self.seen[folder] = self.read(folder)
        return self.seen[folder]

    @staticmethod
    def read(folder: Path) -> dict | None:
        import numpy as np

        conv_path, cache = folder / "conversation.json", folder / "cache" / "voices.json"
        if not (conv_path.exists() and cache.exists()):
            return None
        conv = read_json(conv_path)
        heard = read_json(cache)["pieces"]
        words = conv["words"]
        pieces = pieces_of(words)
        keys = [piece_key(p, words) for p in pieces]
        return {"pieces": pieces, "keys": keys,
                "vectors": [None if heard.get(k) is None else unit(np.array(heard[k], dtype=float)) for k in keys],
                "owner": [Counter(words[k]["spk"] for k in p["words"]).most_common(1)[0][0] for p in pieces],
                "speakers": {sp["id"]: sp for sp in conv["speakers"]}}


def source(p: dict) -> Path | None:
    """The project a person was named in, as their record says."""
    heard = p.get("from", "")
    return Path(heard.removeprefix("named in ")) if heard.startswith("named in ") else None


def chosen(person_ids: list[str]) -> list[dict]:
    if not person_ids:
        return people_store.every()
    out = []
    for pid in person_ids:
        p = people_store.known(pid)
        if not p:
            raise Failed(f"nobody has the id {pid}; `scribe people` lists everyone")
        out.append(p)
    return out


def read_ratings(log: Path) -> dict[str, tuple[int | None, str]]:
    """{clip's path: (its last swipe rating, its last comment)}, as `ratings` logs them."""
    if not log.exists():
        raise Failed(f"{log} does not exist: no clip was rated yet (`ratings serve {log.parent} --scale swipe`)")
    rating: dict[str, int | None] = {}
    note: dict[str, str] = {}
    path: dict[str, str] = {}
    for line in log.read_text().splitlines():
        if not line.strip():
            continue
        x = json.loads(line)
        if x.get("scale") != "swipe":
            continue
        path[x["sha"]] = x["path"]
        if "note" in x:
            note[x["sha"]] = x["note"]
        elif "rating" in x:
            rating[x["sha"]] = x["rating"]
    return {path[sha]: (rating.get(sha), note.get(sha, "")) for sha in path}


def cut(audio: Path, a: float, b: float, to: Path) -> None:
    """Seconds a to b of a project's audio.opus, as an Opus file."""
    if not shutil.which("ffmpeg"):
        raise Failed("ffmpeg is not on PATH; it cuts the clips")
    with tempfile.TemporaryDirectory(prefix="scribe-clip-") as tmp:
        part = Path(tmp) / "clip.opus"
        run_cmd(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(audio), "-c:a", "libopus",
                 "-b:a", "32k", str(part)], f"cutting a clip from {audio}")
        shutil.move(part, to)
