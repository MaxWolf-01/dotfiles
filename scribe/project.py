"""`scribe make`: a project's transcript, notes and page, made from what its project.toml lists.

A project is a folder holding project.toml:

    title = "Hackathon"
    recordings = ["2026-12-18-120659-zephylux", "2026-12-19-011500-phone#01:35-02:25"]
    people = ["max", "alex-ortner", "Jason"]
    want = ["transcript", "clean"]

It lists `recordings` by id, whole or a stretch of clock time, or names the `url` of a talk
whose files are handed over with --audio and --video; never both. `people` are ids of people
known by voice, recognised without asking Claude, or plain names of people expected.
`me` is who the notes are written for, `context` what is known about the recording, `date`,
`language` and `keyterms` what the transcription is told. `want` picks from transcript,
notes, clean, slides and page; without it a project gets transcript, notes and page, and
slides where a video is given.

A project's time is the clock with the gaps taken out: its recordings and stretches are laid
where the clock puts them, time in which none ran is cut, and where two overlap their audio
is mixed. Recordings are found with `rec path`, and nothing else here knows where they are.

Beside project.toml, make writes conversation.json, analysis.json, clean.json, figures.json and
slides/, <folder>.md, analysis.md, clean.md, report.html and audio.opus, and in cache/ what
each step was made from (make.json), the words of each recording and the project's audio.
A step runs when what it is made from changed: the list, the audio, or what the step before
made. A new prompt or model in scribe itself changes nothing until --again names the step;
renaming someone makes nothing again but the page. An output that is there with no record of
what made it, as in a folder made before make, is taken as made from what is there now.
"""

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from scribe import clean as clean_step
from scribe import notes as notes_step
from scribe import people as people_store
from scribe import voices as voices_step
from scribe import words as words_step
from scribe.common import LOG, Failed, Progress, read_json, recording_date, run_cmd, sha256_of, slug, write_json
from scribe.conversation import shape_of, with_surnames
from scribe.page import render_folder


STEPS = ["words", "voices", "clean", "notes", "slides", "page"]
AFTER = {"words": ["voices"], "voices": ["clean", "notes", "page"], "clean": ["page"], "notes": ["page"], "slides": ["page"]}
"""What each step's output is made into."""
FIELDS = {"title", "recordings", "url", "date", "people", "me", "context", "language", "keyterms", "want"}
WANTS = {"transcript", "notes", "clean", "slides", "page"}
STRETCH = re.compile(r"^(?P<id>[^#]+)(?:#(?P<a>\d{1,2}:\d{2})-(?P<b>\d{1,2}:\d{2}))?$")
SLIDES = Path(__file__).resolve().parent / "slides.py"


@dataclass


class Entry:
    """One line of `recordings`: the recording, its audio, and the clock times it is cut to."""

    id: str
    audio: list
    running: bool
    clock: tuple[dt.datetime, dt.datetime] | None = None
    span: tuple[float, float] | None = None
    pieces: list = field(default_factory=list)
    """(clock from, clock to, file, seconds into the file) for every stretch of a file the entry holds."""


def make(folder: Path, again: list[str] = (), audio: Path | None = None, video: Path | None = None, model: str = "opus",
         progress: Progress | None = None) -> Path:
    folder = folder.expanduser().resolve()
    if not (folder / "project.toml").is_file():
        raise Failed(f"{folder} has no project.toml. `scribe make --help` says what one holds.")
    LOG.move(folder)
    (folder / "cache").mkdir(exist_ok=True)
    lock = os.fdopen(os.open(folder / "cache" / "make.lock", os.O_WRONLY | os.O_CREAT), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Failed(f"another scribe make is working on {folder}; this one would only repeat it")
    m = Make(folder, read_project(folder), again, audio, video, model, progress or Progress([]))
    m.run()
    return folder


def read_project(folder: Path) -> dict:
    try:
        p = tomllib.loads((folder / "project.toml").read_text())
    except tomllib.TOMLDecodeError as exc:
        raise Failed(f"{folder / 'project.toml'} is not valid TOML: {exc}")
    unknown = set(p) - FIELDS
    if unknown:
        raise Failed(f"project.toml says {', '.join(sorted(unknown))}, which scribe does not know; it knows {', '.join(sorted(FIELDS))}")
    if bool(p.get("recordings")) == bool(p.get("url")):
        raise Failed("project.toml names `recordings` or a `url`, one of the two")
    if set(p.get("want", [])) - WANTS:
        raise Failed(f"want holds {', '.join(sorted(set(p['want']) - WANTS))}; it can hold {', '.join(sorted(WANTS))}")
    return p


def digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


class Make:
    def __init__(self, folder, project, again, audio, video, model, progress):
        self.folder, self.p, self.model, self.progress = folder, project, model, progress
        self.records_path = folder / "cache" / "make.json"
        self.records = read_json(self.records_path) if self.records_path.exists() else {}
        unknown = set(again) - set(STEPS)
        if unknown:
            raise Failed(f"--again takes {', '.join(STEPS)}, not {', '.join(sorted(unknown))}")
        self.again = set()
        todo = list(again)
        while todo:
            s = todo.pop()
            if s not in self.again:
                self.again.add(s)
                todo += AFTER.get(s, [])
        self.audio_file, self.video_file = audio, video
        if self.p.get("recordings") and (audio or video):
            raise Failed("--audio and --video are for a project with a url; a project of recordings finds its audio with `rec path`")
        self.want = set(self.p.get("want") or ["transcript", "notes", "page", *(["slides"] if video else [])])
        self.ran: list[str] = []

    # ------------------------------------------------------------ bookkeeping

    def step(self, name: str, key: str, outputs: list[Path], work) -> bool:
        """Runs work when the outputs are missing or were made from something else; True when it ran."""
        here = all(p.exists() for p in outputs)
        if name.split()[0] not in self.again and here and self.records.get(name, key) == key:
            if name not in self.records:
                LOG.write(f"{name}: taken as made from what is there now")
                self.record(name, key)
            return False
        self.progress.say(f"{name} ...")
        LOG.write(f"{name}: making")
        work()
        self.ran.append(name)
        self.record(name, key)
        return True

    def record(self, name: str, value) -> None:
        if self.records.get(name) == value:
            return
        self.records[name] = value
        write_json(self.records_path, self.records)

    # ------------------------------------------------------------ the run

    def run(self) -> None:
        words = self.words()
        conv_path = self.folder / "conversation.json"
        audio = self.voice_audio
        key = self.voices_key()
        self.step("voices", key, [conv_path], lambda: self.voices(words, audio()))
        self.keep_people(conv_path, key)
        self.follow_names(conv_path)
        self.follow_project(conv_path)
        conv = read_json(conv_path)
        shape = shape_of(conv)
        if "notes" in self.want:
            self.step("notes", digest(shape, self.p.get("context", ""), self.p.get("me", "")), [self.folder / "analysis.json"],
                      lambda: write_json(self.folder / "analysis.json", notes_step.notes(read_json(conv_path), self.p.get("context", ""), self.model, self.progress)))
        if "clean" in self.want:
            self.step("clean", digest(shape, self.p.get("context", "")), [self.folder / "clean.json"], lambda: self.clean(conv_path))
        if "slides" in self.want:
            self.slides()
        self.opus()
        if self.want & {"transcript", "page"}:
            inputs = [read_json(p) if p.exists() else None for p in (conv_path, self.folder / "analysis.json", self.folder / "figures.json")]
            outs = [self.folder / f"{self.folder.name}.md", self.folder / "report.html", self.folder / "analysis.md"]
            self.step("page", digest(inputs, (self.folder / "audio.opus").exists()), outs, lambda: render_folder(self.folder))
        if "clean" in self.want and (self.folder / "clean.json").exists():
            md = clean_step.markdown(read_json(conv_path), read_json(self.folder / "clean.json"), self.title())
            if not (self.folder / "clean.md").exists() or (self.folder / "clean.md").read_text() != md:
                (self.folder / "clean.md").write_text(md)
        self.progress.say("made " + ", ".join(self.ran) if self.ran else "nothing to make: everything is up to date")

    def voices_key(self) -> str:
        return digest(read_json(self.folder / "cache" / "words.json"), self.p.get("people", []), self.p.get("context", ""), self.known())

    def reckon(self) -> None:
        """After a rename: the conversation as it is now is what its list and the notes are made from."""
        conv = read_json(self.folder / "conversation.json")
        if "voices" in self.records and (self.folder / "cache" / "words.json").exists():
            self.record("voices", self.voices_key())
        for name, extra in (("notes", [self.p.get("me", "")]), ("clean", [])):
            if name in self.records:
                self.record(name, digest(shape_of(conv), self.p.get("context", ""), *extra))

    def title(self) -> str:
        an = self.folder / "analysis.json"
        return (read_json(an)["title"] if an.exists() else "") or self.p.get("title") or self.folder.name

    def known(self) -> list:
        """The people of the list known by voice, with their fingerprints: what voices compares the voices to."""
        out = []
        for x in self.p.get("people", []):
            if (person := people_store.known(x)) and person.get("fingerprint"):
                out.append({"id": person["id"], "fingerprint": person["fingerprint"]})
        return out

    # ------------------------------------------------------------ words

    def words(self) -> Path:
        """cache/words.json: the words of every recording in the list, in the project's time."""
        out = self.folder / "cache" / "words.json"
        if self.p.get("url"):
            entry = self.talk_audio()
            got = self.words_of("talk", entry.audio, False, None)
            merged = {**got, "stretches": []}
        else:
            entries = [self.entry(x) for x in self.p["recordings"]]
            got = [self.words_of(e.id + (f"#{e.clock[0]:%H%M}-{e.clock[1]:%H%M}" if e.clock else ""), e.audio, e.running, e.span) for e in entries]
            merged = self.merge(entries, got)
        if not out.exists() or read_json(out) != merged:
            write_json(out, merged)
        return out

    def words_of(self, name: str, audio: list, running: bool, span) -> dict:
        terms = self.p.get("keyterms", [])
        lang = self.p.get("language", "auto")
        out = self.folder / "cache" / "words" / f"{slug(name, 80)}.json"
        key = digest([a.sha256 for a in audio], span, lang, terms)
        self.step(f"words {name}" if name != "talk" else "words", key, [out], lambda: write_json(out, words_step.transcribe(
            audio, running, span, lang, terms, fresh="words" in self.again, key=fetch_key, progress=self.progress)))
        return read_json(out)

    def talk_audio(self) -> Entry:
        if self.audio_file:
            f = self.audio_file.expanduser().resolve()
            if not f.is_file():
                raise Failed(f"no such file: {f}")
            a = words_step.Audio(f, sha256_of(f), words_step.duration_of(f))
            self.record("audio", {"sha256": a.sha256, "seconds": a.seconds})
            return Entry("talk", [a], False)
        known = self.records.get("audio")
        if not known and (self.folder / "conversation.json").exists():
            meta = read_json(self.folder / "conversation.json")["meta"]
            known = {"sha256": meta["sha256"], "seconds": meta["duration"]}
            self.record("audio", known)
        if not known:
            raise Failed("this project names a url, and its audio was never given: `scribe make PROJECT --audio FILE`")
        return Entry("talk", [words_step.Audio(None, known["sha256"], known["seconds"])], False)

    def entry(self, line: str) -> Entry:
        m = STRETCH.match(line.strip())
        if not m:
            raise Failed(f"{line!r} in recordings is no recording id, nor one with a stretch such as ID#23:35-00:25")
        r = subprocess.run(["rec", "path", m["id"]], capture_output=True, text=True)
        if r.returncode:
            raise Failed(f"rec path {m['id']} failed: {(r.stderr or r.stdout).strip()[-400:]}")
        where = Path(r.stdout.strip())
        audio, running = words_step.inputs([where])
        if not audio:
            raise Failed(f"recording {m['id']} holds no finished audio yet")
        clocks = [(dt.datetime.fromisoformat(a.clock), a) for a in audio]
        clock = span = None
        if m["a"]:
            start = clocks[0][0]
            frm = start.replace(hour=int(m["a"].split(":")[0]), minute=int(m["a"].split(":")[1]), second=0, microsecond=0)
            if frm < start - dt.timedelta(hours=1):
                frm += dt.timedelta(days=1)
            to = frm.replace(hour=int(m["b"].split(":")[0]), minute=int(m["b"].split(":")[1]))
            if to <= frm:
                to += dt.timedelta(days=1)
            clock = (frm, to)
            span = words_step.span_between(audio, frm, to)
        e = Entry(m["id"], audio, running, clock, span)
        for c0, a in clocks:
            c1 = c0 + dt.timedelta(seconds=a.seconds)
            lo, hi = (max(c0, clock[0]), min(c1, clock[1])) if clock else (c0, c1)
            if lo < hi:
                e.pieces.append((lo, hi, a, (lo - c0).total_seconds()))
        return e

    def merge(self, entries: list[Entry], got: list[dict]) -> dict:
        """Every entry's words laid on the clock, the gaps in which none ran cut out."""
        spans = sorted((lo, hi) for e in entries for lo, hi, *_ in e.pieces)
        segments: list[list] = []
        for lo, hi in spans:
            if segments and lo <= segments[-1][1]:
                segments[-1][1] = max(segments[-1][1], hi)
            else:
                segments.append([lo, hi])
        at, stretches = 0.0, []
        for lo, hi in segments:
            stretches.append({"at": round(at, 3), "seconds": round((hi - lo).total_seconds(), 3), "clock": lo.isoformat(timespec="milliseconds")})
            at += (hi - lo).total_seconds()

        words = []
        for n, (e, w) in enumerate(zip(entries, got)):
            for x in w["words"]:
                f = next((a for a in reversed(e.audio) if a.at <= x["start"]), e.audio[0])
                c = dt.datetime.fromisoformat(f.clock) + dt.timedelta(seconds=x["start"] - f.at)
                s = project_time(stretches, c)
                words.append({**x, "start": round(s, 3), "end": round(s + x["end"] - x["start"], 3),
                              **({"speaker_id": f"r{n + 1}:{x.get('speaker_id')}"} if len(entries) > 1 else {})})
        words.sort(key=lambda x: x["start"])
        for st in stretches:
            st["recording"] = next(e.id for e in entries for lo, hi, *_ in e.pieces if lo <= dt.datetime.fromisoformat(st["clock"]) < hi)
        lang = next((w["language"] for w in got if w.get("language")), None)
        return {"audio": [{"file": None, "sha256": digest(*(a.sha256 for e in entries for a in e.audio)), "seconds": round(at, 3), "clock": None}],
                "from": 0.0, "to": round(at, 3), "language": lang, "transcription": got[0]["transcription"] if got else "",
                "words": words, "stretches": stretches}

    # ------------------------------------------------------------ the audio

    def voice_audio(self) -> list:
        """The audio the conversation's times refer to, as the words step's inputs: built for a project of recordings."""
        if self.p.get("url"):
            entry = self.talk_audio()
            if entry.audio[0].path is None:
                raise Failed("this step has to hear the talk, whose audio is gone: give it again with --audio FILE")
            return entry.audio
        flac = self.folder / "cache" / "audio.flac"
        entries = [self.entry(x) for x in self.p["recordings"]]
        stretches = read_json(self.folder / "cache" / "words.json")["stretches"]
        build_audio(entries, stretches, flac)
        return [words_step.Audio(flac, sha256_of(flac), words_step.duration_of(flac))]

    def opus(self) -> None:
        """audio.opus, the audio the page plays, made once from the project's audio."""
        opus = self.folder / "audio.opus"
        key = self.records.get("audio") if self.p.get("url") else read_json(self.folder / "cache" / "words.json")["audio"][0]["sha256"]
        if opus.exists() and self.records.get("opus", key) == key and "page" not in self.again:
            self.records.get("opus") or self.record("opus", key)
            return
        try:
            src = self.voice_audio()[0].path
        except Failed as exc:
            LOG.write(f"audio.opus not made: {exc}")
            return
        part = self.folder / "cache" / "audio.opus.part"
        run_cmd(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-vn", "-ac", "1", "-c:a", "libopus", "-b:a", "24k",
                 "-application", "voip", "-f", "opus", str(part)], "making audio.opus")
        part.replace(opus)
        self.record("opus", key)

    # ------------------------------------------------------------ the steps past words

    def voices(self, words: Path, audio: list) -> None:
        known = [{**people_store.known(x["id"]), "fingerprint": x["fingerprint"]} for x in self.known()]
        names = [x for x in self.p.get("people", []) if not people_store.known(x)]
        names += [people_store.known(x)["name"] for x in self.p.get("people", []) if people_store.known(x)]
        w = read_json(words)
        conv = voices_step.hear(w, audio, known, names, self.p.get("context", ""), self.p.get("me", ""), self.model, self.progress)
        meta = conv["meta"]
        meta["source"] = self.p.get("title") or self.folder.name
        meta["sha256"] = w["audio"][0]["sha256"]
        meta["date"] = str(self.p.get("date") or (w["stretches"][0]["clock"][:10] if w.get("stretches") else recording_date(audio[0].path)))
        if self.p.get("url"):
            meta["url"] = self.p["url"]
        meta["built"] = dt.datetime.now().isoformat(timespec="seconds")
        if w.get("stretches"):
            conv["stretches"] = w["stretches"]
        write_json(self.folder / "conversation.json", conv)
        (self.folder / "cache" / "audio.flac").unlink(missing_ok=True)

    def keep_people(self, conv_path: Path, voices_key: str) -> None:
        """Everyone Claude named is kept by voice, and joins the project's list; the conversation and
        its record are those of the list with them, so the next make finds nothing to do."""
        conv = read_json(conv_path)
        new = []
        for sp in conv["speakers"]:
            if sp.get("named") and sp.get("fingerprint") and not sp.get("person"):
                person = people_store.keep(sp["name"], sp["fingerprint"], f"{self.p.get('title') or self.folder.name} ({self.folder})")
                sp["person"] = person["id"]
                new.append(person["id"])
                LOG.write(f"kept {sp['name']}'s voice as {person['id']}")
        if not new:
            return
        write_json(conv_path, conv)
        add_people(self.folder, new)
        self.p = read_project(self.folder)
        if self.records.get("voices") == voices_key:
            self.record("voices", self.voices_key())
        self.progress.say(f"kept the voices of {', '.join(new)}, who are now on the project's list")

    def follow_project(self, conv_path: Path) -> None:
        """The date, url and reader project.toml gives, in the conversation, without hearing it again."""
        conv = read_json(conv_path)
        me = self.p.get("me", "")
        want = {"date": str(self.p.get("date") or ""), "url": self.p.get("url", ""), "me": (people_store.known(me) or {}).get("name", me) if me else ""}
        meta = {**conv["meta"], **{k: v for k, v in want.items() if v or k != "date"}}
        if not meta.get("url"):
            meta.pop("url", None)
        if meta != conv["meta"]:
            write_json(conv_path, {**conv, "meta": meta})

    def follow_names(self, conv_path: Path) -> None:
        """A known person's name, changed with `scribe people`, shows here too; the notes follow it."""
        conv = read_json(conv_path)
        to = {}
        for sp in conv["speakers"]:
            if sp.get("person") and (person := people_store.known(sp["person"])) and person["name"] != sp["name"]:
                to[sp["name"]] = person["name"]
                sp["name"] = person["name"]
        if not to:
            return
        write_json(conv_path, conv)
        an = self.folder / "analysis.json"
        if an.exists():
            write_json(an, notes_step.fit_notes(notes_step.rename_in_notes(read_json(an), with_surnames(to)), conv))
        LOG.write("names followed: " + ", ".join(f"{a} to {b}" for a, b in to.items()))

    def clean(self, conv_path: Path) -> None:
        out = self.folder / "clean.json"
        before = read_json(out) if out.exists() and "clean" not in self.again else None
        conv = read_json(conv_path)
        try:
            got = clean_step.clean(conv, before, self.p.get("context", ""), self.model, progress=self.progress)
        except Failed:
            got = clean_step.clean(conv, None, self.p.get("context", ""), self.model, progress=self.progress)
        write_json(out, got)

    def slides(self) -> None:
        figures = self.folder / "figures.json"
        if not self.video_file:
            if not figures.exists():
                self.progress.say("slides: no video given, so no slides; `--video FILE` gives one")
            return
        video = self.video_file.expanduser().resolve()
        if not video.is_file():
            raise Failed(f"no such file: {video}")

        def find():
            figures.write_text(subprocess_in(self.folder, [str(SLIDES), str(video), "--out", "slides", "--name", self.folder.name]))

        self.step("slides", sha256_of(video), [figures], find)


def subprocess_in(cwd: Path, cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise Failed(f"finding the slides failed (exit {r.returncode}): {r.stderr.strip()[-800:]}")
    return r.stdout


def fetch_key() -> str:
    """The transcription service's key: from the environment, else through with-secrets."""
    if key := os.environ.get("ELEVENLABS_API_KEY"):
        return key
    if not shutil.which("with-secrets"):
        raise Failed("ELEVENLABS_API_KEY is not set and with-secrets is not on PATH to fetch it")
    key = run_cmd(["with-secrets", "elevenlabs", "printenv", "ELEVENLABS_API_KEY"], "fetching the ElevenLabs key").strip()
    if not key:
        raise Failed("with-secrets elevenlabs gave no ELEVENLABS_API_KEY")
    return key


def add_people(folder: Path, ids: list[str]) -> None:
    """ids appended to project.toml's people, the rest of the file as it was."""
    path = folder / "project.toml"
    text = path.read_text()
    have = tomllib.loads(text).get("people", [])
    line = "people = [" + ", ".join(json.dumps(x, ensure_ascii=False) for x in [*have, *[i for i in ids if i not in have]]) + "]"
    found = re.search(r"^people\s*=\s*\[[^\]]*\]", text, flags=re.M | re.S)
    text = text[: found.start()] + line + text[found.end():] if found else text.rstrip("\n") + "\n" + line + "\n"
    tmp = path.with_name("project.toml.tmp")
    tmp.write_text(text)
    tmp.replace(path)


def project_time(stretches: list[dict], clock: dt.datetime) -> float:
    """Seconds into the project of a clock time, as the stretches lay the clock out."""
    for st in reversed(stretches):
        c = dt.datetime.fromisoformat(st["clock"])
        if clock >= c:
            return st["at"] + min((clock - c).total_seconds(), st["seconds"])
    return 0.0


def build_audio(entries: list[Entry], stretches: list[dict], out: Path, frm: float = 0.0, to: float | None = None) -> None:
    """Seconds frm to `to` of the project's audio, 16 kHz mono FLAC: each entry's files placed where the
    clock puts them, silence where an entry did not run, the entries mixed where they overlap.

    The files of one recording are read as one stream, so they share a format, but recordings
    differ (rec's 48 kHz FLAC, a phone's 44.1 kHz stereo AAC): each is brought to one format
    before they are joined to silence and mixed."""
    total = sum(st["seconds"] for st in stretches)
    to = total if to is None else min(to, total)
    with tempfile.TemporaryDirectory(prefix="scribe-mix-") as tmp:
        inputs, graph, tracks = [], [], []
        for n, e in enumerate(entries):
            runs: list[list] = []  # [project start, project end, [(file, seconds into it, seconds)]]
            for lo, hi, a, off in sorted(e.pieces, key=lambda p: p[0]):
                s, d = project_time(stretches, lo), (hi - lo).total_seconds()
                a0, a1 = max(s, frm), min(s + d, to)
                if a1 <= a0:
                    continue
                off, s, d = off + a0 - s, a0, a1 - a0
                prev = runs[-1] if runs else None
                if prev and abs(prev[1] - s) < 0.001 and off < 0.001 and abs(prev[2][-1][1] + prev[2][-1][2] - prev[2][-1][0].seconds) < 0.001:
                    prev[1] = s + d
                    prev[2].append((a, off, d))
                else:
                    runs.append([s, s + d, [(a, off, d)]])
            parts, at = [], frm
            for s, end, files in runs:
                if s - at > 0.001:
                    graph.append(f"aevalsrc=0:c=mono:s=16000:d={s - at:.6f}[g{n}_{len(parts)}]")
                    parts.append(f"[g{n}_{len(parts)}]")
                k = len(inputs)
                lst = Path(tmp) / f"run-{k}.txt"
                lst.write_text("".join("file '" + str(a.path).replace("'", "'\\''") + "'\n" for a, _, _ in files))
                inputs.append(lst)
                graph.append(f"[{k}:a:0]atrim=start={files[0][1]:.6f}:duration={end - s:.6f},asetpts=N/SR/TB,"
                             f"aresample=16000,aformat=sample_fmts=fltp:channel_layouts=mono[r{k}]")
                parts.append(f"[r{k}]")
                at = end
            if parts:
                graph.append(f"{''.join(parts)}concat=n={len(parts)}:v=0:a=1[t{n}]")
                tracks.append(f"[t{n}]")
        if not tracks:
            raise Failed(f"nothing of the project was recorded between {frm:.1f} and {to:.1f} s")
        graph.append(f"{''.join(tracks)}amix=inputs={len(tracks)}:normalize=0:duration=longest[mix]" if len(tracks) > 1
                     else f"{tracks[0]}anull[mix]")
        run_cmd(["ffmpeg", "-nostdin", "-v", "error", "-y", *(x for f in inputs for x in ("-f", "concat", "-safe", "0", "-i", str(f))), "-filter_complex", ";".join(graph), "-map", "[mix]",
                 "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", "-t", f"{to - frm:.3f}", "-c:a", "flac", str(out)],
                "making the project's audio")
