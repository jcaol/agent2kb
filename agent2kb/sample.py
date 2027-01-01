"""The bundled sample KB (``agent2kb/sample_kb/``): a few sources, the pages compile would make
from them, two concept pages and one saved answer, about a fictional project.

Copied into an **empty** KB (or one where an earlier copy was interrupted) so that a reader,
Obsidian or an agent has something to show before anything is ingested or compiled. Nothing
here calls an LLM. Each compiled page gets the ``raw_content_hash`` of its source at copy time,
so a later compile treats it as up to date instead of compiling it again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from agent2kb.models import Frontmatter
from agent2kb.s3_client import PreconditionFailed
from agent2kb.utils import content_hash

SAMPLE_DIR = Path(__file__).parent / "sample_kb"
AREAS = ("raw/", "wiki/", "outputs/")


class SampleError(Exception):
    """The sample was not copied; the message says why."""


@dataclass
class SeedResult:
    written: list[str] = field(default_factory=list)


def sample_files() -> dict[str, str]:
    """``{"raw/x.md": text, "wiki/x.md": text, ...}``: what goes into the KB, relative keys."""
    files: dict[str, str] = {}
    for area in AREAS:
        root = SAMPLE_DIR / area.rstrip("/")
        for path in sorted(root.rglob("*.md")):
            files[f"{area}{path.relative_to(root).as_posix()}"] = path.read_text(encoding="utf-8")
    for rel, text in list(files.items()):
        if not rel.startswith("wiki/") or rel.startswith("wiki/concepts/"):
            continue
        raw = files.get("raw/" + rel[len("wiki/"):])
        if raw is None:
            raise SampleError(f"sample page {rel} has no source in raw/")
        fm, body = Frontmatter.from_yaml_block(text)
        fm.raw_content_hash = content_hash(raw)
        files[rel] = fm.to_yaml_block() + "\n" + body.lstrip("\n")
    return files


#: What `a2kb new` puts into every KB; not content.
_SCAFFOLD = ("wiki/index.md", "wiki/log.md")


def existing_pages(s3) -> list[str]:
    """Markdown files the KB already holds in raw/, wiki/ or outputs/ (scaffold aside)."""
    found: list[str] = []
    for area in AREAS:
        for key in s3.list_keys(sub_prefix=area, suffix=".md"):
            if key[len(s3.prefix):] not in _SCAFFOLD:
                found.append(key)
    return found


def seed(s3) -> SeedResult:
    """Copy the sample into the KB behind ``s3`` (an ``S3Client``), or finish a partial copy.

    A KB with any page that is not the sample's own is refused, and so is one that has the
    whole sample. Files that are there are never overwritten.
    """
    files = sample_files()
    present = {key[len(s3.prefix):] for key in existing_pages(s3)}
    if not present < files.keys():
        raise SampleError(
            f"the KB already has {len(present)} page(s); the sample goes only into an empty KB"
        )
    result = SeedResult()
    for rel, text in files.items():
        if rel in present:
            continue
        try:
            s3.upload(f"{s3.prefix}{rel}", text, if_none_match=True)
        except PreconditionFailed:  # written by someone else since the listing
            continue
        result.written.append(rel)
    return result
