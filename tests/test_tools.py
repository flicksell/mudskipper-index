"""What tools/check.py refuses, and what tools/plan.py finds to build in a change."""

import json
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
import plan  # noqa: E402

ENTRY = 'name = "{0}"\nversion = "1.2.3"\ngit = "https://example.org/{0}"\nrev = "{1}"\n'
NOTE = "---\ndescription: A library\nlicence: MIT\ncategories: Math, Web\n---\n"


class Tree(unittest.TestCase):
    """An index of three libraries: b uses a, and c uses b."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for name in "abc":
            self.write(f"registry/{name}.toml", ENTRY.format(name, "0" * 40))
            self.write(f"notes/{name}.md", NOTE)
        self.write("consumers/a.cpp", "int main() {}\n")
        self.write("consumers/consumers.toml", '[consumers.b]\nincludes = ["<b.h>"]\n[consumers.c]\nincludes = ["<c.h>"]\n')
        self.write("registry/installs.txt", "# header\na 1.2.3 include=a.h\n")

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")


class Check(Tree):
    def refuses(self, expect):
        found = check.problems(self.root)
        self.assertEqual(len(found), 1, msg=found)
        self.assertIn(expect, found[0])

    def test_an_index_with_nothing_wrong(self):
        self.assertEqual(check.problems(self.root), [])

    def test_an_entry(self):
        good = ENTRY.format("a", "0" * 40)
        for text, expect in (
            (good.replace('"a"', '"b"', 1), "`name` is 'b'"),
            (good.replace("0" * 40, "v1"), "not a full commit"),
            (good.replace("1.2.3", "1.2-rc1"), "one to four numbers"),
            (good + 'url = "https://example.org/a.zip"\n', "either `git`"),
            (good + "x\n", "does not parse"),
            (good + "x = [\n" + "  1,\n" * 40 + "]\n", "46 lines, more than 40"),
            ("# Long because: it is not\n" + good, "need no"),
        ):
            with self.subTest(expect):
                self.write("registry/installs.txt", "")
                self.write("registry/a.toml", text)
                self.refuses(expect)
        self.write("registry/a.toml", "# Long because: of its files\n" + good + "x = [\n" + "  1,\n" * 40 + "]\n")
        self.assertEqual(check.problems(self.root), [])

    def test_a_note(self):
        for text, expect in (
            (NOTE.replace("licence: MIT\n", ""), "no `licence`"),
            (NOTE.replace("Math", "Maths"), "no category `Maths`"),
            (NOTE.replace("Math, Web", "Math, Web, Audio, Images"), "more than three"),
            (NOTE.replace("A library", "A" * 96), "longer than 95"),
            ("A library\n", "does not begin"),
            (NOTE + "[x](../docs/x.md)\n", "`../docs/x.md` leads to no file"),
            (NOTE + "[x](../../b.toml)\n", "`../../b.toml` leads to no file"),
            (NOTE + "[x](d.toml#y)\n", "`d.toml#y` leads to no file"),
        ):
            with self.subTest(expect):
                self.write("notes/a.md", text)
                self.refuses(expect)

    def test_links_of_a_note(self):
        self.write("notes/a.md", NOTE + "[x](b.toml) [x](#y) [x](https://example.org/../x) [x](../notes/b.md)\n")
        self.assertEqual(check.problems(self.root), [])

    def test_what_is_missing_or_left_over(self):
        for path, expect in (("notes/a.md", "no note"), ("consumers/a.cpp", "no program")):
            with self.subTest(expect):
                kept = (self.root / path).read_text(encoding="utf-8")
                (self.root / path).unlink()
                self.refuses(expect)
                self.write(path, kept)
        for path in ("notes/d.md", "consumers/d.cpp"):
            with self.subTest(path):
                self.write(path, "")
                self.refuses("`d` is no entry")
                (self.root / path).unlink()

    def test_a_row_of_another_version(self):
        self.write("registry/installs.txt", "a 1.2.2 include=a.h\n")
        self.refuses("a 1.2.2, but the entry is 1.2.3")


class Plan(Tree):
    def setUp(self):
        super().setUp()
        measured = {name: {"1.2.3": {system: {"result": "pass", "seconds": 10, "deps": deps}
                                     for system in plan.SYSTEMS}}
                    for name, deps in (("a", []), ("b", ["a"]), ("c", ["b"]))}
        self.status = {"runs": {}, "libraries": measured}
        self.write("tools/corpus.py", "")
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

    def changed(self):
        self.commit()
        return plan.git("rev-parse", "HEAD~1", cwd=self.root).stdout.strip()

    def after(self):
        base = self.changed()
        with mock.patch.object(plan, "git", lambda *a, cwd=self.root, check=True: subprocess.run(
                ["git", *a], cwd=cwd, capture_output=True, text=True, check=check)):
            return plan.changed(base)

    def test_what_a_change_is_to(self):
        entry = ENTRY.format("a", "0" * 40)
        for path, text, expect in (
            ("registry/a.toml", "# a comment\n" + entry, (set(), set(), False)),
            ("registry/a.toml", ENTRY.format("a", "1" * 40), ({"a"}, set(), False)),
            ("consumers/a.cpp", "int main() { return 0; }\n", ({"a"}, set(), False)),
            ("consumers/consumers.toml", '[consumers.b]\nincludes = ["<b.h>"]\n[consumers.c]\nincludes = ["<c.hpp>"]\n',
             ({"c"}, set(), False)),
            ("notes/a.md", NOTE + "\n", (set(), set(), False)),
            ("tools/corpus.py", "# other\n", (set(), set(), True)),
        ):
            with self.subTest(path=path):
                self.write(path, text)
                self.assertEqual(self.after(), expect)
        (self.root / "registry/b.toml").unlink()
        self.assertEqual(self.after(), (set(), {"b"}, False))

    def test_dependents(self):
        measured = plan.Measured(self.status, plan.load_entries(), "linux")
        self.assertEqual(measured.dependents({"a"}), (["b"], []))
        self.assertEqual(measured.dependents({"c"}), ([], []))
        self.status["libraries"]["b"]["1.2.3"]["linux"]["seconds"] = plan.DEPENDENTS_SECONDS + 1
        measured = plan.Measured(self.status, plan.load_entries(), "linux")
        self.assertEqual(measured.dependents({"a"}), ([], ["b"]))
        # One that failed before says nothing about the change.
        self.status["libraries"]["b"]["1.2.3"]["linux"]["result"] = "fail"
        measured = plan.Measured(self.status, plan.load_entries(), "linux")
        self.assertEqual(measured.dependents({"a"}), ([], []))

    def test_the_jobs(self):
        rows = json.loads(plan.matrix({"linux": ["a", "b", "c"], "macos": []}, {"linux": 2, "macos": 1}))["include"]
        self.assertEqual([row["system"] for row in rows], ["linux"])
        self.assertEqual([job["shard"] for job in rows[0]["jobs"]], ["1/2", "2/2"])
        self.assertEqual(plan.matrix({"linux": []}, {"linux": 1}), "")


if __name__ == "__main__":
    unittest.main()
