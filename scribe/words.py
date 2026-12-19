"""`scribe words`: audio into words with times, as the transcription service heard them.

Every response paid for is kept in $XDG_DATA_HOME/scribe/transcriptions/, one file per
request, named by the audio it covers:

    {"files": [{"sha256", "seconds"}], "start": float, "end": float,
     "at": "ISO 8601", "request": {"model", ...}, "response": {...}}

`files` is the run of audio files the request's audio was cut from, by their content;
`start` and `end` are seconds from the start of the first of them. Audio is found again by
those hashes, wherever it is kept and under whatever name, so no second of it is sent twice.
A piece of a recording that still runs ends at a quiet moment, never inside a word.
"""

import datetime as dt
import io
import json
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from scribe.common import LOG, Failed, Progress, data_dir, duration_of, hms, in_background, read_json, run_cmd, sha256_of, write_json


SCRIBE_URL = os.environ.get("SCRIBE_API_URL") or "https://api.elevenlabs.io/v1/speech-to-text"
"""Where the transcription request goes; $SCRIBE_API_URL points it, and the account queries beside it, at a test server."""
MODEL_ID = "scribe_v3"
MODEL = "ElevenLabs Scribe v3"
RATE = 16000
SHORTEST = 1.0
"""Seconds: less audio than this is not worth a request; the next run sends it with what follows."""
QUIET_WITHIN = 10.0
"""Seconds before the end of a running recording in which a piece looks for its quiet end."""


@dataclass


class Audio:
    """One audio file of the input, in order: what it holds, and the clock time it starts at where a recording says."""

    path: Path | None
    sha256: str
    seconds: float
    clock: str | None = None
    at: float = 0.0
    """Seconds of the input before this file."""


def store() -> Path:
    return data_dir() / "transcriptions"


def inputs(paths: list[Path]) -> tuple[list[Audio], bool]:
    """The audio files the paths hold, in order, and whether the last is a recording still running.
    A path is an audio file, or a recording's folder, whose recording.json lists its finished files."""
    out, running = [], False
    for p in paths:
        p = p.expanduser().resolve()
        if (p / "recording.json").is_file():
            rec = read_json(p / "recording.json")
            out += [Audio(p / f["file"], sha256_of(p / f["file"]), f["seconds"], f["start"]) for f in rec["files"]]
            running = rec.get("end") is None
        elif p.is_file():
            out.append(Audio(p, sha256_of(p), duration_of(p)))
            running = False
        else:
            raise Failed(f"{p} is neither an audio file nor a recording's folder (one holding recording.json). `rec path ID` prints a recording's folder.")
    at = 0.0
    for a in out:
        a.at, at = at, at + a.seconds
    return out, running


def span_between(audio: list[Audio], start: dt.datetime, end: dt.datetime) -> tuple[float, float]:
    """The seconds of the input that were recorded between two clock times."""
    if any(a.clock is None for a in audio):
        raise Failed("a stretch in clock time needs a recording's folder, whose files say when they were recorded")
    a = b = None
    for f in audio:
        s = dt.datetime.fromisoformat(f.clock)
        lo, hi = max(start, s), min(end, s + dt.timedelta(seconds=f.seconds))
        if lo < hi:
            a = f.at + (lo - s).total_seconds() if a is None else a
            b = f.at + (hi - s).total_seconds()
    if a is None:
        raise Failed(f"nothing was recorded between {start:%Y-%m-%d %H:%M} and {end:%H:%M}")
    return a, b


def transcribe(audio: list[Audio], running: bool, span: tuple[float, float] | None = None, language: str = "auto",
               keyterms: list[str] = (), fresh: bool = False, key: Callable[[], str] | None = None,
               progress: Progress | None = None) -> dict:
    """The words of the input, from the pieces kept and from requests for what no piece covers.

    {"audio": [{"file", "sha256", "seconds", "clock"}], "from", "to", "language", "transcription", "words": [...]}
    Each word is the service's own (text, start, end, type, speaker_id), with its times moved to
    seconds of the input. `to` is how far the input is transcribed, short of its end where a
    running recording's last piece ended at a quiet moment."""
    progress = progress or Progress([])
    total = sum(a.seconds for a in audio)
    a, b = span or (0.0, total)
    pieces = [] if fresh else placed(audio)
    done = []
    for p in sorted(pieces, key=lambda p: -p["at_ts"]):  # the newest wins where two overlap; an older one keeps the rest
        free = [(max(a, p["s"]), min(b, p["e"]))]
        for q in done:
            free = [(lo, hi) for f0, f1 in free for lo, hi in ((f0, min(f1, q["s"])), (max(f0, q["e"]), f1)) if lo < hi]
        done += [{**p, "s": lo, "e": hi} for lo, hi in free]
    gaps, at = [], a
    for p in sorted(done, key=lambda p: p["s"]):
        if p["s"] - at >= SHORTEST:
            gaps.append((at, p["s"]))
        at = max(at, p["e"])
    end = b
    if b - at >= SHORTEST:
        gaps.append((at, b))
    elif done and running:
        end = min(max(at, a), b)
    for g0, g1 in gaps:
        last = g1 == b
        if last and running and b >= total - 0.01:
            g1 = quiet_end(audio, g0, g1)
            end = g1
            if g1 - g0 < SHORTEST:
                continue
        done.append(request(audio, g0, g1, language, keyterms, key or env_key, progress))
    if not gaps:
        progress.kept = True
    responses = list(dict.fromkeys(id(p["response"]) for p in sorted(done, key=lambda p: p["s"])))
    words, voices = [], len(responses) > 1
    done.sort(key=lambda p: p["s"])
    for p, after in zip(done, [*done[1:], None]):
        k = responses.index(id(p["response"]))
        # A kept piece can state less audio than was sent, as ffprobe counts an m4a, so its words run on to the next piece.
        lo, hi = max(a, p["s"]), after["s"] if after else end
        for w in p["response"]["words"]:
            s = p["offset"] + w["start"]
            if lo <= s < hi or (s >= hi and hi == p["files_end"]):
                words.append({**w, "start": round(min(s, hi), 3), "end": round(min(p["offset"] + w["end"], hi), 3),
                              **({"speaker_id": f"{k + 1}/{w.get('speaker_id')}"} if voices else {})})
    lang = next((p["response"].get("language_code") for p in done if p["response"].get("language_code")), None)
    models = ", ".join(dict.fromkeys(p["model"] for p in sorted(done, key=lambda p: p["s"]))) or MODEL
    return {"audio": [{"file": str(x.path) if x.path else None, "sha256": x.sha256, "seconds": x.seconds, "clock": x.clock} for x in audio],
            "from": round(a, 3), "to": round(end, 3), "language": lang, "transcription": models, "words": words}


def placed(audio: list[Audio]) -> list[dict]:
    """The kept pieces that fit the input, each with the seconds of the input it covers and where the files it was cut from end."""
    out = []
    for i, x in enumerate(audio):
        for f in store().glob(f"{x.sha256}-*.json") if store().is_dir() else []:
            r = read_json(f)
            run = [y["sha256"] for y in r["files"]]
            if [y.sha256 for y in audio[i : i + len(run)]] != run:
                continue
            last = audio[i + len(run) - 1]
            out.append({"s": x.at + r["start"], "e": x.at + r["end"], "offset": x.at + r["start"], "response": r["response"],
                        "files_end": last.at + last.seconds,
                        "model": r["request"].get("model", "ElevenLabs Scribe v2"),
                        "at_ts": dt.datetime.fromisoformat(r["at"]).timestamp()})
    return out


def pcm(audio: list[Audio], a: float, b: float, to: Path, fmt: str = "flac") -> None:
    """Seconds a to b of the input as 16 kHz 16-bit mono, at `to`."""
    missing = [x for x in audio if x.path is None or not x.path.exists()]
    if missing:
        raise Failed(f"the audio is needed but missing: {missing[0].path or missing[0].sha256}. Give the file again.")
    with tempfile.TemporaryDirectory(prefix="scribe-words-") as tmp:
        lst = Path(tmp) / "files.txt"
        lst.write_text("".join(f"file '{str(x.path).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n" for x in audio))
        run_cmd(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}",
                 "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE), "-sample_fmt", "s16", "-c:a", "flac" if fmt == "flac" else "pcm_s16le",
                 str(to)], "cutting the audio")


def quiet_end(audio: list[Audio], a: float, b: float) -> float:
    """The middle of the quietest fifth of a second in the last QUIET_WITHIN seconds before b."""
    lo = max(a, b - QUIET_WITHIN)
    with tempfile.TemporaryDirectory(prefix="scribe-quiet-") as tmp:
        raw = Path(tmp) / "tail.wav"
        pcm(audio, lo, b, raw, fmt="wav")
        data = memoryview(raw.read_bytes()[44:]).cast("h")
    step = RATE // 5
    if len(data) < step:
        return lo
    loud = lambda i: sum(x * x for x in data[i : i + step])  # noqa: E731
    best = min(range(0, len(data) - step + 1, step // 2), key=loud)
    return lo + (best + step / 2) / RATE


def env_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        raise Failed("ELEVENLABS_API_KEY is not set. Run the step as `with-secrets elevenlabs scribe words ...`; `scribe make` fetches it itself.")
    return key


class Counting(io.FileIO):
    """A file that reports how many bytes have been read from it."""

    sent = 0

    def read(self, size: int = -1) -> bytes:
        chunk = super().read(size)
        self.sent += len(chunk)
        return chunk


def request(audio: list[Audio], a: float, b: float, language: str, keyterms: list[str], key: Callable[[], str],
            progress: Progress) -> dict:
    """One request for seconds a to b of the input, kept in the store before it is used."""
    import httpx

    first = next(i for i, x in enumerate(audio) if x.at + x.seconds > a)
    last = next(i for i, x in reversed(list(enumerate(audio))) if x.at < b)
    terms = [t for t in keyterms if t]
    data = {"model_id": MODEL_ID, "diarize": "true", "timestamps_granularity": "word", "tag_audio_events": "true"}
    if language != "auto":
        data["language_code"] = language
    fields = {**data, **({"keyterms": terms} if terms else {})}  # httpx repeats a field given a list
    secret = key()
    with tempfile.TemporaryDirectory(prefix="scribe-send-") as tmp:
        flac = Path(tmp) / "audio.flac"
        pcm(audio, a, b, flac)
        total = flac.stat().st_size
        progress.say(f"sending {hms(b - a)} of audio, from {hms(a)}")
        LOG.write(f"request: POST {SCRIBE_URL}, {total} bytes for {a:.2f}-{b:.2f} s, fields {json.dumps(fields)}")
        started = time.monotonic()
        upload: dict = {}

        def send():
            with Counting(flac) as f, httpx.Client(timeout=httpx.Timeout(60, read=3 * 3600, write=600)) as c:
                upload["file"] = f
                return c.post(SCRIBE_URL, headers={"xi-api-key": secret}, data=fields, files={"file": (flac.name, f, "audio/flac")})

        def tick():
            sent = getattr(upload.get("file"), "sent", 0)
            if sent < total:
                progress.update(f"uploading {sent / 1e6:.1f} of {total / 1e6:.1f} MB, {hms(time.monotonic() - started)}")
            else:
                upload.setdefault("done", time.monotonic())
                progress.update(f"uploaded {total / 1e6:.1f} MB, waiting for the transcription {hms(time.monotonic() - upload['done'])}")

        try:
            r = in_background(send, tick)
        except httpx.HTTPError as exc:
            raise Failed(f"the request to ElevenLabs failed ({exc!r}). Check the network and run again; nothing was kept or charged.")
    headers = {k: v for k, v in r.headers.items()
               if k in ("x-trace-id", "request-id", "character-cost", "fiat-cost-before-overages", "fiat-currency")}
    LOG.write(f"response: {r.status_code} after {time.monotonic() - started:.1f} s, headers {json.dumps(headers)}")
    if r.status_code == 401 and "quota_exceeded" in r.text:
        raise Failed(f"ElevenLabs refused the request for lack of credits: {r.text[:400]}. "
                     "Nothing was kept or charged. The plan's credits and their reset date: https://elevenlabs.io/app/subscription")
    if r.status_code == 401:
        raise Failed(f"ElevenLabs rejected the key (401): {r.text[:300]}. Check the key in `with-secrets elevenlabs`.")
    if r.status_code != 200:
        raise Failed(f"ElevenLabs answered {r.status_code}: {r.text[:800]}. Nothing was kept; the answer above says "
                     "what to change, and https://status.elevenlabs.io whether the service is down.")
    body = r.json()
    run_of = audio[first : last + 1]
    start, now = a - audio[first].at, dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
    record = {"files": [{"sha256": x.sha256, "seconds": x.seconds} for x in run_of], "start": round(start, 3), "end": round(b - audio[first].at, 3),
              "at": now, "request": {"model": MODEL, "transcription_id": body.get("transcription_id"), "bytes": total, "seconds": round(time.monotonic() - started, 1),
                                     "audio_seconds": round(b - a, 3), "keyterms": terms, "headers": headers}, "response": body}
    write_json(store() / f"{audio[first].sha256}-{start:.3f}-{int(time.time() * 1000)}.json", record)
    LOG.write(f"transcription {body.get('transcription_id')}, request {headers.get('x-trace-id') or headers.get('request-id')}")
    if "fiat-cost-before-overages" in headers:
        progress.paid(float(headers["fiat-cost-before-overages"]), f"{int(headers.get('character-cost', 0)):,} credits, as ElevenLabs reports it")
    else:
        progress.paid(None, "unknown, ElevenLabs reported no cost for this request")
    return {"s": a, "e": b, "offset": a, "files_end": audio[last].at + audio[last].seconds, "response": body, "at_ts": time.time(), "model": MODEL}
