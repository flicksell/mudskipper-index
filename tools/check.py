#!/usr/bin/env python3
"""Checks what every library of the index must have, without building anything.

  python3 tools/check.py

That FORMAT holds the number of the format. For each folder of libraries/: that library.toml and each
source.toml parse, hold no key that mud does not know and fit together, that
the folder is named after the library's name and each version's after its version, that the
description, the licence and the categories are there, that the source is pinned, that `breaks-at` is
a number the versions have and not what goes without saying, that library.toml with its newest version
says at most MAX_LINES lines or why it needs more, that there is an example, that a patch says why it
is there, and that the links of its notes lead somewhere. That libraries which are released together,
as the modules of Qt and the parts of the Vulkan SDK are, are at one version. Also what `mud` refuses in an index that it fetches: a
symbolic link, a source that is on the machine, a patch that makes a link, and files of more than
LARGEST bytes. Prints every problem; exits 1 when there is one.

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
# The keys mud knows (docs/contracts/index.md in its repository), by table: `*` is any name, and in a
# table that is not here every name is one. mud passes over any other in an index that it fetched, so
# nobody but this check would say that one is misspelt.
SOURCES_PART = {"files", "defines", "links"}
KEYS = {
    "": {"name", "title", *library.OF_VERSION, *library.ABOUT, library.BREAKS_AT, "git", "repositories", "systems", "find",
         *library.SYSTEMS},
    "install-first": {"apt", "dnf", "pacman", "brew", "winget", "pip"},
    "vendor.*": {"git", "rev", "url", "sha256"},
    "sources": SOURCES_PART | {"include", "headers", "deps", "libraries", *library.SYSTEMS},
    "sources.libraries.*": SOURCES_PART | {"include", "headers"},
    "commands": {"tools", "deps", "args", "configure", "build", "install"},
    **{f"sources.{system}": SOURCES_PART for system in library.SYSTEMS},
}
# These may stand at the top and in a system's table.
SETTINGS = {"module-only", "components", "options", "targets", "subdir", "aliases", "find-variables", "vendor", "build",
            "deps", "sources", "commands", "submodules", "trim"}
# The number of the index's format ("How the format grows" in the same document).
FORMAT = 1

# What a library's folder holds, and a version's.
OF_LIBRARY = {"library.toml", "notes.md", "example", "versions"}
OF_VERSION = {"source.toml", "notes.md", "example", "patches", "files"}
# How a problem begins that names the file it is in.
PATHS = ("library.toml", "notes.md", "example", "versions")
# What of an example's folder has a meaning by its name; it may hold other files.
OF_EXAMPLE = {"example.toml", "main.cpp", "main.c", "CMakeLists.txt", "mud.toml"}
EXAMPLE_KEYS = {"deps": list, "timeout": int, "target": str}

# As in mud (docs/contracts/index.md, "What an index may make mud do"): the most that the files it
# reads of an index may hold together, and the line of a patch that makes a symbolic link.
LARGEST = 64 * 1024 * 1024
LINK_IN_PATCH = re.compile(r"^(?:new (?:file )?mode |index [^ \n]* )[ \t0]*12[^\n]{4}[ \t\r]*$", re.M)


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


def names_host(url: str) -> bool:
    """Whether `url` names a host, as mud decides it: `<scheme>://` other than `file://`, or
    `user@host:path`."""
    if "::" in url:
        return False
    scheme, found, _ = url.partition("://")
    if found:
        return bool(scheme) and scheme.lower() != "file"
    return bool(re.match(r"[^@:/]*@[^:/]*:", url))


def local_sources(entry: dict[str, Any]) -> list[str]:
    """The sources of an entry, those of `vendor` on each system included, that name no host."""
    pins = {"": entry}
    for where, table in (("", entry), *((f"{system}.", entry.get(system)) for system in library.SYSTEMS)):
        vendor = table.get("vendor") if isinstance(table, dict) else None
        if isinstance(vendor, dict):
            pins |= {f"{where}vendor.{request}.": pin for request, pin in vendor.items() if isinstance(pin, dict)}
    return [f"`{where}{key}` must name a host: `{pin[key]}`" for where, pin in pins.items() for key in ("git", "url")
            if key in pin and not names_host(str(pin[key]))]


def source_problems(entry: dict[str, Any]) -> list[str]:
    if ("git" in entry) == ("url" in entry):
        return ["needs either `git` with `rev`, or `url` with `sha256`"]
    if "git" in entry and not re.fullmatch(r"[0-9a-f]{40}", str(entry.get("rev", ""))):
        return ["`rev` is not a full commit of 40 hexadecimal characters"]
    if "url" in entry and not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256", ""))):
        return ["`sha256` is not 64 hexadecimal characters"]
    return local_sources(entry)


def unknown_keys(table: dict[str, Any], path: tuple[str, ...] = (), system: str = "") -> list[str]:
    """The keys of a library.toml or a source.toml that mud does not know."""
    known = KEYS.get(".".join(path)) or KEYS.get(".".join((*path[:-1], "*")))
    if not path:
        known = SETTINGS if system else KEYS[""] | SETTINGS
    found = []
    for key, value in table.items():
        if known is not None and key not in known:
            found.append(f"unknown key `{'.'.join(part for part in (system, *path, key) if part)}`")
        elif isinstance(value, dict) and value != library.UNSET:
            of_system = not path and not system and key in library.SYSTEMS
            found += unknown_keys(value, () if of_system else (*path, key), key if of_system else system)
    return found


def format_problems(root: Path) -> list[str]:
    text = (root / "FORMAT").read_text(encoding="utf-8") if (root / "FORMAT").is_file() else ""
    return [] if text == f"{FORMAT}\n" else [f"FORMAT: must hold {FORMAT}, the number of the index's format, and a line end"]


def boundary_problems(one: library.Library) -> list[str]:
    """Why the `breaks-at` of a library cannot be meant, by the versions it has."""
    if one.breaks_at is None:
        return []
    versions = [version.version for version in one.versions]
    numbers = max(len(library.VERSION.fullmatch(version)[1].split(".")) for version in versions)
    if one.breaks_at > numbers:
        return [f"`{library.BREAKS_AT}` says that number {one.breaks_at} of a version breaks code, and none of its "
                f"versions has more than {numbers}"]
    if all(library.breaking_number(version) == one.breaks_at for version in versions):
        return [f"`{library.BREAKS_AT} = {one.breaks_at}` is what mud takes for these versions without it: leave it out"]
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
    found = miscased(example, OF_EXAMPLE)
    if not found and not library.program(example):
        found.append("holds no main.cpp, main.c or CMakeLists.txt")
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
    if link := LINK_IN_PATCH.search(text):
        return [f"makes a symbolic link: `{link[0].strip()}`"]
    head = re.split(r"^(?:diff --git |--- )", text, maxsplit=1, flags=re.M)
    if len(head) < 2:
        return ["holds no change"]
    if not re.search(r"^Upstream: \S", head[0], re.M) or not re.search(r"^(?!Upstream: )\S", head[0], re.M):
        return ["does not begin with a line that says why, and one `Upstream: <where it was sent, or why not>`"]
    return []


def miscased(folder: Path, known: set[str]) -> list[str]:
    """What is named as something this folder holds but for the case of its letters, which is found
    on Windows and macOS and not on Linux."""
    names = {name.lower(): name for name in known}
    return [f"{path.name}: must be named {names[path.name.lower()]}" for path in sorted(folder.iterdir())
            if path.name not in known and path.name.lower() in names]


def folder_problems(folder: Path, known: set[str]) -> list[str]:
    lower = {name.lower() for name in known}
    return miscased(folder, known) + [
        f"{path.name}: not something this folder holds" for path in sorted(folder.iterdir())
        if path.name.lower() not in lower and not path.name.startswith(".")]


def missing(folder: Path) -> list[str]:
    """Why the files of a library's folder that say what it is cannot all be read. By the names that
    the folders list: a system that ignores case opens `Source.toml` as source.toml."""
    if "library.toml" not in {path.name for path in folder.iterdir()}:
        return miscased(folder, {"library.toml"}) or ["holds no library.toml"]
    if wrong := miscased(folder, {"versions"}):
        return wrong
    found = []
    for path in sorted((folder / "versions").iterdir()) if (folder / "versions").is_dir() else []:
        if path.name.startswith(".") and not path.is_dir():
            continue
        where = f"versions/{path.name}"
        if not path.is_dir():
            found.append(f"{where}: not the folder of a version")
        elif "source.toml" not in {file.name for file in path.iterdir()}:
            found += [f"{where}/{problem}" for problem in miscased(path, {"source.toml"})] or [
                f"{where}: holds no source.toml"]
    return found


def symbolic_links(root: Path) -> list[str]:
    """Every link in what mud may read of the index: it could lead anywhere on a user's machine."""
    found = []
    for top in (root / "libraries", root / "measured"):
        for path in (top, *sorted(top.rglob("*"))):
            if path.is_symlink():
                found.append(f"{path.relative_to(root).as_posix()}: a symbolic link")
    return found


def size_read(root: Path) -> int:
    """How much the files hold that mud reads of the index."""
    files = [root / "measured" / "installs.txt", *root.glob("libraries/*/library.toml")]
    for version in root.glob("libraries/*/versions/*"):
        files += [version / "source.toml", *(version / "patches").rglob("*"), *(version / "files").rglob("*")]
    return sum(path.stat().st_size for path in files if path.is_file())


def library_problems(folder: Path, root: Path) -> tuple[str, list[str]]:
    """The name a folder's library gives itself, and what is wrong with it, by file."""
    if wrong := missing(folder):
        return "", wrong
    found = folder_problems(folder, OF_LIBRARY)
    try:
        read = library.load_library(folder)
    except library.BadIndex as error:
        return "", [*found, str(error).removeprefix(f"{folder}/")]
    say = found.append
    for file in (folder / "library.toml", *(version.folder / "source.toml" for version in read.versions)):
        found += [f"{file.relative_to(folder).as_posix()}: {problem}" for problem in unknown_keys(library.read_toml(file))]
    if not NAME.fullmatch(read.name):
        say("library.toml: `name` is not lower-case letters, digits and `_ . + -`")
    if folder.name != read.name:
        say(f"library.toml: `name` is {read.name!r}, but the folder is named {folder.name!r}")
    found += [f"library.toml: {problem}" for problem in about_problems(read.about)]
    found += [f"library.toml: {problem}" for problem in boundary_problems(read)]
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
    if links := symbolic_links(root):
        return links  # nothing is read through one
    found, folders = format_problems(root), {}
    if (size := size_read(root)) > LARGEST:
        found.append(f"libraries: what mud reads of the index is {size} bytes, more than {LARGEST}")
    for folder in sorted((root / "libraries").iterdir()):
        if folder.name.startswith(".") and not folder.is_dir():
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
    return found + apart(root)


def apart(root: Path) -> list[str]:
    """The libraries that are released together and are not at one version."""
    try:
        index = library.load_index(root)
    except library.BadIndex:  # said already
        return []
    found = []
    for head in library.TOGETHER.keys() & index.keys():
        newest = index[head].newest.version
        if others := [f"{n} at {index[n].newest.version}" for n in library.together(index, head) if index[n].newest.version != newest]:
            found.append(f"libraries/{index[head].folder.name}: its newest version is {newest}, but {', '.join(others)}: "
                         "they are released together, so a new version is one for all of them")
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
