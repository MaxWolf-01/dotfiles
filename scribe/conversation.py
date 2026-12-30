"""conversation.json: words, speakers and turns, and the rules that build turns from words.

Its shape, as `scribe voices` prints it and every later step reads it:

    {"meta": {"source", "sha256", "date", "duration", "language", "me", "url"?, "transcription", "built"},
     "speakers": [{"id", "name", "kind": "person|not-a-person", "voices": [...], "role"?, "person"?, "fingerprint"?}],
     "words": [{"w", "s", "e", "voice", "spk", "event"?}],
     "turns": [{"id", "spk", "s", "e", "w0", "w1", "text"}],
     "stretches"?: [{"at", "seconds", "clock", "recording"}]}

Times are seconds of the conversation's audio. `stretches`, where a project made the
conversation from recordings, turns a time back into the clock time it was said at.
A speaker's `person` is the id of someone `scribe` knows by voice; their `name` follows
that person's. `role` is true where the name says only what someone did, such as "Host".
"""

import datetime as dt
import hashlib
import json
import re

from scribe.common import hms


def words_of(response: dict) -> list[dict]:
    """Words in the order spoken, each with its voice, times and a leading space where one was heard.
    A word's index in this list is its identity: turn ids name the turn's first word."""
    words, gap = [], ""
    for x in response["words"]:
        if x["type"] == "spacing":
            gap = " "
            continue
        words.append({
            "w": (gap if words else "") + x["text"],
            "s": round(x["start"], 3),
            "e": round(x["end"], 3),
            "voice": x.get("speaker_id") or "unknown",
            **({"event": True} if x["type"] == "audio_event" else {}),
        })
        gap = ""
    return words


def stretches(words: list[dict], by: str = "spk", max_gap: float = 1.0) -> list[dict]:
    """Stretches of speech: runs of words with the same `by` label, less than max_gap apart.
    Tagged sounds such as laughter are left out."""
    out: list[dict] = []
    for i, w in enumerate(words):
        if w.get("event"):
            continue
        if out and out[-1]["who"] == w[by] and w["s"] - out[-1]["e"] <= max_gap:
            out[-1]["e"] = max(out[-1]["e"], w["e"])
            out[-1]["words"].append(i)
        else:
            out.append({"s": w["s"], "e": w["e"], "who": w[by], "words": [i]})
    return out


PAUSE = 0.6
"""Seconds of silence that end an utterance."""


def by_utterance(spoken: list[list[dict]]) -> list[dict]:
    """The words of several streams heard at once, as a transcription gives them, in one order: an utterance, up to a
    sentence's end or a pause, stays whole where another stream speaks into it, which then follows it."""
    keyed = []
    for words in spoken:
        begun, last, gap = 0.0, None, []
        for x in words:
            if x["type"] == "spacing":
                gap.append(x)
                continue
            if (last is None or x["start"] - last["end"] > PAUSE or x.get("speaker_id") != last.get("speaker_id")
                    or SENTENCE_END.search(last["text"])):
                begun = x["start"]
            keyed += [(begun, y) for y in (*gap, x)]
            last, gap = x, []
    return [x for _, x in sorted(keyed, key=lambda k: k[0])]


def talking_time(runs: list[dict]) -> dict[str, float]:
    total: dict[str, float] = {}
    for st in runs:
        total[st["who"]] = total.get(st["who"], 0.0) + st["e"] - st["s"]
    return total


STRAY_LONGEST = 5.0
"""Seconds: a stretch at most this long can be a stray."""
STRAY_WINDOW = 90.0
"""Seconds either side in which the stray's speaker says nothing else."""
STRAY_TALKER = 120.0
"""Seconds: only a speaker who talks longer than this in all can have strays."""


def fix_strays(words: list[dict], keep: set[int] = frozenset()) -> int:
    """A stretch no longer than STRAY_LONGEST from a speaker who says nothing else within
    STRAY_WINDOW either side, but talks more than STRAY_TALKER in all, goes to the nearest other
    speaker, and so do its words. Someone who only ever speaks briefly, a waiter say, keeps their
    own label. A stretch holding a word in keep stays where it is. Returns the number of words moved."""
    runs = stretches(words)
    total = talking_time(runs)
    moved = 0
    for i, st in enumerate(runs):
        who, s, e = st["who"], st["s"], st["e"]
        if e - s > STRAY_LONGEST or total[who] <= STRAY_TALKER or keep.intersection(st["words"]):
            continue
        if any(o["who"] == who and o["e"] > s - STRAY_WINDOW and o["s"] < e + STRAY_WINDOW for j, o in enumerate(runs) if j != i):
            continue
        others = [o for o in runs if o["who"] != who]
        if not others:
            continue
        to = min(others, key=lambda o: max(0.0, o["s"] - e, s - o["e"]))["who"]
        for k in st["words"]:
            words[k]["spk"] = to
            moved += 1
        for w in words:  # the sounds inside the stretch go with it
            if w.get("event") and w["spk"] == who and s <= w["s"] <= e:
                w["spk"] = to
        st["who"] = to
    return moved


TURN_LONGEST = 45.0
"""Seconds: a turn this long ends at its next sentence end, so that the notes can cite, and a
chapter start, inside a monologue such as a talk."""
SENTENCE_END = re.compile(r"[.?!][\"')\]]*$")


def build_turns(words: list[dict]) -> list[dict]:
    turns: list[dict] = []
    for i, w in enumerate(words):
        long = turns and w["s"] - turns[-1]["s"] >= TURN_LONGEST and SENTENCE_END.search(words[i - 1]["w"])
        if turns and turns[-1]["spk"] == w["spk"] and not long:
            turns[-1]["e"] = max(turns[-1]["e"], w["e"])
            turns[-1]["w1"] = i + 1
        else:
            turns.append({"id": f"t{i}", "spk": w["spk"], "s": w["s"], "e": w["e"], "w0": i, "w1": i + 1})
    for t in turns:
        t["text"] = "".join(w["w"] for w in words[t["w0"] : t["w1"]]).strip()
    return turns


NOT_A_PERSON = "Not a person"
"""The label of a voice that is no person and has no description of its own; such voices stay apart."""


def people(conv: dict) -> list[dict]:
    return [sp for sp in conv["speakers"] if sp["kind"] == "person"]


def labels(speakers: list[dict]) -> dict[str, str]:
    """What each speaker, by id, is called wherever names are shown: their name, and where two share it, what tells
    them apart. People known by voice carry their person id, "Alex (alex-ortner)"; someone who only has the name of
    a person known by voice is "Alex (unconfirmed)". Two nobody knows by voice, as a person and a sound of one name,
    are numbered."""
    out = {}
    for sp in speakers:
        same = [o for o in speakers if o["name"] == sp["name"]]
        known = [o for o in same if o.get("person")]
        rest = [o["id"] for o in same if not o.get("person")]
        if sp.get("person"):
            tag = sp["person"] if len(known) > 1 else ""
        else:
            number = str(rest.index(sp["id"]) + 1) if rest.index(sp["id"]) else ""
            tag = f"{'unconfirmed' if known else ''} {number}".strip()
        out[sp["id"]] = sp["name"] + (f" ({tag})" if tag else "")
    return out


def with_surnames(to: dict[str, str]) -> dict[str, str]:
    """The renames, and for a person whose first name stayed, their surname alone: notes say both."""
    surnames = {}
    for old, new in to.items():
        o, n = old.split(), new.split()
        if len(o) == len(n) > 1 and o[:-1] == n[:-1]:
            surnames[o[-1]] = n[-1]
    return {**surnames, **to}


def known_about(context: str) -> str:
    """The context the recording came with, as the opening of a prompt to Claude."""
    return f"What is known about this recording:\n{context}\n\n" if context else ""


def clock_at(conv: dict, s: float) -> dt.datetime | None:
    """The clock time a moment of the conversation was said at, where its stretches say."""
    for st in reversed(conv.get("stretches") or []):
        if s >= st["at"]:
            return dt.datetime.fromisoformat(st["clock"]) + dt.timedelta(seconds=s - st["at"])
    return None


def when(conv: dict, s: float) -> str:
    """A moment as a reader sees it: the clock time where the conversation has one, else m:ss into it."""
    at = clock_at(conv, s)
    return at.strftime("%H:%M:%S") if at else hms(s)


def shape_of(conv: dict) -> str:
    """A digest of who said which word when, which names leave alone: what the notes and the
    clean-up are made from, so renaming someone makes neither again."""
    words = [(w["w"], w["s"], w["e"], w["spk"], bool(w.get("event"))) for w in conv["words"]]
    kinds = sorted((sp["id"], sp["kind"]) for sp in conv["speakers"])
    return hashlib.sha256(json.dumps([words, kinds]).encode()).hexdigest()
