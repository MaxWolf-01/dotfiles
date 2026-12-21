#!/usr/bin/env -S uv run --script --quiet
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["pyannote.audio==4.2.0", "torch", "torchaudio", "numpy"]
#
# [[tool.uv.index]]
# name = "pytorch-cpu"
# url = "https://download.pytorch.org/whl/cpu"
# explicit = true
#
# [tool.uv.sources]
# torch = { index = "pytorch-cpu" }
# torchaudio = { index = "pytorch-cpu" }
# ///
"""Voice fingerprints of stretches of a recording, on the CPU; `scribe voices` runs it.

Reads {"audio": "16 kHz 16-bit mono WAV", "pieces": [[from, to], ...]} on stdin, seconds into
the audio, and prints a JSON list with one fingerprint, 256 numbers, per piece: null for a
piece too short to tell, under 0.4 s.

The model is the embedding model of pyannote's speaker-diarization-community-1, read from the
Hugging Face cache; its first install takes some 1.4 GB.

It runs at the lowest CPU and I/O priority Linux has, on half the machine's CPU threads, or on
as many as $SCRIBE_EMBED_THREADS says.
"""

import ctypes
import json
import os
import platform
import sys
import warnings
import wave
from pathlib import Path


REPO = "pyannote/speaker-diarization-community-1"
SHORTEST = 0.4
HELP = f"""the voice fingerprint model is not in the Hugging Face cache. Its page asks for a login:
  1. accept its conditions at https://huggingface.co/{REPO} while logged in
  2. uvx hf auth login            (a read token from https://huggingface.co/settings/tokens)
  3. uvx hf download {REPO}
then run scribe again."""


IOPRIO_SET = 251
"""ioprio_set's syscall number on x86_64; Python's standard library has no call for it."""
IOPRIO_IDLE = 3 << 13
"""The idle I/O class, IOPRIO_CLASS_IDLE (3), shifted by IOPRIO_CLASS_SHIFT (13), as ioprio_set takes it."""


def main() -> None:
    to_the_background()
    import numpy as np
    import torch

    ask = json.load(sys.stdin)
    hub = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{REPO.replace('/', '--')}"
    weights = sorted(hub.glob("snapshots/*/embedding/pytorch_model.bin"))
    if not weights:
        sys.exit(f"scribe voices: {HELP}")
    warnings.filterwarnings("ignore")
    torch.set_num_threads(threads())
    from pyannote.audio import Model

    model = Model.from_pretrained(str(weights[-1])).eval()
    with wave.open(ask["audio"]) as w:
        rate = w.getframerate()
        x = torch.from_numpy(np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768)
    out = []
    for a, b in ask["pieces"]:
        y = x[int(a * rate) : int(b * rate)]
        if len(y) < SHORTEST * rate:
            out.append(None)
            continue
        with torch.no_grad():
            v = model(y[None, None])[0].numpy()
        out.append(None if np.isnan(v).any() else [round(float(f), 6) for f in v])
    json.dump(out, sys.stdout)


def to_the_background() -> None:
    """This thread, and every thread it starts later, at nice 19, SCHED_IDLE and the idle I/O class. Linux
    sets each per thread and a new thread inherits them, so this runs before any import that starts one."""
    os.setpriority(os.PRIO_PROCESS, 0, 19)
    os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
    if platform.machine() == "x86_64":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.syscall(IOPRIO_SET, 1, 0, IOPRIO_IDLE):
            raise OSError(ctypes.get_errno(), "ioprio_set to the idle I/O class failed")


def threads() -> int:
    asked = os.environ.get("SCRIBE_EMBED_THREADS", "")
    if not asked:
        return max(1, (os.cpu_count() or 2) // 2)
    if not asked.isdigit() or int(asked) < 1:
        sys.exit(f"scribe voices: SCRIBE_EMBED_THREADS is {asked!r}; it takes a whole number of threads, 1 or more")
    return int(asked)


if __name__ == "__main__":
    main()
