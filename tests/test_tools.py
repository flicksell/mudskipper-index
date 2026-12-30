"""What tools/check.py refuses, and what tools/plan.py finds to build in a change."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import check  # noqa: E402
import corpus  # noqa: E402
import library  # noqa: E402
import new  # noqa: E402
import plan  # noqa: E402

COMMON = 'name = "{0}"\ndescription = "A library"\nlicence = "MIT"\ncategories = ["Math", "Web"]\ngit = "https://example.org/{0}"\n'
SOURCE = 'version = "{0}"\nrev = "{1}"\n'
ZEROS, ONES = "0" * 40, "1" * 40


class Tree(unittest.TestCase):
    """An index of three libraries: b uses a, and c uses b."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.write("FORMAT", "1\n")
        for name in "abc":
            self.write(f"libraries/{name}/library.toml", COMMON.format(name))
            self.write(f"libraries/{name}/versions/1.2.3/source.toml", SOURCE.format("1.2.3", ZEROS))
            self.write(f"libraries/{name}/example/main.cpp", "int main() {}\n")

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")

    def remove(self, path):
        shutil.rmtree(self.root / path)


class Library(Tree):
    def test_a_version_is_laid_over_the_library(self):
        common = {"git": "u", "options": {"A": 1, "B": 2}, "targets": ["a", "b"], "windows": {"options": {"C": 1}},
                  "vendor": {"x": {"git": "v", "rev": "r"}}}
        self.assertEqual(library.merge(common, {
            "version": "1", "options": {"A": {"unset": True}, "D": 4}, "targets": ["a"],
            "windows": {"options": {"C": {"unset": True}, "B": {"unset": True}}},
            "vendor": {"x": {"url": "w", "sha256": "h"}}}), {
                "git": "u", "version": "1", "options": {"B": 2, "D": 4}, "targets": ["a"],
                "windows": {"options": {"C": {"unset": True}, "B": {"unset": True}}},
                "vendor": {"x": {"url": "w", "sha256": "h"}}})
        self.assertEqual(library.merge({"git": "u"}, {"url": "w", "sha256": "h"}), {"url": "w", "sha256": "h"})
        self.assertEqual(
            library.merge({"windows": {"vendor": {"x": {"git": "v", "rev": "r"}, "y": {"url": "w", "sha256": "h"}}}},
                          {"windows": {"vendor": {"x": {"url": "w", "sha256": "h"}, "y": {"git": "v", "rev": "r"}}}}),
            {"windows": {"vendor": {"x": {"url": "w", "sha256": "h"}, "y": {"git": "v", "rev": "r"}}}})
        for own in ({"find": {"unset": True}}, {"options": {"Z": {"unset": True}}}, {"new": {"a": {"unset": True}}}):
            with self.assertRaisesRegex(ValueError, "nothing to unset"):
                library.merge(common, own)

    def test_the_order_of_versions(self):
        given = ["1.3", "1.10", "1.3a", "2.0-rc10", "2.0-rc2", "2.0-1", "2.0", "20190702", "1.3.0.1"]
        self.assertEqual(sorted(given, key=library.version_key),
                         ["1.3", "1.3a", "1.3.0.1", "1.10", "2.0-1", "2.0-rc2", "2.0-rc10", "2.0", "20190702"])
        self.assertEqual(library.version_key("1.3"), library.version_key("1.3.0"))
        for bad in ("v1", "1.2.3.4.5", "1.0rc1", "1.0-", "1-a..b", ""):
            with self.assertRaises(ValueError):
                library.version_key(bad)

    def test_which_versions_fit_together(self):
        # The same rows as tests/unit/spec/spec_test.cpp of mud's repository.
        for one, other, breaks_at, expected in (
            # The first number that is not 0.
            ("11.2.0", "12.2.1", None, False),  # fmt
            ("12.0.0", "12.2.1", None, True),
            ("3.50.4", "3.55.0", None, True),  # sqlite3
            ("37.0", "38.0", None, False),  # protobuf
            ("0.71.0", "0.72.0", None, False),  # cpp-httplib
            ("0.8.3", "0.8.4", None, True),  # xxhash
            ("0.9.1", "1.0", None, False),
            ("0.0.4", "0.0.5", None, False),  # replxx
            ("1.1.1", "1.1.1w", None, True),
            ("2.0.0-rc1", "2.0.0", None, True),
            ("1.4.370.0", "1.4.372", None, True),  # the Vulkan libraries
            # A date breaks nothing by itself, and is on no side of a number that counts.
            ("20190702", "20210625", None, True),  # argon2
            ("2025.12.30", "2026.1.2", None, True),  # pl_mpeg
            ("26.12.11", "27.1.1", None, False),
            ("20190702", "1.0", None, False),
            ("1989.1", "1990.1", None, False),
            # `breaks-at`.
            ("20250814.1", "20260817.0", 1, False),  # abseil
            ("20260817.0", "20260817.1", 1, True),
            ("1.92.0", "1.93.1", 2, False),  # imgui
            ("1.93.0", "1.93.1", 2, True),
            ("5.4.9", "5.5.0", 2, False),  # lua
            ("26.12.11", "26.12.12", 3, False),  # flatbuffers
            ("2026.12.14.0", "2026.12.21.0", 4, False),  # folly
            ("14.2.1", "15.2.0", 0, True),  # harfbuzz
            ("49", "50", 0, True),  # trompeloeil
            ("0.5.1", "1.0", 0, True),
            # A number that is left out is open.
            ("12", "12.2.1", None, True),
            ("0", "0.72.0", None, True),
            ("0", "1.0", None, False),
            ("1", "1.93.1", 2, True),
        ):
            with self.subTest(one=one, other=other, breaks_at=breaks_at):
                self.assertEqual(library.compatible(one, other, breaks_at), expected)
                self.assertEqual(library.compatible(other, one, breaks_at), expected)
                self.assertTrue(library.compatible(one, one, breaks_at))

    def test_a_library_with_versions(self):
        self.write("libraries/a/versions/2.0/source.toml", SOURCE.format("2.0", ONES) + 'licence = "Zlib"\n')
        self.write("libraries/a/versions/3.0/source.toml", SOURCE.format("3.0", ONES) + 'withdrawn = "broken"\n')
        self.write("libraries/a/versions/4.0-rc1/source.toml", SOURCE.format("4.0-rc1", ONES))
        self.write("libraries/a/notes.md", "Common.\n")
        self.write("libraries/a/versions/2.0/notes.md", "Of 2.0.\n")
        self.write("libraries/a/versions/2.0/example/main.c", "int main(void) { return 0; }\n")
        self.write("libraries/a/versions/2.0/patches/a.patch", "x")
        a = library.load_index(self.root)["a"]
        self.assertEqual([v.version for v in a.versions], ["1.2.3", "2.0", "3.0", "4.0-rc1"])
        self.assertEqual((a.newest.version, a.newest.about["licence"]), ("2.0", "Zlib"))
        self.assertEqual(a.newest.notes, "Common.\n\nOf 2.0.")
        self.assertEqual(library.program(a.newest.example), ("src/main.c", "int main(void) { return 0; }\n"))
        self.assertEqual(list(a.newest.entry["patches"]), ["a.patch"])
        self.assertNotIn("licence", a.newest.entry)
        self.assertEqual(library.program(a.find("1.2.3").example)[0], "src/main.cpp")
        self.assertEqual([a.label(v) for v in a.versions], ["a@1.2.3", "a", "a@3.0", "a@4.0-rc1"])
        self.assertEqual(a.find("3").withdrawn, "broken")


class Check(Tree):
    def refuses(self, expect):
        found = check.problems(self.root)
        self.assertEqual(len(found), 1, msg=found)
        self.assertIn(expect, found[0])

    def test_an_index_with_nothing_wrong(self):
        self.assertEqual(check.problems(self.root), [])

    def test_libraries_that_are_released_together(self):
        for name, version in (("qt", "6.1"), ("qtsvg", "6.1"), ("other", "1.0")):
            address = f"https://github.com/{'qt' if name != 'other' else 'o'}/{name}"
            self.write(f"libraries/{name}/library.toml", re.sub(r'git = ".*"', f'git = "{address}"', COMMON.format(name)))
            self.write(f"libraries/{name}/versions/{version}/source.toml", SOURCE.format(version, ONES))
            self.write(f"libraries/{name}/example/main.cpp", "int main() {}\n")
        self.assertEqual(check.apart(self.root), [])
        self.write("libraries/qtsvg/versions/6.2/source.toml", SOURCE.format("6.2", ONES))
        self.refuses("libraries/qt: its newest version is 6.1, but qtsvg at 6.2: they are released together")

    def test_what_a_library_says(self):
        good = COMMON.format("a")
        for text, expect in (
            (good.replace('"a"', '"d"', 1), "`name` is 'd', but the folder is named 'a'"),
            (good.replace('licence = "MIT"\n', ""), "libraries/a/library.toml: has no `licence`"),
            (good.replace("Math", "Maths"), "no category `Maths`"),
            (good.replace('"Web"', '"Web", "Audio", "Images"'), "more than three"),
            (good.replace("A library", "A" * 96), "longer than 95"),
            (good.replace('"A library"', '"""\nA library\n"""'), "not one line"),
            (good + "x\n", "libraries/a/library.toml: "),
            (good + "deps = [\n" + "  'b',\n" * 40 + "]\n", "49 lines with its newest version, more than 40"),
            ("# Long because: it is not\n" + good, "need no"),
            (good + "breaks-at = 4\n", "none of its versions has more than 3"),
            (good + "breaks-at = 1\n", "is what mud takes for these versions without it"),
            (good + "breaks-at = 5\n", "must be a number from 0 to 4"),
            (good + "breaks-at = true\n", "must be a number from 0 to 4"),
        ):
            with self.subTest(expect):
                self.write("libraries/a/library.toml", text)
                self.refuses(expect)
        self.write("libraries/a/library.toml", "# Long because: of its files\n" + good + "deps = [\n" + "  'b',\n" * 40 + "]\n")
        self.assertEqual(check.problems(self.root), [])
        self.write("libraries/a/library.toml", good + "breaks-at = 2\n")
        self.assertEqual(check.problems(self.root), [])
        read = library.load_library(self.root / "libraries/a")
        self.assertEqual(read.breaks_at, 2)
        self.assertNotIn("breaks-at", read.newest.entry)

    def test_a_key_that_mud_does_not_know(self):
        good, own = COMMON.format("a"), SOURCE.format("1.2.3", ZEROS)
        for text, key in (
            ("optoins = {}\n", "optoins"),
            ("[windows]\nsystems = []\n", "windows.systems"),
            ("[freebsd]\nsubdir = 'x'\n", "freebsd"),
            ("[sources]\nfile = []\n", "sources.file"),
            ("[sources.linux]\ninclude = []\n", "sources.linux.include"),
            ("[sources.libraries.part]\nlibs = []\n", "sources.libraries.part.libs"),
            ("[linux.commands]\nstep = []\n", "linux.commands.step"),
            ("[vendor.x]\ntag = 'v1'\n", "vendor.x.tag"),
            ("install-first = { port = 'x' }\n", "install-first.port"),
        ):
            for file, before in (("library.toml", good), ("versions/1.2.3/source.toml", own)):
                with self.subTest(key, file=file):
                    self.write(f"libraries/a/{file}", before + text)
                    self.refuses(f"libraries/a/{file}: unknown key `{key}`")
                    self.write(f"libraries/a/{file}", before)
        # Names of the library's own are no keys.
        self.write("libraries/a/library.toml", good + "[options]\nANY = 1\n[aliases]\nany = 'a::a'\n[linux.options]\n"
                   "OTHER = { unset = true }\n[find-variables]\nX = 1\n[sources.libraries.any]\nfiles = []\n")
        self.assertEqual(check.problems(self.root), [])

    def test_the_number_of_the_format(self):
        for text in ("2\n", "one\n", "1", ""):
            with self.subTest(text):
                self.write("FORMAT", text)
                self.refuses("FORMAT: must hold 1, the number of the index's format")

    def test_what_a_version_says(self):
        good = SOURCE.format("1.2.3", ZEROS)
        for text, expect in (
            (good.replace("1.2.3", "1.2.4"), "`version` is '1.2.4', but the folder is named '1.2.3'"),
            (good.replace("1.2.3", "v1.2"), "not a version: 'v1.2'"),
            (good.replace(ZEROS, "v1"), "versions/1.2.3/source.toml: `rev` is not a full commit"),
            (good.replace("rev", "url", 1), "`sha256` is not 64"),
            (good + "find = { unset = true }\n", "`find` is not set in library.toml"),
            (good + "breaks-at = 2\n", "`breaks-at` is the same for every version"),
        ):
            with self.subTest(expect):
                self.write("libraries/a/versions/1.2.3/source.toml", text)
                self.refuses(expect)

    def test_the_folder_of_a_library(self):
        self.write("libraries/a/versions/1.2.3/readme.md", "")
        self.refuses("libraries/a/versions/1.2.3: readme.md: not something")
        (self.root / "libraries/a/versions/1.2.3/readme.md").unlink()
        self.remove("libraries/a/example")
        self.refuses("versions/1.2.3: no example/")
        self.write("libraries/a/example/other.cpp", "")
        self.refuses("libraries/a/example: holds no main.cpp")
        self.write("libraries/a/example/main.cpp", "")
        self.write("libraries/a/example/example.toml", 'deps = "b"\n')
        self.refuses("example.toml: `deps`")
        (self.root / "libraries/a/example/example.toml").unlink()
        self.remove("libraries/a/versions")
        self.refuses("has no version")

    def test_a_version_without_its_file(self):
        self.write("libraries/a/versions/2.0/notes.md", "Of 2.0.\n")
        self.refuses("libraries/a/versions/2.0: holds no source.toml")
        self.remove("libraries/a/versions/2.0")
        self.write("libraries/a/versions/2.0", "")
        self.refuses("libraries/a/versions/2.0: not the folder of a version")

    def test_a_folder_with_a_dot_is_read_too(self):
        self.write("libraries/.DS_Store", "")
        self.assertEqual(check.problems(self.root), [])
        self.write("libraries/a/versions/.2.0/source.toml", SOURCE.format("2.0", ONES))
        self.refuses("the folder is named '.2.0'")
        self.remove("libraries/a/versions/.2.0")
        self.write("libraries/.d/library.toml", COMMON.format("d"))
        self.refuses("libraries/.d/library.toml: has no version")

    def test_a_name_in_other_letters(self):
        for path, right in (("library.toml", "Library.toml"), ("versions/1.2.3/source.toml", "Source.toml"),
                            ("versions", "Versions"), ("example", "Example"), ("example/main.cpp", "Main.cpp"),
                            ("notes.md", "Notes.md"), ("versions/1.2.3/notes.md", "NOTES.md"),
                            ("versions/1.2.3/patches", "Patches"), ("example/example.toml", "example.TOML")):
            with self.subTest(right):
                self.remove("libraries/a")
                shutil.copytree(self.root / "libraries/c", self.root / "libraries/a")
                self.write("libraries/a/library.toml", COMMON.format("a"))
                given = self.root / "libraries/a" / path
                if not given.exists():
                    self.write(f"libraries/a/{path}", "")
                given.rename(given.with_name(right))
                found = check.problems(self.root)
                self.assertTrue(any(f"{right}: must be named {given.name}" in problem for problem in found), msg=found)

    def test_a_symbolic_link(self):
        for path in ("libraries/d", "libraries/a/notes.md", "libraries/a/versions/2.0",
                     "libraries/a/versions/1.2.3/files/x/y", "libraries/a/example/data", "measured/installs.txt"):
            with self.subTest(path):
                link = self.root / path
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(self.root / "libraries/b")
                self.refuses(f"{path}: a symbolic link")
                link.unlink()
        (self.root / "libraries/a/example/data").symlink_to("nothing")
        self.refuses("libraries/a/example/data: a symbolic link")

    def test_a_source_on_the_machine(self):
        for url in ("https://example.org/a", "ssh://git@example.org/a", "git@example.org:a/b", "HTTP://example.org/a"):
            self.assertTrue(check.names_host(url), url)
        for url in ("file:///srv/a", "FILE:///srv/a", "/srv/a", "../a", "C:/a", "C:\\a", "a", "://a", "ext::sh -c x",
                    "file::https://example.org/a", "./a@b:c"):
            self.assertFalse(check.names_host(url), url)
        source = SOURCE.format("1.2.3", ZEROS)
        for text, expect in (
            (source + 'git = "file:///srv/a"\n', "`git` must name a host: `file:///srv/a`"),
            (source + '[vendor]\nx = { git = "/srv/x", rev = "r" }\n', "`vendor.x.git` must name a host"),
            (source + '[windows.vendor]\nx = { url = "../x.zip", sha256 = "h" }\n', "`windows.vendor.x.url` must name a host"),
        ):
            with self.subTest(expect):
                self.write("libraries/a/versions/1.2.3/source.toml", text)
                self.refuses(expect)

    def test_how_much_mud_reads(self):
        read = check.size_read(self.root)
        self.write("libraries/a/notes.md", "x" * 100)
        self.write("libraries/a/example/data", "x" * 100)
        self.assertEqual(check.size_read(self.root), read)
        with mock.patch.object(check, "LARGEST", read):
            self.assertEqual(check.problems(self.root), [])
            self.write("measured/installs.txt", "x")
            self.refuses(f"is {read + 1} bytes, more than {read}")
        self.write("libraries/a/versions/1.2.3/files/x/y", "x" * 10)
        self.assertEqual(check.size_read(self.root), read + 11)

    def test_a_patch_says_why(self):
        change = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        for text, expect in (
            (change, "does not begin with a line that says why"),
            ("Fixes the build.\n\n" + change, "Upstream"),
            ("Upstream: https://example.org/1\n\n" + change, "says why"),
            ("Fixes the build.\nUpstream: https://example.org/1\n", "holds no change"),
            ("x\nUpstream: y\n\ndiff --git a/x b/x\nnew file mode 120000\n" + change, "`new file mode 120000`"),
            ("x\nUpstream: y\n\ndiff --git a/x b/x\nold mode 100644\nnew mode 0120000\n" + change, "`new mode 0120000`"),
            ("x\nUpstream: y\n\ndiff --git a/x b/x\nindex 1..2 120000\n" + change, "`index 1..2 120000`"),
        ):
            with self.subTest(expect):
                self.write("libraries/a/versions/1.2.3/patches/a.patch", text)
                self.refuses(expect)
        self.write("libraries/a/versions/1.2.3/patches/a.patch",
                   "Fixes the build.\nUpstream: https://example.org/1\n\n" + change)
        self.assertEqual(check.problems(self.root), [])

    def test_links_of_a_note(self):
        self.write("libraries/a/notes.md", "[x](../b) [x](#y) [x](https://example.org/../x) [x](library.toml)\n")
        self.assertEqual(check.problems(self.root), [])
        for link in ("../d", "../../../x", "b.toml#y"):
            with self.subTest(link):
                self.write("libraries/a/notes.md", f"[x]({link})\n")
                self.refuses(f"`{link}` leads to nothing")


class Runner(Tree):
    def test_a_workspace_with_read_only_sources_is_removed(self):
        self.write("work/mud-home/src/a/include/a.h", "")
        outside = self.root / "libraries" / "a"
        (self.root / "work/mud-home/src/a/link").symlink_to(outside)
        for path in ("include/a.h", "include", "."):
            (self.root / "work/mud-home/src/a" / path).chmod(0o444 if path.endswith(".h") else 0o555)
        corpus.remove_tree(self.root / "work")
        self.assertFalse((self.root / "work").exists())
        self.assertTrue((outside / "library.toml").is_file())

    def test_an_example_that_names_its_library_is_built_as_it_says(self):
        self.write("project/mud.toml", '[dependencies]\na = { find-variables = { A_HEADERS = true } }\n')
        version = library.Version(self.root, "1.0", {"name": "a"}, {}, "", "", None)
        self.assertTrue(corpus.lists_newest(self.root / "project", version, "a"))
        self.assertFalse(corpus.lists_newest(self.root / "project", version, "a@0.9"))
        self.assertFalse(corpus.lists_newest(self.root, version, "a"))


class Errors(unittest.TestCase):
    def test_the_line_that_says_why_a_build_failed(self):
        last = "error: building `corpus-nng` failed\n"
        for said, expected in (
            ("/t/nng/src/main.cpp:2:10: fatal error: nng/pair.h: No such file or directory\n",
             "main.cpp:2:10: fatal error: nng/pair.h: No such file or directory"),
            ("C:\\mc\\nng\\src\\main.cpp(2): fatal error C1083: Cannot open include file: 'nng/pair.h'\n",
             "main.cpp(2): fatal error C1083: Cannot open include file: 'nng/pair.h'"),
            ("/usr/bin/ld: main.cpp:(.text+0x1): undefined reference to `nng_close'\n", "undefined reference to `nng_close'"),
            ("main.cpp.obj : error LNK2019: unresolved external symbol nng_close\n",
             "error LNK2019: unresolved external symbol nng_close"),
            ("[1/2] Building\n", last.strip()),
        ):
            with self.subTest(said):
                self.assertEqual(corpus.extract_error_lines(said + last, "")[0], expected)
                self.assertEqual(corpus.extract_error_lines(last, said)[0], expected)
        # An error of mud that says why stands as it is.
        self.assertEqual(corpus.extract_error_lines("error: no target\n", "main.c:1:1: error: x\n")[0], "error: no target")


class New(Tree):
    def make(self, *args):
        with mock.patch.object(new, "ROOT", self.root), mock.patch.object(new, "commit_of", lambda url, tag: ONES), \
                mock.patch.object(sys, "argv", ["new.py", *args]), mock.patch("builtins.print"):
            return new.main()

    def test_the_version_of_a_tag(self):
        for tag, version in (("v1.2.3", "1.2.3"), ("curl-8_24_0", "8.24.0"), ("bzip2-1.0.8", "1.0.8"),
                             ("v1.0-rc2", "1.0-rc2"), ("1.1.1w", "1.1.1w"), ("Version-3-0-0-release", "3.0.0")):
            self.assertEqual(new.version_of(tag), version)

    def test_a_library(self):
        self.make("https://example.org/New_Lib.git", "v2.0")
        folder = self.root / "libraries" / "new_lib"
        self.assertEqual((folder / "versions/2.0/source.toml").read_text(), SOURCE.format("2.0", ONES).replace(
            "rev", 'tag = "v2.0"\nrev'))
        # What is left to fill in is asked for.
        found = check.problems(self.root)
        self.assertEqual([problem.split(": ", 1)[1] for problem in found],
                         ["has no `description`", "has no `licence`", "has no `categories`"])

    def test_a_version_of_one_that_is_here(self):
        self.make("https://example.org/a/", "v2.0")
        self.assertEqual(library.load_index(self.root)["a"].newest.version, "2.0")
        self.assertEqual(check.problems(self.root), [])
        with self.assertRaisesRegex(SystemExit, "a has version 2.0 already"):
            self.make("https://example.org/a", "2.0")


class Modules(unittest.TestCase):
    ENTRIES = [
        {"name": "glew", "unresolved_requires": ["lib/pkgconfig/glew.pc requires glu"]},
        {"name": "grpc", "unresolved_requires": ["lib/pkgconfig/grpc++.pc requires openssl", "lib/pkgconfig/grpc.pc requires openssl"]},
        {"name": "zlib", "unresolved_requires": []},
    ]

    def test_a_module_that_is_not_there(self):
        self.assertEqual(corpus.missing_modules(self.ENTRIES, "grpc"),
                         ["grpc++.pc, grpc.pc require `openssl`, a pkg-config module that nothing in the build has"])
        # That of another library is its own row's.
        self.assertEqual(corpus.missing_modules(self.ENTRIES, "zlib"), [])

    def test_it_is_a_failure(self):
        text, good = plan.result_cell({"result": "fail", "failed_stage": corpus.PC_STAGE, "seconds": 1,
                                       "error_line": corpus.missing_modules(self.ENTRIES, "glew")[0]})
        self.assertFalse(good)
        self.assertTrue(text.startswith("**builds and runs, but glew.pc requires `glu`"))


class Plan(Tree):
    def setUp(self):
        super().setUp()
        measured = {name: {"1.2.3": {system: {"result": "pass", "seconds": 10, "deps": deps}
                                     for system in plan.SYSTEMS}}
                    for name, deps in (("a", []), ("b", ["a"]), ("c", ["b"]))}
        self.status = {"runs": {}, "libraries": measured}
        self.write("tools/corpus.py", "")
        self.write("measured/results.json", json.dumps(self.status))
        patch = mock.patch.object(plan, "ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)
        self.git("init", "-q")
        self.commit()

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=self.root, check=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def after(self, what=None):
        """What `what`, plan.changed by default, says of the changes made since the last commit."""
        self.commit()
        base = plan.git("rev-parse", "HEAD~1", cwd=self.root).stdout.strip()
        with mock.patch.object(plan, "git", lambda *a, cwd=self.root, check=True: subprocess.run(
                ["git", *a], cwd=cwd, capture_output=True, text=True, check=check)):
            return (what or plan.changed)(base)

    def test_what_a_change_is_to(self):
        source = SOURCE.format("1.2.3", ONES)
        for path, text, expect in (
            ("libraries/a/library.toml", "# a comment\n" + COMMON.format("a"), (set(), set(), False)),
            ("libraries/a/library.toml", COMMON.format("a").replace("MIT", "Zlib"), (set(), set(), False)),
            ("libraries/a/versions/1.2.3/source.toml", source, ({"a@1.2.3"}, set(), False)),
            ("libraries/a/versions/1.2.3/patches/a.patch", "x", ({"a@1.2.3"}, set(), False)),
            ("libraries/a/versions/2.0/source.toml", SOURCE.format("2.0", ONES), ({"a@2.0"}, set(), False)),
            ("libraries/a/library.toml", COMMON.format("a") + 'targets = ["a"]\n', ({"a@1.2.3", "a@2.0"}, set(), False)),
            ("libraries/a/versions/2.0/example/main.cpp", "int main() { return 0; }\n", ({"a@2.0"}, set(), False)),
            ("libraries/a/example/helper.h", "\n", ({"a@1.2.3"}, set(), False)),
            ("libraries/c/example/example.toml", 'target = "c::c"\n', (set(), set(), False)),
            ("libraries/c/example/example.toml", 'deps = ["a"]\n', ({"c@1.2.3"}, set(), False)),
            ("libraries/a/notes.md", "A note.\n", (set(), set(), False)),
            ("tools/corpus.py", "# other\n", (set(), set(), True)),
        ):
            with self.subTest(path=path, text=text):
                self.write(path, text)
                self.assertEqual(self.after(), expect)
        self.remove("libraries/a/versions/1.2.3")
        self.assertEqual(self.after(), (set(), {"a@1.2.3"}, False))

    def plan_of(self, base):
        out = self.root / "plan.json"
        with mock.patch.object(plan, "check_pin", lambda entry: (True, "pinned")), \
                mock.patch("builtins.print"):
            plan.plan_change(argparse.Namespace(base=base, out=out))
        return json.loads(out.read_text())

    def test_a_new_version_is_built_with_what_uses_the_library(self):
        self.write("libraries/a/versions/2.0/source.toml", SOURCE.format("2.0", ONES))
        found = self.after(self.plan_of)
        self.assertEqual({name: row["why"] for name, row in found["entries"].items()}, {"a": "changed", "b": "uses a"})
        # An older one is used by nobody who does not ask for it.
        self.write("libraries/a/versions/1.0/source.toml", SOURCE.format("1.0", ONES))
        self.assertEqual(list(self.after(self.plan_of)["entries"]), ["a@1.0"])

    def test_a_withdrawn_version_is_not_built(self):
        self.write("libraries/a/versions/2.0/source.toml", SOURCE.format("2.0", ONES) + 'withdrawn = "it breaks"\n')
        self.assertEqual(self.after(self.plan_of)["entries"]["a@2.0"],
                         {"why": "withdrawn", "pin_ok": True, "pin": "pinned", "example": True, "systems": []})

    def test_a_removed_version_is_said(self):
        self.write("libraries/a/versions/2.0/source.toml", SOURCE.format("2.0", ONES))
        self.commit()
        self.remove("libraries/a/versions/1.2.3")
        self.assertEqual(self.after(self.plan_of)["removed"], ["a@1.2.3"])

    def test_a_change_to_everything_builds_a_sample(self):
        self.write("libraries/stb/library.toml", COMMON.format("stb"))
        self.write("libraries/stb/versions/1/source.toml", SOURCE.format("1", ZEROS))
        self.write("libraries/stb/example/main.cpp", "")
        with mock.patch.object(plan, "MOST_CHANGED", 0):
            found = self.after(self.plan_of)
        self.assertEqual((found["whole"], list(found["entries"])), (["stb"], ["stb"]))

    def test_dependents(self):
        def measured():
            return plan.Measured(self.status, corpus.load_packages(self.root), "linux")
        self.assertEqual(measured().dependents({"a"}), (["b"], {}))
        self.assertEqual(measured().dependents({"c"}), ([], {}))
        b = self.status["libraries"]["b"]["1.2.3"]
        b["linux"]["seconds"] = plan.DEPENDENTS_SECONDS + 1
        self.assertEqual(measured().dependents({"a"}), ([], {"b": plan.LONG}))
        # One that failed before says nothing about the change, but the result has to name it. What it
        # needs is what it needed elsewhere.
        b["linux"] = {"result": "fail", "reason": "no `x`", "seconds": 1}
        self.assertEqual(measured().dependents({"a"}), ([], {"b": "failed there last time: no `x`"}))
        del b["linux"]
        self.assertEqual(measured().dependents({"a"}), ([], {"b": plan.NEVER}))
        self.write("libraries/b/versions/1.0/source.toml", SOURCE.format("1.0", ONES) + 'deps = ["a"]\n')
        self.write("libraries/b/versions/0.9/source.toml", SOURCE.format("0.9", ONES) + 'deps = ["a"]\nwithdrawn = "x"\n')
        self.assertEqual(measured().dependents({"a"})[1], {"b": plan.NEVER, "b@1.0": plan.OLDER})

    def report_of(self, planned, results=()):
        folder = self.root / "results"
        for system in plan.SYSTEMS:
            self.write(f"results/results-{system}-1/results.json", json.dumps({"libraries": [
                {"name": name, "result": "pass", "seconds": 1} for name in results]}))
        self.write("plan.json", json.dumps(planned))
        with mock.patch("builtins.print") as said:
            code = plan.report(argparse.Namespace(plan=self.root / "plan.json", results=folder))
        return code, said.call_args.args[0]

    def test_the_result_names_what_was_not_built(self):
        for system in ("windows", "macos"):
            self.status["libraries"]["b"]["1.2.3"][system] = {"result": "fail", "reason": "a | b", "seconds": 1}
        self.write("measured/results.json", json.dumps(self.status))
        self.commit()
        self.write("libraries/a/versions/1.2.3/source.toml", SOURCE.format("1.2.3", ONES))
        code, text = self.report_of(self.after(self.plan_of), ("a", "b"))
        self.assertEqual(code, 0)
        self.assertIn("| b | uses a | - | builds and runs, 1 s | not built | not built |", text)
        self.assertIn("| b | macOS | failed there last time: a \\| b |", text)
        self.assertNotIn("| b | Linux |", text)

    def test_what_a_change_is_to_is_built_whatever_happened_before(self):
        for system in plan.SYSTEMS:
            self.status["libraries"]["b"]["1.2.3"][system] = {"result": "fail", "seconds": 1}
        self.write("measured/results.json", json.dumps(self.status))
        self.commit()
        self.write("libraries/b/versions/1.2.3/source.toml", SOURCE.format("1.2.3", ONES))
        found = self.after(self.plan_of)
        self.assertEqual(found["entries"]["b"]["systems"], list(plan.SYSTEMS))
        # Without a result it is not green.
        self.assertEqual(self.report_of(found)[0], 1)

    def test_a_program_is_built_on_old_systems_with_what_needs_it(self):
        self.write("libraries/b/library.toml", COMMON.format("b") + 'build = "meson"\n')
        self.write("libraries/c/library.toml", COMMON.format("c") + 'build = "autotools"\n[commands]\ntools = ["a", "sh"]\n')
        for name in ("meson", "dxc"):
            self.write(f"libraries/{name}/library.toml", COMMON.format(name))
            self.write(f"libraries/{name}/versions/1/source.toml", SOURCE.format("1", ZEROS))
            self.write(f"libraries/{name}/example/main.cpp", "")
        self.commit()

        def old(name):
            self.write(f"libraries/{name}/example/main.cpp", f"int main() {{}} // {len(list(self.root.rglob('*')))} {name}\n")
            return self.after(self.plan_of)["old_systems"]

        everywhere = list(plan.OLD_SYSTEMS)
        self.assertEqual(old("meson"), {system: ["b", "meson"] for system in everywhere})
        self.assertEqual(old("a"), {system: ["a", "c"] for system in everywhere})
        self.assertEqual(old("c"), {system: ["c"] for system in everywhere})
        self.assertEqual(old("dxc"), {system: ["dxc"] for system in everywhere if system != plan.OLD_COMPILER})
        # A change to the check itself.
        self.write("tools/corpus.py", "# other\n")
        self.assertEqual(self.after(self.plan_of)["old_systems"]["rocky"], ["a", "b", "c", "meson"])
        # And one to none of them.
        self.write("libraries/a/notes.md", "A note.\n")
        self.assertEqual(self.after(self.plan_of)["old_systems"], {})

    def test_the_jobs(self):
        rows = json.loads(plan.matrix({"linux": ["a", "b", "c"], "macos": []}, {"linux": 2, "macos": 1}))["include"]
        self.assertEqual([row["system"] for row in rows], ["linux"])
        self.assertEqual([job["shard"] for job in rows[0]["jobs"]], ["1/2", "2/2"])
        self.assertEqual(plan.matrix({"linux": []}, {"linux": 1}), "")


if __name__ == "__main__":
    unittest.main()
