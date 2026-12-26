#!/usr/bin/env python3
"""Says what the workflows build, and reports what came of it.

  plan.py pull-request --base <commit> --out <plan.json>
      What the change from <commit> to HEAD builds: every entry whose settings or consumer program
      it changes, and the entries that depend on one of those, as far as DEPENDENTS_SECONDS goes.
      Checks the pin of each changed entry. Prints the matrix of the jobs, nothing when there is
      nothing to build.
  plan.py corpus --libraries <names or all> --systems <names> --shards <n>
      The matrix for a selection of the index.
  plan.py report --plan <plan.json> --results <folder>
      One table of every entry of the plan, from the results.json files under the folder. Exits 1
      when a pin, a consumer program or a build failed.

Which entries depend on which, and how long each takes, is what status/status.json measured.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

import corpus
from check import NAME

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
BUILDERS = ("MUD_REF", "tools/corpus.py", "tools/plan.py", ".github/workflows/build.yml",
            ".github/workflows/libraries.yml", ".github/actions/")

# How long the entries that only depend on a changed one may take on each system, together. Those
# left out are named in the report.
DEPENDENTS_SECONDS = 1800
# A job for about this much work, and at most this many on one system.
JOB_SECONDS, MOST_JOBS = 5400, 4


def git(*args: str, cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=check, timeout=600)


# ------------------------------------------------------------ what changed


def toml_at(commit: str, path: str) -> dict[str, Any] | None:
    shown = git("show", f"{commit}:{path}", check=False)
    try:
        return tomllib.loads(shown.stdout) if shown.returncode == 0 else None
    except tomllib.TOMLDecodeError:
        return None


def changed(base: str, head: str = "HEAD") -> tuple[set[str], set[str], bool]:
    """The entries whose settings or program differ, those removed, and whether what builds the
    libraries changed."""
    names, removed, builders = set(), set(), False
    for path in git("diff", "--name-only", "--no-renames", base, head).stdout.splitlines():
        folder, _, rest = path.partition("/")
        if path.startswith(BUILDERS):
            builders = True
        elif folder == "registry" and rest.endswith(".toml"):
            name = rest.removesuffix(".toml")
            after = toml_at(head, path)
            if after is None and git("cat-file", "-e", f"{head}:{path}", check=False).returncode:
                removed.add(name)
            elif after is None or after != toml_at(base, path):  # not only its comments
                names.add(name)
        elif path == "consumers/consumers.toml":
            before, after = ((toml_at(c, path) or {}).get("consumers", {}) for c in (base, head))
            names |= {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
        elif folder == "consumers":
            names.add(rest.split("/")[0] if "/" in rest else rest.rsplit(".", 1)[0])
    present = {path.stem for path in (ROOT / "registry").glob("*.toml")}
    return {n for n in names if NAME.fullmatch(n)} & present, removed, builders


def named_deps(node: Any) -> set[str]:
    """What an entry names in its `deps`, at any depth."""
    if not isinstance(node, dict):
        return set()
    own = {d for d in node.get("deps", []) if isinstance(d, str)} if isinstance(node.get("deps"), list) else set()
    return own.union(*(named_deps(value) for value in node.values()))


class Measured:
    """What status.json says of one system."""

    def __init__(self, status: dict[str, Any], entries: dict[str, dict[str, Any]], system: str) -> None:
        self.entries = {n: e for n, e in entries.items() if system in e.get("systems", SYSTEMS)}
        self.of = {n: versions[str(e["version"])][system] for n, e in self.entries.items()
                   if system in (versions := status["libraries"].get(n, {})).get(str(e["version"]), {})}

    def deps(self, name: str) -> set[str]:
        return set(self.of.get(name, {}).get("deps", [])) | named_deps(self.entries.get(name, {}))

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

    def dependents(self, names: set[str]) -> tuple[list[str], list[str]]:
        """The entries that depend on one of `names` and worked when last measured: those that fit
        into DEPENDENTS_SECONDS, quickest first, and the others."""
        built = set().union(*(self.with_deps(n) for n in names))
        users = [n for n in self.entries if n not in names and self.deps(n) & names
                 and self.of.get(n, {}).get("result") == "pass"]
        chosen, left_out, spent = [], [], 0.0
        for name in sorted(users, key=lambda n: (sum(map(self.seconds, self.with_deps(n))), n)):
            new = self.with_deps(name) - built
            cost = sum(map(self.seconds, new))
            if spent + cost > DEPENDENTS_SECONDS:
                left_out.append(name)
                continue
            spent += cost
            built |= new
            chosen.append(name)
        return sorted(chosen), sorted(left_out)


def load_entries() -> dict[str, dict[str, Any]]:
    entries = {}
    for path in sorted((ROOT / "registry").glob("*.toml")):
        try:
            entries[path.stem] = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            pass
    return entries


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


def plan_pull_request(args: argparse.Namespace) -> int:
    names, removed, builders = changed(args.base)
    entries = load_entries()
    consumers = corpus.load_consumers(corpus.DEFAULT_CONSUMERS)
    status = json.loads((ROOT / "status" / "status.json").read_text(encoding="utf-8"))
    sample = {n for n in SAMPLE if n in entries} if builders and not names else set()

    rows: dict[str, dict[str, Any]] = {}
    for name in sorted(names):
        ok, pin = check_pin(entries[name]) if name in entries else (False, "does not parse")
        consumer = corpus.resolve_consumer_source(name, consumers, corpus.DEFAULT_CONSUMERS_DIR) is not None
        rows[name] = {"why": "changed", "pin_ok": ok, "pin": pin, "consumer": consumer, "systems": list(SYSTEMS)}
    buildable = {n for n in names if n in entries and rows[n]["consumer"]}
    wanted, shards, left_out = {}, {}, {}
    for system in SYSTEMS:
        measured = Measured(status, entries, system)
        chosen, left_out[system] = measured.dependents(names | removed) if names | removed else ([], [])
        wanted[system] = sorted(buildable | set(chosen) | sample)
        total = sum(map(measured.seconds, set().union(*(measured.with_deps(n) for n in wanted[system]))))
        shards[system] = min(MOST_JOBS, 1 + int(total // JOB_SECONDS))
        for name in [*chosen, *sorted(sample)]:
            used = sorted(measured.deps(name) & (names | removed))
            row = rows.setdefault(name, {"why": f"uses {', '.join(used)}" if used else "sample", "systems": []})
            row["systems"].append(system)
    planned = {"entries": rows, "left_out": {s: found for s, found in left_out.items() if found}}
    Path(args.out).write_text(json.dumps(planned, indent=2) + "\n", encoding="utf-8")
    print(matrix(wanted, shards))
    return 0


def plan_corpus(args: argparse.Namespace) -> int:
    entries = load_entries()
    given = args.libraries.strip()
    names = sorted(entries) if given == "all" else sorted({n.strip() for n in given.split(",") if n.strip()})
    systems = [s.strip() for s in args.systems.split(",") if s.strip()]
    unknown = [n for n in names if n not in entries] + [s for s in systems if s not in SYSTEMS]
    if unknown or not names or not systems:
        sys.exit(f"error: no library or no system by this name: {', '.join(unknown) or '(none given)'}")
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
    return f"**`mud {record.get('failed_stage')}` fails**: {line}", False


def report(args: argparse.Namespace) -> int:
    planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    results: dict[str, dict[str, Any]] = {system: {} for system in SYSTEMS}
    for path in Path(args.results).glob("results-*/results.json"):
        system = path.parent.name.split("-")[1]
        for record in json.loads(path.read_text(encoding="utf-8"))["libraries"]:
            results[system][record["name"]] = record

    ok = True
    lines = ["| Entry | Why | Source | " + " | ".join(s["label"] for s in SYSTEMS.values()) + " |",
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
                cells.append("-")
            elif row.get("consumer") is False:
                cells.append("**no program in consumers/**")
                ok = False
            else:
                text, good = result_cell(results[system].get(name))
                cells.append(text)
                ok = ok and good
        lines.append(f"| {name} | {row['why']} | {source} | " + " | ".join(cells) + " |")
    if not planned["entries"]:
        lines = ["This change builds no library."]
    for system, names in planned["left_out"].items():
        lines += ["", f"Not built on {SYSTEMS[system]['label']}, to keep this short: {', '.join(names)}. They use a "
                  "changed entry too; the Corpus workflow builds them."]
    print("\n".join(lines))
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    one = commands.add_parser("pull-request")
    one.add_argument("--base", required=True)
    one.add_argument("--out", required=True)
    one.set_defaults(run=plan_pull_request)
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
