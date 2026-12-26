#!/usr/bin/env python3
"""Writes status/status.json, what was measured of each library on each system, from runs of the
Corpus workflow, and the numbers in README.md that come from it.

  python3 status/update.py [<run id>...]

Downloads the merged results of each run with `gh` and lays them over the file: for a library, at
the version it had in that run, and a system, the newest measurement stays. A run counts only when
the commit it ran on is part of this checkout's history. A download that failed says nothing about
the library, so it is not a measurement. Versions the index no longer has are dropped. With no run
it only does that and writes the numbers again. Never edit the file by hand.

A run has its `date`, its `repository` and `commit`, the commit of `mud` it used, and for each
system it measured the `compiler` and the `image` of the machine (several, when its jobs got
different ones). A run that names no `repository` is one of flicksell/mudskipper, where the commit
holds the index and `mud`. A measurement has:

  result, reason  pass or fail, and why it failed
  run, of         the run, and what was measured (`digest`)
  deps            the libraries of the index it was built against
  seconds         how long adding it, building it and building and running its program took
  built           the libraries built in that time; left out when it is the library alone. Another
                  one it needs was built earlier in the same job
  disk_gib        the most disk that took at once, and what of it stayed
  not_found       the optional packages its build asked for and did not find
  tools           the programs of the machine its build found, without the compiler's own
                  (CMake looks for `nm`, `strip` and the like in every build)
  system          the libraries of the system its build found

The last three are left out when empty.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUS_FILE = REPO_ROOT / "status" / "status.json"
README = REPO_ROOT / "README.md"
REPOSITORY = "flicksell/mudskipper-index"

# The runner knows how a consumer program is written down.
sys.path.insert(0, str(REPO_ROOT / "tools"))
import corpus  # noqa: E402

SYSTEMS = ("linux", "macos", "windows")


def load_tree(root: Path) -> dict[str, tuple[dict[str, Any], tuple[str, str] | None]]:
    """The index entries of a checkout by name, each with its consumer program (file, text)."""
    folder = root / "consumers"
    consumers = corpus.load_consumers(folder / "consumers.toml")
    tree = {}
    for path in sorted((root / "registry").glob("*.toml")):
        entry = tomllib.loads(path.read_text(encoding="utf-8"))
        name = entry["name"]
        tree[name] = (entry, corpus.resolve_consumer_source(name, consumers, folder))
    return tree


def digest(entry: dict[str, Any], program: tuple[str, str] | None, system: str) -> str:
    """Identifies what a measurement on one system is of: the entry's source and settings,
    without its comments and what it says for the other systems, and the consumer program."""
    others = set(SYSTEMS) - {system}
    kept = {k: v for k, v in entry.items() if k not in others | {"repositories", "systems", "tag"}}
    if isinstance(kept.get("sources"), dict):
        kept["sources"] = {k: v for k, v in kept["sources"].items() if k not in others}
    return hashlib.sha256(json.dumps([kept, program], sort_keys=True).encode()).hexdigest()[:12]


def load_status(path: Path = STATUS_FILE) -> dict[str, Any]:
    if not path.is_file():
        return {"runs": {}, "libraries": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def without_folders(text: str) -> str:
    """The runner's temporary folders tell a reader nothing: file names only."""
    return re.sub(r"(?:[A-Za-z]:)?[\\/](?:[^\s\"'`:()\\/]+[\\/])+", "", text)


def failure_reason(record: dict[str, Any], logs_dir: Path) -> str:
    name = record["name"]
    line = str(record.get("error_line") or "").removeprefix("error: ").strip()
    if line == f"building `corpus-{name}` failed":
        log = logs_dir / f"{name}.build.txt"
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        errors = (l for l in text.splitlines() if re.search(r"\berror(?: [A-Z]+\d+)?: ", l) and not l.startswith("error: "))
        detail = without_folders(next(errors, "")).strip()
        return "the library builds, but its consumer program does not" + (f": {detail}" if detail else "")
    # What follows in parentheses, when it holds a path, is where on the machine it was seen.
    where = re.search(r"\s\([^`]*[\\/]", line)
    line = without_folders(line[: where.start()] if where else line)
    if any("this recipe is not one for Windows" in l for l in record.get("error_lines", [])):
        line += "; its recipe is not one for Windows"
    return line or f"`mud {record.get('failed_stage') or 'build'}` failed"


def run_text(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True, cwd=REPO_ROOT).stdout


def tree_at(commit: str) -> dict[str, tuple[dict[str, Any], tuple[str, str] | None]]:
    data = subprocess.run(
        ["git", "archive", commit, "registry", "consumers"],
        check=True, capture_output=True, cwd=REPO_ROOT,
    ).stdout
    with tempfile.TemporaryDirectory() as folder, tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter="data")
        return load_tree(Path(folder))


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


def read_run(run_id: str) -> tuple[dict[str, Any], list[tuple[str, str, str, dict[str, Any]]]]:
    """One run's date and commit, and its measurements: (library, version, system, measurement)."""
    info = json.loads(run_text("gh", "run", "view", run_id, "--json", "headSha,createdAt,workflowName,status"))
    if info["workflowName"] != "Corpus" or info["status"] != "completed":
        raise SystemExit(f"error: {run_id} is not a completed run of the Corpus workflow")
    commit = info["headSha"]
    if subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=REPO_ROOT, capture_output=True).returncode:
        raise SystemExit(f"error: run {run_id} measured {commit}, which is not part of this checkout's history")
    with tempfile.TemporaryDirectory() as folder:
        run_text("gh", "run", "download", run_id, "-n", "corpus-merged", "-D", folder)
        found = read_results(run_id, Path(folder), tree_at(commit))
        machines = {}
        for system in SYSTEMS:
            if (path := Path(folder) / system / "results.json").is_file():
                results = json.loads(path.read_text(encoding="utf-8"))
                machines[system] = {fact: results[fact] for fact in ("compiler", "image")}
    run = {"date": info["createdAt"][:19] + "Z", "repository": REPOSITORY, "commit": commit,
           "mud": run_text("git", "show", f"{commit}:MUD_REF").strip(), **machines}
    return run, found


def read_results(
    run_id: str, folder: Path, tree: dict[str, tuple[dict[str, Any], tuple[str, str] | None]]
) -> list[tuple[str, str, str, dict[str, Any]]]:
    found = []
    for system in SYSTEMS:
        results = folder / system / "results.json"
        if not results.is_file():
            continue
        for record in json.loads(results.read_text(encoding="utf-8"))["libraries"]:
            name = record["name"]
            if record["result"] not in ("pass", "fail") or name not in tree:
                continue
            if "cannot download" in str(record.get("error_line")):
                continue
            entry, program = tree[name]
            measured: dict[str, Any] = {
                "result": record["result"],
                "run": run_id,
                "of": digest(entry, program, system),
            }
            if record["result"] == "fail":
                measured["reason"] = failure_reason(record, results.parent / "logs")
            deps = next((e["deps"] for e in record.get("entries", []) if e["name"] == name), [])
            if deps:
                measured["deps"] = sorted(deps)
            measured.update(measurements(name, record))
            found.append((name, str(entry["version"]), system, measured))
    return found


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
        for version, systems in sorted(versions.items()):
            cells = ",\n".join(f'        "{s}": {compact(systems[s])}' for s in SYSTEMS if s in systems)
            body.append(f'      "{version}": {{\n{cells}\n      }}')
        rows.append(f'    "{name}": {{\n' + ",\n".join(body) + "\n    }")
    lines += [",\n".join(rows), "  }", "}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def readme_numbers(status: dict[str, Any], tree: dict[str, tuple[dict[str, Any], tuple[str, str] | None]]) -> str:
    """The part of README.md between the two `numbers` marks. A result counts while the entry and its
    program are what was measured."""
    rows = []
    for system, name in (("linux", "Linux"), ("windows", "Windows"), ("macos", "macOS")):
        made_for = {n for n, (entry, _) in tree.items() if system in entry.get("systems", SYSTEMS)}
        found = {n: systems[system] for n, versions in status["libraries"].items() if n in made_for
                 for systems in versions.values()
                 if system in systems and systems[system]["of"] == digest(*tree[n], system)}
        failing = sorted(n for n, m in found.items() if m["result"] == "fail")
        newest = max((status["runs"][m["run"]] for m in found.values()), key=lambda run: run["date"])
        rows.append(f"| {name}, {newest[system]['compiler']} | {len(found) - len(failing)} | {len(failing)}"
                    + (f": {', '.join(failing)}" if failing else "")
                    + f" | {len(tree) - len(made_for)} | {len(made_for) - len(found)} |")
    dates = sorted(run["date"][:10] for run in status["runs"].values())
    return "\n".join([
        f"{len(tree)} libraries, measured between {dates[0]} and {dates[-1]}:", "",
        "| System | Build and run | Fail | Not for this system | Not tested yet |", "|---|---:|---|---:|---:|", *rows])


def with_numbers(text: str, numbers: str) -> str:
    marks = re.compile(r"(<!-- numbers: [^\n]*-->\n).*?(<!-- /numbers -->)", re.S)
    if len(marks.findall(text)) != 1:
        raise SystemExit("error: README.md has no `<!-- numbers: ... -->` and `<!-- /numbers -->` marks")
    return marks.sub(lambda found: found[1] + numbers + "\n" + found[2], text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="*", help="Run ids of the workflow \"Corpus\"")
    args = parser.parse_args(argv)

    status = load_status()
    libraries = status["libraries"]
    with ThreadPoolExecutor(4) as pool:
        read = list(pool.map(read_run, args.runs))
    for run_id, (run, found) in zip(args.runs, read):
        status["runs"][run_id] = run
        kept = 0
        for name, version, system, measured in found:
            systems = libraries.setdefault(name, {}).setdefault(version, {})
            old = systems.get(system)
            if old is None or status["runs"][old["run"]]["date"] <= run["date"]:
                systems[system] = measured
                kept += 1
        print(f"{run_id} ({run['date'][:10]}): {len(found)} measurements, {kept} of them the newest")

    tree = load_tree(REPO_ROOT)
    current = {name: str(entry["version"]) for name, (entry, _) in tree.items()}
    status["libraries"] = {
        name: {v: systems for v, systems in versions.items() if v == current[name]}
        for name, versions in libraries.items()
        if current.get(name) in versions
    }
    used = {m["run"] for vs in status["libraries"].values() for systems in vs.values() for m in systems.values()}
    status["runs"] = {rid: run for rid, run in status["runs"].items() if rid in used}
    write_status(status, STATUS_FILE)
    numbers = with_numbers(README.read_text(encoding="utf-8"), readme_numbers(status, tree))
    README.write_text(numbers, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
