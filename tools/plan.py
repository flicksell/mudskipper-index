#!/usr/bin/env python3
"""Says what the workflows build, and reports what came of it.

  plan.py change --base <commit> --out <plan.json>
      What the change from <commit> to HEAD builds: every version whose settings, source or example
      it changes, whatever came of it last time, and the libraries that depend on one of those, as
      far as DEPENDENTS_SECONDS goes and but for those that failed last time. Checks the pin of each
      changed version. Prints the matrix of the jobs, nothing when there is nothing to build.
  plan.py old --plan <plan.json>
      The matrix of what the change builds on old systems, as tools/old_systems.py does: the programs that
      builds run and the libraries whose recipes run one, of those the change is to. Nothing when it is to
      none.
  plan.py corpus --libraries <names or all> --systems <names> --shards <n>
      The matrix for a selection of the index.
  plan.py report --plan <plan.json> --results <folder>
      One table of every version of the plan, from the results.json files under the folder, and one of
      what the change touches and was not built, with the reason. Exits 1 when a pin, an example or a
      build failed, or a version was removed.

A library is named as `mud add` takes it: `fmt` for its newest version, `fmt@11.2.0` for another.
Which depend on which, and how long each takes, is what measured/results.json holds.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import corpus
import library
from old_systems import recipe_tools

ROOT = Path(__file__).resolve().parent.parent

SYSTEMS = {
    # A bare Ubuntu image, so that a library cannot quietly use one the system has.
    "linux": {"label": "Linux", "os": "ubuntu-24.04", "container": "ubuntu:24.04"},
    "windows": {"label": "Windows", "os": "windows-latest", "container": ""},
    "macos": {"label": "macOS", "os": "macos-15", "container": ""},
}

# Built when a change is to what builds the libraries and not to a library: one with a CMake build
# and one without.
SAMPLE = ("fmt", "stb")
BUILDERS = ("MUD_REF", "tools/corpus.py", "tools/library.py", "tools/plan.py", "tools/old_systems.py", "tools/muds.sh",
            ".github/workflows/build.yml",
            ".github/workflows/libraries.yml", ".github/actions/")

# The oldest systems of each kind that mud's documents name, as its tests/distributions calls them:
# Rocky Linux 9, Debian 12, Ubuntu 20.04 and Amazon Linux 2, whose Python is the oldest of all.
OLD_SYSTEMS = ("rocky", "debian-old", "ubuntu-2004", "amazon-2")
# Its compiler is older than those mud supports: enough for a program that a recipe runs, no more.
OLD_COMPILER = "amazon-2"
# What does not build on one of them whichever program its recipe gets, and why.
DISTUTILS = "asks for Python's distutils, which that system has in a package of its own"
NOT_THERE = {("cairo", "ubuntu-2004"): DISTUTILS, ("glib", "ubuntu-2004"): DISTUTILS}
# Programs that a project's own build runs. Those that recipes run are in the `tools` of these.
PROGRAMS = ("dxc", "shaderc", "spirv-tools")

# How long the entries that only depend on a changed one may take on each system, together. The report
# names those left out.
DEPENDENTS_SECONDS = 1800
# Why one that depends on a changed one is left out, beside a failure last time.
OLDER = "an older version: only the newest is built with a library that it uses"
NEVER = "never built there, so that a failure would say nothing of this change"
LONG = "to keep this short"
# A job for about this much work, and at most this many on one system.
JOB_SECONDS, MOST_JOBS = 5400, 4
# A change to more versions than this is one to the index as a whole: the Corpus workflow builds what
# of it is asked for.
MOST_CHANGED = 40


def git(*args: str, cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=check, timeout=600)


# ------------------------------------------------------------ what changed


def packages_at(commit: str) -> dict[str, tuple[Any, ...]]:
    """What is built of each version of the index at a commit, by its name and number."""
    archive = subprocess.run(["git", "archive", commit], cwd=ROOT, capture_output=True, check=True, timeout=600)
    with tempfile.TemporaryDirectory() as folder, tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(folder, filter="data")
        found = library.load_index(Path(folder))
        return {f"{one.name}@{version.version}": (version.entry, example_of(version))
                for one in found.values() for version in one.versions}


def example_of(version: library.Version) -> dict[str, Any]:
    """What an example is, but for the comments and the target that its example.toml holds."""
    if version.example is None:
        return {}
    files = library.digests(version.example)
    files.pop("example.toml", None)
    return {**files, "": {k: v for k, v in library.example_settings(version.example).items() if k != "target"}}


def changed(base: str, head: str = "HEAD") -> tuple[set[str], set[str], bool]:
    """The versions whose entry or example differ, and those removed, each as <name>@<version>, and
    whether what builds the libraries changed."""
    paths = git("diff", "--name-only", "--no-renames", base, head).stdout.splitlines()
    builders = any(path.startswith(BUILDERS) for path in paths)
    if not any(path.startswith("libraries/") for path in paths):
        return set(), set(), builders
    before, after = packages_at(base), packages_at(head)
    return {name for name, what in after.items() if before.get(name) != what}, before.keys() - after.keys(), builders


def named_deps(node: Any) -> set[str]:
    """What an entry names in its `deps`, at any depth."""
    if not isinstance(node, dict):
        return set()
    own = {d for d in node.get("deps", []) if isinstance(d, str)} if isinstance(node.get("deps"), list) else set()
    return own.union(*(named_deps(value) for value in node.values()))


class Measured:
    """What results.json says of one system, by label."""

    def __init__(self, status: dict[str, Any], packages: dict[str, library.Version], system: str) -> None:
        self.entries = {n: v.entry for n, v in packages.items() if system in v.entry.get("systems", SYSTEMS)}
        self.withdrawn = {n for n, v in packages.items() if v.withdrawn}
        everywhere = {n: status["libraries"].get(e["name"], {}).get(e["version"], {}) for n, e in self.entries.items()}
        self.of = {n: measured[system] for n, measured in everywhere.items() if system in measured}
        # A build that failed, or that never was, does not say what it needs: those on other systems do.
        self.needs = {n: set().union(*(one.get("deps", []) for one in (
            [self.of[n]] if self.works(n) else measured.values()))) for n, measured in everywhere.items()}

    def works(self, name: str) -> bool:
        return self.of.get(name, {}).get("result") == "pass"

    def deps(self, name: str) -> set[str]:
        return self.needs.get(name, set()) | named_deps(self.entries.get(name, {}))

    def seconds(self, name: str) -> float:
        return self.of.get(name, {}).get("seconds", corpus.DEFAULT_SECONDS)

    def with_deps(self, name: str) -> set[str]:
        """The library and everything built for it."""
        whole, left = set(), [name]
        while left:
            if (one := left.pop()) not in whole:
                whole.add(one)
                left += self.deps(one)
        return whole

    def dependents(self, names: set[str]) -> tuple[list[str], dict[str, str]]:
        """The libraries that depend on one of `names`: those to build, which are the newest versions that
        worked when last measured, quickest first, as many as fit into DEPENDENTS_SECONDS; and the
        others, each with the reason."""
        built = set().union(*(self.with_deps(n) for n in names))
        users = [n for n in self.entries if n not in names | self.withdrawn and self.deps(n) & names]
        chosen, left_out, spent = [], {}, 0.0
        for name in sorted(users, key=lambda n: (sum(map(self.seconds, self.with_deps(n))), n)):
            if "@" in name:
                left_out[name] = OLDER
                continue
            if not self.works(name):
                last = self.of.get(name)
                left_out[name] = f"failed there last time: {last.get('reason', 'no reason given')}" if last else NEVER
                continue
            new = self.with_deps(name) - built
            cost = sum(map(self.seconds, new))
            if spent + cost > DEPENDENTS_SECONDS:
                left_out[name] = LONG
                continue
            spent += cost
            built |= new
            chosen.append(name)
        return sorted(chosen), dict(sorted(left_out.items()))


def on_old_systems(names: set[str], builders: bool, packages: dict[str, library.Version], measured: Measured) -> dict[str, list[str]]:
    """What of a change is built on each old system: a program with the quickest library that needs it, and a
    library that needs one. A change to what builds them is to every program that a recipe runs."""
    here = {n: v.entry for n, v in packages.items()
            if n in measured.entries and "@" not in n and not v.withdrawn and v.example is not None}
    needs = {n: recipe_tools(entry) & here.keys() for n, entry in here.items()}
    run = set().union(*needs.values())
    programs = run if builders else names & (run | set(PROGRAMS)) & here.keys()

    def cost(name: str) -> tuple[bool, float, str]:
        return not measured.works(name), sum(map(measured.seconds, measured.with_deps(name))), name
    chosen = programs | {n for n in names & here.keys() if needs[n]}
    chosen |= {min((n for n in here if program in needs[n]), key=cost) for program in programs & run}
    return {system: found for system in OLD_SYSTEMS
            if (found := sorted(n for n in chosen if (n, system) not in NOT_THERE
                                and (system != OLD_COMPILER or n in run or needs[n])))}


# ------------------------------------------------------------ pins


def check_pin(entry: dict[str, Any]) -> tuple[bool, str]:
    if "git" in entry:
        url, rev, tag = str(entry["git"]), str(entry.get("rev", "")), entry.get("tag")
        if tag:
            listed = git("ls-remote", "--tags", "--", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}", check=False)
            if listed.returncode != 0:
                return False, f"cannot list the tags of {url}"
            refs = {ref: sha for sha, _, ref in (line.partition("\t") for line in listed.stdout.splitlines())}
            commit = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))
            if commit is None:
                return False, f"no tag `{tag}`"
            if commit != rev:
                return False, f"tag `{tag}` is {commit}, not {rev[:10]}"
            return True, f"tag `{tag}`"
        with tempfile.TemporaryDirectory() as folder:
            git("init", "--quiet", cwd=Path(folder))
            fetched = git("fetch", "--quiet", "--depth", "1", "--", url, rev, cwd=Path(folder), check=False)
        if fetched.returncode != 0:
            return False, f"commit {rev[:10]} cannot be fetched"
        return True, f"commit {rev[:10]}"
    if "url" in entry:
        digest = hashlib.sha256()
        try:
            request = urllib.request.Request(str(entry["url"]), headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(request, timeout=120) as response:
                for chunk in iter(lambda: response.read(1 << 20), b""):
                    digest.update(chunk)
        except (OSError, ValueError) as error:
            return False, f"cannot download the archive: {error}"
        if digest.hexdigest() != entry.get("sha256"):
            return False, f"the archive's SHA-256 is {digest.hexdigest()}"
        return True, "SHA-256 of the archive"
    return False, "no `git` or `url`"


# ------------------------------------------------------------ the commands


def matrix(names: dict[str, list[str]], shards: dict[str, int]) -> str:
    rows = []
    for system, only in names.items():
        if only:
            count = max(1, min(shards[system], len(only)))
            jobs = [{"id": str(i), "shard": f"{i}/{count}", "only": ",".join(only)} for i in range(1, count + 1)]
            rows.append({"system": system, **SYSTEMS[system], "jobs": jobs})
    return json.dumps({"include": rows}) if rows else ""


def plan_change(args: argparse.Namespace) -> int:
    numbered, removed, builders = changed(args.base)
    packages = corpus.load_packages(ROOT)
    labels = {f"{v.entry['name']}@{v.version}": label for label, v in packages.items()}
    names = {labels[name] for name in numbered}
    status = json.loads((ROOT / "measured" / "results.json").read_text(encoding="utf-8"))
    whole = sorted(names) if len(names) > MOST_CHANGED else []
    if whole:
        names, builders = set(), True
    sample = {n for n in SAMPLE if n in packages} if builders and not names else set()

    rows: dict[str, dict[str, Any]] = {}
    for name in sorted(names):
        ok, pin = check_pin(packages[name].entry)
        example = library.program(packages[name].example) is not None
        # A withdrawn version need not build: that may be why it was withdrawn.
        withdrawn = bool(packages[name].withdrawn)
        rows[name] = {"why": "withdrawn" if withdrawn else "changed", "pin_ok": ok, "pin": pin, "example": example,
                      "systems": [] if withdrawn else list(SYSTEMS)}
    buildable = {n for n in names if rows[n]["example"] and rows[n]["systems"]}
    # A library whose last version went is still what another may depend on.
    gone = {name.partition("@")[0] for name in removed}
    wanted, shards, left_out = {}, {}, {}
    for system in SYSTEMS:
        measured = Measured(status, packages, system)
        chosen, left_out[system] = measured.dependents(names | gone) if names | gone else ([], {})
        wanted[system] = sorted(buildable | set(chosen) | sample)
        total = sum(map(measured.seconds, set().union(*(measured.with_deps(n) for n in wanted[system]))))
        shards[system] = min(MOST_JOBS, 1 + int(total // JOB_SECONDS))
        for name in [*chosen, *sorted(sample)]:
            used = sorted(measured.deps(name) & (names | gone))
            row = rows.setdefault(name, {"why": f"uses {', '.join(used)}" if used else "sample", "systems": []})
            row["systems"].append(system)
    planned = {"entries": rows, "removed": sorted(removed), "whole": whole,
               "left_out": {s: found for s, found in left_out.items() if found},
               "old_systems": on_old_systems(names, builders and not names, packages, Measured(status, packages, "linux"))}
    Path(args.out).write_text(json.dumps(planned, indent=2) + "\n", encoding="utf-8")
    print(matrix(wanted, shards))
    return 0


def plan_old(args: argparse.Namespace) -> int:
    planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))["old_systems"]
    if planned:
        print(json.dumps({"include": [{"system": system, "only": ",".join(names)} for system, names in planned.items()]}))
    return 0


def plan_corpus(args: argparse.Namespace) -> int:
    packages = corpus.load_packages(ROOT)
    systems = [s.strip() for s in args.systems.split(",") if s.strip()]
    unknown = [s for s in systems if s not in SYSTEMS]
    if unknown or not systems:
        sys.exit(f"error: no system by this name: {', '.join(unknown) or '(none given)'}")
    try:
        names = [one["name"] for one in corpus.select_libraries(packages, [args.libraries], args.libraries.strip() == "all")]
    except corpus.RunnerError as error:
        sys.exit(f"error: {error}")
    print(matrix({s: names for s in systems}, {s: args.shards for s in systems}))
    return 0


def result_cell(record: dict[str, Any] | None) -> tuple[str, bool]:
    if record is None:
        return "**no result**", False
    if record["result"] == "pass":
        return f"builds and runs, {record['seconds']:.0f} s", True
    if record["result"] == "skipped" and record.get("reason") == "wrong_platform":
        return "not for this system", True
    if record["result"] == "skipped":
        return f"**not tried: {record.get('reason')}**", False
    line = corpus.escape_md_cell(str(record.get("error_line") or ""), 120)
    if record.get("failed_stage") == corpus.PC_STAGE:
        return f"**builds and runs, but {line}**", False
    return f"**`mud {record.get('failed_stage')}` fails**: {line}", False


def read_results(folder: Path) -> dict[str, dict[str, Any]]:
    """The record of each library on each system, from the results.json files of the jobs."""
    results: dict[str, dict[str, Any]] = {system: {} for system in SYSTEMS}
    for path in folder.glob("results-*/results.json"):
        system = path.parent.name.split("-")[1]
        for record in json.loads(path.read_text(encoding="utf-8"))["libraries"]:
            results[system][record["name"]] = record
    return results


def not_built(left_out: dict[str, dict[str, str]]) -> list[str]:
    """The libraries that depend on what changed and were left out, those with one reason in a row."""
    rows: dict[tuple[str, str], list[str]] = {}
    for system, names in left_out.items():
        for name, why in names.items():
            rows.setdefault((SYSTEMS[system]["label"], why), []).append(name)
    if not rows:
        return []
    return ["", "**Not built**, though each uses something that changed. The Corpus workflow builds them.", "",
            "| Library | System | Why it was left out |", "|---|---|---|",
            *(f"| {', '.join(names)} | {label} | {corpus.escape_md_cell(why, 200)} |" for (label, why), names in rows.items())]


def report(args: argparse.Namespace) -> int:
    planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    results = read_results(Path(args.results))

    ok = True
    lines = ["| Library | Why | Source | " + " | ".join(s["label"] for s in SYSTEMS.values()) + " |",
             "|---|---|---|" + "---|" * len(SYSTEMS)]
    for name, row in planned["entries"].items():
        source = "-"
        if "pin" in row:
            source = corpus.escape_md_cell(row["pin"], 120)
            source = source if row["pin_ok"] else f"**wrong**: {source}"
            ok = ok and row["pin_ok"]
        cells = []
        for system in SYSTEMS:
            if system not in row["systems"]:
                cells.append("not built" if name in planned["left_out"].get(system, {}) else "-")
            elif row.get("example") is False:
                cells.append("**no example**")
                ok = False
            else:
                text, good = result_cell(results[system].get(name))
                cells.append(text)
                ok = ok and good
        lines.append(f"| {name} | {row['why']} | {source} | " + " | ".join(cells) + " |")
    if not planned["entries"]:
        lines = ["This change builds no library."]
    if planned["whole"]:
        lines += ["", f"**Not built**: this changes {len(planned['whole'])} versions, too many to build here. A sample is, "
                  f"and the Corpus workflow builds the others: {', '.join(planned['whole'])}."]
    if planned["removed"]:
        ok = False
        lines += ["", f"**Removed**: {', '.join(planned['removed'])}. A project may have pinned it: a version that should "
                  "not be used any more stays, with `withdrawn = \"<why>\"` in its source.toml."]
    if planned["old_systems"]:
        names = sorted(set().union(*planned["old_systems"].values()))
        lines += ["", f"**Built on old systems too**, each in a job of its own: {', '.join(names)}."]
    lines += not_built(planned["left_out"])
    print("\n".join(lines))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    one = commands.add_parser("change")
    one.add_argument("--base", required=True)
    one.add_argument("--out", required=True)
    one.set_defaults(run=plan_change)
    one = commands.add_parser("old")
    one.add_argument("--plan", required=True)
    one.set_defaults(run=plan_old)
    one = commands.add_parser("corpus")
    one.add_argument("--libraries", required=True)
    one.add_argument("--systems", required=True)
    one.add_argument("--shards", required=True, type=int)
    one.set_defaults(run=plan_corpus)
    one = commands.add_parser("report")
    one.add_argument("--plan", required=True)
    one.add_argument("--results", required=True)
    one.set_defaults(run=report)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
