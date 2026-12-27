#!/usr/bin/env python3
"""Writes measured/, what the builds of the index found, and the numbers in README.md.

  python3 tools/measured.py <run id>...          from runs of the Corpus workflow on main
  python3 tools/measured.py --results <folder>   from the build of the workflow run at hand
  python3 tools/measured.py                      the numbers alone, from what is there

results.json holds, for each library, version and system, the newest measurement. A run counts only
when the commit it ran on is part of this checkout's history. A download that failed says nothing
about the library, so it is not a measurement. Versions the index no longer has are dropped, and those
that are withdrawn: they are not built any more.

A run has its `date`, its `repository` and `commit`, the commit of `mud` it used, and for each
system it measured the `compiler` and the `image` of the machine (several, when its jobs got
different ones). A run that names no `repository` is one of flicksell/mudskipper, where the commit
holds the index and `mud`. A measurement has:

  result, reason  pass or fail, and why it failed
  run, of         the run, and what was measured (`digest` of library.py)
  targets         the CMake targets that a program that names none links
  deps            the libraries of the index it was built against
  seconds         how long adding it, building it and building and running its example took
  built           the libraries built in that time; left out when it is the library alone. Another
                  one it needs was built earlier in the same job
  disk_gib        the most disk that took at once, and what of it stayed
  not_found       the optional packages its build asked for and did not find
  tools           the programs of the machine its build found, without the compiler's own
                  (CMake looks for `nm`, `strip` and the like in every build)
  system          the libraries of the system its build found

`targets` and the last three are left out when empty.

installs.txt has a row for each version that was built: the names of its pkg-config modules and of
what is directly under its include folder. A row is the union of what the runs on every system
found. `mud` tells people by it which library a header or a module is of.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
import os
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS = REPO_ROOT / "measured" / "results.json"
INSTALLS = REPO_ROOT / "measured" / "installs.txt"
README = REPO_ROOT / "README.md"
REPOSITORY = "flicksell/mudskipper-index"

import library  # noqa: E402

SYSTEMS = ("linux", "macos", "windows")


INSTALLS_HEADER = """\
# What each version installs that a project may ask for by name: its pkg-config modules (pc) and the
# names directly under its include folder (include), as the builds found them on any system.
# Written by tools/measured.py.
"""


def load_status(path: Path = RESULTS) -> dict[str, Any]:
    if not path.is_file():
        return {"runs": {}, "libraries": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def without_folders(text: str) -> str:
    """The runner's temporary folders tell a reader nothing: file names only."""
    return re.sub(r"(?:[A-Za-z]:)?[\\/](?:[^\s\"'`:()\\/]+[\\/])+", "", text)


def failure_reason(record: dict[str, Any], logs_dir: Path) -> str:
    name = record["name"]
    project = re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-")
    line = str(record.get("error_line") or "").removeprefix("error: ").strip()
    if line == f"building `corpus-{project}` failed":
        log = logs_dir / f"{name}.build.txt"
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        errors = (l for l in text.splitlines() if re.search(r"\berror(?: [A-Z]+\d+)?: ", l) and not l.startswith("error: "))
        detail = without_folders(next(errors, "")).strip()
        return "the library builds, but its example does not" + (f": {detail}" if detail else "")
    # What follows in parentheses, when it holds a path, is where on the machine it was seen.
    where = re.search(r"\s\([^`]*[\\/]", line)
    line = without_folders(line[: where.start()] if where else line)
    if any("this recipe is not one for Windows" in l for l in record.get("error_lines", [])):
        line += "; its recipe is not one for Windows"
    return line or f"`mud {record.get('failed_stage') or 'build'}` failed"


def run_text(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True, cwd=REPO_ROOT).stdout


def index_at(commit: str) -> dict[str, library.Library]:
    data = subprocess.run(["git", "archive", commit, "libraries"], check=True, capture_output=True, cwd=REPO_ROOT).stdout
    with tempfile.TemporaryDirectory() as folder, tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter="data")
        return with_programs(library.load_index(Path(folder)))


def with_programs(index: dict[str, library.Library]) -> dict[str, library.Library]:
    """The index with the example of each version read, for when its files are gone."""
    for one in index.values():
        for version in one.versions:
            version.main = library.program(version.example)
    return index


def file_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1].removesuffix(".exe")


def measurements(name: str, record: dict[str, Any]) -> dict[str, Any]:
    """What a corpus record says of the build beside whether it worked (the fields above)."""
    entries = record.get("entries", [])
    own = next((e for e in entries if e["name"] == name), {})
    built = sorted({e["name"] for e in entries if e["newly_built"]})
    tools = {
        file_name(t["path"]) for t in own.get("tools_used", [])
        if not t["entry"].startswith("CMAKE_") and "/mud-home/" not in t["path"]
    }
    # Each is `<cache variable>=<path>`: the include folders beside the libraries say no more.
    paths = [file_name(p.partition("=")[2]) for p in own.get("system_paths", [])]
    system = {p for p in paths if re.search(r"\.(a|so|tbd|dylib|framework)[\d.]*$", p)}
    disk = record.get("disk")
    return {
        "seconds": round(record["seconds"], 1),
        **({"targets": own["targets"]} if own.get("targets") else {}),
        **({"built": built} if built != [name] else {}),
        **({"disk_gib": [max(disk["peak_gib"], 0.0), max(disk["kept_gib"], 0.0)]} if disk else {}),
        **{
            key: values
            for key, values in (
                ("not_found", own.get("optional_not_found", [])), ("tools", sorted(tools)), ("system", sorted(system)),
            )
            if values
        },
    }


def read_run(run_id: str) -> tuple[dict[str, Any], list[tuple[str, str, str, dict[str, Any]]], list[Path]]:
    """One run of the Corpus workflow: what it was, and its measurements."""
    info = json.loads(run_text("gh", "run", "view", run_id, "--json", "headSha,createdAt,workflowName,status"))
    if info["workflowName"] != "Corpus" or info["status"] != "completed":
        raise SystemExit(f"error: {run_id} is not a completed run of the Corpus workflow")
    commit = info["headSha"]
    if subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=REPO_ROOT, capture_output=True).returncode:
        raise SystemExit(f"error: run {run_id} measured {commit}, which is not part of this checkout's history")
    with tempfile.TemporaryDirectory() as folder:
        run_text("gh", "run", "download", run_id, "-n", "corpus-merged", "-D", folder)
        return read_folder(run_id, commit, info["createdAt"][:19] + "Z", Path(folder))


def read_folder(run_id: str, commit: str, date: str, folder: Path) -> tuple[Any, ...]:
    """The merged results of a run, <system>/results.json below a folder: what the run was, its
    measurements (library, version, system, measurement), and what each version installed."""
    index = index_at(commit)
    machines, found, installed = {}, [], {}
    for system in SYSTEMS:
        file = folder / system / "results.json"
        if not file.is_file():
            continue
        results = json.loads(file.read_text(encoding="utf-8"))
        machines[system] = {fact: results[fact] for fact in ("compiler", "image")}
        for record in results["libraries"]:
            for entry in record.get("entries", []):
                names = installed.setdefault((entry["name"], entry["version"]), {"pc": set(), "include": set()})
                for key in names:
                    names[key].update(n for n in entry.get("installs", {}).get(key, []) if plain(n))
            one = index.get(record.get("library", record["name"]))
            version = one and (one.find(record["version"]) if "version" in record else one.newest)
            if record["result"] not in ("pass", "fail") or not version:
                continue
            if "cannot download" in str(record.get("error_line")):
                continue
            measured: dict[str, Any] = {
                "result": record["result"], "run": run_id, "of": library.digest(version.entry, version.main, system),
            }
            if record["result"] == "fail":
                measured["reason"] = failure_reason(record, file.parent / "logs")
            deps = next((e["deps"] for e in record.get("entries", []) if e["name"] == one.name), [])
            if deps:
                measured["deps"] = sorted(deps)
            measured.update(measurements(one.name, record))
            found.append((one.name, version.version, system, measured))
    run = {"date": date, "repository": REPOSITORY, "commit": commit,
           "mud": run_text("git", "show", f"{commit}:MUD_REF").strip(), **machines}
    return run, found, installed


def plain(name: str) -> bool:
    """A name the table can hold: no space, comma, `=` or `#`."""
    return bool(name) and not any(c.isspace() or c in ",=#" for c in name)


def read_installs(path: Path) -> dict[tuple[str, str], dict[str, set[str]]]:
    """(library, version) -> {"pc": modules, "include": names}."""
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        words = line.split()
        if len(words) < 2 or words[0].startswith("#"):
            continue
        names: dict[str, set[str]] = {"pc": set(), "include": set()}
        for word in words[2:]:
            key, _, value = word.partition("=")
            if key in names:
                names[key].update(part for part in value.split(",") if part)
        rows[words[0], words[1]] = names
    return rows


def write_installs(rows: dict[tuple[str, str], dict[str, set[str]]], path: Path) -> None:
    lines = [INSTALLS_HEADER]
    for (name, version), names in sorted(rows.items(), key=lambda row: (row[0][0], library.version_key(row[0][1]))):
        words = [name, version, *(f"{key}={','.join(sorted(names[key]))}" for key in names if names[key])]
        lines.append(" ".join(words) + "\n")
    path.write_text("".join(lines), encoding="utf-8", newline="\n")


def write_status(status: dict[str, Any], path: Path) -> None:
    """One line per measurement, so that a change shows as the measurements it changes."""
    def compact(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = ['{', '  "runs": {']
    runs = sorted(status["runs"].items(), key=lambda item: item[1]["date"])
    lines += [f'    "{rid}": {compact(run)}{"," if i < len(runs) - 1 else ""}' for i, (rid, run) in enumerate(runs)]
    lines += ["  },", '  "libraries": {']
    rows = []
    for name, versions in sorted(status["libraries"].items()):
        body = []
        for version, systems in sorted(versions.items(), key=lambda item: library.version_key(item[0])):
            cells = ",\n".join(f'        "{s}": {compact(systems[s])}' for s in SYSTEMS if s in systems)
            body.append(f'      "{version}": {{\n{cells}\n      }}')
        rows.append(f'    "{name}": {{\n' + ",\n".join(body) + "\n    }")
    lines += [",\n".join(rows), "  }", "}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def readme_numbers(status: dict[str, Any], index: dict[str, library.Library]) -> str:
    """The part of README.md between the two `numbers` marks: each library at its newest version. A
    result counts while the version and its example are what was measured."""
    rows = []
    newest = {name: one.newest for name, one in index.items()}
    for system, title in (("linux", "Linux"), ("windows", "Windows"), ("macos", "macOS")):
        made_for = {n: v for n, v in newest.items() if system in v.entry.get("systems", SYSTEMS)}
        found = {n: m for n, v in made_for.items()
                 if (m := status["libraries"].get(n, {}).get(v.version, {}).get(system))
                 and m["of"] == library.digest(v.entry, library.program(v.example), system)}
        failing = sorted(n for n, m in found.items() if m["result"] == "fail")
        last = max((status["runs"][m["run"]] for m in found.values() if system in status["runs"][m["run"]]),
                   key=lambda run: run["date"])
        rows.append(f"| {title}, {last[system]['compiler']} | {len(found) - len(failing)} | {len(failing)}"
                    + (f": {', '.join(failing)}" if failing else "")
                    + f" | {len(newest) - len(made_for)} | {len(made_for) - len(found)} |")
    dates = sorted(run["date"][:10] for run in status["runs"].values())
    older = sum(len(one.versions) - 1 for one in index.values())
    more = f" and {older} older versions" if older > 1 else " and 1 older version" if older else ""
    return "\n".join([
        f"{len(newest)} libraries{more}. The newest version of each, measured between {dates[0]} and {dates[-1]}:", "",
        "| System | Build and run | Fail | Not for this system | Not tested yet |", "|---|---:|---|---:|---:|", *rows])


def with_numbers(text: str, numbers: str) -> str:
    marks = re.compile(r"(<!-- numbers: [^\n]*-->\n).*?(<!-- /numbers -->)", re.S)
    if len(marks.findall(text)) != 1:
        raise SystemExit("error: README.md has no `<!-- numbers: ... -->` and `<!-- /numbers -->` marks")
    return marks.sub(lambda found: found[1] + numbers + "\n" + found[2], text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="*", help="Run ids of the workflow \"Corpus\"")
    parser.add_argument("--results", type=Path, help="Merged results of the run this is part of: <system>/results.json")
    args = parser.parse_args(argv)

    status, installs = load_status(), read_installs(INSTALLS)
    libraries = status["libraries"]
    with ThreadPoolExecutor(4) as pool:
        read = list(zip(args.runs, pool.map(read_run, args.runs)))
    if args.results:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        run_id = os.environ["GITHUB_RUN_ID"]
        read.append((run_id, read_folder(run_id, os.environ["GITHUB_SHA"], now, args.results)))
    for run_id, (run, found, installed) in read:
        status["runs"][run_id] = run
        kept = 0
        for name, version, system, measured in found:
            systems = libraries.setdefault(name, {}).setdefault(version, {})
            old = systems.get(system)
            if old is None or status["runs"][old["run"]]["date"] <= run["date"]:
                systems[system] = measured
                kept += 1
        for row, names in installed.items():
            for key, more in names.items():
                installs.setdefault(row, {"pc": set(), "include": set()})[key].update(more)
        print(f"{run_id} ({run['date'][:10]}): {len(found)} measurements, {kept} of them the newest")

    index = library.load_index(REPO_ROOT)
    here = {(one.name, version.version) for one in index.values() for version in one.versions}
    built = {(one.name, version.version) for one in index.values() for version in one.versions if not version.withdrawn}
    status["libraries"] = {name: kept for name, versions in libraries.items()
                           if (kept := {v: systems for v, systems in versions.items() if (name, v) in built})}
    used = {m["run"] for vs in status["libraries"].values() for systems in vs.values() for m in systems.values()}
    status["runs"] = {rid: run for rid, run in status["runs"].items() if rid in used}
    write_status(status, RESULTS)
    write_installs({row: names for row, names in installs.items() if row in here}, INSTALLS)
    numbers = with_numbers(README.read_text(encoding="utf-8"), readme_numbers(status, index))
    README.write_text(numbers, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
