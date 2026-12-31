"""What the library holds: which link or video a folder of it came from, and the markdown and media yapit wrote there."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

HEAD_BYTES = 2048
"""How much of a markdown file to read for its frontmatter."""
VIDEO_URL = re.compile(r"^(?:url|source):.*(?:[?&]v=|youtu\.be/|/(?:live|shorts)/)([\w-]{11})(?![\w-])", re.M)
MEDIA_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".mp4", ".webm", ".mov", ".mp3", ".pdf"})
"""What bin/vault-sync publishes to the site, flat by file name."""


def heads(library: Path) -> Iterator[tuple[Path, str]]:
    """Each folder of the library with the start of a markdown file in it, where its frontmatter is."""
    for md in sorted(library.expanduser().glob("*/*.md")):
        if md.is_file():
            with md.open("rb") as f:
                yield md.parent, f.read(HEAD_BYTES).decode(errors="replace")


def folder_of(library: Path, link: str) -> Path | None:
    """The folder whose markdown names link as its url or source in the frontmatter."""
    line = re.compile(rf"^(?:url|source):\s*[\"']?{re.escape(link)}[\"']?\s*$", re.M)
    return next((folder for folder, head in heads(library) if line.search(head)), None)


def video_folders(library: Path) -> dict[str, Path]:
    """The folder of each YouTube video whose finished transcript is in the library, by the video's id.
    A talk's transcript is written last, so a talk a run left half done is not among them."""
    return {video: folder for folder, head in heads(library) for video in VIDEO_URL.findall(head)}


def talk_folders(library: Path) -> dict[str, Path]:
    """The folder of each talk yoink began, finished or not, by its video's id: the record yoink writes before
    anything is downloaded or paid for."""
    found = {}
    for record in sorted(library.expanduser().glob("*/cache/talk.json")):
        try:
            found[json.loads(record.read_text())["id"]] = record.parent.parent
        except (ValueError, KeyError):
            continue  # a record cut short is that folder's own trouble, which claim() meets there
    return found


def embed_audio(doc: Path, audio: str | None) -> int:
    """The audio embedded above the article in its markdown; the article's word count."""
    path = doc / f"{doc.name}.md"
    frontmatter, body = split_frontmatter(path.read_text(encoding="utf-8"))
    words = len(body.split())
    if audio:
        body = f"![[{audio}]]\n\n{body}"
    path.write_text("---\n" + "\n".join(frontmatter) + "\n---\n\n" + body if frontmatter else body, encoding="utf-8")
    return words


def split_frontmatter(text: str) -> tuple[list[str], str]:
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return [], text.lstrip("\n")
    close = lines.index("---", 1)
    return lines[1:close], "\n".join(lines[close + 1:]).lstrip("\n")


def source_of(markdown: str) -> str | None:
    """The link the markdown's frontmatter names as its source."""
    lines, _ = split_frontmatter(markdown)
    return next((line.removeprefix("source:").strip().strip("\"'") for line in lines if line.startswith("source:")), None)


def prefix_media(entry_dir: Path, book: str) -> None:
    """Each media file in entry_dir renamed to start with `<book>-`, and its embeds with it.

    yapit embeds an image as `![alt](./<file>)` in the entry's markdown files.
    A file already carrying the prefix is left as it is.
    """
    notes = list(entry_dir.glob("*.md"))
    texts = {note: note.read_text() for note in notes}
    for media in sorted(entry_dir.iterdir()):
        if media.suffix.lower() not in MEDIA_EXTENSIONS or media.name.startswith(f"{book}-"):
            continue
        new = f"{book}-{media.name}"
        media.rename(entry_dir / new)
        embed = re.compile(rf"\]\((\./)?{re.escape(media.name)}\)")
        for note in notes:
            texts[note] = embed.sub(lambda m: f"]({m.group(1) or ''}{new})", texts[note])
    for note, text in texts.items():
        note.write_text(text)
