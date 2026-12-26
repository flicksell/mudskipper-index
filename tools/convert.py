#!/usr/bin/env python3
"""Turns the index of one file per library into a folder per library. Used once.

  convert.py move   moves the files with git, unchanged
  convert.py edit   splits each entry into library.toml and source.toml, takes the note's header
                    into library.toml, and writes the programs of consumers.toml as files
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIBRARIES = ROOT / "libraries"

OF_VERSION = ("version", "url", "tag", "rev", "sha256", "vendor")
ABOUT = ("homepage", "documentation")
MACHINE = ("apt", "dnf", "pacman", "brew", "winget", "pip")
# Entries whose first comment is about the version and not about the library.
VERSION_COMMENT = {"chipmunk2d", "cryptopp", "imnodes", "squirrel", "openal-soft", "tidy-html5"}
DROPPED_COMMENT = {"gflags"}  # about a measurement long gone


def git(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


def names():
    return sorted(path.stem for path in (ROOT / "registry").glob("*.toml"))


def move():
    consumers = ROOT / "consumers"
    for name in names():
        folder = LIBRARIES / name
        folder.mkdir(parents=True)
        git("mv", f"registry/{name}.toml", f"libraries/{name}/library.toml")
        git("mv", f"notes/{name}.md", f"libraries/{name}/notes.md")
        if (consumers / name).is_dir():
            git("mv", f"consumers/{name}", f"libraries/{name}/example")
        for suffix in ("cpp", "c"):
            if (consumers / f"{name}.{suffix}").is_file():
                (folder / "example").mkdir()
                git("mv", f"consumers/{name}.{suffix}", f"libraries/{name}/example/main.{suffix}")
    (ROOT / "measured").mkdir()
    git("mv", "status/status.json", "measured/results.json")
    git("mv", "registry/installs.txt", "measured/installs.txt")
    git("mv", "status/update.py", "tools/measured.py")


def blocks(text):
    """The entry's statements, each with the comment above it: (blank before, comment, key, text)."""
    found, comment, statement, blank, table = [], [], [], False, None
    for line in text.splitlines():
        if statement:
            statement.append(line)
        elif not line.strip():
            if comment:  # a comment that stands alone
                found.append((blank, comment, None, []))
                comment = []
            blank = True
            continue
        elif line.startswith("#"):
            comment.append(line)
            continue
        elif header := re.match(r"\[+([\w-]+)", line):
            table = header[1]
            found.append((blank, comment, table, [line]))
            comment, blank = [], False
            continue
        elif table:
            found.append((blank, comment, table, [line]))
            statement, comment, blank = [line], [], False
            if parses(statement):
                statement = []
            else:
                found.pop()
                found.append((blank, comment, table, statement))
            continue
        else:
            statement = [line]
        if parses(statement):
            if not table:
                found.append((blank, comment, re.match(r"[\w-]+", statement[0])[0], statement))
                comment, blank = [], False
            statement = []
    assert not comment and not statement, text
    return found


def parses(lines):
    try:
        tomllib.loads("\n".join(lines))
        return True
    except tomllib.TOMLDecodeError:
        return False


def header_of(note):
    head = re.match(r"---\n(.*?)\n---(\n|$)", note, re.S)
    fields = {}
    for line in head[1].splitlines():
        key, _, value = line.partition(": ")
        fields[key] = json.loads(value) if value.startswith('"') else value.strip()
    return fields, note[head.end():].strip()


def quoted(text):
    return json.dumps(text, ensure_ascii=False)


def split(name, text, fields):
    library, source, first = [], [], True
    for blank, comment, key, lines in blocks(text):
        if first and comment and name in DROPPED_COMMENT:
            comment = []
        to_source = key in OF_VERSION
        if name in VERSION_COMMENT and comment and key in ("name", "git"):
            keep = 1 if name == "cryptopp" else 0
            source = comment[keep:] + source
            comment = comment[:keep]
        if key == "name":
            library += comment + lines
            library += [f"{one} = {quoted(fields[one])}" for one in ("description", "licence")]
            library.append("categories = [" + ", ".join(quoted(c.strip()) for c in fields["categories"].split(",")) + "]")
            library += [f"{one} = {quoted(fields[one])}" for one in ABOUT if one in fields]
            machine = ", ".join(f"{one} = {quoted(fields[one])}" for one in MACHINE if one in fields)
            if machine:
                library.append(f"install-first = {{ {machine} }}")
        elif to_source:
            source += ([""] if blank and key == "vendor" else []) + comment + lines
        else:
            library += ([""] if blank else []) + comment + lines
        first = False
    order = {"version": 0, "url": 1, "tag": 2, "rev": 3, "sha256": 4}
    head = [line for line in source if line.startswith("#") and "vendor" not in line]
    return tidy(library), tidy(arrange(source, order))


def arrange(lines, order):
    """`version` first, with the comments that stand above it."""
    top, comments, rest, table = {}, [], [], False
    for line in lines:
        key = re.match(r"[\w-]+", line)
        if table or line.startswith("["):
            table = True
            rest.append(line)
        elif line.startswith("#"):
            comments.append(line)
        elif key and key[0] in order:
            top[key[0]] = comments_above(comments) + [line]
            comments = []
        elif line:
            raise SystemExit(f"cannot place {line!r}")
    out = [line for key in sorted(top, key=order.get) for line in top[key]]
    return out + ([""] + rest if rest else [])


def comments_above(comments):
    return list(comments)


def tidy(lines):
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines).strip("\n"))
    return text + "\n"


def program(entry):
    lines = [f"#define {define}" for define in entry.get("defines", [])]
    lines += [f"#include {include}" for include in entry.get("includes", [])]
    if entry.get("extern_c_includes"):
        lines += ['extern "C" {', *(f"#include {i}" for i in entry["extern_c_includes"]), "}"]
    if lines:
        lines.append("")
    lines.append("int main() {")
    for line in str(entry.get("use", "return 0;")).strip("\n").splitlines():
        lines.append(f"    {line}" if line.strip() else "")
    return "\n".join([*lines, "}"]) + "\n"


def why(tables, name):
    """The comment above a table of consumers.toml."""
    lines = tables.splitlines()
    at = lines.index(f"[consumers.{name}]")
    above = at
    while lines[above - 1].startswith("#"):
        above -= 1
    return lines[above:at]


def edit():
    path = ROOT / "consumers" / "consumers.toml"
    tables = path.read_text(encoding="utf-8")
    consumers = tomllib.loads(tables)["consumers"]
    for folder in sorted(LIBRARIES.iterdir()):
        name = folder.name
        fields, body = header_of((folder / "notes.md").read_text(encoding="utf-8"))
        text = (folder / "library.toml").read_text(encoding="utf-8")
        before = tomllib.loads(text)
        library, source = split(name, text, fields)
        version = folder / "versions" / before["version"]
        version.mkdir(parents=True)
        (folder / "library.toml").write_text(library, encoding="utf-8")
        (version / "source.toml").write_text(source, encoding="utf-8")
        if body:
            body = re.sub(r"\]\(([a-z0-9_.+-]+)\.toml\)", r"](../\1)", body)
            (folder / "notes.md").write_text(body + "\n", encoding="utf-8")
        else:
            (folder / "notes.md").unlink()
        entry, example = consumers.get(name, {}), folder / "example"
        if not example.is_dir():
            example.mkdir()
            (example / "main.cpp").write_text(program(entry), encoding="utf-8")
        wants = {key: entry[key] for key in ("deps", "timeout") if key in entry}
        if wants:
            comment = why(tables, name)
            (example / "example.toml").write_text("\n".join([
                *comment, *(f"{key} = {json.dumps(value)}" for key, value in wants.items())]) + "\n", encoding="utf-8")
    path.unlink()


if __name__ == "__main__":
    {"move": move, "edit": edit}[sys.argv[1]]()
