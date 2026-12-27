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
from releases import Release, Tag, Upstream  # noqa: E402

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
            ("20190702", "20190702", "20270101", "20270101"), ("v1.2.3", "1.2.3", "v1.3.0-rc1", None),
            ("v1.2.3", "1.2.3", "v1.3.0.beta1", None), ("v1.2.3", "1.2.3", "v1.3.0\nx", None),
        ):
            with self.subTest(tag=tag, new=new):
                scheme = releases.scheme_of(tag, version)
                self.assertEqual(library.version_key(scheme.version(tag)), library.version_key(version))
                self.assertEqual(scheme.version(new), expected)

    def test_a_tag_that_does_not_hold_the_version(self):
        for tag, version in (("dec2026", "2026.12"), ("RELEASE_20200207", "2020.2.7"), ("1.2.3", "1.2.4"),
                             ("1.1.1w", "1.1.1w"), ("2.0.0-rc1", "2.0.0-rc1"), ("latest", "1.0")):
            with self.subTest(tag):
                self.assertIsNone(releases.scheme_of(tag, version))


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


def a_release(**changed):
    return Release(**{"name": "greet", "folder": "libraries/greet", "version": "1.1", "before": "1.0",
                      "text": 'version = "1.1"\n', "date": "2027-01-04T10:00:00Z", "link": "https://example.com/r", **changed})


def a_pull_request(number, version, **changed):
    return {"number": number, "title": f"greet {version}", "headRefName": "update/greet", "isCrossRepository": False,
            "headRefOid": ONES, "mergedAt": None,
            "files": [{"path": f"libraries/greet/versions/{version}/source.toml"}], **changed}


class PullRequests(unittest.TestCase):
    def on(self, release, opened=(), closed=(), answer=None):
        with mock.patch.object(releases, "gh", return_value=answer):
            return releases.on_github(release, "o/r", list(opened), list(closed))

    def test_none_is_open(self):
        release = a_release()
        self.assertTrue(self.on(release, [a_pull_request(1, "1.0", headRefName="other")]))
        self.assertEqual(release.number, 0)

    def test_one_is_open_for_an_older_version(self):
        release = a_release()
        self.assertTrue(self.on(release, [a_pull_request(7, "1.0.5")], answer=[{"author": {"login": releases.BOT}}]))
        self.assertEqual((release.number, release.head, release.build_only), (7, ONES, False))
        for author in ({"login": "somebody"}, None):
            with self.assertRaisesRegex(releases.Skip, "#7 .* commits of a person"):
                self.on(a_release(), [a_pull_request(7, "1.0.5")],
                        answer=[{"author": {"login": releases.BOT}}, {"author": author}])

    def test_one_is_open_for_this_version(self):
        self.assertFalse(self.on(a_release(), [a_pull_request(7, "1.1")], answer={"total_count": 1}))
        release = a_release()
        self.assertTrue(self.on(release, [a_pull_request(7, "1.1")], answer={"total_count": 0}))
        self.assertTrue(release.build_only)

    def test_somebody_adds_it(self):
        for changed in ({"headRefName": "mine"}, {"isCrossRepository": True}):
            with self.assertRaisesRegex(releases.Skip, "#3 adds it"):
                self.on(a_release(), [a_pull_request(3, "1.1", **changed)])

    def test_one_was_closed(self):
        with self.assertRaisesRegex(releases.Skip, "#4 was closed without a merge"):
            self.on(a_release(), closed=[a_pull_request(4, "1.1")])
        self.assertTrue(self.on(a_release(), closed=[a_pull_request(4, "1.0.5"), a_pull_request(5, "1.1", mergedAt="x")]))

    def test_the_result_takes_its_place(self):
        body = releases.description(a_release(own=["`patches/`"]))
        self.assertIn("released on 2027-01-04", body)
        self.assertIn("1.0 has `patches/` of its own", body)
        self.assertIn("has not finished yet", body)
        once = releases.with_result(body + "A note.", "fails")
        self.assertNotIn("has not finished yet", once)
        self.assertTrue(once.rstrip().endswith("A note."))
        self.assertEqual(releases.with_result(once, "fails"), once)
        self.assertIn("works", releases.with_result("text of a person", "works"))

    def test_a_run_opens_as_many_as_it_may(self):
        # GitHub answers every question with nothing; the releases are of three libraries of the index.
        dates = {"zlib": "2027-01-03", "fmt": "2027-01-01", "zstd": "2027-01-02"}

        def release_of(one, known):
            return a_release(name=one.name, folder=f"libraries/{one.name}", date=dates[one.name])

        out = REPO / "tests" / "found.json"
        self.addCleanup(out.unlink, missing_ok=True)
        with (mock.patch.object(releases, "ask", return_value={}), mock.patch.object(releases, "release_of", release_of),
              mock.patch.object(releases, "pull_requests", return_value=[]), mock.patch("builtins.print") as said,
              mock.patch.dict("os.environ", GITHUB_REPOSITORY="o/r"),
              mock.patch("sys.argv", ["releases.py", "find", "--libraries", "zlib,fmt, zstd", "--most", "2", "--out", str(out)])):
            self.assertEqual(releases.main(), 0)
        self.assertEqual([one["name"] for one in json.loads(out.read_text(encoding="utf-8"))], ["fmt", "zstd"])
        self.assertTrue(any(re.match(r"- zlib 1.1: .* more than 2 in one run", str(call.args[0])) for call in
                            said.call_args_list if call.args))


if __name__ == "__main__":
    unittest.main()
