#!/usr/bin/env python3
"""Writes the files of a new library, or of a new version of one that is here.

  python3 tools/new.py <repository> <tag> [--name <name>] [--version <version>]

The commit is the one the tag points at. The version is the tag's numbers, and the name that of the
repository, when they are not given. A library that has the repository already gets the version and
nothing else. What only a person can say is left empty, and tools/check.py asks for it.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

import library
from check import NAME

ROOT = Path(__file__).resolve().parent.parent

LIBRARY = '''name = "{name}"
description = ""
licence = ""
categories = []
git = "{url}"
'''
SOURCE = '''version = "{version}"
tag = "{tag}"
rev = "{rev}"
'''
EXAMPLE = '''#include <{name}.h>

int main() {{
    return 1; // call the library, and return 0 when it works
}}
'''


def commit_of(url: str, tag: str) -> str:
    listed = subprocess.run(["git", "ls-remote", "--tags", "--", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],
                            capture_output=True, text=True, timeout=120)
    if listed.returncode != 0:
        sys.exit(f"error: cannot list the tags of {url}: {listed.stderr.strip()}")
    refs = {ref: sha for sha, _, ref in (line.partition("\t") for line in listed.stdout.splitlines())}
    commit = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))  # what an annotated tag points at
    return commit or sys.exit(f"error: {url} has no tag `{tag}`")


def version_of(tag: str) -> str:
    """The numbers of a tag, with one of `.`, `_` and `-` between them, and what follows of them. The
    2 of `bzip2-1.0.8` is the name's."""
    found = re.search(r"(?:^|[^A-Za-z0-9])[A-Za-z]?(\d+(?:[._-]\d+){0,3}(?:[a-z](?![a-zA-Z]))?"
                      r"(?:-(?:rc|alpha|beta|pre)[0-9.]*)?)", tag)
    if not found:
        sys.exit(f"error: the tag `{tag}` holds no version: give it with --version")
    head, dash, tail = re.match(r"([\d._-]*\d[a-z]?)(-?)([a-z][a-z0-9.]*)?$", found[1]).groups(default="")
    return re.sub(r"[_-]", ".", head) + (dash + tail if tail else "")


def owner_of(url: str) -> library.Library | None:
    def key(text: str) -> str:
        return text.lower().removesuffix("/").removesuffix(".git").partition("://")[2]
    return next((one for one in library.load_index(ROOT).values()
                 if key(url) in {key(str(version.entry.get("git", ""))) for version in one.versions}), None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repository")
    parser.add_argument("tag")
    parser.add_argument("--name")
    parser.add_argument("--version")
    args = parser.parse_args()
    url = args.repository.removesuffix("/").removesuffix(".git")
    version = args.version or version_of(args.tag)
    if not library.VERSION.fullmatch(version):
        sys.exit(f"error: `{version}` is not a version: one to four numbers with dots between them")
    known = owner_of(url)
    if known and args.name in (None, known.name):
        folder, name = known.folder, known.name
        if known.find(version):
            sys.exit(f"error: {name} has version {version} already")
    else:
        name = args.name or re.sub(r"[^a-z0-9_.+-]+", "-", url.rsplit("/", 1)[-1].lower())
        folder = ROOT / "libraries" / name
        if not NAME.fullmatch(name) or folder.exists():
            sys.exit(f"error: `{name}` is taken or not a name: give another with --name")
    files = {folder / "versions" / version / "source.toml":
             SOURCE.format(version=version, tag=args.tag, rev=commit_of(url, args.tag))}
    if folder != (known and known.folder):
        files[folder / "library.toml"] = LIBRARY.format(name=name, url=url)
        files[folder / "example" / "main.cpp"] = EXAMPLE.format(name=name)
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
