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
    rec("stop")
    [recording] = json.loads(rec("ls", "--json"))
    folder = HOME / "data" / "recordings" / recording["id"]
    files = [(datetime.fromisoformat(f["start"]).timestamp(), f["seconds"], folder / f["file"])
             for f in recording["files"]]
    print(json.dumps(recording["files"], indent=1), f"slept {slept:.2f} s")

    off = {path.name: round(start - created(path), 2) for start, _, path in files}
    check("every file starts when it was recorded, to half a second", {}, {f: s for f, s in off.items() if abs(s) > 0.5})
    gaps = [b[0] - (a[0] + a[1]) for a, b in zip(files, files[1:])]
    check("one gap between the files is as long as the sleep, to a second, and no other is there", [True],
          [abs(gap - slept) < 1 for gap in gaps if abs(gap) > 0.1])
    check("every .flac is listed", sorted(p.name for p in folder.glob("*.flac")), [path.name for *_, path in files])
    heard = [count for *_, path in files for count in counts(path)]
    check("the audio has one jump, the sleep", 1, len(jumps(heard)))
    check("the files hold all the audio rec status counted", True, len(heard) / RATE > before + 5)
    finish()


{"record": record, "check": verify}[sys.argv[1]]()
