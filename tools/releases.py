#!/usr/bin/env python3
"""Finds the releases that the index does not have yet, and opens a pull request for each.

  releases.py find --libraries <names or all> [--most <n>] --out <releases.json>
      Asks where each library comes from for a release newer than the newest version here, and writes
      those to open a pull request for, at most <n>, the longest out first. Prints them, those that
      wait, and the libraries it cannot watch, each with the reason. Changes nothing.
  releases.py open <releases.json>
      For each of them: a branch `update/<library>` with the version's source.toml, its pull request,
      and the build of both (.github/workflows/update.yml).
  releases.py result --plan <plan.json> --results <folder> --check <result of the check>
      Writes what the build of the branch at hand found into its pull request.

A release is a tag written as the one of the newest version here is, whatever its numbers: beside
`v1.2.3`, `v1.3.0` is one, and neither `v1.3.0-rc1` nor `1.3.0`. The one that GitHub shows as
upstream's latest may be written plainly instead, as `1.3.0` or `v1.3.0`. One that upstream marks as a
pre-release is none. A release with another first number than the newest version here counts when it
is upstream's latest.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import library
import plan

ROOT = Path(__file__).resolve().parent.parent
BRANCH = "update/"
BOT = "github-actions[bot]"
# Repositories in one question to GitHub, which gives up on one that takes it ten seconds.
BATCH = 10
# Tags in its answer, the newest.
TAGS = 100
GITHUB = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?(?:/(?:releases/download|archive)/.*)?/?")

QUERY = """%s: repository(owner: "%s", name: "%s") {
  latestRelease { tagName }
  releases(first: 50, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { tagName isPrerelease publishedAt } }
  refs(refPrefix: "refs/tags/", first: %d, orderBy: {field: TAG_COMMIT_DATE, direction: DESC}) { nodes { name target {
    oid ... on Commit { committedDate } ... on Tag { target { oid ... on Commit { committedDate } } } } } }
}"""

# Tags of these with an odd second number (glib 2.91.1) lead to the next release and are none.
ODD_IS_UNSTABLE = {"cairo", "glib", "pixman"}
# Hosts where 2.17.91 leads to 2.18.0.
NINETY_IS_UNSTABLE = re.compile(r"https://gitlab\.(?:freedesktop|gnome)\.org/")
PRE = re.compile(r"(?i)rc|alpha|beta|pre|dev|snapshot")
PLAIN = re.compile(r"v?(\d+(?:\.\d+){1,3})")

BUILD, BUILD_END = "<!-- build -->", "<!-- /build -->"


class Skip(Exception):
    """Why a library is not watched, or why a release waits."""


class Held(Skip):
    """Why a person has to decide about the release of a library that is watched."""


# ------------------------------------------------------------ what a tag says


@dataclass(frozen=True)
class Scheme:
    """How a library writes its tags."""

    pattern: re.Pattern[str]
    bare: bool  # the index writes 2026.12.8 for `2026-12-08`

    def version(self, tag: str) -> str | None:
        """The version of a tag, None for one written otherwise."""
        match = self.pattern.fullmatch(tag)
        if not match:
            return None
        numbers = re.findall(r"\d+", match[1])
        return ".".join(str(int(n)) if self.bare else n for n in numbers)


def scheme_of(tag: str, version: str) -> Scheme | None:
    """The scheme of a tag that is known to be of `version`, None when it does not hold its numbers."""
    wanted, letter, (release, _) = library.version_key(version)
    if letter or not release:
        return None
    runs = list(re.finditer(r"\d+", tag))
    for count in range(min(4, len(runs)), 0, -1):
        for first in range(len(runs) - count, -1, -1):
            used = runs[first:first + count]
            between = {tag[a.end():b.start()] for a, b in zip(used, used[1:])}
            if (*(int(run[0]) for run in used), *[0] * (4 - count)) != wanted or not between <= {".", "_", "-"}:
                continue
            separator = "[" + re.escape("".join(sorted(between)) or ".") + "]"
            # What follows may count too, as the date of `json-c-0.19-20260627`.
            tail = re.sub(r"\d+", r"\\d+", re.escape(tag[used[-1].end():]))
            pattern = re.compile(rf"{re.escape(tag[:used[0].start()])}(\d+(?:{separator}\d+){{0,3}}){tail}")
            zeros = any(len(run[0]) > 1 and run[0][0] == "0" for run in used)
            return Scheme(pattern, zeros and ".".join(run[0] for run in used) != version)
    return None


@dataclass
class Tag:
    name: str
    rev: str
    date: str = ""  # of the release, else of the commit, where the host says it
    committed: str = ""
    prerelease: bool = False


@dataclass
class Upstream:
    """What a repository holds."""

    tags: list[Tag] = field(default_factory=list)
    latest: str = ""  # the tag of the release it calls its latest


def line_of(version: str) -> int:
    """The first number, which upstream may go on with beside a higher one. One that begins with a year
    is on one line for good."""
    first = library.version_key(version)[0][0]
    return first if first < 1990 else 0


def line_of_name(one: library.Library) -> int | None:
    """The first number of every version of a library that is named after it: 2 for `sdl2_mixer`, whose
    repository goes on with SDL3_mixer."""
    majors = {library.version_key(version.version)[0][0] for version in one.versions}
    return next((int(n) for n in re.findall(r"(?<=[a-z])\d+(?![0-9a-z])", one.name) if majors == {int(n)}), None)


def newer(one: library.Library, schemes: list[Scheme], upstream: Upstream, url: str = "") -> tuple[str, Tag] | None:
    """The release to add, as the module's text says it, of what the repository at `url` holds. Raises
    Held when there is one that a person has to decide on."""
    key = library.version_key
    here = key(one.newest.version)

    def version_of(tag: str) -> str | None:
        plain = PLAIN.fullmatch(tag) if tag == upstream.latest else None
        return next((v for scheme in schemes if (v := scheme.version(tag))), plain and plain[1])

    found = {version: tag for tag in upstream.tags if (version := version_of(tag.name))}
    since = next((tag.committed for version, tag in found.items() if key(version) == here), "")

    def released(version: str, tag: Tag) -> bool:
        numbers = key(version)[0]
        if one.name in ODD_IS_UNSTABLE and numbers[1] % 2 or NINETY_IS_UNSTABLE.match(url) and numbers[2] >= 90:
            return False
        # A higher number on an older commit is from an older way to count.
        return not tag.prerelease and not (tag.committed and tag.committed < since)

    higher = {version: tag for version, tag in found.items() if key(version) > here and released(version, tag)}
    if not higher:
        return None
    latest = version_of(upstream.latest)
    if latest is None or key(latest) < here:  # it marks none, or one of an older line
        latest = max(higher, key=key)
    wanted = {version for version in higher if line_of(version) == line_of(one.newest.version)
              or key(version) == key(latest)}
    line = line_of_name(one)
    held = {version for version in wanted if line is not None and key(version)[0][0] != line}
    left = [version for version in wanted - held if not one.find(version)]
    if left:
        best = max(left, key=key)
        return best, higher[best]
    if held:
        raise Held(f"{max(held, key=key)} is out, but the name of the library says {line}")
    return None


# ------------------------------------------------------------ asking


def gh(*args: str, body: Any = None, check: bool = True) -> Any:
    """What the API of GitHub answers. Without `check`, None for what is no answer."""
    given = ["--input", "-"] if body is not None else []
    done = subprocess.run(["gh", "api", *args, *given], input=None if body is None else json.dumps(body),
                          capture_output=True, text=True, timeout=300)
    if check and done.returncode != 0:
        raise RuntimeError(f"gh api {args[0]}: {done.stderr.strip()}")
    try:
        return json.loads(done.stdout) if done.stdout.strip() else None
    except ValueError:  # the page of a gateway
        if check:
            raise RuntimeError(f"gh api {args[0]}: {done.stdout[:200]}") from None
        return None


def ask_github(names: list[str]) -> dict[str, Upstream | None]:
    """The newest tags and releases of repositories, None for one that is not there."""
    parts = [QUERY % (f"r{i}", *name.split("/"), TAGS) for i, name in enumerate(names)]
    for attempt in range(1, 5):
        # One repository that is gone makes gh fail, beside the answer for the others.
        answer = gh("graphql", body={"query": "{" + "\n".join(parts) + "}"}, check=False)
        if answer and answer.get("data"):
            break
        time.sleep(attempt * 5)
    else:
        raise RuntimeError(f"GitHub does not answer for {', '.join(names)}")
    found: dict[str, Upstream | None] = {}
    for i, name in enumerate(names):
        said = answer["data"].get(f"r{i}")
        found[name] = None
        if said is None:
            continue
        releases = {release["tagName"]: release for release in said["releases"]["nodes"]}
        tags = []
        for ref in said["refs"]["nodes"]:
            commit = ref["target"].get("target") or ref["target"]
            release = releases.get(ref["name"], {})
            committed = commit.get("committedDate", "")
            tags.append(Tag(ref["name"], commit["oid"], release.get("publishedAt") or committed, committed,
                            release.get("isPrerelease", False)))
        found[name] = Upstream(tags, (said["latestRelease"] or {}).get("tagName", ""))
    return found


def ask_git(url: str) -> Upstream | None:
    """The tags of a repository elsewhere, None when it does not answer."""
    try:
        listed = plan.git("ls-remote", "--tags", "--", url, check=False)
    except subprocess.TimeoutExpired:
        return None
    if listed.returncode != 0:
        return None
    refs = {ref.removeprefix("refs/tags/"): sha for sha, _, ref in (line.partition("\t") for line in listed.stdout.splitlines())}
    # An annotated tag is listed again as `<tag>^{}`, with the commit it points at.
    return Upstream([Tag(name, refs.get(name + "^{}", sha)) for name, sha in refs.items() if not name.endswith("^{}")])


def ask(urls: set[str]) -> dict[str, Upstream | None]:
    names = {url: match[1] for url in urls if (match := GITHUB.fullmatch(url))}
    asked = sorted(set(names.values()))
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        batches = pool.map(ask_github, [asked[i:i + BATCH] for i in range(0, len(asked), BATCH)])
        others = sorted(urls - names.keys())
        found = dict(zip(others, pool.map(ask_git, others)))
        known = {name: upstream for batch in batches for name, upstream in batch.items()}
    return {**found, **{url: known[name] for url, name in names.items()}}


def date_of(url: str, rev: str) -> str:
    """The date of a commit, where the host's list of tags does not say it."""
    with tempfile.TemporaryDirectory() as folder:
        plan.git("init", "--quiet", "--bare", cwd=Path(folder))
        plan.git("fetch", "--quiet", "--depth", "1", "--filter=tree:0", "--", url, rev, cwd=Path(folder))
        return plan.git("log", "-1", "--format=%cI", rev, cwd=Path(folder)).stdout.strip()


# ------------------------------------------------------------ one library


@dataclass
class Release:
    """What a pull request is made of."""

    name: str
    folder: str
    version: str
    before: str
    text: str  # of source.toml
    date: str
    link: str
    compare: str = ""
    own: list[str] = field(default_factory=list)  # what the version before has of its own
    number: int = 0  # the pull request to write over, 0 for a new one
    head: str = ""  # and the commit it is at
    build_only: bool = False


def sources(one: library.Library) -> list[str]:
    """The repositories to ask, the best first."""
    entry = one.newest.entry
    if "git" in entry:
        return [entry["git"]]
    own = [entry["url"]] if GITHUB.fullmatch(entry["url"]) else []
    return own or [url for url in entry.get("repositories", []) if "://" in url]


def tag_in(url: str) -> str:
    """The tag that the address of an archive on GitHub names."""
    match = re.search(r"/releases/download/([^/]+)/|/archive/(?:refs/tags/)?(.+?)\.(?:tar\.\w+|tgz|zip)$", url)
    return (match[1] or match[2]) if match else ""


def archive_of(url: str, old: str, new: str, old_tag: str, new_tag: str) -> str:
    """Where the archive of a version is, from where that of the version before is."""
    if old_tag and tag_in(url) == old_tag:
        url = url.replace(f"/{old_tag}", f"/{new_tag}")
    was = url
    url = re.sub(rf"(?<![\d.]){re.escape(old)}(?!\.?\d)", new, url)
    if url == was and new not in url:
        raise Skip("the address of its archive does not hold the version")
    # The folder of a series: /2.90/glib-2.90.3.tar.xz
    series, now = (".".join(version.split(".")[:2]) for version in (old, new))
    return url.replace(f"/{series}/", f"/{now}/") if series != old else url


def sha256_of(url: str) -> str:
    digest = hashlib.sha256()
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
        with urllib.request.urlopen(request, timeout=120) as response:
            for chunk in iter(lambda: response.read(1 << 20), b""):
                digest.update(chunk)
    except (OSError, ValueError) as error:
        raise Skip(f"cannot download {url}: {error}") from error
    return digest.hexdigest()


def schemes_of(tag: str, version: str, upstream: Upstream) -> dict[str, Scheme]:
    """How the library writes its tags, by the tags that say so: that of the version here, or, for one
    without, every tag of the repository that holds its numbers."""
    tags = [tag] if tag else [t.name for t in upstream.tags if not PRE.search(t.name)]
    return {name: found for name in tags if (found := scheme_of(name, version))}


def release_of(one: library.Library, known: dict[str, Upstream | None]) -> Release | None:
    """The release to add to a library, without the text of its source.toml when it is an archive."""
    entry, version = one.newest.entry, one.newest.version
    asked = sources(one)
    if not asked:
        raise Skip("comes as an archive, and `repositories` does not say where it is developed")
    tag = entry.get("tag") or tag_in(entry.get("url", ""))
    for url in asked:
        upstream = known[url]
        if upstream is None:
            continue
        schemes = schemes_of(tag, version, upstream)
        if len(upstream.tags) >= TAGS and not any(found.version(t.name) == version for found in schemes.values()
                                                  for t in upstream.tags):
            # One that tags each build has its releases further back than GitHub was asked for.
            names = {t.name for t in upstream.tags}
            every = ask_git(url) or Upstream()
            upstream = Upstream(upstream.tags + [t for t in every.tags if t.name not in names], upstream.latest)
            schemes = schemes_of(tag, version, upstream)
        if not schemes:
            continue
        found = newer(one, list(schemes.values()), upstream, url)
        if found is None:
            return None
        new, new_tag = found
        old_tag = next(iter(schemes))
        date = new_tag.date or date_of(url, new_tag.rev)
        home = GITHUB.fullmatch(url)
        base = f"https://github.com/{home[1]}" if home else url.removesuffix(".git")
        link = f"{base}/releases/tag/{new_tag.name}" if home else f"{base}/-/tags/{new_tag.name}" if "gitlab" in url else base
        since = entry.get("rev") or old_tag
        compare = f"{base}/compare/{since}...{new_tag.name}" if home and since else ""
        if "git" in entry:
            text = f'version = "{new}"\ntag = "{new_tag.name}"\nrev = "{new_tag.rev}"\n'
        else:
            text = f'version = "{new}"\nurl = "{archive_of(entry["url"], version, new, old_tag, new_tag.name)}"\n'
        source = library.read_toml(one.newest.folder / "source.toml")
        own = [f"`{key}`" for key in source if key not in (*library.OF_VERSION, "git")]
        own += [f"`{path.name}/`" for path in sorted(one.newest.folder.iterdir()) if path.is_dir()]
        return Release(one.name, one.folder.relative_to(ROOT).as_posix(), new, version, text, date, link, compare, own)
    if all(known[url] is None for url in asked):
        raise Skip(f"{asked[0]} does not answer")
    if tag:
        raise Skip(f"its tag `{tag}` does not hold the version {version}")
    raise Skip(f"its repository has no tag for {version}, which is pinned by its {'commit' if 'git' in entry else 'archive'}")


# ------------------------------------------------------------ the pull requests that are there


def on_github(release: Release, repo: str, opened: list[dict[str, Any]], closed: list[dict[str, Any]]) -> bool:
    """Whether a pull request is to be made or built; fills in the one to write over. Raises Skip when
    a person has a hand in it."""
    path = f"{release.folder}/versions/{release.version}/source.toml"
    mine = next((pr for pr in opened if pr["headRefName"] == BRANCH + release.name and not pr["isCrossRepository"]), None)
    for pr in opened:
        if pr is not mine and any(file["path"] == path for file in pr["files"]):
            raise Skip(f"#{pr['number']} adds it")
    if mine is None:
        for pr in closed:
            if pr["headRefName"] == BRANCH + release.name and pr["title"] == title(release) and not pr["mergedAt"]:
                raise Skip(f"#{pr['number']} was closed without a merge")
        return True
    release.number, release.head = mine["number"], mine["headRefOid"]
    if any(file["path"] == path for file in mine["files"]):
        # Normally built when it was opened, unless the run stopped in between.
        runs = gh(f"repos/{repo}/actions/workflows/update.yml/runs?branch={BRANCH}{release.name}&per_page=1")
        release.build_only = True
        return runs["total_count"] == 0
    authors = {(commit["author"] or {}).get("login") for commit in gh(f"repos/{repo}/pulls/{mine['number']}/commits")}
    if authors != {BOT}:
        raise Skip(f"#{mine['number']} is for an older version and has commits of a person: merge or close it first")
    return True


def pull_requests(repo: str, state: str, *fields: str) -> list[dict[str, Any]]:
    only = [] if state == "open" else ["--search", f"head:{BRANCH}"]
    done = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", state, "--limit", "1000", *only, "--json",
                           ",".join(("number", "title", "headRefName", *fields))], capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list: {done.stderr.strip()}")
    return json.loads(done.stdout)


def title(release: Release) -> str:
    return f"{release.name} {release.version}"


def description(release: Release) -> str:
    parts = [f"[{title(release)}]({release.link}) was released on {release.date[:10]}. The newest version here is "
             f"{release.before}" + (f" ([what changed since]({release.compare}))." if release.compare else "."),
             f"This adds `{release.folder}/versions/{release.version}/source.toml` and changes nothing else:",
             f"```toml\n{release.text}```"]
    if release.own:
        parts.append(f"{release.before} has {', '.join(release.own)} of its own, which this version is built without.")
    return "\n\n".join([*parts, f"{BUILD}\nThe build on the three systems has not finished yet.\n{BUILD_END}\n"])


def find(args: argparse.Namespace) -> int:
    index = library.load_index(ROOT)
    names = list(index) if args.libraries.strip() == "all" else [n.strip() for n in args.libraries.split(",") if n.strip()]
    if unknown := [name for name in names if name not in index]:
        sys.exit(f"error: no library by this name: {', '.join(unknown)}")
    known = ask({url for name in names for url in sources(index[name])})
    repo = os.environ["GITHUB_REPOSITORY"]
    opened = pull_requests(repo, "open", "isCrossRepository", "headRefOid", "files")
    closed = pull_requests(repo, "closed", "mergedAt")

    found: list[Release] = []
    waiting: list[tuple[str, str]] = []
    unwatched: list[tuple[str, str]] = []
    for name in names:
        try:
            release = release_of(index[name], known)
        except Held as why:
            waiting.append((name, str(why)))
            continue
        except Skip as why:
            unwatched.append((name, str(why)))
            continue
        try:
            if release and on_github(release, repo, opened, closed):
                found.append(release)
        except Skip as why:
            waiting.append((title(release), str(why)))

    chosen: list[Release] = []
    for release in sorted(found, key=lambda release: (release.date, release.name)):
        if len(chosen) >= args.most:
            waiting.append((title(release), f"released on {release.date[:10]}: more than {args.most} in one run"))
            continue
        try:
            if url := re.search(r'^url = "(.*)"$', release.text, re.M):
                release.text += f'sha256 = "{sha256_of(url[1])}"\n'
        except Skip as why:
            waiting.append((title(release), str(why)))
            continue
        chosen.append(release)
    Path(args.out).write_text(json.dumps([vars(release) for release in chosen], indent=2) + "\n", encoding="utf-8")

    print(f"{len(names)} libraries, {len(names) - len(unwatched)} of them watched.\n\n## To open: {len(chosen)}\n")
    for release in chosen:
        what = f"writes over #{release.number}" if release.number else "a new pull request"
        print(f"- [{title(release)}]({release.link}), {release.date[:10]}, after {release.before}: {what}")
    for head, rows in (("Not opened", waiting), ("Not watched", unwatched)):
        print(f"\n## {head}: {len(rows)}\n")
        for name, why in rows:
            print(f"- {name}: {why}")
    return 0


# ------------------------------------------------------------ opening one


def open_one(release: Release, repo: str) -> str:
    """Pushes the branch, writes the pull request and starts the build. Returns its address."""
    branch = BRANCH + release.name
    number = release.number
    if not release.build_only:
        plan.git("fetch", "--quiet", "origin", "main")
        plan.git("checkout", "--quiet", "--force", "--detach", "FETCH_HEAD")
        file = ROOT / release.folder / "versions" / release.version / "source.toml"
        file.parent.mkdir(parents=True)
        file.write_text(release.text, encoding="utf-8", newline="\n")
        plan.git("add", "--", str(file))
        plan.git("-c", f"user.name={BOT}", "-c", f"user.email=41898282+{BOT}@users.noreply.github.com",
                 "commit", "--quiet", "-m", title(release))
        # Only over what was looked at: somebody may have pushed to it meanwhile.
        there = release.head or plan.git("ls-remote", "origin", f"refs/heads/{branch}").stdout.partition("\t")[0]
        plan.git("push", "--quiet", f"--force-with-lease=refs/heads/{branch}:{there}", "origin", f"HEAD:refs/heads/{branch}")
        text = {"title": title(release), "body": description(release)}
        if number:
            gh(f"repos/{repo}/pulls/{number}", "-X", "PATCH", body=text)
        else:
            number = gh(f"repos/{repo}/pulls", body={**text, "head": branch, "base": "main"})["number"]
    # A push with the token of a workflow starts nothing by itself; this it may start.
    gh(f"repos/{repo}/actions/workflows/update.yml/dispatches", body={"ref": branch})
    return f"https://github.com/{repo}/pull/{number}"


def open_all(args: argparse.Namespace) -> int:
    failed = False
    for given in json.loads(Path(args.releases).read_text(encoding="utf-8")):
        release = Release(**given)
        try:
            print(f"- {title(release)}: {open_one(release, os.environ['GITHUB_REPOSITORY'])}")
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            failed = True
            print(f"- {title(release)}: **not opened**: {getattr(error, 'stderr', None) or error}")
    return 1 if failed else 0


# ------------------------------------------------------------ what the build found


def with_result(body: str, result: str) -> str:
    """A pull request's text with the result in its place, whatever else somebody wrote there."""
    before, _, rest = body.partition(BUILD)
    return f"{before.rstrip()}\n\n{BUILD}\n{result}\n{BUILD_END}\n{rest.partition(BUILD_END)[2].lstrip()}"


def result(args: argparse.Namespace) -> int:
    repo, branch = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_REF_NAME"]
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    of = f"[Build]({run}) of {os.environ['GITHUB_SHA'][:10]}"
    if Path(args.plan).is_file():
        table = io.StringIO()
        with contextlib.redirect_stdout(table):
            ok = plan.report(args) == 0
        ok = ok and args.check == "success"
        checked = "" if args.check == "success" else "\n\nThe check of the files fails too: the run says why."
        # An error of a compiler may hold an @, which would call somebody.
        rows = table.getvalue().strip().replace("@", "&#64;")
        text = f"{of}: {'**works on every system.**' if ok else '**fails.** The recipe needs a change for this version.'}" \
               f"\n\n{rows}{checked}"
    else:
        text = f"{of}: **did not come to an end.** The run says why."
    found = gh(f"repos/{repo}/pulls?state=open&head={repo.split('/')[0]}:{branch}")
    if not found:
        print(f"No pull request is open for {branch}.")
        return 0
    gh(f"repos/{repo}/pulls/{found[0]['number']}", "-X", "PATCH", body={"body": with_result(found[0]["body"] or "", text)})
    print(text)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    one = commands.add_parser("find")
    one.add_argument("--libraries", required=True)
    one.add_argument("--most", type=int, default=5)
    one.add_argument("--out", required=True)
    one.set_defaults(run=find)
    one = commands.add_parser("open")
    one.add_argument("releases")
    one.set_defaults(run=open_all)
    one = commands.add_parser("result")
    one.add_argument("--plan", required=True)
    one.add_argument("--results", required=True)
    one.add_argument("--check", required=True)
    one.set_defaults(run=result)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
