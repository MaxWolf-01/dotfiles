"""What tests/rec/suspend-vm.nix runs inside its VM: `record` before the machine sleeps, `check` once it woke.

ffmpeg creates a file when the first of its audio comes, so the time the file system keeps for that is when the file
was recorded from, whatever recording.json says.
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage import FAKES, RATE, RODE, counts, jumps  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check import BIN, check, finish, until  # noqa: E402

HOME = Path("/tmp/rec")
ENV = {
    **os.environ,
    "PATH": f"{FAKES}:{os.environ['PATH']}",
    "XDG_DATA_HOME": str(HOME / "data"),
    "XDG_STATE_HOME": str(HOME / "state"),
    "FAKE_NODES": str(HOME / "nodes.json"),
    "FAKE_NOTIFY_LOG": str(HOME / "notify.log"),
    "REC_FILE_SECONDS": "2",
}


def rec(*args: str) -> str:
    return subprocess.run([sys.executable, str(BIN / "rec"), *args], env=ENV, stdout=subprocess.PIPE, text=True,
                          check=True).stdout


def seconds() -> float:
    return json.loads(rec("status", "--json"))["seconds"]


def created(path: Path) -> float:
    return float(subprocess.run(["stat", "--format=%.3W", str(path)], capture_output=True, text=True, check=True).stdout)


def record() -> None:
    HOME.mkdir()
    (HOME / "nodes.json").write_text(json.dumps(RODE))
    rec()
    until(lambda: seconds() > 5, "five seconds of audio")


def verify() -> None:
    slept = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
    check("the machine slept", True, slept > 5)
    before = seconds()
    until(lambda: seconds() > before + 5, "five seconds of audio after the sleep")
    rec("pause")
    arrived = seconds()
    rec("stop")
    [recording] = json.loads(rec("ls", "--json"))
    folder = HOME / "data" / "recordings" / recording["id"]
    files = [(datetime.fromisoformat(f["start"]).timestamp(), f["seconds"], folder / f["file"])
             for f in recording["files"]]
    print(json.dumps(recording["files"], indent=1), f"slept {slept:.2f} s")

    off = {path.name: round(start - created(path), 2) for start, _, path in files}
    check("every file starts when it was recorded, to half a second", {}, {f: s for f, s in off.items() if abs(s) > 0.5})
    heard = [counts(path) for *_, path in files]
    late = [((round(start * RATE) - first[0] + 32768) % 65536 - 32768) / RATE for (start, *_), first in zip(files, heard)]
    check("and to a tenth of a second, by the clock the microphone heard", [], [s for s in late if abs(s) > 0.1])
    gaps = [b[0] - (a[0] + a[1]) for a, b in zip(files, files[1:])]
    check("one gap between the files is as long as the sleep and the microphone's three seconds, to a second", [True],
          [abs(gap - slept - 3) < 1 for gap in gaps if abs(gap) > 0.1])
    ends = {i for i, gap in enumerate(gaps) if gap > 0.1} | {len(files) - 1}
    check("only the sleep and the stop end a file before its two seconds", [],
          [path.name for i, (_, length, path) in enumerate(files) if i not in ends and length < 1.9])
    check("every .flac is listed", sorted(p.name for p in folder.glob("*.flac")), [path.name for *_, path in files])
    check("no file holds audio from both sides of the sleep", [], [j for counted in heard for j in jumps(counted)])
    check("the files' audio joins but at the sleep", 1, len(jumps([count for counted in heard for count in counted])))
    check("the files hold all the audio that arrived", arrived, round(sum(map(len, heard)) / RATE, 3))
    finish()


{"record": record, "check": verify}[sys.argv[1]]()
