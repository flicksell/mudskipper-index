#!/usr/bin/env python3
"""Checks what every library of the index must have, without building anything.

  python3 tools/check.py

For each folder of libraries/: that library.toml and each source.toml parse and fit together, that
the folder is named after the library's name and each version's after its version, that the
description, the licence and the categories are there, that the source is pinned, that library.toml
with its newest version says at most MAX_LINES lines or why it needs more, that there is an example,
that a patch says why it is there, and that the links of its notes lead somewhere. Prints every
problem; exits 1 when there is one.

`mud` itself checks every other rule when the build of a pull request loads the index.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import library

ROOT = Path(__file__).resolve().parent.parent

NAME = re.compile(r"[a-z0-9][a-z0-9_.+-]*")

# Lines of a library that say something: not blank, not a comment.
MAX_LINES = 40
REASON = "# Long because: "

DESCRIPTION_LENGTH = 95
CATEGORIES = [
    "Audio", "Compression", "Concurrency", "Cryptography", "Databases", "Game development", "Graphics",
    "Images", "Logging", "Math", "Networking", "Scripting", "Serialization", "Testing", "Text and formats",
    "User interface", "Utilities", "Web",
]
# What a library's folder holds, and a version's.
OF_LIBRARY = {"library.toml", "notes.md", "example", "versions"}
OF_VERSION = {"source.toml", "notes.md", "example", "patches", "files"}
# How a problem begins that names the file it is in.
PATHS = ("library.toml", "notes.md", "example", "versions")
EXAMPLE_KEYS = {"deps": list, "timeout": int, "target": str}


def said(text: str) -> int:
    """The lines of a file that are neither blank nor a comment."""
    return sum(1 for line in map(str.strip, text.splitlines()) if line and not line.startswith("#"))


def about_problems(about: dict[str, Any]) -> list[str]:
    found = [f"has no `{key}`" for key in ("description", "licence", "categories") if not about.get(key)]
    for key in ("title", "description", "licence", "homepage", "documentation"):
        if key in about and (not isinstance(about[key], str) or "\n" in about[key]):
            found.append(f"`{key}` is not one line of text")
    if len(str(about.get("description", ""))) > DESCRIPTION_LENGTH:
        found.append(f"the description is longer than {DESCRIPTION_LENGTH} characters")
    categories = about.get("categories", [])
    if not isinstance(categories, list):
        return [*found, "`categories` is not an array"]
    if len(categories) > 3:
        found.append("more than three categories")
    return found + [f"no category `{one}`; there are: {', '.join(CATEGORIES)}" for one in categories
                    if one not in CATEGORIES]


def source_problems(entry: dict[str, Any]) -> list[str]:
    if ("git" in entry) == ("url" in entry):
        return ["needs either `git` with `rev`, or `url` with `sha256`"]
    if "git" in entry and not re.fullmatch(r"[0-9a-f]{40}", str(entry.get("rev", ""))):
        return ["`rev` is not a full commit of 40 hexadecimal characters"]
    if "url" in entry and not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", ""))):
        return ["`sha256` is not 64 hexadecimal characters"]
    return []


def length_problems(common: str, own: str) -> list[str]:
    lines, reason = said(common) + said(own), any(
        line.startswith(REASON) and line.strip() != REASON.strip() for line in common.splitlines())
    if lines > MAX_LINES and not reason:
        return [f"{lines} lines with its newest version, more than {MAX_LINES}: shorten it, or begin it with "
                f"`{REASON}<why>`"]
    if lines <= MAX_LINES and reason:
        return [f"{lines} lines need no `{REASON.strip()}` line"]
    return []


def link_problems(note: Path, root: Path) -> list[str]:
    """The relative links of a note that lead to nothing in the index."""
    found = []
    for link in re.findall(r"\]\(([^)\s]+)", note.read_text(encoding="utf-8")):
        path = link.partition("#")[0]
        if not path or re.match(r"[a-z][a-z0-9+.-]*:", link):
            continue
        target = (note.parent / path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.exists():
            found.append(f"the link `{link}` leads to nothing in this repository")
    return found


def example_problems(example: Path) -> list[str]:
    found = [] if library.program(example) else ["holds no main.cpp, main.c or CMakeLists.txt"]
    for key, value in library.example_settings(example).items():
        if not isinstance(value, EXAMPLE_KEYS.get(key, ())):
            found.append(f"example.toml: `{key}` is no key of an example, or of another type")
    return found


def patch_problems(patch: Path) -> list[str]:
    if patch.suffix != ".patch" or not patch.is_file():
        return ["is not a file that ends in .patch"]
    try:
        text = patch.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return ["is not text"]
    head = re.split(r"^(?:diff --git |--- )", text, maxsplit=1, flags=re.M)
    if len(head) < 2:
        return ["holds no change"]
    if not re.search(r"^Upstream: \S", head[0], re.M) or not re.search(r"^(?!Upstream: )\S", head[0], re.M):
        return ["does not begin with a line that says why, and one `Upstream: <where it was sent, or why not>`"]
    return []


def folder_problems(folder: Path, known: set[str]) -> list[str]:
    return [f"{path.name}: not something this folder holds" for path in sorted(folder.iterdir())
            if path.name not in known and not path.name.startswith(".")]


def library_problems(folder: Path, root: Path) -> tuple[str, list[str]]:
    """The name a folder's library gives itself, and what is wrong with it, by file."""
    if not (folder / "library.toml").is_file():
        return "", ["holds no library.toml"]
    found = folder_problems(folder, OF_LIBRARY)
    try:
        read = library.load_library(folder)
    except library.BadIndex as error:
        return "", [*found, str(error).removeprefix(f"{folder}/")]
    say = found.append
    if not NAME.fullmatch(read.name):
        say("library.toml: `name` is not lower-case letters, digits and `_ . + -`")
    if folder.name != read.name:
        say(f"library.toml: `name` is {read.name!r}, but the folder is named {folder.name!r}")
    found += [f"library.toml: {problem}" for problem in about_problems(read.about)]
    found += [f"library.toml: {problem}" for problem in length_problems(
        (folder / "library.toml").read_text(encoding="utf-8"),
        (read.newest.folder / "source.toml").read_text(encoding="utf-8"))]
    for version in read.versions:
        own = f"versions/{version.folder.name}"
        found += [f"{own}: {problem}" for problem in folder_problems(version.folder, OF_VERSION)]
        if version.folder.name != version.version:
            say(f"{own}/source.toml: `version` is {version.version!r}, but the folder is named "
                f"{version.folder.name!r}")
        found += [f"{own}/source.toml: {problem}" for problem in source_problems(version.entry)]
        if version.example is None:
            say(f"{own}: no example/, of the library or of the version")
        if (version.folder / "patches").is_dir():
            found += [f"{own}/patches/{patch.name}: {problem}"
                      for patch in sorted((version.folder / "patches").iterdir()) for problem in patch_problems(patch)]
        found += [f"{own}/files/{path.relative_to(version.folder / 'files')}: a symbolic link"
                  for path in sorted((version.folder / "files").rglob("*")) if path.is_symlink()]
    for example in sorted({version.example for version in read.versions if version.example}):
        try:
            found += [f"{example.relative_to(folder)}: {problem}" for problem in example_problems(example)]
        except library.BadIndex as error:
            say(str(error).removeprefix(f"{folder}/"))
    for note in sorted([folder / "notes.md", *folder.glob("versions/*/notes.md")]):
        if note.is_file():
            found += [f"{note.relative_to(folder)}: {problem}" for problem in link_problems(note, root)]
    return read.name, found


def problems(root: Path) -> list[str]:
    found, folders = [], {}
    for folder in sorted((root / "libraries").iterdir()):
        if folder.name.startswith("."):
            continue
        where = f"libraries/{folder.name}"
        if not folder.is_dir():
            found.append(f"{where}: not the folder of a library")
            continue
        name, wrong = library_problems(folder, root)
        found += [f"{where}{'/' if problem.startswith(PATHS) else ': '}{problem}" for problem in wrong]
        if name and name in folders:
            found.append(f"{where}/library.toml: `{name}` is the name of libraries/{folders[name]} too")
        folders.setdefault(name, folder.name)
    if not folders:
        found.append("libraries: holds no library")
    return found


def main() -> int:
    found = problems(ROOT)
    for problem in found:
        print(problem)
    print(f"{len(list((ROOT / 'libraries').glob('*/library.toml')))} libraries, "
          f"{len(list((ROOT / 'libraries').glob('*/versions/*/source.toml')))} versions, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
