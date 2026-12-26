#!/usr/bin/env python3
"""Checks what every library of the index must have, without building anything.

  python3 tools/check.py

For each registry/<name>.toml: that it parses, that its name is the file's, that its source is
pinned, that it says at most MAX_LINES lines or why it needs more, that it has a program in
consumers/ and a note in notes/ with a description, a licence, categories and links that lead
somewhere, and that its row in registry/installs.txt is of its version. Prints every problem; exits 1 when there is one.

`mud` itself checks every other rule of an entry when the build of a pull request loads it.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import corpus
import installs

ROOT = Path(__file__).resolve().parent.parent

NAME = re.compile(r"[a-z0-9][a-z0-9_.+-]*")
VERSION = re.compile(r"\d+(\.\d+){0,3}")

# Lines of an entry that say something: not blank, not a comment.
MAX_LINES = 40
REASON = "# Long because: "

DESCRIPTION_LENGTH = 95
CATEGORIES = [
    "Audio", "Compression", "Concurrency", "Cryptography", "Databases", "Game development", "Graphics",
    "Images", "Logging", "Math", "Networking", "Scripting", "Serialization", "Testing", "Text and formats",
    "User interface", "Utilities", "Web",
]


def entry_problems(name: str, text: str) -> list[str]:
    try:
        entry = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return [f"does not parse: {error}"]
    found = []
    if not NAME.fullmatch(name):
        found.append("the file's name is not lower-case letters, digits and `_ . + -`")
    if entry.get("name") != name:
        found.append(f"`name` is {entry.get('name')!r}, not {name!r}")
    if not VERSION.fullmatch(str(entry.get("version", ""))):
        found.append("`version` is not one to four numbers with dots between them")
    if ("git" in entry) == ("url" in entry):
        found.append("needs either `git` with `rev`, or `url` with `sha256`")
    elif "git" in entry and not re.fullmatch(r"[0-9a-f]{40}", str(entry.get("rev", ""))):
        found.append("`rev` is not a full commit of 40 hexadecimal characters")
    elif "url" in entry and not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", ""))):
        found.append("`sha256` is not 64 hexadecimal characters")
    lines = [line.strip() for line in text.splitlines()]
    said = sum(1 for line in lines if line and not line.startswith("#"))
    reason = any(line.startswith(REASON) and line != REASON.strip() for line in lines)
    if said > MAX_LINES and not reason:
        found.append(f"{said} lines, more than {MAX_LINES}: shorten it, or begin it with `{REASON}<why>`")
    if said <= MAX_LINES and reason:
        found.append(f"{said} lines need no `{REASON.strip()}` line")
    return found


def note_problems(text: str) -> list[str]:
    head = re.match(r"---\n(.*?)\n---(\n|$)", text, re.S)
    if not head:
        return ["does not begin with a block between two `---` lines"]
    fields: dict[str, str] = {}
    found = []
    for line in head[1].splitlines():
        key, colon, value = line.partition(": ")
        try:
            fields[key] = json.loads(value) if value.startswith('"') else value.strip()
        except json.JSONDecodeError:
            colon = ""
        if not colon or not fields.get(key):
            found.append(f"cannot read `{line}`")
    found += [f"has no `{key}`" for key in ("description", "licence", "categories") if not fields.get(key)]
    if len(fields.get("description", "")) > DESCRIPTION_LENGTH:
        found.append(f"the description is longer than {DESCRIPTION_LENGTH} characters")
    categories = [part.strip() for part in fields.get("categories", "").split(",") if part.strip()]
    if len(categories) > 3:
        found.append("more than three categories")
    found += [f"no category `{one}`; there are: {', '.join(CATEGORIES)}" for one in categories if one not in CATEGORIES]
    return found


def link_problems(text: str, root: Path) -> list[str]:
    """The relative links of a note, written as from registry/, that lead to no file of the index."""
    found = []
    for link in re.findall(r"\]\(([^)\s]+)", text):
        path = link.partition("#")[0]
        if not path or re.match(r"[a-z][a-z0-9+.-]*:", link):
            continue
        target = (root / "registry" / path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.exists():
            found.append(f"the link `{link}` leads to no file of this repository")
    return found


def consumer_names(folder: Path, tables: dict[str, Any]) -> set[str]:
    files = {path.name if path.is_dir() else path.stem for path in folder.iterdir()
             if path.name != "consumers.toml" and not path.name.startswith(".")}
    return files | set(tables)


def problems(root: Path) -> list[str]:
    registry, notes, consumers = root / "registry", root / "notes", root / "consumers"
    found = []
    names = {path.stem for path in registry.glob("*.toml")}
    if not names:
        found.append("registry: holds no entries")
    for path in sorted(registry.iterdir()):
        if not path.name.startswith(".") and path.suffix != ".toml" and path.name != "installs.txt":
            found.append(f"registry/{path.name}: neither an entry nor installs.txt")

    try:
        tables = corpus.load_consumers(consumers / "consumers.toml")
    except corpus.RunnerError as error:
        tables = {}
        found.append(f"consumers/consumers.toml: {error}")
    versions = {}
    for name in sorted(names):
        text = (registry / f"{name}.toml").read_text(encoding="utf-8")
        found += [f"registry/{name}.toml: {problem}" for problem in entry_problems(name, text)]
        try:
            versions[name] = str(tomllib.loads(text).get("version", ""))
        except tomllib.TOMLDecodeError:
            pass
        if corpus.resolve_consumer_source(name, tables, consumers) is None:
            found.append(f"registry/{name}.toml: no program in consumers/{name}.cpp, consumers/{name}.c "
                         f"or [consumers.{name}] of consumers/consumers.toml")
        note = notes / f"{name}.md"
        if note.is_file():
            text = note.read_text(encoding="utf-8")
            found += [f"notes/{name}.md: {problem}" for problem in note_problems(text) + link_problems(text, root)]
        else:
            found.append(f"registry/{name}.toml: no note in notes/{name}.md")

    for name in sorted(consumer_names(consumers, tables) - names):
        found.append(f"consumers: `{name}` is no entry of the index")
    for path in sorted(notes.iterdir()):
        if path.suffix != ".md" or path.stem not in names:
            found.append(f"notes/{path.name}: `{path.stem}` is no entry of the index")

    for name, (version, _) in installs.read_table(registry / "installs.txt").items():
        if name not in names:
            found.append(f"registry/installs.txt: `{name}` is no entry of the index")
        elif name in versions and versions[name] != version:
            found.append(f"registry/installs.txt: {name} {version}, but the entry is {versions[name]}: "
                         "run tools/installs.py with the results of its build, or remove the row")
    return found


def main() -> int:
    found = problems(ROOT)
    for problem in found:
        print(problem)
    print(f"{len(list((ROOT / 'registry').glob('*.toml')))} entries, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
