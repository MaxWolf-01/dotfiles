"""`scribe voices`: who said each word, told apart by voice fingerprint.

The transcription service tells voices apart in each request on its own, and in a noisy
room takes some people for one another. Here every stretch of one service voice is
fingerprinted on this machine, the stretches are grouped by how alike they sound, and a
group that sounds like someone known is that person. Claude names the groups nobody knows,
from what they say; a group it cannot name stays a role or "Guest 1". The microphone's side of a
recording that took the computer's sound too is one person, whatever it sounds like: whose recording it is.

A project's verdicts, what max said by ear of single stretches (`scribe verdicts`), win over
what the voices sound like: a stretch confirmed as someone is theirs, and one rejected goes into
no fingerprint.

Heard again as a recording grows, the stretches fingerprinted before are not heard again,
and a voice keeps the name it had: Claude is asked only about a voice new to the conversation.

The fingerprints come from the embedding model of pyannote's speaker-diarization-community-1,
run on the CPU by embed.py beside this file, the one program that loads it. $SCRIBE_EMBED
names another command that does embed.py's job, which reads {"audio": wav, "at": seconds,
"pieces": [[from, to], ...]}, the pieces in seconds of the wav, which starts `at` seconds into
the conversation, and prints one fingerprint, or null, per piece.
"""

import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from scribe.common import LOG, Failed, Progress, claude, hms, transcript_lines
from scribe.conversation import NOT_A_PERSON, build_turns, fix_strays, known_about, labels, stretches, talking_time, words_of
from scribe.sides import MICROPHONE


EMBED = ["uv", "run", "--script", "--quiet", str(Path(__file__).resolve().parent / "embed.py")]
WORD_LONGEST = 1.5
"""Seconds: the service stretches the last word before a silence over that silence, so a word longer than this is cut here."""
PIECE_LONGEST = 10.0
"""Seconds: a piece is short enough to hold one person where the service missed a change of speaker."""
CLUSTER_SHORTEST = 1.2
"""Seconds: pieces at least this long are grouped; a shorter one goes to the group it sounds clearly like."""
SAME_VOICE = 0.5
"""Cosine similarity, on average over their pieces, above which two groups of pieces are one voice."""
SAME_AVERAGE = 0.57
"""Cosine similarity of two groups' averages above which they are one voice. An average has less noise than a piece:
a splinter matches the rest of its person at 0.58 to 0.83, and the nearest two people measured 0.54."""
GROUP_FEWEST = 3
"""Pieces: a group with fewer is no voice of its own; its pieces go where they sound like. A known
person with no group of their own needs this many pieces that clearly sound like them to be heard at all."""
KNOWN = 0.6
"""Cosine similarity of a group's fingerprint to a person's above which the group is that person.
Max's matched him at 0.91 across recordings, the nearest other person at 0.35."""
KNOWN_BRIEFLY = 0.45
"""The same for the average of a group too small for a fingerprint; the nearest other person measured 0.31 to 0.39."""
CLEAR, MARGIN = 0.35, 0.2
"""A piece clearly sounds like a voice when it matches it this well, and this much better than the next.
A voice Claude gives a known speaker's name joins them unless it matches them below CLEAR."""
NEAR = 15.0
"""Seconds: an unclear piece takes the voice of the nearest clear piece of its service voice this close."""
SAMPLES, SAMPLE_SHORTEST, SAMPLE_ALIKE = 5, 2.0, 0.5
"""A fingerprint is made from at least SAMPLES pieces of SAMPLE_SHORTEST seconds at different
moments, each matching the group's average at SAMPLE_ALIKE or better, which drops a piece holding a second voice."""
SAMPLES_MOST = 12


def hear(words_out: dict, cut: Callable[[float, float, Path, bool], None], people: list[dict], names: list[str] = (), context: str = "",
         me: str = "", model: str = "opus", progress: Progress | None = None, before: dict | None = None,
         heard: dict | None = None, verdicts: dict | None = None) -> dict:
    """conversation.json from the words step's output, and cut, which writes seconds a to b of the
    audio the words' times refer to as a 16 kHz mono WAV, of the microphone's side alone or of all else.

    people are everyone known by voice: {"id", "name", "fingerprint"}. names are the people expected, for Claude.
    before is the conversation as heard before: a voice keeps its name, and Claude hears only of new ones.
    heard holds the fingerprints of pieces heard before, by piece; it is given the new ones and loses the gone.
    verdicts are {piece key: {"person": id, "confirmed": bool}}, as a project's verdicts.json holds them; a stretch
    given one goes into no group's fingerprint."""
    import numpy as np

    progress = progress or Progress()
    words = words_of(words_out)
    pieces = pieces_of(words)
    vectors = fingerprints(pieces, words, cut, {} if heard is None else heard, progress)
    known = {p["id"]: {**p, "fp": unit(np.array(p["fingerprint"]))} for p in people if p.get("fingerprint")}
    everyone = {p["id"]: p for p in people}
    verdicts = verdicts or {}
    said = {i: verdicts[k] for i, k in enumerate(piece_key(p, words) for p in pieces) if k in verdicts}
    pinned = {i: v["person"] for i, v in said.items() if v["confirmed"] and v["person"] in everyone}
    rejected = set(said)  # a confirmed stretch counts only in its person's own fingerprint, which `scribe verdicts` keeps
    microphones = [i for i, p in enumerate(pieces) if p["voice"] == MICROPHONE]
    told_apart = [None if p["voice"] == MICROPHONE else v for p, v in zip(pieces, vectors)]
    speakers = []
    for g in group(pieces, told_apart):
        fp = fingerprint(g, pieces, vectors, rejected)
        centre = unit(np.mean([vectors[i] for i in g], axis=0))
        person = recognise(fp, centre, known)
        same = next((sp for sp in speakers if person and sp.get("person") == person["id"]), None)
        if same:
            same["pieces"] += g
            continue
        speakers.append({"pieces": list(g), "centre": centre, "fingerprint": fp, "person": person["id"] if person else None,
                         "name": person["name"] if person else ""})
    for p in known.values():  # someone known whose voice formed no group of its own can still say a few clear words
        if not any(sp["person"] == p["id"] for sp in speakers):
            speakers.append({"pieces": [], "centre": p["fp"], "fingerprint": None, "person": p["id"], "name": p["name"], "groupless": True})
    owner, clear = assign(pieces, told_apart, speakers)
    unheard = [k for k, sp in enumerate(speakers) if sp.get("groupless") and sum(1 for i in range(len(pieces)) if clear[i] and owner[i] == k) < GROUP_FEWEST]
    if unheard:
        speakers = [sp for k, sp in enumerate(speakers) if k not in unheard]
        owner, clear = assign(pieces, told_apart, speakers)
    if microphones:
        recorder = whose(me, microphones, pieces, vectors, rejected, everyone, known)
        k = next((k for k, sp in enumerate(speakers) if recorder["person"] and sp["person"] == recorder["person"]), len(speakers))
        if k == len(speakers):
            speakers.append(recorder)
        for i in microphones:
            owner[i] = k
    for i, pid in pinned.items():
        k = next((k for k, sp in enumerate(speakers) if sp["person"] == pid), None)
        if k is None:
            p = known.get(pid) or everyone[pid]
            speakers.append({"pieces": [], "centre": p.get("fp"), "fingerprint": None, "person": pid, "name": p["name"], "groupless": True})
            k = len(speakers) - 1
        owner[i] = k
    for v in sorted({p["voice"] for i, p in enumerate(pieces) if owner[i] is None}):  # heard too little to tell: a voice of its own
        mine = [i for i, p in enumerate(pieces) if owner[i] is None and p["voice"] == v]
        told = [vectors[i] for i in mine if vectors[i] is not None]
        speakers.append({"pieces": [], "centre": unit(np.mean(told, axis=0)) if len(told) >= GROUP_FEWEST else None,
                         "fingerprint": None, "person": None, "name": ""})
        for i in mine:
            owner[i] = len(speakers) - 1
    label(speakers, owner, pieces, words)
    for i, p in enumerate(pieces):
        for k in p["words"]:
            words[k]["spk"] = speakers[owner[i]]["id"] if owner[i] is not None else words[k]["voice"]
    by_voice: dict[str, dict[str, int]] = {}
    for w in words:
        if w.get("spk"):
            c = by_voice.setdefault(w["voice"], {})
            c[w["spk"]] = c.get(w["spk"], 0) + 1
    last = None
    for w in words:  # a tagged sound goes to whom its service voice mostly went to, else to the word before it
        if not w.get("spk"):
            c = by_voice.get(w["voice"])
            w["spk"] = max(c, key=c.get) if c else (last or w["voice"])
        last = w["spk"]
    ids, after = {sp["id"] for sp in speakers}, None
    for w in reversed(words):  # a sound before anyone spoke goes to whoever speaks first
        w["spk"] = w["spk"] if w["spk"] in ids else after
        after = w["spk"] or after
    others = [k for k, w in enumerate(words) if w["voice"] != MICROPHONE]  # no stray crosses between the two sides
    keep = {k for i in pinned for k in pieces[i]["words"]}
    moved = fix_strays([words[k] for k in others], {n for n, k in enumerate(others) if k in keep})
    LOG.write(f"{moved} words moved off a speaker silent for 90 s either side")
    spoke = {w["spk"] for w in words}
    out = [sp for sp in speakers if sp["id"] in spoke]
    me_name = next((p["name"] for p in people if p["id"] == me), me)
    if before:
        carry_names(out, words, before, me_name)
    unknown = [sp for sp in out if not sp["name"]]
    if unknown:
        name_unknown(unknown, out, words, names, context, model, progress)
    else:
        LOG.write("every voice is known or was named before; Claude is not asked")
    air = talking_time(stretches(words))
    out.sort(key=lambda sp: (sp["kind"] != "person", -air.get(sp["id"], 0.0)))
    out = merge_same_names(out, words, known)
    return {
        "meta": {"source": Path(words_out["audio"][0]["file"] or "").name if words_out.get("audio") else "",
                 "sha256": words_out["audio"][0]["sha256"] if words_out.get("audio") else "",
                 "date": "", "duration": round(words_out.get("to") or (words[-1]["e"] if words else 0.0), 2),
                 "language": words_out.get("language"), "me": me_name, "transcription": words_out.get("transcription", "")},
        "speakers": [{"id": sp["id"], "name": sp["name"], "kind": sp["kind"], "voices": sp["voices"],
                      **({"role": True} if sp.get("role") else {}),
                      **({"person": sp["person"]} if sp["person"] else {}),
                      **({"fingerprint": [round(float(x), 5) for x in sp["fingerprint"]]} if sp["fingerprint"] is not None else {})}
                     for sp in out],
        "words": words,
        "turns": build_turns(words),
    }


def whose(me: str, mine: list[int], pieces: list[dict], vectors: list, rejected: set[int], everyone: dict, known: dict) -> dict:
    """The speaker the microphone's side is: me, by id or by a name only one person known has; without a me, whom it sounds like."""
    import numpy as np

    told = [vectors[i] for i in mine if vectors[i] is not None]
    centre = unit(np.mean(told, axis=0)) if told else None
    fp = fingerprint(mine, pieces, vectors, rejected)
    called = [p for p in everyone.values() if p["name"] == me]
    if me:
        person = everyone.get(me) or (called[0] if len(called) == 1 else None)
    else:
        person = recognise(fp, centre, known) if told else None
    return {"pieces": [], "centre": centre, "fingerprint": fp, "person": person["id"] if person else None,
            "name": person["name"] if person else me}


def recognise(fp, centre, known: dict) -> dict | None:
    """The known person a group is: the nearest, matched at KNOWN by its fingerprint, or at KNOWN_BRIEFLY
    by its average where too little of it was heard for a fingerprint."""
    if not known:
        return None
    v, bar = (fp, KNOWN) if fp is not None else (centre, KNOWN_BRIEFLY)
    sim, person = max(((float(p["fp"] @ v), p) for p in known.values()), key=lambda x: x[0])
    return person if sim >= bar else None


def carry_names(speakers: list[dict], words: list[dict], before: dict, me: str) -> None:
    """A voice most of whose words were heard before, most of them as one speaker, keeps that speaker's
    name, unless another voice holds more of that speaker's words: then it is a voice split off, and new. The microphone's side keeps it only while `me` is who it was."""
    was = {(round(w["s"], 2), w["w"]): w["spk"] for w in before["words"]}
    old = {sp["id"]: sp for sp in before["speakers"]}
    mine = {sp["id"]: [was.get((round(w["s"], 2), w["w"])) for w in words if w["spk"] == sp["id"]] for sp in speakers}
    seen = {k: Counter(x for x in v if x in old) for k, v in mine.items()}
    heir: dict[str, str] = {}
    for k, c in seen.items():
        for o, n in c.items():
            if o not in heir or n > seen[heir[o]][o]:
                heir[o] = k
    for sp in speakers:
        c = seen[sp["id"]]
        if sp["person"] or not c or c.total() * 2 < len(mine[sp["id"]]) or heir[c.most_common(1)[0][0]] != sp["id"]:
            continue
        o = old[c.most_common(1)[0][0]]
        if MICROPHONE in sp["voices"] and me != before["meta"].get("me", ""):
            continue
        sp.update(name=o["name"], kind=o["kind"], role=o.get("role"), person=o.get("person"), carried=True)
        if o["kind"] != "person":
            sp["fingerprint"] = None


def merge_same_names(speakers: list[dict], words: list[dict], known: dict) -> list[dict]:
    """Voices of one name are one speaker, the first of them; speakers come in order of talking time.
    A voice given the name of someone known joins them, the nearest by voice where two share the name,
    unless it sounds unlike them; two people known apart by voice stay two, and so do two guests."""
    to: dict[str, str] = {}
    kept: list[dict] = []
    for sp in speakers:
        guest = not sp["person"] and sp["name"].startswith("Guest ")
        same = [k for k in kept if not guest and k["kind"] == sp["kind"] and (k["name"] == sp["name"] or (sp["person"] and k["person"] == sp["person"]))]
        into = max((k for k in same if not apart(sp, k, known)), key=lambda k: likeness(sp, k, known), default=None)
        if into is None:
            kept.append(sp)
            continue
        if sp["person"] and not into["person"]:  # someone known joins a voice of their name: the voice is them
            into.update(person=sp["person"], fingerprint=sp["fingerprint"], centre=sp["centre"])
        to[sp["id"]] = into["id"]
        into["voices"] += [v for v in sp["voices"] if v not in into["voices"]]
        if into["fingerprint"] is None:
            into["fingerprint"] = sp["fingerprint"]
    for w in words:
        w["spk"] = to.get(w["spk"], w["spk"])
    if to:
        LOG.write("one speaker by name: " + ", ".join(f"{a} into {b}" for a, b in to.items()))
    return kept


def apart(a: dict, b: dict, known: dict) -> bool:
    """Whether two speakers of one name are two people: two known apart, or one known whom the other sounds unlike."""
    if a["person"] and b["person"]:
        return a["person"] != b["person"]
    return bool(a["person"] or b["person"]) and likeness(a, b, known) < CLEAR


def likeness(a: dict, b: dict, known: dict) -> float:
    """How alike two speakers sound; 1 where one of them was heard too little to tell."""
    va, vb = voice_of(a, known), voice_of(b, known)
    return 1.0 if va is None or vb is None else float(va @ vb)


def voice_of(sp: dict, known: dict):
    """A known person's fingerprint, else the speaker's own, else the average of its pieces."""
    if sp["person"] in known:
        return known[sp["person"]]["fp"]
    return sp["fingerprint"] if sp["fingerprint"] is not None else sp["centre"]


def pieces_of(words: list[dict]) -> list[dict]:
    """Stretches of one service voice, each a few seconds at most, with the words they hold."""
    out: list[dict] = []
    for i, w in enumerate(words):
        if w.get("event"):
            continue
        a, b = w["s"], min(w["e"], w["s"] + WORD_LONGEST)
        p = out[-1] if out else None
        ends = p and p["b"] - p["a"] >= CLUSTER_SHORTEST and words[p["words"][-1]]["w"].rstrip()[-1:] in ".?!-"
        if p and p["voice"] == w["voice"] and a - p["b"] < 0.6 and b - p["a"] < PIECE_LONGEST and not ends:
            p["b"] = max(p["b"], b)
            p["words"].append(i)
        else:
            out.append({"voice": w["voice"], "a": a, "b": b, "words": [i]})
    return out


def fingerprints(pieces: list[dict], words: list[dict], cut, heard: dict, progress: Progress) -> list:
    """Each piece's fingerprint, unit length, or None where the model heard no voice in it. Pieces in
    heard are not heard again; the others are added to it, and pieces no longer there leave it."""
    import numpy as np

    keys = [piece_key(p, words) for p in pieces]
    new = [i for i, k in enumerate(keys) if k not in heard]
    for microphone in (True, False):  # each side from its own sound, where nobody of the other is heard
        side = [i for i in new if (pieces[i]["voice"] == MICROPHONE) == microphone]
        if side:
            for i, v in zip(side, embed(lambda a, b, to: cut(a, b, to, microphone), [pieces[i] for i in side], progress)):
                heard[keys[i]] = v
    LOG.write(f"{len(new)} of {len(pieces)} pieces fingerprinted, the rest heard before")
    for k in set(heard) - set(keys):
        del heard[k]
    return [None if heard[k] is None else unit(np.array(heard[k], dtype=float)) for k in keys]


def piece_key(piece: dict, words: list[dict]) -> str:
    """What names a piece across hearings: its times and its words."""
    return hashlib.sha256(f"{piece['a']:.3f} {piece['b']:.3f} {''.join(words[k]['w'] for k in piece['words'])}".encode()).hexdigest()[:20]


def embed(cut, pieces: list[dict], progress: Progress) -> list:
    """The fingerprints of the pieces, as embed.py prints them."""
    import numpy as np

    cmd = shlex.split(os.environ["SCRIBE_EMBED"]) if os.environ.get("SCRIBE_EMBED") else EMBED
    start, end = min(p["a"] for p in pieces), max(p["b"] for p in pieces)
    progress.doing(f"comparing voices, {len(pieces):,} stretch{"" if len(pieces) == 1 else "es"} of {hms(end - start)} of audio")
    with tempfile.TemporaryDirectory(prefix="scribe-voices-") as tmp:
        wav = Path(tmp) / "audio.wav"
        cut(start, end, wav)
        ask = {"audio": str(wav), "at": start, "pieces": [[p["a"] - start, p["b"] - start] for p in pieces]}
        try:
            r = subprocess.run(cmd, input=json.dumps(ask), capture_output=True, text=True)
        except FileNotFoundError:
            raise Failed(f"{cmd[0]} is not on PATH; it fingerprints the voices")
    if r.returncode:
        raise Failed(f"fingerprinting the voices failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
    return [None if v is None or np.isnan(v).any() else [round(float(x), 5) for x in unit(np.array(v, dtype=float))] for v in json.loads(r.stdout)]


def unit(v):
    import numpy as np

    n = np.linalg.norm(v)
    return v / n if n else v


def group(pieces: list[dict], vectors: list) -> list[list[int]]:
    """The long pieces grouped by voice, by average linkage, then the groups whose averages are alike joined, the
    likest first; groups too small to be a voice left out."""
    import numpy as np
    from scipy.cluster.hierarchy import fcluster, linkage

    long = [i for i, p in enumerate(pieces) if vectors[i] is not None and p["b"] - p["a"] >= CLUSTER_SHORTEST]
    if len(long) < 2:
        return [long] if long else []
    z = linkage(np.array([vectors[i] for i in long]), method="average", metric="cosine")
    found: dict[int, list[int]] = {}
    for i, c in zip(long, fcluster(z, t=1 - SAME_VOICE, criterion="distance")):
        found.setdefault(int(c), []).append(i)
    groups = [g for g in found.values() if len(g) >= GROUP_FEWEST]
    sums = [np.sum([vectors[i] for i in g], axis=0) for g in groups]
    while len(groups) > 1:
        centres = np.array([unit(s) for s in sums])
        alike = np.triu(centres @ centres.T, k=1)
        a, b = np.unravel_index(int(alike.argmax()), alike.shape)
        if alike[a, b] < SAME_AVERAGE:
            break
        groups[a] += groups.pop(b)
        sums[a] = sums[a] + sums.pop(b)
    return sorted((sorted(g) for g in groups), key=lambda g: g[0])


def fingerprint(g: list[int], pieces: list[dict], vectors: list, rejected: set[int] = frozenset()):
    """The group's fingerprint, from its samples; None with too few."""
    import numpy as np

    chosen = samples(g, pieces, vectors, rejected)
    return unit(np.mean([vectors[i] for i in chosen], axis=0)) if chosen else None


def samples(g: list[int], pieces: list[dict], vectors: list, rejected: set[int] = frozenset()) -> list[int]:
    """The pieces a fingerprint of the group is made from: pieces at different moments that match each other,
    none of them rejected by ear; none with too few."""
    import numpy as np

    long = [i for i in g if vectors[i] is not None and i not in rejected and pieces[i]["b"] - pieces[i]["a"] >= SAMPLE_SHORTEST]
    if len(long) < SAMPLES:
        return []
    centre = unit(np.mean([vectors[i] for i in long], axis=0))
    alike = sorted((i for i in long if float(vectors[i] @ centre) >= SAMPLE_ALIKE), key=lambda i: pieces[i]["a"])
    if len(alike) < SAMPLES:
        return []
    step = len(alike) / min(len(alike), SAMPLES_MOST)
    return [alike[int(k * step)] for k in range(min(len(alike), SAMPLES_MOST))]


def assign(pieces: list[dict], vectors: list, speakers: list[dict]) -> tuple[list[int | None], list[bool]]:
    """Each piece's speaker: its group's, else the one it clearly sounds like, else that of the nearest
    clear piece of its service voice, else the speaker most of that service voice went to; and
    whether the piece clearly sounds like them. None is left to a piece whose service voice, on
    average, sounds unlike the speaker most of it went to: that is someone else."""
    import numpy as np

    owner: list[int | None] = [None] * len(pieces)
    clear = [False] * len(pieces)
    for k, sp in enumerate(speakers):
        for i in sp["pieces"]:
            owner[i], clear[i] = k, True
    centres = np.array([sp["centre"] for sp in speakers]) if speakers else None
    for i, v in enumerate(vectors):
        if owner[i] is not None or v is None or centres is None:
            continue
        sims = centres @ v
        order = np.argsort(-sims)
        second = sims[order[1]] if len(order) > 1 else -1.0
        if sims[order[0]] > CLEAR and sims[order[0]] - second > MARGIN:
            owner[i], clear[i] = int(order[0]), True
    most: dict[str, dict[int, float]] = {}
    for i, p in enumerate(pieces):
        if clear[i]:
            m = most.setdefault(p["voice"], {})
            m[owner[i]] = m.get(owner[i], 0.0) + p["b"] - p["a"]
    strangers = set()
    for voice, m in most.items():
        own = [vectors[i] for i, p in enumerate(pieces) if p["voice"] == voice and vectors[i] is not None]
        if len(own) >= GROUP_FEWEST and float(centres[max(m, key=m.get)] @ unit(np.mean(own, axis=0))) < SAME_AVERAGE:
            strangers.add(voice)
    for i, p in enumerate(pieces):
        if clear[i] or p["voice"] in strangers:
            continue
        near = [(max(pieces[j]["a"] - p["b"], p["a"] - pieces[j]["b"]), owner[j]) for j in range(len(pieces))
                if clear[j] and pieces[j]["voice"] == p["voice"]]
        if near and min(near, key=lambda x: x[0])[0] < NEAR:
            owner[i] = min(near, key=lambda x: x[0])[1]
        elif most.get(p["voice"]):
            owner[i] = max(most[p["voice"]].items(), key=lambda x: x[1])[0]
    return owner, clear


def label(speakers: list[dict], owner: list, pieces: list[dict], words: list[dict]) -> None:
    """Each speaker's id: the service voice most of its words carried (speaker_0), apart where two share one;
    and the service voices it holds words of."""
    count: dict[int, dict[str, int]] = {}
    for i, p in enumerate(pieces):
        if owner[i] is not None:
            c = count.setdefault(owner[i], {})
            c[p["voice"]] = c.get(p["voice"], 0) + len(p["words"])
    taken: set[str] = set()
    for k, sp in enumerate(speakers):
        c = count.get(k, {})
        base = max(c.items(), key=lambda x: x[1])[0] if c else (sp["person"] or "voice")
        sid, n = base, 1
        while sid in taken:
            n += 1
            sid = f"{base}-{n}"
        taken.add(sid)
        sp["id"], sp["voices"], sp["kind"] = sid, sorted(c, key=lambda v: -c[v]), "person"


NAMES_SCHEMA = {
    "type": "object",
    "properties": {
        "voices": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "voice": {"type": "string"},
                    "kind": {"type": "string", "enum": ["person", "not-a-person"]},
                    "name": {"type": "string", "description": "The label a reader sees: a name, a role, or what the voice is"},
                    "role": {"type": "boolean", "description": "true where name is a role such as Host, false where it is the person's own name"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    "evidence": {"type": "array", "items": {"type": "object", "properties": {"turn": {"type": "string"}, "why": {"type": "string"}},
                                                            "required": ["turn", "why"]}},
                },
                "required": ["voice", "kind", "name", "role", "confidence", "evidence"],
            },
        },
    },
    "required": ["voices"],
}


NAMES_SYSTEM = """You label the speakers in an automatic transcript of a recording. The
voices were told apart by how they sound, and each turn carries its voice's label. Some voices
are named already, as people known by voice or named before, and carry their name; you label
the others, which you are given the labels of. Your labels are used as they are, and can be corrected later.

Work out who each voice is from what is said: self-introductions, being addressed by name (the
person addressed usually speaks next), others talking about them, what they say about themselves.
The transcription may misspell names; take the spelling from what is known about the recording or
from the list of expected people when one of them is meant.

For a person, name is who they are when the recording or what is known about it establishes that;
otherwise their role, such as "Host", "Moderator" or "Audience member 1", numbering the people of
one role in the order they first speak. Never invent a name: an unknown person keeps a role, with
low confidence.

Two voices can be one person, heard differently; give them the exact same name.

Kind "not-a-person" is a voice that is no single person: audience laughter or applause, a video or
ad playing aloud, fragments of crosstalk. Its name says in a few words what it is, such as "Audience
laughter", "Video clip" or "Crosstalk", and voices of the same sort get the same name.

Cite the turn ids your answer rests on, and say why."""


def name_unknown(unknown: list[dict], speakers: list[dict], words: list[dict], names: list[str], context: str, model: str,
                 progress: Progress) -> None:
    """Claude's label for each voice nobody knows; one it leaves unnamed is Guest 1, 2, ..."""
    turns = build_turns(words)
    named = labels([sp for sp in speakers if sp["name"]])
    shown = {sp["id"]: named.get(sp["id"], sp["id"]) for sp in speakers}
    name_of = {named[sp["id"]]: sp["name"] for sp in speakers if sp["id"] in named}
    air = talking_time(stretches(words))
    info = "\n".join(f"- {sp['id']}: {air.get(sp['id'], 0.0) / 60:.1f} min of speech" for sp in unknown)
    prompt = (known_about(context)
              + (f"People expected in this conversation (may be incomplete): {', '.join(names)}\n\n" if names else "")
              + f"Voices to label:\n{info}\n\nTranscript:\n{transcript_lines(turns, lambda t: shown[t['spk']])}")
    answer = claude(NAMES_SYSTEM, prompt, NAMES_SCHEMA, model, progress, "naming the voices")
    said = {p["voice"]: p for p in answer["voices"]}
    asked = {sp["id"] for sp in unknown}
    guests = max((int(sp["name"][6:]) for sp in speakers if sp["id"] not in asked and re.fullmatch(r"Guest \d+", sp["name"])), default=0)
    for sp in unknown:
        p = said.get(sp["id"]) or {}
        sp["kind"] = p.get("kind", "person")
        sp["role"] = p.get("role", False)
        sp["name"] = name_of.get(p.get("name"), p.get("name")) or ("" if sp["kind"] == "person" else NOT_A_PERSON)
        if not sp["name"]:
            guests += 1
            sp["name"] = f"Guest {guests}"
        if sp["kind"] != "person":
            sp["fingerprint"] = None
    LOG.write("voices named: " + ", ".join(f"{sp['id']}={sp['name']}" for sp in unknown))
