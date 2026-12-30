"""The microphones PipeWire has: which is best, whether it is muted, and its sound; and the sound the computer plays.
`rec` records both, `dictate` the microphone."""

import ctypes
import json
import signal
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

# Ranked by how the node is named: the first prefix that matches, else last. A USB receiver such as the
# RØDE's is alsa_input.usb-…, a laptop's own microphone alsa_input.pci-…. Within a rank, PipeWire's own
# priority.session decides.
RANK = ("alsa_input.usb-", "bluez_input.")


@dataclass(frozen=True)
class Microphone:
    id: int
    """PipeWire's number for the node, which a replugged microphone gets anew."""
    name: str
    description: str
    priority: int
    unplugged: bool
    """Its device has inputs and says of each that nothing is plugged in, as a dock's empty headset jack does."""


def sources() -> list[Microphone]:
    """Every microphone PipeWire has. RuntimeError when PipeWire cannot be asked."""
    try:
        objects = json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True, check=True).stdout)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as e:
        raise RuntimeError(f"pw-dump cannot list the microphones: {e}") from None
    inputs = {
        o["id"]: [r.get("available") for r in ((o.get("info") or {}).get("params") or {}).get("EnumRoute") or []
                  if r.get("direction") == "Input"]
        for o in objects if o.get("type") == "PipeWire:Interface:Device"
    }
    found = []
    for o in objects:
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") == "PipeWire:Interface:Node" and props.get("media.class") == "Audio/Source":
            routes = inputs.get(props.get("device.id"), [])
            found.append(Microphone(o["id"], props["node.name"], props.get("node.description") or props["node.name"],
                                    int(props.get("priority.session", 0)),
                                    bool(routes) and all(r == "no" for r in routes)))
    return found


def best_microphone(found: list[Microphone]) -> Microphone | None:
    def rank(m: Microphone) -> tuple[int, int]:
        return next((i for i, prefix in enumerate(RANK) if m.name.startswith(prefix)), len(RANK)), -m.priority

    return min((m for m in found if not m.unplugged), key=rank, default=None)


def is_muted(microphone: Microphone, log: Callable[[str], None]) -> bool:
    """As wpctl tells it: pw-dump shows a sound card's mute on the card's route, and its node as not muted."""
    try:
        return any("[MUTED]" in wpctl("get-volume", str(m.id)) for m in sources() if m.name == microphone.name)
    except RuntimeError as e:
        log(f"cannot tell whether {microphone.description} is muted: {e}")
        return False


def unmute(microphone: Microphone, log: Callable[[str], None]) -> bool:
    """Whether it was muted and no longer is."""
    if not is_muted(microphone, log):
        return False
    try:
        for m in sources():
            if m.name == microphone.name:
                wpctl("set-mute", str(m.id), "0")
    except RuntimeError as e:
        log(f"cannot unmute {microphone.description}: {e}")
    return not is_muted(microphone, log)


def wpctl(*args: str) -> str:
    """What wpctl prints. RuntimeError when it cannot do it."""
    try:
        return subprocess.run(["wpctl", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        raise RuntimeError(f"{e} {(getattr(e, 'stderr', '') or '').strip()}") from None


def capture(microphone: str, rate: int) -> subprocess.Popen:
    """pw-record, printing the microphone's sound as 16-bit mono samples until it gets SIGINT or the microphone goes away."""
    return subprocess.Popen(
        ["pw-record", "--target", microphone, "-P", "{ node.dont-fallback = true, node.dont-reconnect = true }",
         "--rate", str(rate), "--channels", "1", "--format", "s16", "--raw", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, preexec_fn=die_with_parent,
    )


def capture_computer(rate: int) -> subprocess.Popen:
    """pw-record, printing what the computer plays as 16-bit mono samples until it gets SIGINT.

    With no target, WirePlumber moves it along whenever the default output changes; while there is no output, it prints nothing."""
    return subprocess.Popen(
        ["pw-record", "-P", "{ stream.capture.sink = true }", "--rate", str(rate), "--channels", "1", "--format", "s16", "--raw", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, preexec_fn=die_with_parent,
    )


def die_with_parent() -> None:
    PR_SET_PDEATHSIG = 1
    ctypes.CDLL(None).prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
