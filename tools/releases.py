#!/usr/bin/env python3
"""Finds the releases that the index does not have yet, and puts each on a branch that is built.

  releases.py find --libraries <names or all> [--most <n>] --out <releases.json>
      Asks where each library comes from for a release newer than the newest version here, and writes
      those to make a branch for, at most <n>, the longest out first. Prints them, those that wait,
      and the libraries it cannot watch, each with the reason. Changes nothing.
  releases.py open <releases.json> [--most <n>]
      For each of them: a branch `update/<library>-<version>` with the version's source.toml, and its
      build (.github/workflows/update.yml). Deletes the branches that are done with, opens the pull
      requests of the others where the repository lets a workflow do that, and writes the issue that
      lists them all.
  releases.py result --plan <plan.json> --results <folder> --check <result of the check>
      What the build of the branch at hand found: a status of its commit for each system, then the
      issue and the pull request's text, which are made of the branches and the statuses alone.

A release is a tag written as the one of the newest version here is, whatever its numbers: beside
`v1.2.3`, `v1.3.0` is one, and neither `v1.3.0-rc1` nor `1.3.0`. The one that GitHub shows as
upstream's latest may be written plainly instead, as `1.3.0` or `v1.3.0`. One that upstream marks as a
pre-release is none. A release with another first number than the newest version here counts when it
is upstream's latest.

Where an archive comes from a server that is not GitHub, and no repository with tags is known, the files
that the server lists beside it are looked through in the same way. Libraries that are released together
(TOGETHER of library.py) get one branch with a new version of each.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import html
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import library
import plan

ROOT = Path(__file__).resolve().parent.parent
BRANCH = "update/"
BOT = "github-actions[bot]"
BOT_EMAIL = f"41898282+{BOT}@users.noreply.github.com"
ISSUE = "New versions waiting"
GUIDE = "https://github.com/flicksell/mudskipper-index/blob/main/CONTRIBUTING.md#new-releases"
# GitHub's limit for the text of a status.
STATUS_LENGTH = 140
# How often a build is started of which a system gave no result: there was no machine, or a job was cut off.
ATTEMPTS = 3
STATES = {True: "success", False: "failure", None: "error"}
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
ODD_IS_UNSTABLE = {"cairo", "glib", "pixman", "sdl3_mixer", "sdl3_net"}
# Hosts where 2.17.91 leads to 2.18.0.
NINETY_IS_UNSTABLE = re.compile(r"https://gitlab\.(?:freedesktop|gnome)\.org/")
PRE = re.compile(r"(?i)(?<![a-z])(?:rc|alpha|beta|pre|dev|snapshot)")  # and not libevdev-1.14.0
PLAIN = re.compile(r"v?(\d+(?:\.\d+){1,3})")

# A tag with a date that the index writes with dots: `dec2026` for 2026.12, `RELEASE_20200207` for 2020.2.7.
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
DATES = (r"(?P<month>jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)(?P<year>(?:19|20)\d\d)",
         r"(?P<year>(?:19|20)\d\d)(?P<month>0[1-9]|1[0-2])(?P<day>[0-3]\d)")
# Why an archive from a server that is not GitHub is not watched.
NOTHING_SAID = "no repository with a tag for the version here is known, and the server of its archive lists no files"
# As much as is read of the page that lists a folder.
LISTING = 1 << 23

# What merging a breaking release does.
BREAKING = ("`mud update` stops before one and says that it is there, so merging it moves no project by itself, "
            "but for those that use mud 0.1.0, which does not stop.")

BUILD, BUILD_END = "<!-- build -->", "<!-- /build -->"
UNWATCHED, UNWATCHED_END = "<!-- not watched -->", "<!-- /not watched -->"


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


@dataclass(frozen=True)
class Dates:
    """How a library writes its tags when they are dates."""

    pattern: re.Pattern[str]

    def version(self, tag: str) -> str | None:
        match = self.pattern.fullmatch(tag)
        if not match:
            return None
        month = match["month"]
        numbers = [match["year"], month if month.isdigit() else MONTHS.index(month[:3]) + 1, match.groupdict().get("day")]
        return ".".join(str(int(n)) for n in numbers if n is not None)


def dates_of(tag: str, version: str) -> Dates | None:
    for form in DATES:
        for found in re.finditer(form, tag):
            scheme = Dates(re.compile(re.escape(tag[:found.start()]) + form + re.escape(tag[found.end():])))
            if scheme.version(tag) == version:
                return scheme
    return None


def scheme_of(tag: str, version: str) -> Scheme | Dates | None:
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
    return dates_of(tag, version)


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


def newer(one: library.Library, schemes: list[Scheme | Dates], upstream: Upstream, url: str = "") -> tuple[str, Tag] | None:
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
            if len(names) > 1:  # GitHub may have given up on it among so many
                found |= ask_github([name])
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


def open_url(url: str, method: str = "GET") -> Any:
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8"}, method=method), timeout=120)


def ask_folder(url: str) -> Upstream | None:
    """The files that a server lists in a folder, each as a tag, None when it lists none."""
    try:
        with open_url(url) as response:
            page = response.read(LISTING).decode("utf-8", "replace")
    except (OSError, ValueError, http.client.HTTPException):
        return None
    names = {link.rpartition("/")[2] for link in re.findall(r"""(?i)href=["']?([^"'?#\s>]+)""", page)} - {""}
    return Upstream([Tag(name, "") for name in sorted(names)]) if names else None


def ask(urls: set[str]) -> dict[str, Upstream | None]:
    names = {url: match[1] for url in urls if (match := GITHUB.fullmatch(url))}
    asked = sorted(set(names.values()))
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        batches = pool.map(ask_github, [asked[i:i + BATCH] for i in range(0, len(asked), BATCH)])
        others = sorted(urls - names.keys())
        found = dict(zip(others, pool.map(lambda url: ask_folder(url) if is_folder(url) else ask_git(url), others)))
        known = {name: upstream for batch in batches for name, upstream in batch.items()}
    return {**found, **{url: known[name] for url, name in names.items()}}


def date_of(url: str, rev: str) -> str:
    """The date of a commit, where the host's list of tags does not say it."""
    with tempfile.TemporaryDirectory() as folder:
        plan.git("init", "--quiet", "--bare", cwd=Path(folder))
        plan.git("fetch", "--quiet", "--depth", "1", "--filter=tree:0", "--", url, rev, cwd=Path(folder))
        return plan.git("log", "-1", "--format=%cI", rev, cwd=Path(folder)).stdout.strip()


def modified(url: str) -> str:
    """When a file was put on its server, or today where that does not say it."""
    try:
        with open_url(url, "HEAD") as response:
            return parsedate_to_datetime(response.headers["Last-Modified"]).isoformat()
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        return datetime.now(UTC).isoformat()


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
    build_only: bool = False  # the branch is there and was never built
    run: int = 0  # the run to start again where it gave no result
    others: dict[str, str] = field(default_factory=dict)  # folder -> source.toml, of what is released with it

    @property
    def files(self) -> dict[str, str]:
        return {f"{folder}/versions/{self.version}/source.toml": text
                for folder, text in {self.folder: self.text, **self.others}.items()}


def sources(one: library.Library) -> list[str]:
    """The repositories to ask, the best first, and the folder that an archive is in."""
    entry = one.newest.entry
    if "git" in entry:
        return [entry["git"]]
    if GITHUB.fullmatch(entry["url"]):
        return [entry["url"]]
    return [*(url.rstrip("/") for url in entry.get("repositories", []) if "://" in url), entry["url"].rpartition("/")[0] + "/"]


def is_folder(url: str) -> bool:
    return url.endswith("/")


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


def schemes_of(tag: str, version: str, upstream: Upstream) -> dict[str, Scheme | Dates]:
    """How the library writes its tags, by the tags that say so: that of the version here, or, for one
    without, every tag of the repository that holds its numbers."""
    tags = [tag] if tag else [t.name for t in upstream.tags if not PRE.search(t.name)]
    return {name: found for name in tags if (found := scheme_of(name, version))}


def release_of(one: library.Library, known: dict[str, Upstream | None]) -> Release | None:
    """The release to add to a library, without the text of its source.toml when it is an archive."""
    entry, version = one.newest.entry, one.newest.version
    asked = sources(one)
    named = entry.get("tag") or tag_in(entry.get("url", ""))
    for url in asked:
        tag = entry["url"].rpartition("/")[2] if is_folder(url) else named
        upstream = known[url]
        if upstream is None:
            continue
        schemes = schemes_of(tag, version, upstream)
        if len(upstream.tags) >= TAGS and not is_folder(url) and not any(found.version(t.name) == version for found in schemes.values()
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
        if is_folder(url):
            text = f'version = "{new}"\nurl = "{url}{new_tag.name}"\n'
            return Release(one.name, one.folder.relative_to(ROOT).as_posix(), new, version, text, modified(url + new_tag.name), url)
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
        return Release(one.name, one.folder.relative_to(ROOT).as_posix(), new, version, text, date, link, compare)
    if all(known[url] is None for url in asked):
        raise Skip(NOTHING_SAID if any(map(is_folder, asked)) else "its repository does not answer")
    if named:
        raise Skip(f"its tag `{named}` does not hold the version {version}")
    # One text for all that have the same reason: the issue lists them together.
    if "git" not in entry:
        raise Skip(NOTHING_SAID)
    if any(known[url] and known[url].tags for url in asked):
        raise Skip("the commit here has no tag, so none of its tags says how the next release is written")
    raise Skip("its repository has no tags: it makes no releases")


def release_of_all(names: list[str], index: dict[str, library.Library], known: dict[str, Upstream | None]) -> Release | None:
    """The release of libraries that are released together, the first for all of them: at a version that
    each of them has."""
    found = {}
    for name in names:
        try:
            found[name] = release_of(index[name], known)
        except Skip as why:
            raise type(why)(str(why) if len(names) == 1 else f"{name}, which is released with it: {why}") from why
    versions = {release.version for release in found.values() if release}
    if not versions:
        return None
    newest = max(versions, key=library.version_key)
    if behind := [name for name, release in found.items() if release is None or release.version != newest]:
        raise Held(f"{newest} is out, but not yet for {', '.join(behind)}, which it is released with")
    first, *others = found.values()
    first.others = {release.folder: release.text for release in others}
    return first


# ------------------------------------------------------------ the branches that are there


@dataclass
class Waiting:
    """A branch with a new version, by what git and GitHub say of it."""

    name: str
    version: str
    head: str
    ours: bool  # nobody but the workflow has committed to it
    message: str = ""  # of the commit that added the version

    @property
    def branch(self) -> str:
        return f"{BRANCH}{self.name}-{self.version}"

    @property
    def title(self) -> str:
        return f"{self.name} {self.version}"


def fetch_branches() -> None:
    plan.git("fetch", "--quiet", "--prune", "origin", "+refs/heads/main:refs/remotes/origin/main",
             f"+refs/heads/{BRANCH}*:refs/remotes/origin/{BRANCH}*")


def index_of_main() -> dict[str, library.Library]:
    """The index as main has it now, whichever branch the workflow is on."""
    fetch_branches()
    plan.git("checkout", "--quiet", "--force", "--detach", "origin/main")
    return library.load_index(ROOT)


def branches(index: dict[str, library.Library]) -> list[Waiting]:
    """The branches of new versions, as fetched. One that is named otherwise is somebody's own."""
    found = []
    listed = plan.git("for-each-ref", "--format=%(objectname) %(refname:lstrip=3)", f"refs/remotes/origin/{BRANCH}")
    for line in listed.stdout.splitlines():
        head, _, branch = line.partition(" ")
        rest = branch.removeprefix(BRANCH)
        name = next((n for n in index if rest.startswith(f"{n}-") and library.VERSION.fullmatch(rest[len(n) + 1:])), None)
        if name is None:
            continue
        commits = plan.git("log", "--reverse", "--format=%ae%x00%B%x01", f"origin/main..{head}").stdout.split("\x01")
        made = [commit.strip("\n").split("\0") for commit in commits if commit.strip()]
        found.append(Waiting(name, rest[len(name) + 1:], head, all(email == BOT_EMAIL for email, _ in made),
                             next((text for email, text in made if email == BOT_EMAIL), "").strip()))
    return found


def message(release: Release) -> str:
    """The commit of a branch, which says all that the issue and the pull request tell of the release."""
    text = f"{release.name} {release.version}\n\nReleased on {release.date[:10]}: {release.link}\n"
    return text + (f"Changes since {release.before}: {release.compare}\n" if release.compare else "")


def said(waiting: Waiting, what: str) -> str:
    """The date and the address after `Released on`, or the address after `Changes since`."""
    match = re.search(rf"^{what} (\S+): (\S+)$", waiting.message, re.M)
    return f"{match[1]} {match[2]}" if match else ""


def needed(release: Release, repo: str, there: list[Waiting], opened: list[dict[str, Any]],
           closed: list[dict[str, Any]]) -> bool:
    """Whether a branch is to be made or built. Raises Skip when a person has a hand in it."""
    branch = f"{BRANCH}{release.name}-{release.version}"

    def of_the_branch(pr: dict[str, Any]) -> bool:
        return pr["headRefName"] == branch and not pr["isCrossRepository"]

    for pr in opened:
        if not of_the_branch(pr) and any(file["path"] in release.files for file in pr["files"]):
            raise Skip(f"#{pr['number']} adds it")
    for pr in closed:
        if of_the_branch(pr) and not pr["mergedAt"] and not any(map(of_the_branch, opened)):
            raise Skip(f"#{pr['number']} was closed without a merge")
    for one in there:
        if one.name != release.name:
            continue
        if one.version == release.version:
            release.build_only = True
            run = last_run(repo, one.head)
            if run and run["status"] == "completed" and run["run_attempt"] < ATTEMPTS:
                release.run = run["id"] if build_of(repo, one.head).state == "unfinished" else 0
            return run is None or release.run > 0
        if not one.ours:
            raise Skip(f"{one.branch} has commits of a person: merge or delete it first")
    return True


def pull_requests(repo: str, state: str, *fields: str) -> list[dict[str, Any]]:
    only = [] if state == "open" else ["--search", f"head:{BRANCH}"]
    done = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", state, "--limit", "1000", *only, "--json",
                           ",".join(("number", "headRefName", "headRefOid", "isCrossRepository", *fields))],
                          capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"gh pr list: {done.stderr.strip()}")
    return json.loads(done.stdout)


def find(args: argparse.Namespace) -> int:
    index = library.load_index(ROOT)
    names = list(index) if args.libraries.strip() == "all" else [n.strip() for n in args.libraries.split(",") if n.strip()]
    if unknown := [name for name in names if name not in index]:
        sys.exit(f"error: no library by this name: {', '.join(unknown)}")
    # Those that are released together, by the one that stands for all.
    groups = {members[0]: members for name in names if (members := library.together(index, name))}
    known = ask({url for members in groups.values() for name in members for url in sources(index[name])})
    repo = os.environ["GITHUB_REPOSITORY"]
    fetch_branches()
    there = branches(index)
    opened = pull_requests(repo, "open", "files")
    closed = pull_requests(repo, "closed", "mergedAt")

    found: list[Release] = []
    waiting: list[tuple[str, str]] = []
    unwatched: list[tuple[str, str]] = []
    for name, members in groups.items():
        try:
            release = release_of_all(members, index, known)
        except Held as why:
            waiting.append((name, str(why)))
            continue
        except Skip as why:
            unwatched.append((name, str(why)))
            continue
        try:
            if release and needed(release, repo, there, opened, closed):
                found.append(release)
        except Skip as why:
            waiting.append((f"{release.name} {release.version}", str(why)))

    chosen: list[Release] = []
    for release in sorted(found, key=lambda release: (release.date, release.name)):
        if len(chosen) >= args.most:
            waiting.append((f"{release.name} {release.version}", f"released on {release.date[:10]}: more than {args.most} in one run"))
            continue
        try:
            if not release.build_only and (url := re.search(r'^url = "(.*)"$', release.text, re.M)):
                release.text += f'sha256 = "{sha256_of(url[1])}"\n'
        except Skip as why:
            waiting.append((f"{release.name} {release.version}", str(why)))
            continue
        chosen.append(release)
    # A look at some libraries says nothing of the others.
    said = {"releases": [vars(release) for release in chosen], "unwatched": unwatched if len(names) == len(index) else None}
    Path(args.out).write_text(json.dumps(said, indent=2) + "\n", encoding="utf-8")

    count = sum(map(len, groups.values()))
    print(f"{count} libraries, {count - len(unwatched)} of them watched.\n\n## New: {len(chosen)}\n")
    for release in chosen:
        breaking = "" if index[release.name].fits(release.version, release.before) else ", breaking"
        print(f"- [{release.name} {release.version}]({release.link}), {release.date[:10]}, after {release.before}{breaking}")
    for head, rows in (("Left for now", waiting), ("Not watched", unwatched)):
        print(f"\n## {head}: {len(rows)}\n")
        for name, why in rows:
            print(f"- {name}: {why}")
    return 0


# ------------------------------------------------------------ the issue and the pull requests


@dataclass
class Build:
    """What is known of the build of a commit: a line for each system, with None for one that gave no
    result, and the run."""

    systems: dict[str, tuple[bool | None, str]]
    run: str = ""
    over: bool = False

    @property
    def state(self) -> str:
        said = {ok for ok, _ in self.systems.values()}
        if False in said:
            return "fails"
        if None in said or self.over:
            return "unfinished"
        return "works" if said else "builds"

    def cells(self) -> list[str]:
        """For a table: text that comes from a compiler's output must neither end a cell nor call a person."""
        rest = "no result" if self.over or self.systems else "not built yet"
        found = [self.systems.get(system, (None, rest)) for system in plan.SYSTEMS]
        texts = [html.escape(text, quote=False).replace("|", "\\|").replace("@", "&#64;") for _, text in found]
        return [f"**{text}**" if ok is False else text for (ok, _), text in zip(found, texts)]


def last_run(repo: str, head: str) -> dict[str, Any] | None:
    return next(iter(gh(f"repos/{repo}/actions/workflows/update.yml/runs?head_sha={head}&per_page=1")["workflow_runs"]), None)


def build_of(repo: str, head: str) -> Build:
    labels = {what["label"]: system for system, what in plan.SYSTEMS.items()}
    # The newest of each context.
    statuses = [one for one in gh(f"repos/{repo}/commits/{head}/status")["statuses"] if one["context"] in labels]
    if statuses:
        said = {state: ok for ok, state in STATES.items()}
        return Build({labels[one["context"]]: (said.get(one["state"]), one["description"] or "") for one in statuses},
                     statuses[0]["target_url"] or "")
    run = last_run(repo, head)
    return Build({}, run["html_url"], run["status"] == "completed") if run else Build({})


def table(build: Build) -> str:
    labels = [what["label"] for what in plan.SYSTEMS.values()]
    return f"| {' | '.join(labels)} |\n|{'---|' * len(labels)}\n| {' | '.join(build.cells())} |"


def is_breaking(one: Waiting, index: dict[str, library.Library]) -> bool:
    """Whether code written for the newest version here may not work with the one that waits."""
    return not index[one.name].fits(one.version, index[one.name].newest.version)


def description(one: Waiting, index: dict[str, library.Library], build: Build) -> str:
    """The text of a pull request."""
    before, folder = index[one.name].newest, f"libraries/{index[one.name].folder.name}"
    date, _, link = said(one, "Released on").partition(" ")
    since, _, compare = said(one, "Changes since").partition(" ")
    members = library.together(index, one.name)
    adds = f"This adds `{folder}/versions/{one.version}/source.toml` and changes nothing else."
    if len(members) > 1:
        adds = (f"These are released together, and this adds the `source.toml` of {one.version} to each and changes "
                f"nothing else: {', '.join(members)}.")
    parts = [f"[{one.title}]({link}) was released on {date}. The newest version here is {before.version}."
             + (f" [What changed since {since}]({compare})." if compare else ""), adds]
    if is_breaking(one, index):
        parts.append(f"**It is a breaking release**: code written for {before.version} may not work with it. {BREAKING}")
    for name in members:
        last = index[name].newest
        own = [f"`{key}`" for key in library.read_toml(last.folder / "source.toml") if key not in (*library.OF_VERSION, "git")]
        own += [f"`{path.name}/`" for path in sorted(last.folder.iterdir()) if path.is_dir()]
        if own:
            of = f"{name} {last.version}" if len(members) > 1 else last.version
            parts.append(f"{of} has {', '.join(own)} of its own, which this version is built without.")
    return "\n\n".join([*parts, f"{BUILD}\n{build_text(build)}\n{BUILD_END}\n"])


def build_text(build: Build) -> str:
    says = {"works": "It builds on every system.", "fails": "**The build fails:** the settings need a change for this version.",
            "unfinished": "Not every system gave a result: there was no machine for it, or its job was cut off.",
            "builds": "The build has not come to an end yet."}[build.state]
    return f"{says}\n\n{table(build)}" + (f"\n\n[The run]({build.run}) has the whole of it." if build.run else "")


def with_result(body: str, result: str) -> str:
    """A pull request's text with the result in its place, whatever else somebody wrote there."""
    before, _, rest = body.partition(BUILD)
    return f"{before.rstrip()}\n\n{BUILD}\n{result}\n{BUILD_END}\n{rest.partition(BUILD_END)[2].lstrip()}"


def overview(repo: str, waiting: list[Waiting], builds: dict[str, Build], prs: dict[str, int],
             index: dict[str, library.Library]) -> str:
    """The text of the issue."""
    parts = [f"Releases that the index does not have yet, each on a branch that adds its `source.toml`. "
             f"[How this works]({GUIDE}). A workflow writes this text over whenever something changes."]
    for state, head in (("works", "Ready to merge"), ("breaking", "Breaking releases"), ("fails", "Settings need a change"),
                        ("unfinished", "No result on every system"), ("builds", "Not built yet")):
        rows = []
        for one in sorted(waiting, key=lambda one: one.name):
            build = builds[one.branch]
            if ("breaking" if is_breaking(one, index) else build.state) != state:
                continue
            link = said(one, "Released on").partition(" ")[2]
            if one.branch in prs:
                pull = f"[#{prs[one.branch]}](https://github.com/{repo}/pull/{prs[one.branch]})"
            else:
                text = urllib.parse.urlencode({"expand": 1, "title": one.title, "body": f"{link}\n\nBuild: {build.run}"},
                                              quote_via=urllib.parse.quote)
                pull = f"[Open the pull request](https://github.com/{repo}/compare/main...{one.branch}?{text})"
            title = f"[{one.title}]({link})" if link else one.title
            if more := len(library.together(index, one.name)) - 1:
                title += f", with the {more} released with it"
            title += ", breaking" if state == "breaking" else ""
            rows.append(f"| {title} | {index[one.name].newest.version} | {' | '.join(build.cells())} | "
                        f"{f'[Build]({build.run})' if build.run else ''} | {pull} |")
        if rows:
            labels = " | ".join(what["label"] for what in plan.SYSTEMS.values())
            about = [f"Code written for the newest version here may not work with these. {BREAKING}", ""]
            parts.append("\n".join([f"## {head}: {len(rows)}", "", *(about if state == "breaking" else []),
                                    f"| Version | Newest here | {labels} | | |",
                                    "|---|---|" + "---|" * (len(plan.SYSTEMS) + 2), *rows]))
    if not waiting:
        parts.append("Nothing waits.")
    return "\n\n".join(parts) + "\n"


def not_watched(rows: list[tuple[str, str]]) -> str:
    """The part of the issue with the libraries whose releases nobody is told of, each once, by the reason."""
    if not rows:
        return ""
    why: dict[str, list[str]] = {}
    for name, reason in rows:
        why.setdefault(reason, []).append(name)
    lines = [f"| {', '.join(names)} | {reason} |" for reason, names in sorted(why.items(), key=lambda row: (-len(row[1]), row[0]))]
    return "\n".join([f"## Not watched: {len(rows)}", "", f"A new version of these is added by hand. [Why]({GUIDE.partition('#')[0]}"
                      "#what-is-not-watched).", "", "| Library | Why |", "|---|---|", *lines])


def write_down(repo: str, make: bool = False, unwatched: list[tuple[str, str]] | None = None) -> None:
    """Brings the issue and the pull requests' texts to what the branches and the statuses say. Builds
    that end at the same time do this side by side: who has written looks again, so that the last to
    write has seen everything. Without `unwatched`, what the issue says of that stays."""
    found = [one for one in gh(f"repos/{repo}/issues?state=all&creator={urllib.parse.quote(BOT)}&per_page=100")
             if one["title"] == ISSUE and "pull_request" not in one]
    number, body = (found[0]["number"], found[0]["body"]) if found else (0, None)
    rest = (body or "").replace("\r\n", "\n").partition(UNWATCHED)[2].partition(UNWATCHED_END)[0].strip()
    rest = rest if unwatched is None else not_watched(unwatched)
    if found and found[0]["state"] == "closed" and make:
        gh(f"repos/{repo}/issues/{number}", "-X", "PATCH", body={"state": "open"})
    for _ in range(5):
        index = index_of_main()
        waiting = branches(index)
        builds = {one.branch: build_of(repo, one.head) for one in waiting}
        opened = {pr["headRefName"]: pr for pr in pull_requests(repo, "open", "body") if not pr["isCrossRepository"]}
        for one in waiting:
            if pr := opened.get(one.branch):
                text = with_result(pr["body"], build_text(builds[one.branch]))
                if text.strip() != pr["body"].replace("\r\n", "\n").strip():
                    gh(f"repos/{repo}/pulls/{pr['number']}", "-X", "PATCH", body={"body": text})
        text = overview(repo, waiting, builds, {branch: pr["number"] for branch, pr in opened.items()}, index)
        text += f"\n{UNWATCHED}\n{rest}\n{UNWATCHED_END}\n" if rest else ""
        if body is not None and text.strip() == body.replace("\r\n", "\n").strip():
            break
        if number:
            gh(f"repos/{repo}/issues/{number}", "-X", "PATCH", body={"body": text})
        elif make:
            number = gh(f"repos/{repo}/issues", body={"title": ISSUE, "body": text})["number"]
        else:
            break
        body = text
    if number:
        print(f"\nhttps://github.com/{repo}/issues/{number} lists what waits.")


# ------------------------------------------------------------ making one


def push(release: Release) -> None:
    """Pushes the branch of a release: main, and one commit with the source.toml of each library."""
    plan.git("checkout", "--quiet", "--force", "--detach", "origin/main")
    for path, text in release.files.items():
        (ROOT / path).parent.mkdir(parents=True)
        (ROOT / path).write_text(text, encoding="utf-8", newline="\n")
        plan.git("add", "--", path)
    plan.git("-c", f"user.name={BOT}", "-c", f"user.email={BOT_EMAIL}", "commit", "--quiet", "-m", message(release))
    plan.git("push", "--quiet", "origin", f"HEAD:refs/heads/{BRANCH}{release.name}-{release.version}")


def done_with(waiting: list[Waiting], index: dict[str, library.Library], opened: set[str],
              closed: list[dict[str, Any]]) -> list[tuple[Waiting, str]]:
    """The branches to delete, each with the reason. One that a person has committed to stays, unless
    its pull request was merged as it is."""
    key = library.version_key
    found = []
    for one in waiting:
        mine = [pr for pr in closed if pr["headRefName"] == one.branch and pr["headRefOid"] == one.head
                and not pr["isCrossRepository"]]
        newest = max((other.version for other in waiting if other.name == one.name), key=key)
        if any(pr["mergedAt"] for pr in mine):
            found.append((one, "merged"))
        elif not one.ours:
            continue
        elif index[one.name].find(one.version):
            found.append((one, "the index has it"))
        elif key(one.version) < key(index[one.name].newest.version):
            found.append((one, f"the index has {index[one.name].newest.version}"))
        elif key(one.version) < key(newest):
            found.append((one, f"{newest} waits"))
        elif mine and one.branch not in opened:
            found.append((one, f"#{mine[0]['number']} was closed without a merge"))
    return found


def open_all(args: argparse.Namespace) -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    failed = False

    def attempt(what: str, action: Callable[[], Any]) -> bool:
        nonlocal failed
        try:
            action()
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            failed = True
            print(f"- {what}: **failed**: {getattr(error, 'stderr', None) or error}")
            return False
        print(f"- {what}")
        return True

    fetch_branches()
    looked = json.loads(Path(args.releases).read_text(encoding="utf-8"))
    for given in looked["releases"]:
        release = Release(**given)
        branch = f"{BRANCH}{release.name}-{release.version}"
        if release.run:  # what worked stays as it is
            attempt(f"started the build of `{branch}` again where it gave no result", lambda: gh(
                f"repos/{repo}/actions/runs/{release.run}/rerun-failed-jobs", "-X", "POST"))
        elif release.build_only or attempt(f"made `{branch}`", lambda: push(release)):
            # A push with the token of a workflow starts nothing by itself; this it may start.
            attempt(f"started the build of `{branch}`", lambda: gh(
                f"repos/{repo}/actions/workflows/update.yml/dispatches", body={"ref": branch}))

    index = index_of_main()
    waiting = branches(index)
    opened = {pr["headRefName"] for pr in pull_requests(repo, "open") if not pr["isCrossRepository"]}
    for one, why in done_with(waiting, index, opened, pull_requests(repo, "closed", "mergedAt")):
        # Only as it was looked at: somebody may have pushed to it meanwhile.
        if attempt(f"deleted `{one.branch}`: {why}", lambda: plan.git(
                "push", "--quiet", f"--force-with-lease=refs/heads/{one.branch}:{one.head}", "origin", f":refs/heads/{one.branch}")):
            waiting.remove(one)

    for one in [one for one in waiting if one.branch not in opened][:args.most]:
        text = {"title": one.title, "body": description(one, index, build_of(repo, one.head)), "head": one.branch, "base": "main"}
        try:
            print(f"- opened https://github.com/{repo}/pull/{gh(f'repos/{repo}/pulls', body=text)['number']}")
        except RuntimeError as error:
            if "not permitted to create" not in str(error):
                failed = True
                print(f"- pull request of {one.title}: **failed**: {error}")
                continue
            print("\nThis repository does not let a workflow open pull requests: the issue has a link for each that does.")
            break
    write_down(repo, make=True, unwatched=looked["unwatched"])
    return 1 if failed else 0


# ------------------------------------------------------------ what the build found


def findings(planned: dict[str, Any], results: dict[str, dict[str, Any]], check: str) -> dict[str, tuple[bool | None, str]]:
    """One line for each system: whether the version works there, and those that use it. None when nothing
    failed but something has no result."""
    wrong = "" if check == "success" else "the check of the files fails"
    rows = planned["entries"]
    wrong = wrong or next((f"the source is wrong: {row['pin']}" for row in rows.values() if not row.get("pin_ok", True)), "")
    found = {}
    for system in plan.SYSTEMS:
        cells = {name: plan.result_cell(results[system].get(name)) for name, row in rows.items() if system in row["systems"]}
        own = [name for name in cells if "pin" in rows[name]]
        none = {name for name in cells if name not in results[system]}
        bad = sorted((name for name, (_, good) in cells.items() if not good), key=lambda name: (name in none, name not in own))
        if wrong or not own:
            found[system] = (False, wrong or "nothing was built")
        elif bad:
            text = re.sub(r"\*\*|`", "", cells[bad[0]][0]).replace("\\|", "|")
            text = f"{bad[0]}: {text}" if len(own) > 1 and bad[0] in own else text
            more = f" (and {len(bad) - 1} more)" if len(bad) > 1 else ""
            found[system] = (None if bad[0] in none else False,
                             text + more if bad[0] in own else f"{bad[0]}, which uses it: {text}{more}")
        else:
            users = len(cells) - len(own)
            works = cells[own[0]][0] if len(own) == 1 else f"all {len(own)} build and run"
            left = len(planned.get("left_out", {}).get(system, ()))
            found[system] = (True, works + (f", and {users} that use it" if users else "")
                             + (f"; {left} that use it not built" if left else ""))
    return found


def result(args: argparse.Namespace) -> int:
    repo, head = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    if Path(args.plan).is_file():
        planned = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        found = findings(planned, plan.read_results(Path(args.results)), args.check)
    else:
        found = {system: (None, "no result") for system in plan.SYSTEMS}
    for system, (ok, text) in found.items():
        gh(f"repos/{repo}/statuses/{head}", body={
            "context": plan.SYSTEMS[system]["label"], "state": STATES[ok], "target_url": run,
            "description": text if len(text) <= STATUS_LENGTH else text[:STATUS_LENGTH - 3] + "..."})
        print(f"{system}: {text}")
    write_down(repo)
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
    one.add_argument("--most", type=int, default=5)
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
