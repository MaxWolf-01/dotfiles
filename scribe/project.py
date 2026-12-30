"""`scribe make`: a project's transcript, notes and page, made from what its project.toml lists.

A project is a folder holding project.toml:

    title = "Hackathon"
    recordings = ["2026-12-18-120659-zephylux", "2026-12-19-011500-phone#01:35-02:25"]
    people = ["max", "alex-ortner", "Jason"]
    want = ["transcript", "clean"]

It lists `recordings` by id, whole or a stretch of clock time, or names the `url` of a talk
whose files are handed over with --audio and --video; never both. `people` is who is expected,
by the id of someone known by voice or by a plain name, for Claude to name the voices by.
Every voice is compared with everyone known by voice, listed or not; someone becoming known
remakes nothing until --again voices.
`me` is who the notes are written for, `context` what is known about the recording, `date`,
`language` and `keyterms` what the transcription is told. `service` is who transcribes, elevenlabs
or mai; without it, mai. `any_service` = true takes over what another service heard already, and has only
the rest transcribed. `want` picks from transcript, notes, clean, slides and page;
without it a project gets transcript, notes and page, and slides where a video is given.

A project's time is the clock with the gaps taken out: its recordings and stretches are laid
where the clock puts them, time in which none ran is cut, and where two overlap their audio
is mixed. A recording that took the computer's sound too has its two sides transcribed apart, each paid
for by the hour: every word of the microphone's is `me`'s, and the voices of the computer's side are told apart
like any others. Recordings are found with `rec path`, and nothing else here knows where they are.

Beside project.toml, make writes conversation.json, analysis.json, clean.json, figures.json and
slides/, <folder>.md, analysis.md, clean.md, report.html and audio.opus, and in cache/ what
each step was made from (make.json), the words of each recording and the voices' fingerprints.
verdicts.json, beside project.toml, is what was said by ear of single stretches (`scribe verdicts`);
the voices step follows it, and hears the voices again when it changes.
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
import shlex
import subprocess
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from scribe import clean as clean_step
from scribe import notes as notes_step
from scribe import people as people_store
from scribe import voices as voices_step
from scribe import words as words_step
from scribe.common import LOG, Failed, Progress, encode, hms, read_json, recording_date, run_cmd, sha256_of, slug, write_json
from scribe.conversation import by_utterance, labels, people, shape_of, with_surnames
from scribe.page import render_folder
from scribe.sides import MICROPHONE
from scribe.services import DEFAULT, UNNAMED, fetch_secrets, service


STEPS = ["words", "voices", "clean", "notes", "slides", "page"]
AFTER = {"words": ["voices"], "voices": ["clean", "notes", "page"], "clean": ["page"], "notes": ["page"], "slides": ["page"]}
"""What each step's output is made into."""
FIELDS = {"title", "recordings", "url", "date", "people", "me", "context", "language", "keyterms", "service", "any_service", "want"}
WANTS = {"transcript", "notes", "clean", "slides", "page"}
STRETCH = re.compile(r"^(?P<id>[^#]+)(?:#(?P<a>\d{1,2}:\d{2})-(?P<b>\d{1,2}:\d{2}))?$")
SLIDES = Path(__file__).resolve().parent / "slides.py"


@dataclass


class Entry:
    """One line of `recordings`, or one side of it: the recording, its audio, and the clock times it is cut to."""

    id: str
    audio: list
    running: bool
    clock: tuple[dt.datetime, dt.datetime] | None = None
    span: tuple[float, float] | None = None
    pieces: list = field(default_factory=list)
    """(clock from, clock to, file, seconds into the file) for every stretch of a file the entry holds."""
    side: str | None = None
    """Which channel its audio is, in a recording that took the computer's sound too."""

    @property
    def name(self) -> str:
        return self.id + (f"#{self.clock[0]:%H%M}-{self.clock[1]:%H%M}" if self.clock else "") + (f" {self.side}" if self.side else "")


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
    if "NOTIFY_SOCKET" in os.environ:  # in_background's systemd-run waits for this
        subprocess.run(["systemd-notify", "--ready"])
        del os.environ["NOTIFY_SOCKET"]
    m = Make(folder, read_project(folder), again, audio, video, model, progress or Progress())
    m.run()
    return folder


def title_of(folder: Path) -> str | None:
    """The title the notes give, else project.toml's."""
    notes = folder / "analysis.json"
    return (read_json(notes).get("title") if notes.exists() else None) or read_project(folder).get("title")


def is_making(folder: Path) -> bool:
    """Whether a make runs on the folder. Read from the kernel's list, since trying the lock would hold it for a
    moment and turn away a make that starts then. By inode alone: btrfs shows another device there than stat does."""
    try:
        inode = str((folder / "cache" / "make.lock").stat().st_ino)
    except FileNotFoundError:
        return False
    locks = (line.split() for line in Path("/proc/locks").read_text().splitlines())
    return any(f[1] == "FLOCK" and f[5].rsplit(":", 1)[1] == inode for f in locks)


def in_background(folder: Path, command: list[str]) -> str:
    """Starts command, a make of the folder, as a systemd user unit, and returns the unit's name once the make holds its lock."""
    folder = folder.expanduser().resolve()
    if not (folder / "project.toml").is_file():
        raise Failed(f"{folder} has no project.toml. `scribe make --help` says what one holds.")
    read_project(folder)
    if is_making(folder):
        raise Failed(f"another scribe make is working on {folder}")
    unit = f"scribe-make-{slug(folder.name, 80)}"
    # The user manager's own environment lacks what the shell adds; what the notes' `claude` logs in with is in nix/home/claude-token.sh.
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "XDG_DATA_HOME")} | {"CLAUDE_ACCOUNT_SWITCH": "ignore"}
    run_cmd(["systemd-run", "--user", "--collect", "--quiet", "--same-dir", "--expand-environment=no", f"--unit={unit}", f"--description=scribe make {folder.name}",
             "--service-type=notify", "--property=NotifyAccess=all", "--property=TimeoutStartSec=infinity",
             *(f"--setenv={k}={v}" for k, v in env.items()), "--", *command],
            f"starting the make (journalctl --user -u {unit} has its output)")
    return unit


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
    service(p.get("service", DEFAULT))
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

    def step(self, name: str, key: str, outputs: list[Path], work: Callable[[], str]) -> bool:
        """Runs work, which says what came of it, when the outputs are missing or were made from something else; True when it ran."""
        here = all(p.exists() for p in outputs)
        if name.split()[0] not in self.again and here and self.records.get(name, key) == key:
            if name not in self.records:
                LOG.write(f"{name}: taken as made from what is there now")
                self.record(name, key)
            self.progress.unchanged(name)
            return False
        LOG.write(f"{name}: making")
        with self.progress.step(name, self.to_come(name.split()[0])):
            self.progress.outcome = work()
        self.ran.append(name)
        self.record(name, key)
        return True

    def to_come(self, name: str) -> list[str]:
        """The steps after this one whose output is not there yet, so they are sure to run."""
        makes = {"voices": "conversation.json", "clean": "clean.json", "notes": "analysis.json", "slides": "figures.json", "page": "report.html"}
        wanted = {"voices", *(self.want & {"clean", "notes"}), *({"slides"} if "slides" in self.want and self.video_file else ()),
                  *({"page"} if self.want & {"transcript", "page"} else ())}
        order = ["words", "voices", "notes", "clean", "slides", "page"]
        return [s for s in order[order.index(name) + 1 :] if s in wanted and not (self.folder / makes[s]).exists()]

    def record(self, name: str, value) -> None:
        if self.records.get(name) == value:
            return
        self.records[name] = value
        write_json(self.records_path, self.records)

    # ------------------------------------------------------------ the run

    def run(self) -> None:
        words = self.words()
        conv_path = self.folder / "conversation.json"
        self.step("voices", self.voices_key(), [conv_path], lambda: self.voices(words))
        self.follow_names(conv_path)
        self.follow_project(conv_path)
        conv = read_json(conv_path)
        shape = shape_of(conv)
        if "notes" in self.want:
            self.step("notes", digest(shape, self.p.get("context", ""), self.p.get("me", "")), [self.folder / "analysis.json"],
                      lambda: self.notes(conv_path))
        if "clean" in self.want:
            going_on = self.going_on()
            self.step("clean", digest(shape, self.p.get("context", ""), going_on), [self.folder / "clean.json"], lambda: self.clean(conv_path, going_on))
        if "slides" in self.want:
            self.slides()
        self.opus()
        if self.want & {"transcript", "page"}:
            inputs = [read_json(p) if p.exists() else None for p in (conv_path, self.folder / "analysis.json", self.folder / "figures.json")]
            outs = [self.folder / f"{self.folder.name}.md", self.folder / "report.html", self.folder / "analysis.md"]
            self.step("page", digest(inputs, (self.folder / "audio.opus").exists()), outs, lambda: self.page())
        if "clean" in self.want and (self.folder / "clean.json").exists():
            md = clean_step.markdown(read_json(conv_path), read_json(self.folder / "clean.json"), self.title())
            if not (self.folder / "clean.md").exists() or (self.folder / "clean.md").read_text() != md:
                (self.folder / "clean.md").write_text(md)
        if not self.ran:
            self.progress.say(f"{chr(10) + '    ' if self.progress.live else ''}nothing to make: everything is up to date")
        elif not self.progress.live:  # a terminal shows each step's own line
            self.progress.say("made " + ", ".join(self.ran))

    def voices_key(self) -> str:
        v, words = read_verdicts(self.folder), read_json(self.folder / "cache" / "words.json")
        two_sided = any(w.get("speaker_id") == MICROPHONE for w in words["words"])
        return digest(words, self.p.get("people", []), self.p.get("context", ""),
                      *([v] if v else []), *([self.p.get("me", "")] if two_sided else []))  # what is absent leaves the key as it was before there was such a thing

    def reckon(self) -> None:
        """After a rename: the conversation as it is now is what the notes and the clean-up are made from."""
        conv = read_json(self.folder / "conversation.json")
        for name, extra in (("notes", [self.p.get("me", "")]), ("clean", [self.going_on()])):
            if name in self.records:
                self.record(name, digest(shape_of(conv), self.p.get("context", ""), *extra))

    def title(self) -> str:
        return title_of(self.folder) or self.folder.name

    # ------------------------------------------------------------ words

    def words(self) -> Path:
        """cache/words.json: the words of every recording in the list, in the project's time."""
        out = self.folder / "cache" / "words.json"
        if self.p.get("url"):
            entry = self.talk_audio()
            got = self.words_of("talk", entry.audio, False, None)
            merged = {**got, "stretches": []}
        else:
            entries = self.entries()
            got = [self.words_of(e.name, e.audio, e.running, e.span) for e in entries]
            merged = self.merge(entries, got)
        if not out.exists() or read_json(out) != merged:
            write_json(out, merged)
        return out

    def words_of(self, name: str, audio: list, running: bool, span) -> dict:
        terms = self.p.get("keyterms", [])
        lang = self.p.get("language", "auto")
        by = self.p.get("service", DEFAULT)
        out = words_file(self.folder, name)
        others = self.p.get("any_service", False)
        key = digest([a.sha256 for a in audio], span, lang, terms, running, *([by] if by != UNNAMED else []), *(["any"] if others else []))

        def transcribe() -> str:
            got = words_step.transcribe(audio, running, span, lang, terms, fresh="words" in self.again, secrets=fetch_secrets, progress=self.progress, by=by, any_service=others)
            write_json(out, got)
            return f"{sum(w['type'] == 'word' for w in got['words']):,} words in {hms(got['to'] - got['from'])}"

        self.step(f"words {name}" if name != "talk" else "words", key, [out], transcribe)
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

    def going_on(self) -> bool:
        """Whether a recording of the list still runs."""
        return bool(self.p.get("recordings")) and any(e.running for e in self.entries())

    def entries(self) -> list[Entry]:
        if not hasattr(self, "_entries"):
            self._entries = [e for x in self.p["recordings"] for e in sides_of(entry(x))]
        return self._entries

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

        spoken = []
        for n, (e, w) in enumerate(zip(entries, got)):
            words = []
            for x in w["words"]:
                f = next((a for a in reversed(e.audio) if a.at <= x["start"]), e.audio[0])
                c = dt.datetime.fromisoformat(f.clock) + dt.timedelta(seconds=x["start"] - f.at)
                s = project_time(stretches, c)
                words.append({**x, "start": round(s, 3), "end": round(s + x["end"] - x["start"], 3),
                              **({"speaker_id": MICROPHONE} if e.side == MICROPHONE else
                                 {"speaker_id": f"r{n + 1}:{x.get('speaker_id')}"} if len(entries) > 1 else {})})
            spoken.append(words)
        words = by_utterance(spoken) if any(e.side for e in entries) else sorted((x for one in spoken for x in one), key=lambda x: x["start"])
        for st in stretches:
            st["recording"] = next(e.id for e in entries for lo, hi, *_ in e.pieces if lo <= dt.datetime.fromisoformat(st["clock"]) < hi)
        lang = next((w["language"] for w in got if w.get("language")), None)
        # Without any_service only the first recording's is named: another text would have the voices heard again in projects made before.
        named = got if self.p.get("any_service") else got[:1]
        models = dict.fromkeys(m for w in named for m in w["transcription"].split(", "))
        return {"audio": [{"file": None, "sha256": digest(*(a.sha256 for e in entries for a in e.audio)), "seconds": round(at, 3), "clock": None}],
                "from": 0.0, "to": round(at, 3), "language": lang, "transcription": ", ".join(models),
                "words": words, "stretches": stretches}

    # ------------------------------------------------------------ the audio

    def talk_file(self) -> list:
        """A talk's audio, which a step that hears it needs."""
        audio = self.talk_audio().audio
        if audio[0].path is None:
            raise Failed("this step has to hear the talk, whose audio is gone: give it again with --audio FILE")
        return audio

    def cut(self, a: float, b: float, to: Path, microphone: bool) -> None:
        """Seconds a to b of the audio the conversation's times refer to, as 16 kHz mono WAV at `to`: of the
        microphone's side of calls, or of everything else."""
        if self.p.get("url"):
            words_step.pcm(self.talk_file(), a, b, to, fmt="wav")
        else:
            build_audio([e for e in self.entries() if (e.side == MICROPHONE) == microphone],
                        read_json(self.folder / "cache" / "words.json")["stretches"], to, a, b)

    def opus(self) -> None:
        """audio.opus, the audio the page plays, made once from the project's audio."""
        opus = self.folder / "audio.opus"
        key = self.records.get("audio") if self.p.get("url") else read_json(self.folder / "cache" / "words.json")["audio"][0]["sha256"]
        if opus.exists() and self.records.get("opus", key) == key and "page" not in self.again:
            self.records.get("opus") or self.record("opus", key)
            return
        if opus.exists() and self.going_on() and "page" not in self.again:  # made from the whole project, so once it has ended
            LOG.write("audio.opus kept as it is until the recording ends")
            return
        part = self.folder / "cache" / "audio.opus.part"
        with self.progress.step("audio", self.to_come("slides")), tempfile.TemporaryDirectory(prefix="scribe-opus-") as tmp:
            try:
                if self.p.get("url"):
                    src = self.talk_file()[0].path
                else:
                    src = Path(tmp) / "audio.flac"
                    build_audio(self.entries(), read_json(self.folder / "cache" / "words.json")["stretches"], src)
            except Failed as exc:
                LOG.write(f"audio.opus not made: {exc}")
                self.progress.outcome = "none, so the page has no player"
                return
            encode(src, part, 24, "compressing it for the page", self.progress)
            self.progress.outcome = f"{part.stat().st_size / 1e6:.1f} MB"
        part.replace(opus)
        self.record("opus", key)

    # ------------------------------------------------------------ the steps past words

    def notes(self, conv_path: Path) -> str:
        got = notes_step.notes(read_json(conv_path), self.p.get("context", ""), self.model, self.progress)
        write_json(self.folder / "analysis.json", got)
        return f"{counted(got['chapters'], 'chapter')}, {counted(got['quotes'], 'quote')}, {counted(got['mentions'], 'mention')}"

    def page(self) -> str:
        render_folder(self.folder)
        return "report.html"

    def voices(self, words: Path) -> str:
        """conversation.json, the voices heard before not heard again and their names kept, unless --again voices."""
        names = [(people_store.known(x) or {"name": x})["name"] for x in self.p.get("people", [])]
        w = read_json(words)
        conv_path = self.folder / "conversation.json"
        before = read_json(conv_path) if conv_path.exists() and "voices" not in self.again else None
        cache = self.folder / "cache" / "voices.json"
        layout = digest(self.records.get("audio"), [(st["at"], st["clock"]) for st in w.get("stretches", [])])
        heard = read_json(cache)["pieces"] if cache.exists() and read_json(cache)["layout"] == layout else {}
        conv = voices_step.hear(w, self.cut, people_store.every(), names, self.p.get("context", ""), self.p.get("me", ""), self.model, self.progress,
                                before, heard, read_verdicts(self.folder))
        write_json(cache, {"layout": layout, "pieces": heard})
        meta = conv["meta"]
        meta["source"] = self.p.get("title") or self.folder.name
        meta["sha256"] = w["audio"][0]["sha256"]
        meta["date"] = str(self.p.get("date") or (w["stretches"][0]["clock"][:10] if w.get("stretches") else recording_date(self.talk_file()[0].path)))
        if self.p.get("url"):
            meta["url"] = self.p["url"]
        meta["built"] = dt.datetime.now().isoformat(timespec="seconds")
        if w.get("stretches"):
            conv["stretches"] = w["stretches"]
        write_json(self.folder / "conversation.json", conv)
        return counted(people(conv), "speaker")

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
        before = labels(conv["speakers"])
        for sp in conv["speakers"]:
            if sp.get("person") and (person := people_store.known(sp["person"])):
                sp["name"] = person["name"]
        now = labels(conv["speakers"])
        to = {before[i]: now[i] for i in now if before[i] != now[i]}
        if not to:
            return
        write_json(conv_path, conv)
        an = self.folder / "analysis.json"
        if an.exists():
            write_json(an, notes_step.fit_notes(notes_step.rename_in_notes(read_json(an), with_surnames(to)), conv))
        LOG.write("names followed: " + ", ".join(f"{a} to {b}" for a, b in to.items()))

    def clean(self, conv_path: Path, going_on: bool) -> str:
        out = self.folder / "clean.json"
        before = read_json(out) if out.exists() and "clean" not in self.again else None
        got = clean_step.clean(read_json(conv_path), before, self.p.get("context", ""), self.model, progress=self.progress, going_on=going_on)
        write_json(out, got)
        return counted(got["turns"], "turn")

    def slides(self) -> None:
        figures = self.folder / "figures.json"
        if not self.video_file:
            if not figures.exists():
                self.progress.say("slides: no video given, so no slides; `--video FILE` gives one")
            return
        video = self.video_file.expanduser().resolve()
        if not video.is_file():
            raise Failed(f"no such file: {video}")

        def find() -> str:
            self.progress.doing("looking through the video for slides")
            found = subprocess_in(self.folder, [str(SLIDES), str(video), "--out", "slides", "--name", self.folder.name])
            figures.write_text(found)
            return counted({f["file"] for f in json.loads(found)}, "slide")

        self.step("slides", sha256_of(video), [figures], find)


def counted(things, name: str) -> str:
    return f"{len(things):,} {name}{'' if len(things) == 1 else 's'}"


def who(folder: Path) -> list[tuple[str, str, str | None]]:
    """Who is heard in a project, by what is left to do about each: what that is, the names, the command that does it."""
    folder = folder.expanduser().resolve()
    conv = read_json(folder / "conversation.json")
    label = labels(conv["speakers"])
    talk = read_project(folder).get("url")  # its speakers are never kept by voice, so there is nothing to confirm
    known_names = {sp["name"] for sp in conv["speakers"] if sp.get("person")}
    of: dict[str, list[str]] = {}
    for sp in people(conv):
        if sp.get("person"):
            of.setdefault("known", []).append(f"{sp['name']} ({sp['person']})")
            continue
        group = ("guests" if sp.get("role") or re.fullmatch(r"Guest \d+", sp["name"]) else
                 "talk" if talk else "unlike" if sp["name"] in known_names else
                 "waiting" if sp.get("fingerprint") else "brief" if was_heard(folder) else "unheard")
        of.setdefault(group, []).append(label[sp["id"]])
    rename = f"scribe rename {shlex.quote(str(folder))}"
    name_one = lambda group: f"{rename} {shlex.quote(of[group][0] + '=NAME')}"  # noqa: E731
    says = {
        "known": ("known by voice", None),
        "waiting": ("named by Claude, waiting to be confirmed", lambda g: f"{rename} {shlex.join(of[g])}"),
        "unlike": ("named by Claude after someone known by voice whom they sound unlike", name_one),
        "talk": ("named", None),
        "brief": ("named, heard too little to be known by voice", None),
        "unheard": ("named before voices were compared", lambda g: f"scribe make {shlex.quote(str(folder))} --again voices"),
        "guests": ("guests nobody named", name_one),
    }
    return [(what, ", ".join(of[g]), command(g) if command else None) for g, (what, command) in says.items() if g in of]


def read_verdicts(folder: Path) -> dict:
    """{piece key: {"person", "confirmed", "a", "b", "note"}}: what max said by ear of a stretch of the project."""
    p = folder / "verdicts.json"
    return read_json(p) if p.exists() else {}


def was_heard(folder: Path) -> bool:
    """Whether the voices were ever fingerprinted; in a folder from before `scribe make` they were not."""
    return (folder / "cache" / "voices.json").exists()


def subprocess_in(cwd: Path, cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise Failed(f"finding the slides failed (exit {r.returncode}): {r.stderr.strip()[-800:]}")
    return r.stdout


def words_file(folder: Path, name: str) -> Path:
    """Where a project keeps the words of its entry of this name."""
    return folder / "cache" / "words" / f"{slug(name, 80)}.json"


def entry(line: str) -> Entry:
    """What a line of `recordings` names."""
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
        clock = clock_of(m, clocks[0][0])
        span = words_step.span_between(audio, *clock)
    e = Entry(m["id"], audio, running, clock, span)
    for c0, a in clocks:
        c1 = c0 + dt.timedelta(seconds=a.seconds)
        lo, hi = (max(c0, clock[0]), min(c1, clock[1])) if clock else (c0, c1)
        if lo < hi:
            e.pieces.append((lo, hi, a, (lo - c0).total_seconds()))
    return e


def clock_of(m: re.Match, start: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """The clock times of a line's stretch, in a recording that began at start."""
    (h0, m0), (h1, m1) = (map(int, m[k].split(":")) for k in "ab")
    frm = start.replace(hour=h0, minute=m0, second=0, microsecond=0)
    if frm < start - dt.timedelta(hours=1):
        frm += dt.timedelta(days=1)
    to = frm.replace(hour=h1, minute=m1)
    return frm, to if to > frm else to + dt.timedelta(days=1)


def sides_of(entry: Entry) -> list[Entry]:
    """The entry, or where its recording took the computer's sound too, one entry for each side."""
    channels = read_json(entry.audio[0].path.parent / "recording.json").get("channels", [])
    return [replace(entry, side=side, audio=[replace(a, channel=n) for a in entry.audio],
                    pieces=[(lo, hi, replace(a, channel=n), off) for lo, hi, a, off in entry.pieces])
            for n, side in enumerate(channels)] or [entry]


def project_time(stretches: list[dict], clock: dt.datetime) -> float:
    """Seconds into the project of a clock time, as the stretches lay the clock out."""
    for st in reversed(stretches):
        c = dt.datetime.fromisoformat(st["clock"])
        if clock >= c:
            return st["at"] + min((clock - c).total_seconds(), st["seconds"])
    return 0.0


def build_audio(entries: list[Entry], stretches: list[dict], out: Path, frm: float = 0.0, to: float | None = None) -> None:
    """Seconds frm to `to` of the project's audio, 16 kHz mono, FLAC or WAV by out's suffix: each entry's files placed where the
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
                             f"{'' if e.audio[0].channel is None else words_step.only(e.audio[0].channel) + ','}aresample=16000,aformat=sample_fmts=fltp:channel_layouts=mono[r{k}]")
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
                 "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", "-t", f"{to - frm:.3f}", "-c:a", "flac" if out.suffix == ".flac" else "pcm_s16le", str(out)],
                "making the project's audio")
