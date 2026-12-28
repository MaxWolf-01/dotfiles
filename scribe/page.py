"""`scribe page`: a conversation as its transcript in markdown, its notes in markdown, and the report page.

Every number on them is computed here from conversation.json; none comes from a language model.
"""

import base64
import datetime as dt
import functools
import html
import json
import math
import re
import statistics
import subprocess
from pathlib import Path

from scribe.common import LOG, Failed, hms, read_json
from scribe.conversation import SENTENCE_END, labels, people, stretches, when
from scribe.notes import CITATION, fit_notes, no_notes


def union_len(iv: list[tuple[float, float]]) -> float:
    total, end = 0.0, -1.0
    for s, e in sorted(iv):
        if e <= end:
            continue
        total += e - max(s, end)
        end = e
    return total


STAT_ROWS = [
    ("Talking time", "airtime", "hms"),
    ("Share of talking time", "share", "%"),
    ("Words", "words", ""),
    ("Words per minute", "wpm", ""),
    ("Turns", "turns", ""),
    ("Median turn", "median_turn", "s"),
    ("Longest turn", "longest_turn", "s"),
    ("Backchannels", "backchannels", ""),
    ("Median pause before speaking", "median_gap", "s"),
]
"""The per-person table, for the markdown and the page: label, key in per_person, unit."""
BACKCHANNEL_WORDS = 3
BACKCHANNEL_LONGEST = 1.5
"""A backchannel: a reply of at most BACKCHANNEL_WORDS words and BACKCHANNEL_LONGEST seconds,
such as "yeah" or "mm-hmm", after which the speaker before it carries on."""


def floor_turns(conv: dict, ids: list[str]) -> tuple[list[dict], dict[str, int]]:
    """The people's turns as the statistics count them, and each person's backchannels.
    A turn runs until someone else takes the floor; a backchannel does not take it, and a turn
    of tagged sounds alone, such as [laughs], is no turn."""
    words = conv["words"]
    said = [t for t in conv["turns"]
            if t["spk"] in ids and any(not w.get("event") for w in words[t["w0"] : t["w1"]])]
    floor: list[dict] = []
    backchannels = {p: 0 for p in ids}
    for i, t in enumerate(said):
        holder = floor[-1]["spk"] if floor else None
        n = sum(1 for w in words[t["w0"] : t["w1"]] if not w.get("event"))
        resumes = i + 1 < len(said) and said[i + 1]["spk"] == holder
        if t["spk"] != holder and resumes and n <= BACKCHANNEL_WORDS and t["e"] - t["s"] <= BACKCHANNEL_LONGEST:
            backchannels[t["spk"]] += 1
        elif t["spk"] == holder:
            floor[-1]["e"] = max(floor[-1]["e"], t["e"])
        else:
            floor.append({"id": t["id"], "spk": t["spk"], "s": t["s"], "e": t["e"]})
    return floor, backchannels


def compute_stats(conv: dict, bin_s: int = 10) -> dict:
    """Every number the markdown and the page show; none comes from a language model."""
    ids = [sp["id"] for sp in people(conv)]
    dur = conv["meta"]["duration"]
    runs = [s for s in stretches(conv["words"]) if s["who"] in ids]
    turns, backchannels = floor_turns(conv, ids)
    by = {p: [(s["s"], s["e"]) for s in runs if s["who"] == p] for p in ids}
    air = {p: union_len(by[p]) for p in ids}
    air_sum = sum(air.values()) or 1.0
    words_n = {p: 0 for p in ids}
    for w in conv["words"]:
        if w["spk"] in words_n and not w.get("event"):
            words_n[w["spk"]] += 1

    gaps: dict[str, list[float]] = {p: [] for p in ids}
    nmin = max(1, math.ceil(dur / 60))
    per_minute = [0] * nmin
    for prev, cur in zip(turns, turns[1:]):
        if prev["spk"] != cur["spk"]:
            gaps[cur["spk"]].append(cur["s"] - prev["e"])
            per_minute[min(nmin - 1, int(cur["s"] // 60))] += 1

    per = {}
    for p in ids:
        own = [t for t in turns if t["spk"] == p]
        longest = max(own, key=lambda t: t["e"] - t["s"], default=None)
        per[p] = {
            "airtime": round(air[p], 1),
            "share": round(100 * air[p] / air_sum, 1),
            "words": words_n[p],
            "wpm": round(words_n[p] / (air[p] / 60)) if air[p] else 0,
            "turns": len(own),
            "median_turn": round(statistics.median(t["e"] - t["s"] for t in own), 1) if own else 0,
            "longest_turn": round(longest["e"] - longest["s"], 1) if longest else 0,
            "longest_turn_id": longest["id"] if longest else None,
            "backchannels": backchannels[p],
            "median_gap": round(statistics.median(gaps[p]), 2) if gaps[p] else None,
        }

    nbins = max(1, math.ceil(dur / bin_s))
    lanes = {}
    for p in ids:
        lane = [0.0] * nbins
        for s, e in by[p]:
            b = int(s // bin_s)
            while b < nbins and b * bin_s < e:
                lane[b] += max(0.0, min(e, (b + 1) * bin_s) - max(s, b * bin_s)) / bin_s
                b += 1
        lanes[p] = [round(min(1.0, x), 2) for x in lane]
    silences, end = [], 0.0
    for s, e in sorted(iv for p in ids for iv in by[p]):
        if s - end >= 2.0:
            silences.append((round(end, 1), round(s - end, 1)))
        end = max(end, e)
    longest_silence = max(silences, key=lambda x: x[1], default=(0.0, 0.0))
    busiest = max(range(nmin), key=lambda m: per_minute[m])
    changes = sum(per_minute)
    return {
        "speech": round(union_len([iv for p in ids for iv in by[p]]), 1),
        "words": sum(words_n.values()),
        "turn_changes": changes,
        "changes_per_minute": round(changes / (dur / 60), 1) if dur else 0,
        "per_person": per,
        "bin": bin_s,
        "lanes": lanes,
        "longest_silence": {"at": longest_silence[0], "sec": longest_silence[1]},
        "busiest_minute": {"minute": busiest, "changes": per_minute[busiest]},
    }


def stats_text(st: dict) -> dict[str, str]:
    """The sentences around the statistics, for the markdown and the page alike."""
    return {
        "method": "Computed from the times of the transcript's words. A turn runs until someone else takes the floor. "
                  f"A backchannel, a reply of at most {BACKCHANNEL_WORDS} words and {BACKCHANNEL_LONGEST} s such as "
                  '"yeah" or "mm-hmm" after which the speaker before it carries on, does not take the floor.',
        "pause": "The pause before speaking runs from the previous speaker's last word to this speaker's first.",
        "floor": f"The floor changed hands {st['turn_changes']:,} times, {st['changes_per_minute']} times a minute on average, "
                 f"and most often at {hms(st['busiest_minute']['minute'] * 60)}, {st['busiest_minute']['changes']} times in that minute. "
                 f"The longest silence is {st['longest_silence']['sec']} s, at {hms(st['longest_silence']['at'])}.",
    }


def stat_cell(value, unit: str) -> str:
    if value is None:
        return ""
    return {"hms": hms, "%": lambda v: f"{v}%", "s": lambda v: f"{v} s"}.get(unit, lambda v: f"{v:,}")(value)


# ---------------------------------------------------------------- the transcript, analysis.md and report.html


def page(conv: dict, an: dict | None, figures: list[dict], form: str, name: str, audio: str | None = None) -> str:
    """One of a conversation's three renderings: its transcript or its notes in markdown, or the report page."""
    an = fit_notes(an, conv) if an else no_notes()
    an = {**an, "mentions": most_discussed_first(an["mentions"], conv)}
    figs = place_figures(conv, figures)
    st = compute_stats(conv)
    if form == "transcript":
        return transcript_markdown(conv, an, figs)
    notes = analysis_markdown(conv, an, st, name)
    return notes if form == "analysis" else to_html(conv, an, st, figs, notes + "\n" + transcript_markdown(conv, an, figs), audio)


def render_folder(folder: Path, embed_figures: bool = False, audio: str = "audio.opus") -> None:
    """<folder>.md, analysis.md and report.html from conversation.json, analysis.json and
    figures.json alone; no network. embed_figures puts the figures into the report itself,
    smaller, for a copy that travels without the folder. audio is the name the page plays
    audio.opus under, when the folder has it."""
    conv = read_json(folder / "conversation.json")
    an_path = folder / "analysis.json"
    an = fit_notes(read_json(an_path), conv) if an_path.exists() else no_notes()
    an = {**an, "mentions": most_discussed_first(an["mentions"], conv)}
    st = compute_stats(conv)
    figs_path = folder / "figures.json"
    figs = place_figures(conv, read_json(figs_path) if figs_path.exists() else [])
    transcript, notes = transcript_markdown(conv, an, figs), analysis_markdown(conv, an, st, folder.name)
    (folder / "analysis.md").write_text(notes)
    shown = [{**f, "file": embedded(folder / f["file"])} for f in figs] if embed_figures else figs
    (folder / "report.html").write_text(to_html(conv, an, st, shown, notes + "\n" + transcript, audio if (folder / "audio.opus").exists() else None))
    (folder / f"{folder.name}.md").write_text(transcript)  # last: `yoink playlist` counts a talk as finished once this exists
    LOG.write(f"wrote {folder.name}.md, analysis.md and report.html, with {len(figs)} figures")


def most_discussed_first(mentions: list[dict], conv: dict) -> list[dict]:
    """The mentions ordered by how many turns discuss each: the turns that say its name (a
    person's surname alone included) and the turns its note cites, counted from the transcript."""
    words = conv["words"]
    turns = [(t["id"], "".join(w["w"] for w in words[t["w0"] : t["w1"]]).lower()) for t in conv["turns"]]

    def turns_on(m: dict) -> int:
        names = {m["name"].lower(), *([m["name"].split()[-1].lower()] if m["kind"] == "person" else [])}
        said = re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b")
        return len({i for i, text in turns if said.search(text)} | set(m["turns"]))

    return sorted(mentions, key=turns_on, reverse=True)


EMBED_WIDTH = 1280
"""Pixels: an embedded figure is scaled down to this width, enough for a slide's text."""


@functools.cache


def embedded(image: Path) -> str:
    """The image as a data URL, a JPEG at most EMBED_WIDTH wide."""
    jpeg = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(image), "-vf", f"scale='min({EMBED_WIDTH},iw)':-2", "-q:v", "4",
         "-f", "image2pipe", "-c:v", "mjpeg", "-"], capture_output=True)
    if jpeg.returncode:
        raise Failed(f"embedding {image} failed (ffmpeg exited {jpeg.returncode}): {jpeg.stderr.decode()[-400:]}")
    return "data:image/jpeg;base64," + base64.b64encode(jpeg.stdout).decode()


FIGURE_LATE = 15.0
"""Seconds a figure waits for a sentence to end before it cuts into one."""


def place_figures(conv: dict, figures: list[dict]) -> list[dict]:
    """Each figure with the word it goes before (w; len(words) for after the last): the first word
    at or after its time that starts a turn or a sentence, or the first word FIGURE_LATE seconds
    after its time when no sentence ends before then."""
    words = conv["words"]
    starts = {t["w0"] for t in conv["turns"]}
    placed = []
    for f in sorted(figures, key=lambda f: f["s"]):
        w = next((i for i, x in enumerate(words) if x["s"] >= f["s"] and (
            i in starts or SENTENCE_END.search(words[i - 1]["w"]) or x["s"] - f["s"] > FIGURE_LATE)), len(words))
        placed.append({"s": f["s"], "file": f["file"], "w": w})
    return placed


def ref(t: dict, names: dict, conv: dict | None = None) -> str:
    """A reference to a turn as the reader sees it: its speaker and time, never its id."""
    return f"{names[t['spk']]} {when(conv, t['s']) if conv else hms(t['s'])}"


def refs_md(text: str, conv: dict) -> str:
    """Citations in prose, [t12, t40], as (Andre 2:58; Leah 3:10). Unknown ids are left out."""
    by_id = {t["id"]: t for t in conv["turns"]}
    names = labels(conv["speakers"])

    def one(m):
        shown = [ref(by_id[x.strip()], names, conv) for x in m.group(1).split(",") if x.strip() in by_id]
        return f"({'; '.join(shown)})" if shown else ""

    return re.sub(r"\s+([.,;:])", r"\1", CITATION.sub(one, text))


def title_of(conv: dict, an: dict) -> str:
    return an["title"] or Path(conv["meta"]["source"]).stem


def transcript_markdown(conv: dict, an: dict, figs: list[dict]) -> str:
    """<folder>.md: the transcript, a heading where each chapter starts, each figure where it was shown."""
    meta = conv["meta"]
    names = labels(conv["speakers"])
    L = [
        "---",
        f"title: {json.dumps(title_of(conv, an), ensure_ascii=False)}",
        f"date: {meta['date']}",
        f'duration: "{hms(meta["duration"])}"',
        f"speakers: [{', '.join(names[sp['id']] for sp in people(conv))}]",
        f"url: {meta['url']}" if meta.get("url") else f"source: {json.dumps(meta['source'], ensure_ascii=False)}",
        f"transcription: {meta['transcription']}",
        "---",
        "",
        f"# {title_of(conv, an)}",
        "",
        "[Analysis](analysis.md) [Report with the audio](report.html)",
        "",
    ]
    starts = {c["start_turn"]: c["title"] for c in an["chapters"]}
    words = conv["words"]
    at_word: dict[int, list[dict]] = {}
    for f in figs:
        at_word.setdefault(f["w"], []).append(f)

    def figure(f: dict) -> list[str]:
        return [f"![{hms(f['s'])}]({f['file']})", ""]

    for t in conv["turns"]:
        if t["id"] in starts:
            L += [f"## {starts[t['id']]} [{when(conv, t['s'])}]", ""]
        cuts = [i for i in range(t["w0"], t["w1"]) if i in at_word]
        bounds = [t["w0"], *[i for i in cuts if i > t["w0"]], t["w1"]]
        for f in at_word.get(t["w0"], []):
            L += figure(f)
        for k, (a, b) in enumerate(zip(bounds, bounds[1:])):
            if k:
                for f in at_word[a]:
                    L += figure(f)
            text = "".join(w["w"] for w in words[a:b]).strip()
            L += [f"[{when(conv, words[a]['s'])}] " + (f"**{names[t['spk']]}:** " if k == 0 else "") + text, ""]
    for f in at_word.get(len(words), []):
        L += figure(f)
    return "\n".join(L).rstrip() + "\n"


def analysis_markdown(conv: dict, an: dict, st: dict, name: str) -> str:
    """analysis.md: Claude's notes on the conversation, and its statistics, with what made them."""
    by_id = {t["id"]: t for t in conv["turns"]}
    names = labels(conv["speakers"])
    persons = people(conv)

    def at(item: dict, text: str) -> str:
        """The item's turns, less those its text already cites."""
        inline = set(re.findall(r"\bt\d+\b", text))
        shown = ", ".join(ref(by_id[i], names, conv) for i in item["turns"] if i not in inline)
        return f" ({shown})" if shown else ""

    gen = an.get("generated")
    L = [
        "---",
        f"title: {json.dumps(title_of(conv, an) + ': analysis', ensure_ascii=False)}",
        f'transcript: "[[{name}]]"',
        *([f"notes_by: {gen.get('model_id') or 'Claude ' + gen['model']}", f"notes_at: {gen['at']}"] if gen else []),
        "statistics: computed from the times of the transcript's words",
        "---",
        "",
        f"# {title_of(conv, an)}: analysis",
        "",
        f"[Transcript]({name}.md) [Report with the audio](report.html)",
        "",
    ]
    if an["summary"]:
        L += [refs_md(an["summary"], conv), ""]
    if an.get("generated"):
        sketches = {p["speaker"]: p["sketch"] for p in an["people"]}
        L += ["## People", ""]
        for sp in persons:
            pp = st["per_person"][sp["id"]]
            sketch = refs_md(sketches.get(names[sp["id"]], ""), conv)
            L.append(f"- **{names[sp['id']]}** ({pp['share']}% of talking time, {pp['words']:,} words)" + (f": {sketch}" if sketch else ""))
        L += ["", "## Chapters", ""]
        for i, c in enumerate(an["chapters"], 1):
            L.append(f"{i}. **{c['title']}** [{when(conv, by_id[c['start_turn']]['s'])}]. {refs_md(c['summary'], conv)}")
        for key, heading in (("follow_ups", "Planned"), ("open_threads", "Unresolved")):
            L += ["", f"## {heading}", ""]
            L += [f"- {refs_md(x['text'], conv)}{at(x, x['text'])}" for x in an[key]] or ["None found."]
        L += ["", "## Mentions", ""]
        L += [f"- **{m['name']}** ({m['kind']}): {refs_md(m['note'], conv)}{at(m, m['note'])}" for m in an["mentions"]] or ["None found."]
        L += ["", "## Quotes", ""]
        for q in an["quotes"]:
            L += [f"> {q['text']}", ">", f"> {ref(by_id[q['turn']], names, conv)}. {refs_md(q['note'], conv)}", ""]
        if not an["quotes"]:
            L += ["None found.", ""]
    L += statistics_md(persons, names, st)
    return "\n".join(L).rstrip() + "\n"


def statistics_md(persons: list[dict], names: dict[str, str], st: dict) -> list[str]:
    text = stats_text(st)
    header = ["| | " + " | ".join(names[sp["id"]] for sp in persons) + " |", "|---|" + "---|" * len(persons)]
    L = ["## Statistics", "", f"{text['method']} {text['pause']}", "", *header]
    for label, key, unit in STAT_ROWS:
        L.append(f"| {label} | " + " | ".join(stat_cell(st["per_person"][sp["id"]][key], unit) for sp in persons) + " |")
    return L + ["", text["floor"], ""]


PAGE_ROWS = {"airtime": "Talking time", "share": "Share", "words": "Words", "longest_turn": "Longest turn"}
"""The rows of STAT_ROWS the page shows, under shorter labels."""
PAGE = Path(__file__).resolve().parents[1] / "bin" / "scribe.html"
PREVIEW_LONGEST = 300
"""Characters of the summary a link preview shows; chat apps cut a description near here."""


def preview(conv: dict, an: dict) -> str:
    """What a link preview says under the title: length and date as a person writes them
    (66 min, 1 Oct 2026), then the summary's opening without its citations, cut after the
    last whole sentence that fits. The summary names whoever matters, so no speaker list."""
    minutes = max(1, round(conv["meta"]["duration"] / 60))
    length = f"{minutes // 60} h {minutes % 60:02} min" if minutes >= 90 else f"{minutes} min"
    try:
        day = dt.date.fromisoformat(conv["meta"]["date"])
        date = f"{day.day} {day:%b %Y}"
    except (ValueError, TypeError):
        date = conv["meta"]["date"]
    head = ", ".join(x for x in (length, date) if x)
    summary = re.sub(r"\s*\[t\d+(?:\s*,\s*t\d+)*\]", "", an["summary"])
    fits = ""
    for sentence in re.split(r"(?<=[.?!])\s+", summary):
        if len(fits) + len(sentence) + 1 > PREVIEW_LONGEST:
            break
        fits = f"{fits} {sentence}".strip()
    return f"{head}. {fits}" if fits else head


def model_name(generated: dict | None) -> str:
    """The models that wrote the notes as people write them: claude-opus-5-5 as Claude Opus 5.5, and
    Claude Opus where only the alias is on record. Empty where no model wrote them."""
    if not generated:
        return ""
    ids = [i.strip() for i in (generated.get("model_id") or "").split(",") if i.strip()]
    if not ids:
        return f"Claude {generated['model'].title()}"

    def named(model_id: str) -> str:
        words = [w for w in model_id.split("-") if not re.fullmatch(r"\d{8}", w)]
        version = ".".join(w for w in words if w.isdigit())
        return " ".join([*(w.title() for w in words if not w.isdigit()), *([version] if version else [])])
    return ", ".join(named(i) for i in ids)


def clock_seconds(iso: str) -> float:
    """Seconds into its day of a clock time, in the time zone it was recorded in."""
    t = dt.datetime.fromisoformat(iso)
    return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6


def to_html(conv: dict, an: dict, st: dict, figs: list[dict], md: str, audio: str | None) -> str:
    """report.html: the template with the data embedded. The audio is optional: the page plays
    the file named audio beside it, else shows no player. Figures are linked, not embedded, so they show
    where the page sits in its folder."""
    colours = {sp["id"]: i for i, sp in enumerate(people(conv))}
    names = labels(conv["speakers"])
    meta = conv["meta"]
    data = {
        "meta": {k: meta.get(k, "") for k in ("source", "url", "date", "duration", "transcription")},
        "speakers": [{"id": sp["id"], "name": names[sp["id"]], "kind": sp["kind"], "c": colours.get(sp["id"], -1)} for sp in conv["speakers"]],
        "turns": [
            {"id": t["id"], "spk": t["spk"], "s": t["s"], "e": t["e"],
             "w": [[w["w"], round(w["s"], 2)] for w in conv["words"][t["w0"] : t["w1"]]],
             "f": [[f["w"] - t["w0"], f["file"], f["s"]] for f in figs
                   if t["w0"] <= f["w"] < t["w1"] or (f["w"] == len(conv["words"]) and t is conv["turns"][-1])]}
            for t in conv["turns"]
        ],
        "analysis": an,
        "stats": st,
        "rows": [[PAGE_ROWS[key], key, {sp["id"]: stat_cell(st["per_person"][sp["id"]][key], unit) for sp in people(conv)}]
                 for _, key, unit in STAT_ROWS if key in PAGE_ROWS],
        "floor": stats_text(st)["floor"],
        "notes_by": model_name(an.get("generated")),
        "md": md,
        "audio": audio,
        "clock": [[st["at"], clock_seconds(st["clock"])] for st in conv.get("stretches") or []],
        "recordings": list({st["recording"]: [st["recording"], st["clock"]] for st in reversed(conv.get("stretches") or []) if st.get("recording")}.values())[::-1],
        "built": dt.datetime.now().isoformat(timespec="seconds"),
    }
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    parts = {"TITLE": html.escape(title_of(conv, an)), "DESCRIPTION": html.escape(preview(conv, an)), "DATA": blob}
    # In one pass, so a title that says __DATA__ is not filled in turn, with the data's raw text in an attribute.
    return re.sub(r"__(TITLE|DESCRIPTION|DATA)__", lambda m: parts[m[1]], PAGE.read_text())
