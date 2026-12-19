#!/usr/bin/env python3
"""Stands in for scribe/embed.py in the checks: a piece's fingerprint is the voice of the person
$SCRIBE_TEST_VOICES says spoke most of it, [[from, to, label], ...] in seconds of the audio, plus
a little noise. Logs each call to $SCRIBE_TEST_CALLS."""

import hashlib
import json
import os
import random
import sys

ask = json.load(sys.stdin)
said = json.load(open(os.environ["SCRIBE_TEST_VOICES"]))
with open(os.environ["SCRIBE_TEST_CALLS"], "a") as log:
    log.write(f"embed {len(ask['pieces'])}\n")


def voice(label: str) -> list[float]:
    rng = random.Random(hashlib.sha256(label.encode()).digest())
    return [rng.gauss(0, 1) for _ in range(256)]


def who(a: float, b: float) -> str | None:
    heard: dict[str, float] = {}
    for s, e, label in said:
        if s < b and e > a:
            heard[label] = heard.get(label, 0.0) + min(b, e) - max(a, s)
    return max(heard, key=heard.get) if heard else None


rng = random.Random(0)
out = []
for a, b in ask["pieces"]:
    label = who(a, b)
    out.append(None if label is None or b - a < 0.4 else [x + rng.gauss(0, 0.35) for x in voice(label)])
json.dump(out, sys.stdout)
