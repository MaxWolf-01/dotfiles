#!/usr/bin/env python3
"""Stands in for scribe/embed.py in the checks: a piece's fingerprint is the voice of the person
$SCRIBE_TEST_VOICES says spoke most of it, [[from, to, label], ...] in seconds of the conversation,
plus noise of $SCRIBE_TEST_NOISE, 0.35 unless set. A label "alex~0.4" is a voice that matches alex's at 0.4, and "bob+alex"
one that sounds like both, halfway. Logs each call, and
how many pieces it heard, to $SCRIBE_TEST_CALLS."""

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
    if "+" in label:
        a, b = (unit(voice(x)) for x in label.split("+"))
        return [16 * x for x in unit([x + y for x, y in zip(a, b)])]
    if "~" in label:
        like, alike = label.split("~")
        a, b = unit(voice(like)), unit(voice(f"{like} at {alike}"))
        b = unit([y - x * sum(p * q for p, q in zip(a, b)) for x, y in zip(a, b)])
        return [16 * (float(alike) * x + (1 - float(alike) ** 2) ** 0.5 * y) for x, y in zip(a, b)]
    rng = random.Random(hashlib.sha256(label.encode()).digest())
    return [rng.gauss(0, 1) for _ in range(256)]


def unit(v: list[float]) -> list[float]:
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


def who(a: float, b: float) -> str | None:
    heard: dict[str, float] = {}
    for s, e, label in said:
        if s < b and e > a:
            heard[label] = heard.get(label, 0.0) + min(b, e) - max(a, s)
    return max(heard, key=heard.get) if heard else None


rng = random.Random(0)
noise = float(os.environ.get("SCRIBE_TEST_NOISE") or 0.35)
out = []
at = ask.get("at", 0.0)
for a, b in ask["pieces"]:
    label = who(at + a, at + b)
    out.append(None if label is None or b - a < 0.4 else [x + rng.gauss(0, noise) for x in voice(label)])
json.dump(out, sys.stdout)
