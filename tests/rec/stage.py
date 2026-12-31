"""What the rec tests stand rec on, suspend.test's VM on its fakes and its reading of audio alone: a scratch home, fakes for PipeWire, systemd and notify, and a way to read audio.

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
from check import BIN, uv_homes  # noqa: E402

UV = uv_homes()

RATE = 48000
FAKES = Path(__file__).resolve().parent / "fake-bin"


def microphone(device: int, name: str, description: str, priority: int, *inputs: str) -> list[dict]:
    """A microphone as pw-dump shows it: its device, saying of each input whether something is plugged into it
    ("yes", "no" or "unknown"), and its node."""
    routes = [{"index": i, "direction": "Input", "name": f"analog-input-{i}", "available": a} for i, a in enumerate(inputs)]
    return [
        {"id": device, "type": "PipeWire:Interface:Device",
         "info": {"params": {"EnumRoute": routes + [{"index": 9, "direction": "Output", "name": "analog-output",
                                                     "available": "yes"}],
                             "Route": [{"direction": "Input", "props": {"mute": False}}]}}},
        {"id": device + 1000, "type": "PipeWire:Interface:Node",
         "info": {"props": {"media.class": "Audio/Source", "node.name": name, "node.description": description,
                            "priority.session": priority, "device.id": device}}},
    ]


def described(mic: list[dict]) -> str:
    return mic[1]["info"]["props"]["node.description"]


# The laptop's pw-dump, as max read it on 2026-12-19: its speakers, its own microphone (whose second input, its
# jack, is empty), the dock's headset jack, empty or not, and the RØDE's receiver; and a Bluetooth headset.
SPEAKERS = [{"id": 0, "type": "PipeWire:Interface:Node", "info": {"props": {
    "media.class": "Audio/Sink", "node.name": "alsa_output.pci-0000_00_1f.3.analog-stereo",
    "node.description": "Built-in Audio Analog Stereo", "priority.session": 1009}}},
    {"id": 3, "type": "PipeWire:Interface:Device", "info": None}]
LAPTOP = microphone(116, "alsa_input.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo", 2009,
                    "unknown", "no")
DOCK = "alsa_input.usb-Lenovo_ThinkPad_Thunderbolt_4_Dock_USB_Audio_000000000000-00.mono-fallback"
EMPTY_DOCK = microphone(105, DOCK, "ThinkPad Thunderbolt 4 Dock USB Audio Mono", 2100, "no")
DOCK_HEADSET = microphone(105, DOCK, "ThinkPad Thunderbolt 4 Dock USB Audio Mono", 2100, "yes")
RODE = microphone(113, "alsa_input.usb-R__DE_Wireless_MICRO_201RXB2608705672-01.analog-stereo", "RØDE Wireless MICRO",
                  2109, "unknown")
BLUETOOTH = microphone(120, "bluez_input.AC_80_0A_12_34_56.1", "Headset Mic", 2010, "unknown")
AT_HOME = SPEAKERS + LAPTOP + EMPTY_DOCK
"""The laptop at its desk with nothing plugged in."""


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
            **UV,
            "PATH": f"{FAKES}:{os.environ['PATH']}",
            "XDG_DATA_HOME": str(self.root / "data"),
            "XDG_STATE_HOME": str(self.root / "state"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "FAKE_NODES": str(self.root / "nodes.json"),
            "FAKE_NOTIFY_LOG": str(self.notified),
            "FAKE_MIC_GONE": str(self.gone),
            "FAKE_MIC_SENDS": str(self.root / "mic-sends"),
            "FAKE_COMPUTER_SENDS": str(self.root / "computer-sends"),
            "FAKE_COMPUTER_GONE": str(self.root / "computer-gone"),
            "REC_FILE_SECONDS": str(file_seconds),
            "TZ": "Europe/Berlin",
        }
        self.env.pop("TMUX_PANE", None)  # the pane the tests themselves run in
        atexit.register(self.clear)

    def sends(self, what: str) -> None:
        """What the microphone sends from now on: "nothing", "zeros", "hiss" (a quiet room), "rush" (audio faster than time), or "clock"."""
        (self.root / "mic-sends").write_text(what)

    def plug(self, nodes: list[dict]) -> None:
        new = self.root / "nodes.json.new"
        new.write_text(json.dumps(nodes))
        new.rename(self.root / "nodes.json")

    def mute(self, mic: list[dict], muted: bool = True) -> None:
        subprocess.run([str(FAKES / "wpctl"), "set-mute", str(mic[1]["id"]), str(int(muted))], env=self.env, check=True)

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
