"""`scribe share`: a conversation's report put online with its audio, through `share`."""

import json
import secrets
import shutil
import tempfile
from pathlib import Path

from scribe.common import LOG, Failed, duration_of, read_json, run_cmd, write_json
from scribe.page import render_folder


def put_online(folder: Path, password: bool = False) -> str:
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
        render_folder(folder, embed_figures=True, audio=audio)
        shutil.copyfile(folder / "report.html", Path(tmp) / "index.html")
        render_folder(folder)
        fit_audio(folder / "audio.opus", Path(tmp) / audio)
        url = run_share([tmp, *(["--replace", old] if old in live else []), *(["--password"] if password else [])],
                        "putting the report online").strip()
    share_id = url.rstrip("/").rsplit("/", 1)[-1]
    write_json(record_path, {"id": share_id, "url": url})
    LOG.write(f"share: {url}")
    return url


SHARE_LARGEST = 25 * 1024 * 1024
"""The largest file `share` puts online."""


def fit_audio(opus: Path, to: Path) -> None:
    """The audio copied to `to`; audio over SHARE_LARGEST, a recording past about three hours, is
    encoded again at the bitrate that fits, which speech survives down to some 12 kbit/s."""
    if opus.stat().st_size <= SHARE_LARGEST:
        shutil.copyfile(opus, to)
        return
    kbit = int(SHARE_LARGEST * 8 * 0.85 / duration_of(opus) / 1000)  # opus runs a few percent over what it is asked
    run_cmd(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(opus), "-ac", "1", "-c:a", "libopus",
             "-b:a", f"{kbit}k", "-application", "voip", "-f", "opus", str(to)], f"encoding the audio at {kbit} kbit/s to share it")


def run_share(args: list[str], what: str) -> str:
    try:
        return run_cmd(["share", *args], what)
    except Failed as exc:
        raise Failed(f"{exc}. `share --help` says what share needs.")
