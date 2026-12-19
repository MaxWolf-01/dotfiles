"""`scribe notes`: Claude's notes on a conversation, in analysis.json's shape.

One call drafts them, a second edits the prose against max's writing standard and checks every
attribution against the turns it cites, and code then enforces what neither call can be trusted
with: quotes verbatim, citations real, no bare turn id in prose.
"""

import datetime as dt
import difflib
import json
import re
from pathlib import Path

from scribe.common import LOG, Progress, claude
from scribe.common import transcript_lines
from scribe.conversation import known_about


REFS = {"type": "array", "items": {"type": "string"}, "description": "turn ids, e.g. t12"}
ITEMS = {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}, "turns": REFS}, "required": ["text", "turns"]}}
ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "people": {
            "type": "array",
            "items": {"type": "object", "properties": {"speaker": {"type": "string"}, "sketch": {"type": "string"}}, "required": ["speaker", "sketch"]},
        },
        "chapters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "start_turn": {"type": "string"}, "summary": {"type": "string"}},
                "required": ["title", "start_turn", "summary"],
            },
        },
        "follow_ups": ITEMS,
        "open_threads": ITEMS,
        "mentions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["person", "work", "tool", "organisation", "place", "date", "other"]},
                    "note": {"type": "string"},
                    "turns": REFS,
                },
                "required": ["name", "kind", "note", "turns"],
            },
        },
        "quotes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"turn": {"type": "string"}, "text": {"type": "string"}, "note": {"type": "string"}},
                "required": ["turn", "text", "note"],
            },
        },
    },
    "required": ["title", "summary", "people", "chapters", "follow_ups", "open_threads", "mentions", "quotes"],
}


PROSE = ["title", "summary", "people[].sketch", "chapters[].title", "chapters[].summary", "follow_ups[].text",
         "open_threads[].text", "mentions[].note", "quotes[].note"]
"""The fields of the notes that are prose. quotes[].text is a quote, not prose."""
TITLES = {"title", "chapters[].title"}
"""Prose fields shown without references, so they carry none."""
NOTES_SYSTEM = """You write the notes for a recorded conversation, from its automatic transcript.
The notes are read later, a day or a year after, by {reader} and by agents looking for context.
They must let a reader find what was discussed, who argued what, what was agreed or left open,
and what was promised, without reading the transcript.

The transcript: one turn per line, "<turn id> [<time>] <speaker>: <text>". Turn ids are t and a
number; the numbers are not consecutive. The transcript comes from speech recognition, so names
and jargon may be misspelled and crosstalk garbled; write the correct spelling where context makes
it clear. Speaker labels are usually right, but a short turn inside someone else's speech can be
misattributed; weigh content over labels there. Sounds such as [laughs] are tagged in brackets.

Write the notes in English, whatever language is spoken. Quotes stay in the language spoken.

Every claim about who said or did what cites the turns it rests on, inline, as [t12] or [t12, t40].
A turn id appears nowhere else in the prose: never write "at t12" or "t12-t40", and never in a
title; the citation in brackets is the only form. Use the speakers' names exactly as the transcript
labels them. Write no statistics: no counts of words, turns or minutes of speech. Those are
measured elsewhere.

- title: what the conversation was about, a few words, no clickbait.
- summary: one paragraph of three to six sentences, under 130 words: what the conversation was about
  and where it ended up. Cite the one or two turns that best support each sentence, not every turn.
- people: one entry per speaker, two to four sentences: their role in this conversation and the
  positions they took; a character sketch is welcome when the transcript supports it. Cite sparingly.
- chapters: consecutive topic segments covering the whole conversation in order, each starting at
  the turn where the topic begins. A chapter is usually 3 to 10 minutes. Summary: two to four
  sentences, with citations.
- follow_ups: commitments, invitations, plans, dates, things someone will send or do.
- open_threads: questions argued and not settled, disagreements left standing.
- mentions: people, works, tools, organisations, places and dates referred to, spelled correctly,
  with a note on why each came up.
- quotes: 5 to 12 short verbatim excerpts worth keeping. "text" is copied exactly, character for
  character, from the one turn it comes from; "note" says why it matters.
Write plainly: short sentences, concrete facts, no filler, no superlatives, straight quotes, no em dashes."""
EDIT_SYSTEM = f"""You are the copy editor for conversation notes stored as JSON. Return the same JSON
with every prose field edited: {", ".join(PROSE)}.

Two jobs:
1. Check every attribution against the cited turns, which you are given with their speakers. Where a
   sentence says a person said, asked, claimed or did something that the cited turns do not show that
   person doing, rewrite it to match the turns or remove it. Keep the [t12] citations. A turn id
   written anywhere but in a bracketed citation becomes a citation or goes; titles carry none.
2. Edit the prose to the writing standard below: cut what the reader would not miss, plain words,
   active voice, no em dashes, straight quotes. The notes stay in English, and they carry no
   statistics of their own: no counts of words, turns or minutes.

Never change quotes[].text, any turn id, start_turn, speaker, name or kind. Keep every item unless
its only content was a wrong attribution.

The writing standard:

"""
CITATION = re.compile(r"\[(t\d+(?:\s*,\s*t\d+)*)\]")
IDS_IN_BRACKETS = re.compile(r"\[\s*t\d+(?:\s*(?:,|;|-|–|to|and)\s*t\d+)*\s*\]")
BARE_ID = re.compile(r"\bt(\d+)(?:\s*(?:-|–|to)\s*t(\d+))?\b")


def notes(conv: dict, context: str = "", model: str = "opus", progress: Progress | None = None) -> dict:
    """Two Claude calls, the draft and the edit, then the checks code enforces in fit_notes."""
    progress = progress or Progress([])
    me = conv["meta"].get("me")
    reader = f"{me}, one of the speakers," if me else "the person who recorded it"
    names = {sp["id"]: sp["name"] for sp in conv["speakers"]}
    draft = claude(NOTES_SYSTEM.replace("{reader}", reader), known_about(context) + transcript_lines(conv["turns"], lambda t: names[t["spk"]]),
                   ANALYSIS_SCHEMA, model, progress, "drafting the notes")
    by_id = {t["id"]: t for t in conv["turns"]}
    cited = sorted({i for i in re.findall(r"\bt\d+\b", json.dumps(draft)) if i in by_id}, key=lambda i: int(i[1:]))
    edited = claude(EDIT_SYSTEM + style_guide(progress),
                    f"Notes:\n{json.dumps(draft, ensure_ascii=False, indent=1)}\n\n"
                    f"Cited turns:\n{transcript_lines([by_id[i] for i in cited], lambda t: names[t['spk']])}",
                    ANALYSIS_SCHEMA, model, progress, "editing the notes")
    # the model claude -p resolved the alias to, as its two results report it
    ids = sorted({u.get("canonicalModel", m) for r in progress.calls[-2:] for m, u in r.get("modelUsage", {}).items()})
    return {**fit_notes(edited, conv), "generated": {
        "model": model, **({"model_id": ", ".join(ids)} if ids else {}), "at": dt.datetime.now().isoformat(timespec="seconds")}}


def style_guide(progress: "Progress") -> str:
    """The writing-for-humans skill's SKILL.md and CATALOGUE.md, from its newest installed version."""
    roots = sorted(
        Path.home().glob(".claude/plugins/cache/*/mx/*/skills/writing-for-humans"),
        key=lambda p: [int(x) if x.isdigit() else 0 for x in p.parent.parent.name.split(".")],
    )
    if not roots:
        progress.say("note: the writing-for-humans skill is not installed here, so the edit pass runs without its catalogue")
        LOG.write("writing-for-humans skill not found; the edit pass ran without it")
        return "(not available on this machine; edit to the two jobs above)"
    LOG.write(f"style guide: {roots[-1]}")
    return "\n\n".join((roots[-1] / f).read_text() for f in ("SKILL.md", "CATALOGUE.md") if (roots[-1] / f).exists())


def prose_fields(an: dict):
    """(container, key, path) for every prose field of the notes, as PROSE lists them."""
    for path in PROSE:
        if "[]." in path:
            group, key = path.split("[].")
            for item in an[group]:
                yield item, key, path
        else:
            yield an, path, path


def fit_notes(an: dict, conv: dict) -> dict:
    """The notes fitted to the conversation's current turns, every fix logged:
    - an id whose turn no longer starts there, after speakers merged, points at the turn now holding its word
    - a quote is a verbatim substring of its turn: repaired to the turn's own words when nearly identical, else dropped
    - a citation to a missing turn is removed, never shown
    - a bare turn id in prose becomes a citation, and titles carry none
    Runs after every notes call and before every render, so the outputs always fit."""
    by_id = {t["id"]: t for t in conv["turns"]}

    def fit(tid: str) -> str:
        if tid in by_id or not re.fullmatch(r"t\d+", tid):
            return tid
        k = int(tid[1:])
        return next((t["id"] for t in conv["turns"] if t["w0"] <= k < t["w1"]), tid)

    def cite(ids: list[str], where: str) -> str:
        ids = list(dict.fromkeys(fit(x) for x in ids))
        gone = [x for x in ids if x not in by_id]
        if gone:
            LOG.write(f"notes: dropped citation of missing {', '.join(gone)} in {where}")
        kept = [x for x in ids if x in by_id]
        return f"[{', '.join(kept)}]" if kept else ""

    def prose(text: str, where: str, title: bool) -> str:
        parts = re.split(r"(\[[^\]]*\])", text)
        for k, part in enumerate(parts):
            if IDS_IN_BRACKETS.fullmatch(part):
                parts[k] = "" if title else cite(re.findall(r"t\d+", part), where)
            elif BARE_ID.search(part):
                LOG.write(f"notes: turn id outside a citation in {where}: {BARE_ID.search(part).group()}")
                parts[k] = BARE_ID.sub(lambda m: "" if title else cite([f"t{g}" for g in m.groups() if g], where), part)
        out = re.sub(r"\s+([.,;:)])", r"\1", "".join(parts))
        return re.sub(r"\s{2,}", " ", out).strip()

    an = json.loads(json.dumps(an))
    for q in an["quotes"]:
        q["turn"] = fit(q["turn"])
    quotes = []
    for q in an["quotes"]:
        t = by_id.get(q["turn"])
        fixed = repair_quote(q["text"], t["text"]) if t else None
        if fixed is None:
            LOG.write(f"notes: dropped quote not in {q['turn']}: {q['text']!r}")
            continue
        if fixed != q["text"]:
            LOG.write(f"notes: quote {q['text']!r} repaired to the words of {q['turn']}: {fixed!r}")
        quotes.append({**q, "text": fixed})
    an["quotes"] = quotes
    for item, key, path in prose_fields(an):
        item[key] = prose(item[key], path, path in TITLES)
    for group in ("follow_ups", "open_threads", "mentions"):
        for item in an[group]:
            item["turns"] = [x for x in re.findall(r"t\d+", cite(item["turns"], group))]
    chapters = []
    for c in an["chapters"]:
        c["start_turn"] = fit(c["start_turn"])
        if c["start_turn"] not in by_id:
            LOG.write(f"notes: dropped chapter {c['title']!r}, which starts at missing {c['start_turn']}")
        elif any(o["start_turn"] == c["start_turn"] for o in chapters):
            LOG.write(f"notes: dropped chapter {c['title']!r}, which starts where another does")
        else:
            chapters.append(c)
    chapters.sort(key=lambda c: by_id[c["start_turn"]]["s"])
    if chapters:
        chapters[0]["start_turn"] = conv["turns"][0]["id"]
    an["chapters"] = chapters
    sketches: dict[str, list[str]] = {}
    for p in an["people"]:
        sketches.setdefault(p["speaker"], []).append(p["sketch"])
    an["people"] = [{"speaker": s, "sketch": " ".join(v)} for s, v in sketches.items()]
    return an


def norm_tokens(text: str) -> list[tuple[int, int, str]]:
    """Words with their span in text, lowercased and stripped of punctuation; empty ones left out."""
    out = []
    for m in re.finditer(r"\S+", text):
        n = re.sub(r"[^\w]+", "", m.group().lower())
        if n:
            out.append((m.start(), m.end(), n))
    return out


QUOTE_ALIKE = 0.9
"""How alike, word by word, a quote and a stretch of its turn must be for the quote to be repaired to it."""


def repair_quote(quote: str, turn: str) -> str | None:
    """The quote as the turn has it: itself when verbatim, the turn's own words when nearly identical, else None."""
    if quote and quote in turn:
        return quote
    q = [n for *_, n in norm_tokens(quote)]
    t = norm_tokens(turn)
    if not q or not t:
        return None
    best, span = 0.0, None
    for size in range(max(1, len(q) - 3), len(q) + 4):
        for i in range(0, len(t) - size + 1):
            r = difflib.SequenceMatcher(None, q, [n for *_, n in t[i : i + size]], autojunk=False).ratio()
            if r > best:
                best, span = r, (t[i][0], t[i + size - 1][1])
    return turn[span[0] : span[1]] if span and best >= QUOTE_ALIKE else None


def rename_in_notes(an: dict, to: dict[str, str]) -> dict:
    """Names swapped in the notes' prose and speakers, whole words only; quotes stay as spoken."""
    if not to:
        return an
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(o) for o in sorted(to, key=len, reverse=True)) + r")(?!\w)")
    swap = lambda text: pattern.sub(lambda m: to[m.group(1)], text)  # noqa: E731
    an = json.loads(json.dumps(an))
    for item, key, _ in prose_fields(an):
        item[key] = swap(item[key])
    for p in an["people"]:
        p["speaker"] = to.get(p["speaker"], p["speaker"])
    return an


def no_notes() -> dict:
    return {"title": "", "summary": "", "people": [], "chapters": [], "follow_ups": [], "open_threads": [],
            "mentions": [], "quotes": []}
