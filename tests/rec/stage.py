"""What both rec tests stand rec on: a scratch home, fakes for PipeWire, systemd and notify, and a way to read audio.

tests/rec/fake-bin/pw-record is the microphone: it hears the clock, so the audio says when it was recorded.
"""

import array
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check import BIN  # noqa: E402

RATE = 48000
FAKES = Path(__file__).resolve().parent / "fake-bin"
BLUETOOTH = ("bluez_input.AC_80_0A_12_34_56.1", "Headset Mic")
RODE = ("alsa_input.usb-R__DE_Wireless_MICRO_201RXB2608705672-01.analog-stereo", "RØDE Wireless MICRO")
LAPTOP = ("alsa_input.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo")


def node(name: str, description: str, media_class: str = "Audio/Source") -> dict:
    return {"id": 0, "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.class": media_class, "node.name": name, "node.description": description}}}


# What pw-dump shows on the laptop: its speakers and their monitor, its own microphone, a device that is no node.
LAPTOP_NODES = [
    node("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo", "Audio/Sink"),
    node(*LAPTOP),
    {"id": 3, "type": "PipeWire:Interface:Device", "info": None},
]


class Stage:
    """One scratch home with its own recordings, runtime directory (so its own recorder) and microphones."""

    def __init__(self, nodes: list[dict], file_seconds: float = 60):
        self.root = Path(tempfile.mkdtemp())
        self.data = self.root / "data" / "recordings"
        self.notified = self.root / "notify.log"
        self.gone = self.root / "mic-gone"
        (self.root / "run").mkdir()
        self.plug(nodes)
        self.env = {
            **os.environ,
            "PATH": f"{FAKES}:{os.environ['PATH']}",
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "FAKE_NODES": str(self.root / "nodes.json"),
            "FAKE_NOTIFY_LOG": str(self.notified),
            "FAKE_MIC_GONE": str(self.gone),
            "REC_FILE_SECONDS": str(file_seconds),
            "TZ": "Europe/Berlin",
        }
        atexit.register(self.clear)

    def plug(self, nodes: list[dict]) -> None:
        (self.root / "nodes.json").write_text(json.dumps(nodes))

    def rec(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(BIN / "rec"), *args], env=self.env, capture_output=True, text=True, timeout=60)

    def recordings(self) -> list[dict]:
        return json.loads(self.rec("ls", "--json").stdout)

    def running(self, program: str) -> list[int]:
        """The processes of this stage whose command is program, found by their runtime directory."""
        mine = f"XDG_RUNTIME_DIR={self.env['XDG_RUNTIME_DIR']}".encode()
        found = []
        for proc in Path("/proc").iterdir():
            try:
                cmdline = (proc / "cmdline").read_bytes().split(b"\0")
                environ = (proc / "environ").read_bytes().split(b"\0")
            except (OSError, ValueError):
                continue
            if any(Path(os.fsdecode(c)).name == program for c in cmdline[:3]) and mine in environ:
                found.append(int(proc.name))
        return found

    def clear(self) -> None:
        """No recorder of this stage outlives the test, however the test ends."""
        self.rec("stop")
        for pid in self.running("_record") + self.running("pw-record"):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        shutil.rmtree(self.root, ignore_errors=True)


def samples(path: Path) -> array.array:
    """The 16-bit samples of an audio file."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "quiet", "-i", str(path), "-f", "s16le", "-ac", "1", "-"],
                         capture_output=True).stdout
    return array.array("h", raw[: len(raw) // 2 * 2])


def counts(path: Path) -> list[int]:
    """What the clock-hearing microphone wrote: each sample's number since the epoch, modulo 2^16."""
    return [s + 32768 for s in samples(path)]


def jumps(values: list[int]) -> list[tuple[int, int]]:
    """(index, step) wherever the count does not go up by one."""
    return [(i, (b - a) % 65536) for i, (a, b) in enumerate(zip(values, values[1:])) if (b - a) % 65536 != 1]
