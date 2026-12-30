#!/usr/bin/env python3
"""Builds libraries of the index on the oldest Linux systems that mud supports, in containers.

  tools/old_systems.py --mudskipper <folder> --muds <folder> --only meson,pixman --out <folder> <system>...

A program that a build runs may need more than an old system has: a newer Python, say. A mud that is
already installed takes such a program from the index by itself, so it is tried here with each mud
below --muds, as <name>/mud. For each library: a new project with its example, `mud add` and `mud run`,
on a machine with what mud's documents say to install. What mud asks for on the way is installed. A
library whose recipe runs a program of the index has to take that one.

The systems, and how a machine is driven, are those of tests/distributions in mud's own repository,
of which --mudskipper is a copy. Needs Docker; .github/workflows/build.yml is where it runs."""

from __future__ import annotations

import argparse
import shlex
import sys
import tempfile
from pathlib import Path

import corpus
import library

ROOT = Path(__file__).resolve().parent.parent


# A compiler without C++20 gets a project for C++17: `mud new` writes 20.
CPP17 = ("{ echo 'int main() {}' | c++ -std=c++20 -fsyntax-only -x c++ - 2> /dev/null || "
         "sed -i -e '/^cpp = /d' -e 's/^\\[package\\]$/&\\ncpp = 17/' mud.toml; }")


def recipe_tools(entry: dict) -> set[str]:
    """The programs that the recipe of an entry runs on Linux."""
    here = entry.get("linux", {})
    commands = {**entry.get("commands", {}), **here.get("commands", {})}
    return {*commands.get("tools", ()), *(("meson",) if here.get("build", entry.get("build")) == "meson" else ())}


def script(mud: str, name: str, version: library.Version, project: Path) -> str:
    """What builds the example of a library, once it is written to `project`."""
    corpus.create_scratch_project(project, version.example)
    lines = ["cd \"$(mktemp -d)\"", f"cp -R /projects/{name}/. ."]
    if not (project / "mud.toml").exists():
        lines.append(f"{mud} init --name {corpus.safe_package_name(name)}")
    lines.append(CPP17)
    if not corpus.lists_newest(project, version, name):
        wanted = [name, *library.example_settings(version.example).get("deps", [])]
        lines.append(f"{mud} add {shlex.join(wanted)}")
    return " && ".join([*lines, f"{mud} run"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mudskipper", type=Path, required=True)
    parser.add_argument("--muds", type=Path, required=True)
    parser.add_argument("--only", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--index", type=Path, default=ROOT)
    parser.add_argument("systems", nargs="+")
    args = parser.parse_args()

    sys.path.insert(0, str(args.mudskipper.resolve() / "tests" / "distributions"))
    import later
    import run

    index = args.index.resolve()
    packages = corpus.load_packages(index)
    muds = args.muds.resolve()
    projects = Path(tempfile.mkdtemp())
    projects.chmod(0o755)

    class Old(run.Machine):
        def docker(self, *given, timeout=0):
            return super().docker(*given, timeout=5 * 3600)  # a large program takes hours

        def play(self):
            system = self.system
            code, out = self.docker("run", "-d", "--name", self.box, "-v", f"{index}:/index:ro", "-v", f"{muds}:/muds:ro",
                                    "-v", f"{projects}:/projects:ro", system.image, "sleep", "20000")
            if code:
                self.note("start the container", False, out.strip()[-200:])
                return
            self.run("mkdir -p /home/user && chown 1000:1000 /home/user", root=True)
            names = sorted(folder.name for folder in muds.iterdir())
            lines = [run.documented(system.row)] if system.row else [system.setup]
            if not system.row:  # mud's own advice, where the documents name no command
                said = self.run(f"/muds/{names[0]}/mud doctor")[1]
                lines += [line.strip() for line in run.ADVICE.findall(said)]
            for line in lines:
                if not self.step(f"what is documented: {line[:60]}", line, root=True)[0]:
                    return
            self.run("cat /etc/os-release | head -4; cc --version | head -1; python3 --version; meson --version")
            for mud in names:
                for name in args.only.split(","):
                    first = packages[name].about.get("install-first", {})
                    for manager in ("apt", "dnf", "yum"):  # yum's packages have the names of dnf's
                        needed = first.get("dnf" if manager == "yum" else manager)
                        if needed and f"{manager} " in lines[-1]:
                            self.run(f"sudo {manager} install {needed}", root=True)
                    taken = sorted(recipe_tools(packages[name].entry) & packages.keys())
                    self.step(f"mud {mud}: {name}" + (f" with {', '.join(taken)}" if taken else ""),
                              script(f"/muds/{mud}/mud", name, packages[name], projects / name),
                              "(?s)" + "".join(f"(?=.*Using {tool} [^ ]+ from the index)" for tool in taken), follow=True,
                              env={"MUD_HOME": f"/home/user/of-{mud}", "MUD_REGISTRY": "/index"})

    run.SYSTEMS.update(later.RELEASES)
    run.Machine = Old
    sys.argv = [sys.argv[0], "--out", str(args.out), *args.systems]
    return run.main()


if __name__ == "__main__":
    sys.exit(main())
