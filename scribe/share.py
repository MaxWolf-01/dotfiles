"""`scribe share`: a conversation's report put online with its audio, through `share`."""

import contextlib
import json
import secrets
import shutil
import tempfile
from pathlib import Path

from scribe.common import LOG, Failed, Progress, duration_of, encode, read_json, run_cmd, write_json
from scribe.page import render_folder


def put_online(folder: Path, password: bool, progress: Progress) -> str:
    """report.html with its figures embedded, as index.html, and audio.opus beside it, put online by
    `share`, behind the link an earlier share made while that share still exists. The only place
    anything is uploaded. Returns the link.

    With a password, share encrypts the page but not the audio, so the audio's name is random:
    who has the link but not the password cannot guess where it is."""
    if not (folder / "audio.opus").exists():
        raise Failed(f"{folder} has no audio.opus to share. `scribe make` makes it.")
    record_path = folder / "cache" / "share.json"
    old = read_json(record_path).get("id") if record_path.exists() else None
    live = {s["id"] for s in json.loads(run_share(["list", "--json"], "listing the shares"))}
    with tempfile.TemporaryDirectory(prefix="scribe-share-") as tmp:
        audio = f"audio-{secrets.token_hex(16)}.opus" if password else "audio.opus"
        index = Path(tmp) / "index.html"
        with progress.step("page", ["audio", "upload"]):
            progress.doing("putting its images inside it")
            render_folder(folder, embed_figures=True, audio=audio)
            shutil.copyfile(folder / "report.html", index)
            render_folder(folder)
            progress.outcome = megabytes(index)
        with progress.step("audio", ["upload"]):
            fit_audio(folder / "audio.opus", Path(tmp) / audio, progress)
        size = f"{(index.stat().st_size + (Path(tmp) / audio).stat().st_size) / 1e6:.1f} MB"
        with contextlib.nullcontext() if password else progress.step("upload"):  # with a password, share asks for it on the terminal
            progress.doing(f"sending {size} to share.mwolf.dev")
            url = run_share([tmp, *(["--replace", old] if old in live else []), *(["--password"] if password else [])],
                            "putting the report online").strip()
            progress.outcome = size + (", behind the same link as before" if old in live else "")
    share_id = url.rstrip("/").rsplit("/", 1)[-1]
    write_json(record_path, {"id": share_id, "url": url})
    LOG.write(f"share: {url}")
    return url


SHARE_LARGEST = 25 * 1024 * 1024
"""The largest file `share` puts online."""


def fit_audio(opus: Path, to: Path, progress: Progress) -> None:
    """The audio copied to `to`; audio over SHARE_LARGEST, a recording past about three hours, is
    encoded again at the bitrate that fits, which speech survives down to some 12 kbit/s."""
    if opus.stat().st_size <= SHARE_LARGEST:
        shutil.copyfile(opus, to)
        progress.outcome = megabytes(to)
        return
    kbit = int(SHARE_LARGEST * 8 * 0.85 / duration_of(opus) / 1000)  # opus runs a few percent over what it is asked
    encode(opus, to, kbit, f"shrinking {megabytes(opus)} to fit the {SHARE_LARGEST / 1e6:.0f} MB limit", progress)
    progress.outcome = f"{megabytes(to)}, shrunk from {megabytes(opus)} to fit the {SHARE_LARGEST / 1e6:.0f} MB limit"


def megabytes(file: Path) -> str:
    return f"{file.stat().st_size / 1e6:.1f} MB"


def run_share(args: list[str], what: str) -> str:
    try:
        return run_cmd(["share", *args], what)
    except Failed as exc:
        raise Failed(f"{exc}. `share --help` says what share needs.")
