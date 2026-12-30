"""What tools/releases.py takes for a release, and what it does with one.

tests/releases.json holds what the repositories of some libraries answered on 2026-12-28: their newest
tags, each with the date of its commit and whether upstream calls it a pre-release, the release GitHub
showed as the latest, and the versions the index had."""

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import library  # noqa: E402
import releases  # noqa: E402
from releases import Build, Release, Tag, Upstream, Waiting  # noqa: E402

RECORDED = json.loads((REPO / "tests" / "releases.json").read_text(encoding="utf-8"))
ONES = "1" * 40


def a_library(name, versions, withdrawn=(), **entry):
    return library.Library(Path(name), name, name, {}, [
        library.Version(Path(name), v, {"name": name, "version": v, **entry}, {}, "why" if v in withdrawn else "")
        for v in versions])


class Schemes(unittest.TestCase):
    def test_the_version_of_a_tag_by_the_one_before(self):
        for tag, version, new, expected in (
            ("v1.2.3", "1.2.3", "v1.3.0", "1.3.0"), ("v1.2.3", "1.2.3", "1.3.0", None),
            ("1.2.3", "1.2.3", "1.2.3.4", "1.2.3.4"), ("1.2.3", "1.2.3", "v1.3.0", None),
            ("release-1.2.3", "1.2.3", "release-2.0", "2.0"), ("release-1.2.3", "1.2.3", "prerelease-2.0", None),
            ("curl-8_24_0", "8.24.0", "curl-8_25_0", "8.25.0"), ("curl-8_24_0", "8.24.0", "rc-8_25_0-1", None),
            ("asio-1-39-0", "1.39.0", "asio-1-40-0", "1.40.0"), ("R_2_11_0", "2.11.0", "R_2_12_0", "2.12.0"),
            ("bzip2-1.0.8", "1.0.8", "bzip2-1.0.9", "1.0.9"), ("lcms2.20", "2.20", "lcms2.21", "2.21"),
            ("lcms2.20", "2.20", "lcms2.21rc1", None), ("Version-3-0-0-release", "3.0.0", "Version-3-1-0-release", "3.1.0"),
            ("v5.9.6-stable", "5.9.6", "v5.9.8-stable", "5.9.8"), ("v5.9.6-stable", "5.9.6", "v5.9.8", None),
            ("json-c-0.19-20260627", "0.19", "json-c-0.20-20270101", "0.20"),
            ("v1.178.9699-627", "1.178.9699", "v1.179.9700-628", "1.179.9700"),
            ("1.53.0-1", "1.53.0.1", "1.53.1-0", "1.53.1.0"), ("v3.2", "3.2.0", "v3.2.1", "3.2.1"),
            ("2026-12-08", "2026.12.8", "2027-01-05", "2027.1.5"), ("v2025.05.0", "2025.05.0", "v2026.01.0", "2026.01.0"),
            ("v2026.12.14.00", "2026.12.14.0", "v2027.01.04.00", "2027.1.4.0"), ("r63", "63", "r64", "64"),
            ("20190702", "20190702", "20270101", "20270101"), ("dec2026", "2026.12", "jan2027", "2027.1"),
            ("may2026", "2026.5", "sept2026", "2026.9"), ("dec2026", "2026.12", "jan2027b", None),
            ("RELEASE_20200207", "2020.2.7", "RELEASE_20270111", "2027.1.11"),
            ("RELEASE_20200207", "2020.2.7", "version_1_0", None), ("Clipper2_2.0.1", "2.0.1", "Clipper2_2.1.0", "2.1.0"),
            ("Clipper2_2.0.1", "2.0.1", "Clipper2_2.1.0_DLLs", None),
            ("readline-8.3.tar.gz", "8.3", "readline-8.4.tar.gz", "8.4"),
            ("readline-8.3.tar.gz", "8.3", "readline-8.4-rc1.tar.gz", None),
            ("readline-8.3.tar.gz", "8.3", "readline-8.4.tar.gz.sig", None),
            ("SDL2_ttf-2.24.0.tar.gz", "2.24.0", "SDL3_ttf-3.2.2.tar.gz", None), ("v1.2.3", "1.2.3", "v1.3.0-rc1", None),
            ("v1.2.3", "1.2.3", "v1.3.0.beta1", None), ("v1.2.3", "1.2.3", "v1.3.0\nx", None),
        ):
            with self.subTest(tag=tag, new=new):
                scheme = releases.scheme_of(tag, version)
                self.assertEqual(library.version_key(scheme.version(tag)), library.version_key(version))
                self.assertEqual(scheme.version(new), expected)

    def test_a_tag_that_does_not_hold_the_version(self):
        for tag, version in (("dec2026", "2026.11"), ("RELEASE_20200207", "2020.2.8"), ("1.2.3", "1.2.4"),
                             ("1.1.1w", "1.1.1w"), ("2.0.0-rc1", "2.0.0-rc1"), ("latest", "1.0")):
            with self.subTest(tag):
                self.assertIsNone(releases.scheme_of(tag, version))


    def test_a_name_is_no_pre_release(self):
        tags = Upstream([Tag("libevdev-1.14.0", ONES), Tag("v1.14.0-dev", ONES), Tag("1.14.0beta2", ONES)])
        self.assertEqual(list(releases.schemes_of("", "1.14.0", tags)), ["libevdev-1.14.0"])


class Recorded(unittest.TestCase):
    def look(self, name, *more, **changed):
        said = {**RECORDED[name], **changed}
        one = a_library(name, said["versions"], said["withdrawn"])
        upstream = Upstream([Tag(t, ONES, day, day, pre) for t, day, pre in [*said["tags"], *more]], said["latest"])
        schemes = releases.schemes_of(said["tag"], one.newest.version, upstream)
        self.assertTrue(schemes)
        found = releases.newer(one, list(schemes.values()), upstream, said["repository"])
        return found and (found[0], found[1].name)

    def test_what_was_new(self):
        new = {"asio": ("1.40.0", "asio-1-40-0"), "fontconfig": ("2.19.0", "2.19.0"),
               # Its latest release is of another line.
               "glad": ("2.0.8", "v2.0.8"),
               # It writes its tags in another way now.
               "hdf5": ("2.3.1", "2.3.1"),
               "libsodium": ("1.0.23", "1.0.23-RELEASE")}
        self.assertGreaterEqual(len(RECORDED), 20)
        for name in RECORDED.keys() - {"sdl2_mixer"}:
            with self.subTest(name):
                self.assertEqual(self.look(name), new.get(name))

    def test_the_next_one(self):
        day = "2027-01-04"
        for name, tag, expected in (
            ("fmt", "12.3.0", "12.3.0"), ("curl", "curl-8_25_0", "8.25.0"), ("curl", "rc-8_25_0-1", None),
            ("expat", "R_2_11_1", "2.11.1"), ("boost", "boost-1.94.0", "1.94.0"), ("boost", "boost-1.94.0.beta1", None),
            ("json-c", "json-c-0.20-20270104", "0.20"), ("wolfssl", "v5.9.8-stable", "5.9.8"), ("wolfssl", "WCv6.0.0", None),
            ("re2", "2027-01-04", "2027.1.4"), ("bgfx", "v1.179.9700-628", "1.179.9700"), ("lcms2", "lcms2.21", "2.21"),
            ("lcms2", "lcms2.21rc1", None), ("msgpack-c", "c-7.1.0", "7.1.0"), ("msgpack-c", "cpp-9.1.0", None),
            ("argparse", "v3.3", "3.3"), ("capstone", "6.0.0-Beta1", None), ("capstone", "5.0.10", "5.0.10"),
            ("folly", "v2027.01.04.00", "2027.1.4.0"), ("luv", "1.53.0-2", "1.53.0.2"), ("openal-soft", "1.25.3", "1.25.3"),
            ("cairo", "1.18.8", "1.18.8"), ("cairo", "1.19.2", None), ("glib", "2.92.0", "2.92.0"),
        ):
            with self.subTest(tag):
                self.assertEqual(self.look(name, (tag, day, False)), expected and (expected, tag))
                self.assertIsNone(self.look(name, (tag, day, True)))  # upstream calls it a pre-release

    def test_the_line_the_index_is_on(self):
        # 5.1.0 is here, withdrawn: neither a version of the line of 4.5.8 nor a later one waits for it.
        self.assertEqual(self.look("libwebsockets", ("v4.5.9", "", False)), ("4.5.9", "v4.5.9"))
        self.assertEqual(self.look("libwebsockets", ("v4.5.9", "", False), ("v5.1.1", "", False)), ("5.1.1", "v5.1.1"))
        # A tag of the next line, which upstream does not call its latest yet.
        self.assertIsNone(self.look("fmt", ("13.0.0", "2027-01-04", False)))
        self.assertEqual(self.look("fmt", ("13.0.0", "2027-01-04", False), latest="13.0.0"), ("13.0.0", "13.0.0"))
        self.assertEqual(self.look("fmt", ("13.0.0", "2027-01-04", False), ("12.2.2", "2027-01-04", False)),
                         ("12.2.2", "12.2.2"))

    def test_a_library_named_after_its_line(self):
        with self.assertRaisesRegex(releases.Held, "3.2.6 is out, but the name of the library says 2"):
            self.look("sdl2_mixer")
        self.assertEqual(self.look("sdl2_mixer", ("release-2.8.3", "2027-01-04", False)), ("2.8.3", "release-2.8.3"))

    def test_a_higher_number_on_an_older_commit(self):
        self.assertIsNone(self.look("fmt", ("12.9.9", "2016-01-01", False)))

    def test_a_number_that_leads_to_a_release(self):
        self.assertIsNone(self.look("fontconfig", versions=["2.19.0"]))
        self.assertIsNone(self.look("fontconfig", ("2.19.91", "", False), versions=["2.19.0"]))


class Archives(unittest.TestCase):
    def test_the_address_of_the_next_one(self):
        github = "https://github.com/o/r/"
        for url, old, new, old_tag, new_tag, expected in (
            (github + "releases/download/boost-1.93.0/boost-1.93.0-cmake.tar.xz", "1.93.0", "1.94.0", "boost-1.93.0",
             "boost-1.94.0", github + "releases/download/boost-1.94.0/boost-1.94.0-cmake.tar.xz"),
            (github + "releases/download/v1.6/x-1.6.tar.gz", "1.6", "1.6.1", "v1.6", "v1.6.1",
             github + "releases/download/v1.6.1/x-1.6.1.tar.gz"),
            (github + "archive/liburing-2.15.tar.gz", "2.15", "2.16", "liburing-2.15", "liburing-2.16",
             github + "archive/liburing-2.16.tar.gz"),
            ("https://download.gnome.org/sources/glib/2.90/glib-2.90.3.tar.xz", "2.90.3", "2.92.0", "2.90.3", "2.92.0",
             "https://download.gnome.org/sources/glib/2.92/glib-2.92.0.tar.xz"),
            ("https://ftp.postgresql.org/pub/source/v19.0/postgresql-19.0.tar.bz2", "19.0", "19.1", "REL_19_0", "REL_19_1",
             "https://ftp.postgresql.org/pub/source/v19.1/postgresql-19.1.tar.bz2"),
        ):
            with self.subTest(url):
                self.assertEqual(releases.archive_of(url, old, new, old_tag, new_tag), expected)
        self.assertEqual(releases.tag_in(github + "archive/refs/tags/v1.2.tar.gz"), "v1.2")
        with self.assertRaisesRegex(releases.Skip, "does not hold the version"):
            releases.archive_of("https://sqlite.org/2026/sqlite-amalgamation-3550000.zip", "3.55.0", "3.56.0", "", "")

    def test_a_release_with_its_archive(self):
        url = "https://github.com/o/r/releases/download/v1.0/r-1.0.tar.gz"
        index = library.load_index(REPO)
        one = index["tre"]
        tag = releases.tag_in(one.newest.entry["url"])
        upstream = Upstream([Tag(tag, ONES, "2020-01-01", "2020-01-01"), Tag("v99.0", ONES, "2027-01-01", "2027-01-01")])
        asked = releases.sources(one)
        self.assertEqual(asked, [one.newest.entry["url"]])
        found = releases.release_of(one, {asked[0]: upstream})
        self.assertEqual((found.version, found.folder), ("99.0", "libraries/tre"))
        self.assertIn('url = "https://github.com/laurikari/tre/releases/download/v99.0/tre-99.0.tar.gz"\n', found.text)
        with self.assertRaisesRegex(releases.Skip, "does not answer"):
            releases.release_of(one, {asked[0]: None})
        self.assertEqual(releases.GITHUB.fullmatch(url)[1], "o/r")

    def test_a_folder_of_archives(self):
        index = library.load_index(REPO)
        one = index["readline"]
        folder = "https://ftp.gnu.org/gnu/readline/"
        self.assertEqual(releases.sources(one), [folder])
        here = one.newest.version
        page = f"""<a href="?C=N;O=D">Name</a> <a href="/gnu/">Up</a> <a href="readline-{here}.tar.gz">x</a>
                   <A HREF='readline-99.1.tar.gz'>x</A> <a href="readline-99.1.tar.gz.sig">x</a> <a href="readline-99.2-rc1.tar.gz">x</a>"""
        with mock.patch.object(releases, "open_url") as opened:
            answer = opened.return_value.__enter__.return_value
            answer.read.return_value = page.encode()
            answer.headers = {"Last-Modified": "Mon, 04 Jan 2027 10:00:00 GMT"}
            known = releases.ask({folder})
            found = releases.release_of(one, known)
        self.assertEqual((found.version, found.date[:10], found.link), ("99.1", "2027-01-04", folder))
        self.assertEqual(found.text, f'version = "99.1"\nurl = "{folder}readline-99.1.tar.gz"\n')
        with self.assertRaisesRegex(releases.Skip, "lists no files"):
            releases.release_of(one, {folder: None})

    def test_a_repository_that_did_not_answer_among_others(self):
        def gh(*_, body, **__):
            names = re.findall(r'owner: "(\w+)"', body["query"])
            there = {"latestRelease": None, "releases": {"nodes": []}, "refs": {"nodes": []}}
            return {"data": {f"r{i}": None if name == "gone" or name == "slow" and len(names) > 1 else there
                             for i, name in enumerate(names)}}

        with mock.patch.object(releases, "gh", gh):
            found = releases.ask_github(["a/a", "slow/b", "gone/c"])
        self.assertEqual({name: upstream is not None for name, upstream in found.items()},
                         {"a/a": True, "slow/b": True, "gone/c": False})


class Together(unittest.TestCase):
    def setUp(self):
        self.index = library.load_index(REPO)
        self.names = library.together(self.index, "qtsvg")
        self.here = self.index["qt"].newest

    def known(self, *without):
        """What the repositories of Qt say when 6.99.0 is out, but not yet of `without`."""
        old = Tag(self.here.entry["tag"], ONES, "2026-12-01", "2026-12-01")
        new = Tag("v6.99.0", "2" * 40, "2027-01-04", "2027-01-04")
        return {self.index[name].newest.entry["git"]: Upstream([old] if name in without else [old, new]) for name in self.names}

    def test_who_is(self):
        self.assertEqual(self.names[0], "qt")
        self.assertGreater(len(self.names), 10)
        self.assertNotIn("quill", self.names)
        self.assertEqual(library.together(self.index, "zlib"), ["zlib"])
        vulkan = library.together(self.index, "volk")
        self.assertEqual(vulkan[0], "vulkan-headers")
        self.assertLessEqual({"spirv-headers", "vulkan-loader", "vulkan-validationlayers"}, set(vulkan))
        self.assertNotIn("vulkan-memory-allocator", vulkan)

    def test_one_release_for_all(self):
        release = releases.release_of_all(self.names, self.index, self.known())
        self.assertEqual((release.name, release.version, len(release.files)), ("qt", "6.99.0", len(self.names)))
        self.assertIn('tag = "v6.99.0"', release.files["libraries/qtsvg/versions/6.99.0/source.toml"])
        # As it is after its way through a file.
        self.assertEqual(Release(**json.loads(json.dumps(vars(release)))).files, release.files)
        self.assertIsNone(releases.release_of_all(self.names, self.index, self.known(*self.names)))

    def test_none_goes_ahead(self):
        with self.assertRaisesRegex(releases.Held, "6.99.0 is out, but not yet for qtsvg, which it is released with"):
            releases.release_of_all(self.names, self.index, self.known("qtsvg"))

    def test_what_is_said_of_it(self):
        waiting = a_branch("6.99.0", name="qt")
        self.assertIn(f"nothing else: {', '.join(self.names)}.", releases.description(waiting, self.index, Build({})))
        text = releases.overview("o/r", [waiting], {waiting.branch: Build({})}, {}, self.index)
        self.assertIn(f"| [qt 6.99.0](https://example.com/r), with the {len(self.names) - 1} released with it |", text)
        planned = {"entries": {name: {"why": "changed", "pin": "", "systems": ["linux", "macos"]} for name in ("qt", "qtsvg")}}
        good = {"result": "pass", "seconds": 1}
        found = releases.findings(planned, {"linux": {"qt": good, "qtsvg": good}, "windows": {}, "macos": {"qt": good}}, "success")
        self.assertEqual(found["linux"], (True, "all 2 build and run"))
        self.assertEqual(found["macos"], (None, "qtsvg: no result"))
        planned["left_out"] = {"linux": ["host"]}
        found = releases.findings(planned, {"linux": {"qt": good, "qtsvg": good}, "windows": {}, "macos": {}}, "success")
        self.assertEqual(found["linux"], (True, "all 2 build and run; 1 that use it not built"))


def a_release(**changed):
    return Release(**{"name": "greet", "folder": "libraries/greet", "version": "1.1", "before": "1.0",
                      "text": 'version = "1.1"\n', "date": "2027-01-04T10:00:00Z", "link": "https://example.com/r", **changed})


def a_branch(version, name="greet", head=ONES, ours=True):
    release = a_release(name=name, version=version, compare="https://example.com/c")
    return Waiting(name, version, head, ours, releases.message(release).strip())


def a_pull_request(number, version, **changed):
    return {"number": number, "headRefName": f"update/greet-{version}", "isCrossRepository": False, "headRefOid": ONES,
            "mergedAt": None, "files": [{"path": f"libraries/greet/versions/{version}/source.toml"}], **changed}


class Branches(unittest.TestCase):
    def needed(self, release, there=(), opened=(), closed=(), runs=(), statuses=()):
        def gh(what):
            return {"statuses": list(statuses)} if what.endswith("/status") else {"workflow_runs": list(runs)}

        with mock.patch.object(releases, "gh", gh):
            return releases.needed(release, "o/r", list(there), list(opened), list(closed))

    def test_what_is_made(self):
        self.assertTrue(self.needed(a_release()))
        self.assertTrue(self.needed(a_release(), [a_branch("1.0.5"), a_branch("9", name="other", ours=False)]))
        with self.assertRaisesRegex(releases.Skip, "update/greet-1.0.5 has commits of a person"):
            self.needed(a_release(), [a_branch("1.0.5", ours=False)])

    def test_one_that_is_there_is_built_once(self):
        for ours in (True, False):  # what a person pushed is built too
            release = a_release()
            self.assertTrue(self.needed(release, [a_branch("1.1", ours=ours)]))
            self.assertTrue(release.build_only)
            for status in ("queued", "in_progress"):
                run = {"id": 7, "status": status, "run_attempt": 1, "html_url": ""}
                self.assertFalse(self.needed(a_release(), [a_branch("1.1", ours=ours)], runs=[run]))

    def test_what_gave_no_result_is_started_again(self):
        def again(attempt, *states):
            release = a_release()
            needed = self.needed(release, [a_branch("1.1")], statuses=[
                {"context": label, "state": state, "description": "", "target_url": ""}
                for label, state in zip(("Linux", "Windows", "macOS"), states)],
                runs=[{"id": 7, "status": "completed", "run_attempt": attempt, "html_url": ""}])
            return needed, release.run

        self.assertEqual(again(1, "success", "success", "error"), (True, 7))
        self.assertEqual(again(2), (True, 7))
        self.assertEqual(again(3, "success", "success", "error"), (False, 0))
        self.assertEqual(again(1, "success", "failure", "error"), (False, 0))  # it needs a person all the same
        self.assertEqual(again(1, "success", "success", "success"), (False, 0))

    def test_a_pull_request_of_somebody(self):
        for changed in ({"headRefName": "mine"}, {"isCrossRepository": True}):
            with self.assertRaisesRegex(releases.Skip, "#3 adds it"):
                self.needed(a_release(), opened=[a_pull_request(3, "1.1", **changed)])
        with self.assertRaisesRegex(releases.Skip, "#4 was closed without a merge"):
            self.needed(a_release(), closed=[a_pull_request(4, "1.1")])
        self.assertTrue(self.needed(a_release(), closed=[a_pull_request(4, "1.0.5"), a_pull_request(5, "1.1", isCrossRepository=True)]))

    def test_what_is_deleted(self):
        index = {"greet": a_library("greet", ["1.0", "1.2"])}

        def deleted(*waiting, opened=(), closed=()):
            return [(one.version, why) for one, why in releases.done_with(list(waiting), index, set(opened), list(closed))]

        self.assertEqual(deleted(a_branch("1.3")), [])
        self.assertEqual(deleted(a_branch("1.3"), a_branch("1.4")), [("1.3", "1.4 waits")])
        self.assertEqual(deleted(a_branch("1.1"), a_branch("1.2")), [("1.1", "the index has 1.2"), ("1.2", "the index has it")])
        self.assertEqual(deleted(a_branch("1.3"), closed=[a_pull_request(4, "1.3")]), [("1.3", "#4 was closed without a merge")])
        self.assertEqual(deleted(a_branch("1.3"), opened=["update/greet-1.3"], closed=[a_pull_request(4, "1.3")]), [])
        # What a person committed is kept until it is merged as it stands.
        for one in (a_branch("1.1", ours=False), a_branch("1.2", ours=False)):
            self.assertEqual(deleted(one, a_branch("1.4")), [])
        merged = a_pull_request(4, "1.2", mergedAt="x")
        self.assertEqual(deleted(a_branch("1.2", ours=False), closed=[merged]), [("1.2", "merged")])
        self.assertEqual(deleted(a_branch("1.2", ours=False, head="2" * 40), closed=[merged]), [])

    def test_a_branch_says_its_library(self):
        index = dict.fromkeys(("zlib", "zlib-ng", "json-c", "sdl2"))
        lines = "".join(f"{ONES} update/{rest}\n" for rest in ("zlib-ng-2.4.0", "zlib-1.5", "json-c-0.20", "sdl2-fix", "nobody-1.0"))
        with mock.patch.object(releases.plan, "git", return_value=mock.Mock(stdout=lines)) as git:
            git.side_effect = lambda what, *_: mock.Mock(stdout=lines if what == "for-each-ref" else "")
            self.assertEqual([(one.name, one.version) for one in releases.branches(index)],
                             [("zlib-ng", "2.4.0"), ("zlib", "1.5"), ("json-c", "0.20")])


class Results(unittest.TestCase):
    PLAN = {"entries": {"greet": {"why": "changed", "pin_ok": True, "pin": "tag `1.1`", "example": True,
                                  "systems": ["linux", "windows", "macos"]},
                        "host": {"why": "uses greet", "systems": ["linux", "macos"]}}}
    PASS = {"result": "pass", "seconds": 12.3}
    FAIL = {"result": "fail", "failed_stage": "build", "error_line": "error: no `x` | @somebody"}

    def test_a_line_for_each_system(self):
        results = {"linux": {"greet": self.PASS, "host": self.PASS}, "windows": {"greet": self.FAIL},
                   "macos": {"greet": self.PASS, "host": self.FAIL}}
        found = releases.findings(self.PLAN, results, "success")
        self.assertEqual(found, {
            "linux": (True, "builds and runs, 12 s, and 1 that use it"),
            "windows": (False, "mud build fails: error: no x | @somebody"),
            "macos": (False, "host, which uses it: mud build fails: error: no x | @somebody")})
        for linux, expected in (({}, (None, "no result (and 1 more)")),
                                ({"greet": self.PASS}, (None, "host, which uses it: no result")),
                                ({"host": self.FAIL}, (False, "host, which uses it: mud build fails: error: no x | @somebody (and 1 more)"))):
            self.assertEqual(releases.findings(self.PLAN, {**results, "linux": linux}, "success")["linux"], expected)
        self.assertEqual({text for _, text in releases.findings(self.PLAN, results, "failure").values()},
                         {"the check of the files fails"})

    def test_the_issue(self):
        index = {name: a_library(name, ["1.0"]) for name in ("greet", "host", "other", "tail")}
        good, bad = (True, "builds and runs, 1 s"), (False, "mud build fails: a | b @c <d>")
        waiting = [a_branch("1.1", name=name) for name in index]
        builds = {"update/greet-1.1": Build(dict.fromkeys(releases.plan.SYSTEMS, good), "https://run/1"),
                  "update/host-1.1": Build({"linux": good, "windows": bad, "macos": good}, "https://run/2"),
                  "update/other-1.1": Build({}, "https://run/3"), "update/tail-1.1": Build({}, "https://run/4", True)}
        text = releases.overview("o/r", waiting, builds, {"update/host-1.1": 8}, index)
        ready, change, none, rest = (text.index(head) for head in (
            "## Ready to merge: 1", "## Settings need a change: 1", "## No result on every system: 1", "## Not built yet: 1"))
        self.assertEqual(sorted((ready, change, none, rest)), [ready, change, none, rest])
        self.assertIn("| [greet 1.1](https://example.com/r) | 1.0 | builds and runs, 1 s |", text[ready:change])
        self.assertIn("https://github.com/o/r/compare/main...update/greet-1.1?expand=1&title=greet%201.1&body=", text[ready:change])
        self.assertIn("| **mud build fails: a \\| b &#64;c &lt;d&gt;** |", text[change:none])
        self.assertIn("[#8](https://github.com/o/r/pull/8)", text[change:none])
        self.assertIn("| no result | no result | no result |", text[none:rest])
        self.assertIn("Nothing waits.", releases.overview("o/r", [], {}, {}, index))

    def test_the_issue_names_what_is_not_watched(self):
        issue = {"number": 8, "title": releases.ISSUE, "state": "open", "body": None}

        def gh(what, *_, body=None, **__):
            if body:
                issue.update(body)
            return [dict(issue)]

        def write(**more):
            with (mock.patch.object(releases, "gh", gh), mock.patch.object(releases, "index_of_main", return_value={}),
                  mock.patch.object(releases, "branches", return_value=[]), mock.patch("builtins.print"),
                  mock.patch.object(releases, "pull_requests", return_value=[])):
                releases.write_down("o/r", **more)
            return issue["body"]

        rows = [("a", "no tags"), ("b", "no list"), ("c", "no tags")]
        text = write(unwatched=rows)
        self.assertIn("## Not watched: 3", text)
        self.assertIn("| Library | Why |\n|---|---|\n| a, c | no tags |\n| b | no list |\n", text)
        # The end of a build and a look at one library know nothing of it.
        issue["body"] = text.replace("\n", "\r\n")
        self.assertEqual(write().replace("\r\n", "\n"), text)
        self.assertNotIn("Not watched", write(unwatched=[]))

    def test_a_breaking_release_has_a_section_of_its_own(self):
        index = {name: a_library(name, ["1.0"]) for name in ("fails", "greet", "host", "never")}
        index["never"].breaks_at = 0
        good, bad = (True, "builds"), (False, "fails")
        waiting = [a_branch("1.1", name="greet"), *(a_branch("2.0", name=name) for name in ("fails", "host", "never"))]
        builds = {one.branch: Build(dict.fromkeys(releases.plan.SYSTEMS, bad if one.name == "fails" else good))
                  for one in waiting}
        text = releases.overview("o/r", waiting, builds, {}, index)
        ready, breaking = text.index("## Ready to merge: 2"), text.index("## Breaking releases: 2")
        self.assertLess(ready, breaking)
        self.assertNotIn("Settings need a change", text)
        for name in ("greet 1.1", "never 2.0"):
            self.assertIn(f"| [{name}](https://example.com/r) |", text[ready:breaking])
        for name in ("host 2.0", "fails 2.0"):
            self.assertIn(f"| [{name}](https://example.com/r), breaking |", text[breaking:])
        self.assertIn("`mud update` stops before one", text[breaking:])

    def test_the_result_takes_its_place_in_a_pull_request(self):
        index = library.load_index(REPO)
        body = releases.description(a_branch("99.0", name="cpptrace"), index, Build({}))
        self.assertIn("[cpptrace 99.0](https://example.com/r) was released on 2027-01-04.", body)
        self.assertIn("[What changed since 1.0](https://example.com/c)", body)
        self.assertIn("has `vendor` of its own", body)
        self.assertIn("**It is a breaking release**: code written for ", body)
        same = releases.description(a_branch("1.99", name="cpptrace"), index, Build({}))
        self.assertNotIn("breaking release", same)
        once = releases.with_result(body + "A note.", "fails")
        self.assertNotIn("has not come to an end yet", once)
        self.assertTrue(once.rstrip().endswith("A note."))
        self.assertEqual(releases.with_result(once, "fails"), once)
        self.assertIn("works", releases.with_result("text of a person", "works"))


class Runs(unittest.TestCase):
    def test_a_run_takes_on_as_many_as_it_may(self):
        # GitHub answers every question with nothing; the releases are of three libraries of the index.
        dates = {"zlib": "2027-01-03", "fmt": "2027-01-01", "zstd": "2027-01-02"}

        def release_of(one, known):
            return a_release(name=one.name, folder=f"libraries/{one.name}", date=dates[one.name])

        out = REPO / "tests" / "found.json"
        self.addCleanup(out.unlink, missing_ok=True)
        with (mock.patch.object(releases, "ask", return_value={}), mock.patch.object(releases, "release_of", release_of),
              mock.patch.object(releases, "pull_requests", return_value=[]), mock.patch.object(releases, "fetch_branches"),
              mock.patch.object(releases, "branches", return_value=[]), mock.patch("builtins.print") as said,
              mock.patch.dict("os.environ", GITHUB_REPOSITORY="o/r"),
              mock.patch("sys.argv", ["releases.py", "find", "--libraries", "zlib,fmt, zstd", "--most", "2", "--out", str(out)])):
            self.assertEqual(releases.main(), 0)
        said_of_it = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([one["name"] for one in said_of_it["releases"]], ["fmt", "zstd"])
        self.assertIsNone(said_of_it["unwatched"])
        self.assertTrue(any(re.match(r"- zlib 1.1: .* more than 2 in one run", str(call.args[0])) for call in
                            said.call_args_list if call.args))


if __name__ == "__main__":
    unittest.main()
