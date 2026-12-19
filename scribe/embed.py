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
"""

import json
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


def main() -> None:
    import numpy as np
    import torch

    ask = json.load(sys.stdin)
    hub = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{REPO.replace('/', '--')}"
    weights = sorted(hub.glob("snapshots/*/embedding/pytorch_model.bin"))
    if not weights:
        sys.exit(f"scribe voices: {HELP}")
    warnings.filterwarnings("ignore")
    torch.set_num_threads(max(1, (torch.get_num_threads() or 2)))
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


if __name__ == "__main__":
    main()
