"""`scribe rename`: who a speaker is, corrected in one conversation's folder.

The words and the quotes stay as said; the speaker labels, the notes' prose and the outputs
change. Two speakers given one name become one. In a project of recordings, a speaker whose
voice has a fingerprint becomes someone known by voice, under the id given when one exists,
else a new one, so every later make recognises them; a name Claude gave is kept by voice only
once it is confirmed this way, given to the speaker it already labels.
"""

from pathlib import Path

from scribe import people as people_store
from scribe.common import LOG, Failed, read_json, write_json
from scribe.conversation import NOT_A_PERSON, build_turns, labels, with_surnames
from scribe.notes import fit_notes, rename_in_notes
from scribe.page import render_folder


def rename(folder: Path, to: dict[str, str]) -> list[str]:
    """Each line says who is known by voice now, and who too little was heard of to be."""
    conv = read_json(folder / "conversation.json")
    before = labels(conv["speakers"])
    missing = [old for old in to if old not in before.values()]
    if missing:
        raise Failed(f"no speaker called {', '.join(missing)} in {folder.name}. The speakers are {', '.join(sorted(before.values()))}.")
    project = (folder / "project.toml").exists()
    from scribe.project import Make, read_project

    # The speakers of a talk from the web are never kept by voice.
    recorded = project and bool(read_project(folder).get("recordings"))
    asked, said = {i for i, label in before.items() if label in to}, []
    given = set()
    for sp in conv["speakers"]:
        if sp["id"] not in asked:
            continue
        new = to[before[sp["id"]]]
        if new == before[sp["id"]]:  # a name alone, confirmed
            new = sp["name"]
            if sp.get("person"):
                said.append(f"{new} is known by voice as {sp['person']}")
                continue
        given.add(sp["id"])
        person = people_store.known(new)
        rest = [o for o in conv["speakers"] if o["id"] not in asked]
        others = [o for o in rest if before[o["id"]] == new] or [o for o in rest if o["name"] == new]
        if len(others) > 1 and not person:
            raise Failed(f"{len(others)} speakers are called {new}; say which: {', '.join(before[o['id']] for o in others)}")
        if others and not person:  # given another speaker's name: the two are one
            name = others[0]["name"]
            sp.pop("person", None)
            if others[0].get("person"):
                sp["person"] = others[0]["person"]
        elif person:
            sp["person"], name = person["id"], person["name"]
        else:
            name = new
            mine = people_store.known(sp["person"]) if sp.get("person") else None
            if mine and (new == sp["name"] or mine.get("from") == f"named in {folder}"):  # known already, or named here: the same person, named right
                if new != mine["name"]:
                    people_store.rename(mine["id"], new)
            elif recorded and sp.get("fingerprint") and sp["kind"] == "person":
                person = people_store.keep(new, sp["fingerprint"], f"named in {folder}")
                sp["person"] = person["id"]
            else:
                sp.pop("person", None)
        if sp.get("person") and (person or not others):
            said.append(f"{name} is known by voice as {sp['person']}")
        elif recorded and not others and sp["kind"] == "person":
            said.append(f"{name}: too little of the voice was heard to know it again")
        if sp["name"] == NOT_A_PERSON:
            sp["kind"] = "person"
        sp["name"] = name
    into = merge_same_names(conv, given)
    write_json(folder / "conversation.json", conv)
    now = labels(conv["speakers"])
    changed = {label: now[into.get(i, i)] for i, label in before.items() if label != now[into.get(i, i)]}
    an_path = folder / "analysis.json"
    if an_path.exists():
        write_json(an_path, fit_notes(rename_in_notes(read_json(an_path), with_surnames(changed)), conv))
    LOG.write("renamed " + (", ".join(f"{o} to {n}" for o, n in changed.items()) or "nobody"))
    if project:
        m = Make(folder, read_project(folder), [], None, None, "opus", None)
        m.reckon()
    render_folder(folder)
    return said


def merge_same_names(conv: dict, given: set[str]) -> dict[str, str]:
    """A speaker just given a name becomes one with the speaker who has it, unless the two are people known apart by
    voice; who went into whom, by id. Two who shared a name before stay as they were."""
    kept: list[dict] = []
    to: dict[str, str] = {}
    for sp in conv["speakers"]:
        same = [k for k in kept if k["name"] == sp["name"] and given & {k["id"], sp["id"]}
                and not (k.get("person") and sp.get("person") and k["person"] != sp["person"])]
        into = next((k for k in same if k.get("person") == sp.get("person")), same[0] if same else None)
        if into is None:
            kept.append(sp)
            continue
        to[sp["id"]] = into["id"]
        into["voices"] += [v for v in sp["voices"] if v not in into["voices"]]
        if sp.get("person"):
            into["person"] = sp["person"]
    if to:
        for w in conv["words"]:
            w["spk"] = to.get(w["spk"], w["spk"])
        conv["speakers"] = kept
        conv["turns"] = build_turns(conv["words"])
    return to
