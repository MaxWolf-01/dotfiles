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
from scribe.conversation import NOT_A_PERSON, build_turns, with_surnames
from scribe.notes import fit_notes, rename_in_notes
from scribe.page import render_folder


def rename(folder: Path, to: dict[str, str]) -> list[str]:
    """Each line says who is known by voice now, and who too little was heard of to be."""
    conv = read_json(folder / "conversation.json")
    known = {sp["name"] for sp in conv["speakers"]}
    missing = [old for old in to if old not in known]
    if missing:
        raise Failed(f"no speaker called {', '.join(missing)} in {folder.name}. The speakers are {', '.join(sorted(known))}.")
    project = (folder / "project.toml").exists()
    from scribe.project import Make, read_project

    # The speakers of a talk from the web are never kept by voice.
    recorded = project and bool(read_project(folder).get("recordings"))
    changed, said = {}, []
    for sp in conv["speakers"]:
        if sp["name"] not in to:
            continue
        new = to[sp["name"]]
        person = people_store.known(new)
        other = next((o for o in conv["speakers"] if o is not sp and o["name"] == new and o["name"] not in to), None)
        if other:  # given another speaker's name: the two are one
            name = new
            sp.pop("person", None)
            if other.get("person"):
                sp["person"] = other["person"]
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
        if sp.get("person") and not other:
            said.append(f"{name} is known by voice as {sp['person']}")
        elif recorded and not other and sp["kind"] == "person":
            said.append(f"{name}: too little of the voice was heard to know it again")
        changed[sp["name"]] = name
        if sp["name"] == NOT_A_PERSON:
            sp["kind"] = "person"
        sp["name"] = name
    merge_same_names(conv)
    write_json(folder / "conversation.json", conv)
    an_path = folder / "analysis.json"
    if an_path.exists():
        write_json(an_path, fit_notes(rename_in_notes(read_json(an_path), with_surnames(changed)), conv))
    LOG.write("renamed " + ", ".join(f"{o} to {n}" for o, n in changed.items()))
    if project:
        m = Make(folder, read_project(folder), [], None, None, "opus", None)
        m.reckon()
    render_folder(folder)
    return said


def merge_same_names(conv: dict) -> None:
    """Speakers of one name become the first of them, unless they are two people known apart by voice."""
    first: dict[str, dict] = {}
    to: dict[str, str] = {}
    for sp in conv["speakers"]:
        f = first.get(sp["name"])
        if f is None or (f.get("person") and sp.get("person") and f["person"] != sp["person"]):
            first.setdefault(sp["name"], sp)
            continue
        to[sp["id"]] = f["id"]
        f["voices"] += [v for v in sp["voices"] if v not in f["voices"]]
    if not to:
        return
    for w in conv["words"]:
        w["spk"] = to.get(w["spk"], w["spk"])
    conv["speakers"] = [sp for sp in conv["speakers"] if sp["id"] not in to]
    conv["turns"] = build_turns(conv["words"])
