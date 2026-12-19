"""`scribe voices`: who said each word, told apart by voice fingerprint.

The transcription service tells voices apart in each request on its own, and in a noisy
room takes some people for one another. Here every stretch of one service voice is
fingerprinted on this machine, the stretches are grouped by how alike they sound, and a
group that sounds like someone known is that person. Claude names the groups nobody knows,
from what they say; a group it cannot name stays a role or "Guest 1".

The fingerprints come from the embedding model of pyannote's speaker-diarization-community-1,
run on the CPU by embed.py beside this file, the one program that loads it. $SCRIBE_EMBED
names another command that does embed.py's job, which reads {"audio": wav, "pieces": [[from, to], ...]}
and prints one fingerprint, or null, per piece.
"""

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from scribe.common import LOG, Failed, Progress, claude, hms, transcript_lines
from scribe.conversation import NOT_A_PERSON, build_turns, fix_strays, known_about, stretches, talking_time, words_of
from scribe.words import Audio, pcm


EMBED = ["uv", "run", "--script", "--quiet", str(Path(__file__).resolve().parent / "embed.py")]
WORD_LONGEST = 1.5
"""Seconds: the service stretches the last word before a silence over that silence, so a word longer than this is cut here."""
PIECE_LONGEST = 10.0
"""Seconds: a piece is short enough to hold one person where the service missed a change of speaker."""
CLUSTER_SHORTEST = 1.2
"""Seconds: pieces at least this long are grouped; a shorter one goes to the group it sounds clearly like."""
SAME_VOICE = 0.45
"""Cosine similarity, on average, above which two groups of pieces are one voice."""
GROUP_FEWEST = 3
"""Pieces: a group with fewer is no voice of its own; its pieces go where they sound like."""
KNOWN = 0.6
"""Cosine similarity of a group's fingerprint to a person's above which the group is that person.
Max's matched him at 0.91 across recordings, the nearest other person at 0.35."""
CLEAR, MARGIN = 0.35, 0.2
"""A piece clearly sounds like a voice when it matches it this well, and this much better than the next."""
NEAR = 15.0
"""Seconds: an unclear piece takes the voice of the nearest clear piece of its service voice this close."""
SAMPLES, SAMPLE_SHORTEST, SAMPLE_ALIKE = 5, 2.0, 0.5
"""A fingerprint is made from at least SAMPLES pieces of SAMPLE_SHORTEST seconds at different
moments, each matching the group's average at SAMPLE_ALIKE or better, which drops a piece holding a second voice."""
SAMPLES_MOST = 12


def hear(words_out: dict, audio: list[Audio], people: list[dict], names: list[str] = (), context: str = "", me: str = "",
         model: str = "opus", progress: Progress | None = None) -> dict:
    """conversation.json from the words step's output and the audio its times refer to.

    people are the known: {"id", "name", "fingerprint"}. names are people expected whose voice is not known."""
    import numpy as np

    progress = progress or Progress([])
    words = words_of(words_out)
    pieces = pieces_of(words)
    vectors = embed(audio, words_out, pieces, progress)
    known = [p for p in people if p.get("fingerprint")]
    groups = group(pieces, vectors)
    speakers = []
    for g in groups:
        fp = fingerprint(g, pieces, vectors)
        centre = unit(np.mean([vectors[i] for i in g], axis=0))
        sims = [(float(unit(np.array(p["fingerprint"])) @ (fp if fp is not None else centre)), p) for p in known]
        best = max(sims, key=lambda x: x[0], default=(0.0, None))
        person = best[1] if best[0] >= KNOWN else None
        same = next((sp for sp in speakers if person and sp.get("person") == person["id"]), None)
        if same:
            same["pieces"] += g
            continue
        speakers.append({"pieces": list(g), "centre": centre, "fingerprint": fp, "person": person["id"] if person else None,
                         "name": person["name"] if person else ""})
    for p in known:  # someone known whose voice formed no group of its own can still say a few clear words
        if not any(sp["person"] == p["id"] for sp in speakers):
            speakers.append({"pieces": [], "centre": unit(np.array(p["fingerprint"])), "fingerprint": None, "person": p["id"], "name": p["name"], "quiet": True})
    owner = assign(pieces, vectors, speakers)
    for v in sorted({p["voice"] for i, p in enumerate(pieces) if owner[i] is None}):  # heard too little to tell: a voice of its own
        speakers.append({"pieces": [], "centre": None, "fingerprint": None, "person": None, "name": ""})
        for i, p in enumerate(pieces):
            if owner[i] is None and p["voice"] == v:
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
    moved = fix_strays(words)
    LOG.write(f"{moved} words moved off a speaker silent for 90 s either side")
    heard = {w["spk"] for w in words}
    out = [sp for sp in speakers if sp["id"] in heard]
    unknown = [sp for sp in out if not sp["person"]]
    if unknown:
        name_unknown(unknown, out, words, names, context, model, progress)
        out = merge_same_names(out, words)
    else:
        LOG.write("every voice is someone known; Claude is not asked")
    air = talking_time(stretches(words))
    out.sort(key=lambda sp: (sp["kind"] != "person", -air.get(sp["id"], 0.0)))
    me_name = next((p["name"] for p in people if p["id"] == me), me)
    return {
        "meta": {"source": Path(words_out["audio"][0]["file"] or "").name if words_out.get("audio") else "",
                 "sha256": words_out["audio"][0]["sha256"] if words_out.get("audio") else "",
                 "date": "", "duration": round(words_out.get("to") or (words[-1]["e"] if words else 0.0), 2),
                 "language": words_out.get("language"), "me": me_name, "transcription": words_out.get("transcription", "")},
        "speakers": [{"id": sp["id"], "name": sp["name"], "kind": sp["kind"], "voices": sp["voices"],
                      **({"person": sp["person"]} if sp["person"] else {}),
                      **({"named": True} if sp.get("named") else {}),
                      **({"fingerprint": [round(float(x), 5) for x in sp["fingerprint"]]} if sp["fingerprint"] is not None else {})}
                     for sp in out],
        "words": words,
        "turns": build_turns(words),
    }


def merge_same_names(speakers: list[dict], words: list[dict]) -> list[dict]:
    """Voices Claude gave one name are one speaker, the first of them, unless one of them is someone known."""
    first: dict[tuple, dict] = {}
    to: dict[str, str] = {}
    for sp in speakers:
        k = (sp["kind"], sp["name"])
        if sp["person"] or sp["name"].startswith("Guest ") or k not in first or first[k]["person"]:
            first.setdefault(k, sp)
            continue
        to[sp["id"]] = first[k]["id"]
        first[k]["voices"] += [v for v in sp["voices"] if v not in first[k]["voices"]]
        first[k]["fingerprint"] = first[k]["fingerprint"] if first[k]["fingerprint"] is not None else sp["fingerprint"]
    for w in words:
        w["spk"] = to.get(w["spk"], w["spk"])
    return [sp for sp in speakers if sp["id"] not in to]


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


def embed(audio: list[Audio], words_out: dict, pieces: list[dict], progress: Progress) -> list:
    import numpy as np

    cmd = shlex.split(os.environ["SCRIBE_EMBED"]) if os.environ.get("SCRIBE_EMBED") else EMBED
    start = words_out.get("from") or 0.0
    end = words_out.get("to") or sum(a.seconds for a in audio)
    progress.say(f"fingerprinting {len(pieces)} stretches of {hms(end - start)} of audio")
    with tempfile.TemporaryDirectory(prefix="scribe-voices-") as tmp:
        wav = Path(tmp) / "audio.wav"
        pcm(audio, start, end, wav, fmt="wav")
        ask = {"audio": str(wav), "pieces": [[p["a"] - start, p["b"] - start] for p in pieces]}
        try:
            r = subprocess.run(cmd, input=json.dumps(ask), capture_output=True, text=True)
        except FileNotFoundError:
            raise Failed(f"{cmd[0]} is not on PATH; it fingerprints the voices")
    if r.returncode:
        raise Failed(f"fingerprinting the voices failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
    got = json.loads(r.stdout)
    return [unit(np.array(v, dtype=float)) if v is not None and not np.isnan(v).any() else None for v in got]


def unit(v):
    import numpy as np

    n = np.linalg.norm(v)
    return v / n if n else v


def group(pieces: list[dict], vectors: list) -> list[list[int]]:
    """The long pieces grouped by voice, by average linkage; groups too small to be a voice left out."""
    import numpy as np
    from scipy.cluster.hierarchy import fcluster, linkage

    long = [i for i, p in enumerate(pieces) if vectors[i] is not None and p["b"] - p["a"] >= CLUSTER_SHORTEST]
    if len(long) < 2:
        return [long] if long else []
    z = linkage(np.array([vectors[i] for i in long]), method="average", metric="cosine")
    found: dict[int, list[int]] = {}
    for i, c in zip(long, fcluster(z, t=1 - SAME_VOICE, criterion="distance")):
        found.setdefault(int(c), []).append(i)
    return sorted((g for g in found.values() if len(g) >= GROUP_FEWEST), key=lambda g: pieces[g[0]]["a"])


def fingerprint(g: list[int], pieces: list[dict], vectors: list):
    """The group's fingerprint, from pieces at different moments that match each other; None with too few."""
    import numpy as np

    long = [i for i in g if pieces[i]["b"] - pieces[i]["a"] >= SAMPLE_SHORTEST]
    if len(long) < SAMPLES:
        return None
    centre = unit(np.mean([vectors[i] for i in long], axis=0))
    alike = sorted((i for i in long if float(vectors[i] @ centre) >= SAMPLE_ALIKE), key=lambda i: pieces[i]["a"])
    if len(alike) < SAMPLES:
        return None
    step = len(alike) / min(len(alike), SAMPLES_MOST)
    chosen = [alike[int(k * step)] for k in range(min(len(alike), SAMPLES_MOST))]
    return unit(np.mean([vectors[i] for i in chosen], axis=0))


def assign(pieces: list[dict], vectors: list, speakers: list[dict]) -> list[int | None]:
    """Each piece's speaker: its group's, else the one it clearly sounds like, else that of the nearest
    clear piece of its service voice, else the speaker most of that service voice went to."""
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
    for i, p in enumerate(pieces):
        if clear[i]:
            continue
        near = [(max(pieces[j]["a"] - p["b"], p["a"] - pieces[j]["b"]), owner[j]) for j in range(len(pieces))
                if clear[j] and pieces[j]["voice"] == p["voice"]]
        if near and min(near, key=lambda x: x[0])[0] < NEAR:
            owner[i] = min(near, key=lambda x: x[0])[1]
        elif most.get(p["voice"]):
            owner[i] = max(most[p["voice"]].items(), key=lambda x: x[1])[0]
    return owner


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
                    "named": {"type": "boolean", "description": "true where name is who the person is, not a role"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    "evidence": {"type": "array", "items": {"type": "object", "properties": {"turn": {"type": "string"}, "why": {"type": "string"}},
                                                            "required": ["turn", "why"]}},
                },
                "required": ["voice", "kind", "name", "confidence", "evidence"],
            },
        },
    },
    "required": ["voices"],
}


NAMES_SYSTEM = """You label the speakers in an automatic transcript of a recording. The
voices were told apart by how they sound, and each turn carries its voice's label. Some voices
are people already known by voice and carry their name; you label the others, which you are
given the labels of. Your labels are used as they are, and can be corrected later.

Work out who each voice is from what is said: self-introductions, being addressed by name (the
person addressed usually speaks next), others talking about them, what they say about themselves.
The transcription may misspell names; take the spelling from what is known about the recording or
from the list of expected people when one of them is meant.

For a person, name is who they are when the recording or what is known about it establishes that,
with named true; otherwise their role, such as "Host", "Moderator" or "Audience member 1", numbering
the people of one role in the order they first speak, with named false. Never invent a name: an
unknown person keeps a role, with low confidence.

Two voices can be one person, heard differently; give them the exact same name.

Kind "not-a-person" is a voice that is no single person: audience laughter or applause, a video or
ad playing aloud, fragments of crosstalk. Its name says in a few words what it is, such as "Audience
laughter", "Video clip" or "Crosstalk", and voices of the same sort get the same name.

Cite the turn ids your answer rests on, and say why."""


def name_unknown(unknown: list[dict], speakers: list[dict], words: list[dict], names: list[str], context: str, model: str,
                 progress: Progress) -> None:
    """Claude's label for each voice nobody knows; one it leaves unnamed is Guest 1, 2, ..."""
    turns = build_turns(words)
    shown = {sp["id"]: sp["name"] or sp["id"] for sp in speakers}
    air = talking_time(stretches(words))
    info = "\n".join(f"- {sp['id']}: {air.get(sp['id'], 0.0) / 60:.1f} min of speech" for sp in unknown)
    prompt = (known_about(context)
              + (f"People expected in this conversation (may be incomplete): {', '.join(names)}\n\n" if names else "")
              + f"Voices to label:\n{info}\n\nTranscript:\n{transcript_lines(turns, lambda t: shown[t['spk']])}")
    answer = claude(NAMES_SYSTEM, prompt, NAMES_SCHEMA, model, progress, "naming the voices")
    said = {p["voice"]: p for p in answer["voices"]}
    guests = 0
    for sp in unknown:
        p = said.get(sp["id"]) or {}
        sp["kind"] = p.get("kind", "person")
        sp["name"] = p.get("name") or ("" if sp["kind"] == "person" else NOT_A_PERSON)
        sp["named"] = bool(p.get("named")) and sp["kind"] == "person" and bool(sp["name"])
        if not sp["name"]:
            guests += 1
            sp["name"] = f"Guest {guests}"
        if sp["kind"] != "person":
            sp["fingerprint"] = None
    LOG.write("voices named: " + ", ".join(f"{sp['id']}={sp['name']}" for sp in unknown))
