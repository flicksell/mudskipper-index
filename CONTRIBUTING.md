# Contributing

You can add a library you wrote or one you use, or a version of a library that is here. Each library is a folder:

```
libraries/<name>/
  library.toml          what is true of every version
  versions/<version>/
    source.toml         where this version comes from, and what is different in it
  example/main.cpp      a program that uses the library and returns 0
  notes.md              optional: what a user of the library should know
```

The checks build it on Linux, Windows and macOS, so you can open a pull request without having `mud` or all three systems.

## Add a library

The library is [tinyxml2](https://github.com/leethomason/tinyxml2), which has a CMake build.

### 1. Write the files

A script makes the folder from the repository and the tag of a release:

```sh
python3 tools/new.py https://github.com/leethomason/tinyxml2 11.0.0
```

It writes `libraries/tinyxml2/versions/11.0.0/source.toml`, which is done:

```toml
version = "11.0.0"
tag = "11.0.0"
rev = "9148bdf719e997d1f474be6bcc7943881046dba1"
```

and `libraries/tinyxml2/library.toml`, whose empty lines are yours to fill:

```toml
name = "tinyxml2"
description = "XML parser and writer in two C++ files"
licence = "Zlib"
categories = ["Serialization"]
git = "https://github.com/leethomason/tinyxml2"
```

Start with no settings. `mud` builds static libraries and switches off a library's tests, examples and documentation by itself.

### 2. Write the example

`libraries/tinyxml2/example/main.cpp`, or `main.c`:

```cpp
#include <tinyxml2.h>

int main() {
    tinyxml2::XMLDocument document;
    return document.Parse("<a/>") == tinyxml2::XML_SUCCESS ? 0 : 1;
}
```

Call a function that is compiled into the library, not only one from a header, so that the program proves the link. It must not open a window, use the network, or wait for input.

### 3. Try it

The first command needs Python 3.11 or newer. The second also needs [`mud`](https://github.com/flicksell/mudskipper#install), and builds the library on your machine:

```sh
python3 tools/check.py
python3 tools/corpus.py --mud mud --only tinyxml2 --out out
```

When the build fails, the message says what is missing, and `out/logs/` has the whole output. [Settings](#settings) lists what a library can say about it.

### 4. Open a pull request

The checks start by themselves. The run called **Build** ends in a table with a row for your library:

| Library | Why | Source | Linux | Windows | macOS |
|---|---|---|---|---|---|
| tinyxml2 | changed | tag `11.0.0` | builds and runs, 2 s | builds and runs, 5 s | builds and runs, 3 s |

Once the pull request is merged, `mud add tinyxml2` works for everyone. No release of `mud` is needed.

## Add a version

A version that builds as the others do is one file of three lines. The same script writes it when the library is here already:

```sh
python3 tools/new.py https://github.com/leethomason/tinyxml2 11.1.0
```

- **Leave the older versions.** Somebody has pinned them. A pull request that removes one fails its check.
- **Read `library.toml` and the notes again.** A default, a dependency or the licence may have changed. What changed for good goes into `library.toml`, and what the older versions still need into theirs.
- **`mud add` takes the newest version** as soon as the pull request is merged. Libraries that use this one are built with it on the pull request.
- **`mud update` stops before a [breaking release](#breaking-releases).** It says that there is one, and takes it for those who name it.

What is different in one version goes into its `source.toml`, which is laid over `library.toml` key by key. A table is merged, anything else takes the place of what is there, and `{ unset = true }` removes it:

```toml
version = "1.9.0"
tag = "v1.9.0"
rev = "8c5e1d2b3a49687f0e1d2c3b4a5968778695a4b3"
targets = ["foo::foo"]
options = { FOO_IDN = { unset = true }, FOO_OLD_TLS = false }
```

A version may also have an `example/` of its own, in place of the library's, and a `notes.md` that is shown after the library's.

The new releases of most libraries [come by themselves](#new-releases).

### A version nobody should use

```toml
withdrawn = "writes past the end of its buffer: https://example.com/greet/issues/68"
```

This line in its `source.toml` keeps it from anyone new. Who has pinned it still builds, and is told the reason once. Write it for them: what is wrong, and where to read more. A withdrawn version is not built any more.

A library that begins to count anew, from `20190702` to `1.0`, needs it too, since 20190702 is the higher number. Say then that nothing is wrong: `withdrawn = "nothing is wrong with it: the library counts from 1.0 since, which mud cannot compare with this number"`.

## New releases

The **Releases** workflow looks once a day where each library comes from. A release that is newer than the newest version here gets a branch, `update/<library>-<version>`, which adds the `source.toml` of that version and nothing else. The library, and those that depend on it, are then built on the three systems with the settings as they are.

The issue [**New versions waiting**](https://github.com/flicksell/mudskipper-index/issues?q=is%3Aissue+is%3Aopen+in%3Atitle+%22New+versions+waiting%22) lists them all, with the result on each system:

- **Ready to merge**: it builds everywhere. A maintainer opens its pull request with the link in its row, reads and merges it.
- **Breaking releases**: code written for the newest version here may not work with it, whether it builds or not. Look at what else in the index uses the library before you merge one.
- **Settings need a change**: it fails somewhere, and the row says how. This is the list to take work from.
- **No result on every system**: nothing failed, but there was no machine for a system or its job was cut off. The next run starts what is missing again, three times at most.

To take one, make a branch from the one in the list, change what the build says is wrong, and open a pull request of your own. A maintainer can push to the branch itself, which the next run builds again.

### What counts as a release

- **A tag written as the last one was.** Beside `v1.2.3` that is `v1.3.0`, but neither `v1.3.0-rc1` nor `docs-1.3.0`. When a library begins to write its tags in another way, only the release that GitHub shows as its latest is found, as `1.3.0` or `v1.3.0`.
- **Not a pre-release**, by its tag or because the library's release page says so.
- **Higher than the newest version here**, by the order `mud` has for versions.
- **From the line the index is on**, the versions with the same first number, unless it is the library's latest release.
- **For an archive**, the same address with the new version in it. The release waits until the archive is there. When no repository is known whose tags hold the version, the server is asked which files lie beside the archive: next to `readline-8.3.tar.gz` that is `readline-8.4.tar.gz`.
- **For a tag that is a date**, what the index makes of it: `jan2027` is 2027.1.
- **For libraries that are released together**, a version that each of them has. The modules of Qt fit together at one version only, so one branch, `update/qt-<version>`, adds it to all of them, and the check refuses a change that moves some of them alone. So do the libraries whose tag is one of the Vulkan SDK, `vulkan-sdk-<version>`, on `update/vulkan-headers-<version>`.

One version of a library waits at a time. A newer release takes the place of the one before, whose branch is deleted, unless somebody has pushed to it. A branch that is merged is deleted too. A run takes on at most five releases, those that have been out the longest first.

**A release that should not come in**: open its pull request and close it. The branch is deleted, and it does not come back. The next release does.

### Breaking releases

`mud` reads a version as most libraries mean it: a new first number may break code that uses the library, and so may a new second number while the first is 0. So 12.0.0 is a breaking release after 11.2.0, and 0.72.0 after 0.71.0, but 12.2.1 is none after 12.0.0. A version that is a date, such as `2026.12.8` or `20190702`, says nothing about it and counts as none.

A library that this is wrong for says it in `library.toml`, with a comment that says how it is known: `breaks-at = 2` when the second number breaks too. A release then needs no line of its own.

`mud update` moves nobody across one unless they name the version. mud 0.1.0 does not stop: it takes the newest version there is, and says so when the first number rises.

### What is not watched

The issue ends with a list of the libraries that the workflow cannot watch, and why. Their new versions are added [by hand](#add-a-version):

- **A library without releases**, whose version is the date of a commit.
- **A commit without a tag.** Nothing says then how upstream writes the tag of the next release.
- **An archive from a server that is not GitHub** and does not list its files, when nothing says where the library is developed. `repositories` in its `library.toml` with the address of its git repository is enough, when the tags there hold the version.

## Names

- **`name`** is what people type after `mud add`: the name they know the library by, in lower-case letters, digits and `_ . + -`.
- **`title`** is what they are shown in its place, any text: `Qt 6 Base`. Leave it out when it would be the name again.
- **`version`** is upstream's, without what surrounds it: `37.0` for the tag `v37.0`, `8.24.0` for `curl-8_24_0`, the date of the commit (`2026.12.8`) for a library without releases. One to four numbers, then a letter (`1.1.1w`) or a pre-release (`2.0.0-rc1`) when upstream has one.

What the files say counts, and nothing reads a name from a folder. So that people find things, a folder is named after the library or the version in it, which the check holds you to.

## Settings

These are the keys most libraries use in `library.toml`:

| Key | What it says |
|---|---|
| `description` | What the library is, in at most 95 characters. No praise |
| `licence` | The [SPDX expression](https://spdx.org/licenses/), from its source |
| `categories` | One to three, the best fitting first: Audio, Compression, Concurrency, Cryptography, Databases, Game development, Graphics, Images, Logging, Math, Networking, Scripting, Serialization, Testing, Text and formats, User interface, Utilities, Web |
| `homepage`, `documentation` | Addresses |
| `install-first` | What to install on the machine first, when the build needs it: `{ apt = "uuid-dev", dnf = "libuuid-devel" }`. Also `pacman`, `brew`, `winget`, `pip` |
| `git` | The repository. A library that comes as an archive has `url` and `sha256` in each `source.toml` instead |
| `repositories` | Other addresses of the same library, such as mirrors and old homes |
| `find` | Other names that projects use for it in `find_package` |
| `options` | CMake options of the library: `options = { PNG_SHARED = false }` |
| `targets` | The targets to link, when the library exports several and none is named after it |
| `subdir` | The folder of its `CMakeLists.txt`, when that is not the top one |
| `deps` | Libraries of the index it needs and does not ask for with `find_package` |
| `breaks-at` | Which number of its versions [breaks code](#breaking-releases) when it changes, when that is not the first one that is not 0: `2` for a library whose 5.5 breaks code written for 5.4, `3` for one with three numbers that may break in every release, `0` for one that never does |
| `systems` | The systems it builds on, when not all three: `systems = ["linux", "macos"]` |
| `[linux]`, `[windows]`, `[macos]` | Settings for one system |

A library with no CMake build says so with `build`:

| `build` | For | Example |
|---|---|---|
| `"autotools"`, `"meson"` | A `configure` script or a Meson build. Often this one line is all of it | [gmp](libraries/gmp/library.toml), [pixman](libraries/pixman/library.toml) |
| `"sources"` | Files to compile, or headers alone | [sqlite3](libraries/sqlite3/library.toml), [stb](libraries/stb/library.toml) |
| `"commands"` | The commands of the library's own build, when nothing else fits | [luajit](libraries/luajit/library.toml) |

The complete reference is part of `mud`'s documentation: [every key](https://github.com/flicksell/mudskipper/blob/main/docs/contracts/index.md#librarytoml), and [how to write a recipe](https://github.com/flicksell/mudskipper/blob/main/docs/adding-libraries.md).

A library says as little as possible:

- **One line for each thing that differs.** Leave out what the library does by itself.
- **A comment says why**, where a reader cannot see it from the line.
- **At most 40 lines** in `library.toml` and the newest `source.toml` together, blank lines and comments not counted. One that needs more begins with a line `# Long because: ` and the reason.
- **Dependencies come from the index.** A library must not build its own copy of one that is here.

### pkg-config

Many projects look for a library with pkg-config, which reads the `.pc` file that the library installs. Every module that such a file requires has to be there: from the library itself, from a library it is built against, or, on Linux, from the platform (OpenGL, X11, ALSA). A library whose file names another builds and works from CMake, but `pkg_check_modules` does not find it, or the program does not link. The check fails then, as in `glew.pc requires "glu", a pkg-config module that nothing in the build has`. Look for the first of these that is true:

1. **The library uses the module.** It is missing from `deps`, or its own entry installs no `.pc` file, as opusfile's did not.
2. **The library was built without it**, and names it all the same. An option that says so often takes it out: `ENABLE_WEBP = false` for leptonica.
3. **The module has another name**, or upstream's file is wrong. That takes [a patch](#patches-and-files).

## Patches and files

A library is built as it was released. When it does not build so, look for a setting first, then for a newer commit. What is left can be changed in the source, for one version:

- **`versions/<version>/patches/`** holds `*.patch` files, applied in the order of their names, as `git diff` writes them.
- **`versions/<version>/files/`** holds files that are placed over the source at the same paths: a header that the library's own build would have written, a `CMakeLists.txt` for a library that has none.

A patch is accepted when it makes the library build, lets pkg-config find it, or fixes what is unsafe, is small, and is on its way upstream. One that adds a feature, changes what the library does or silences a warning is not. It begins with why it is there and where it was sent:

```diff
GCC 15 no longer includes <cstdint> through <string>.
Upstream: https://example.com/greet/pull/71

--- a/src/greet.hpp
+++ b/src/greet.hpp
@@ -1,2 +1,3 @@
 #pragma once
+#include <cstdint>
 #include <string>
```

For a library that nobody maintains any more, say so in place of the address.

## Notes

`notes.md` is Markdown, and most libraries need none. Add any of these sections a user of the library would miss: `## Use it`, `## What you get`, `## If you need more`, `## Platforms`, `## Warnings`. [The notes of openssl](libraries/openssl/notes.md) have most of them.

`## If you need more` begins with a table. `For` is the use case, `Add` names libraries of the index, `Set` holds settings in backticks, and `Note` is free text:

```markdown
| For | Add | Set | Note |
|---|---|---|---|
| Logging | spdlog | | Uses this fmt, not a copy of its own. |
| `import fmt;` | | `FMT_MODULE = true` | Needs a compiler that supports modules. |
```

A link to another library is one to its folder: `[zlib](../zlib)`.

## More about the example

An example may have more files beside `main.cpp`. One with a `CMakeLists.txt` and a `mud.toml` is a CMake project of its own, for a library that is used from CMake. The library is added to it, unless its `mud.toml` names the library with settings of its own, as [the one of pybind11](libraries/pybind11/example/mud.toml) does. An entry that is a program and no library, such as [gperf](libraries/gperf), has such an example too: it finds the program with `find_program`, but not the machine's own, and builds what the program writes. `example.toml` beside them says what is out of the ordinary:

| Key | What it says |
|---|---|
| `deps` | More libraries the example needs: `deps = ["vulkan-headers"]` |
| `timeout` | Seconds that a command may take, for a library that builds for longer than half an hour |
| `target` | The CMake target a program links, when neither `targets` nor a build says it |

## What the checks do

| Check | When | What |
|---|---|---|
| **Check** | Every push and pull request | The files parse and fit together, folders are named after what is in them, every version is pinned, every library has a description, a licence, categories and an example, and is short or says why not. Every patch says why it is there. Links in notes lead somewhere. Nothing is a symbolic link, no source is on somebody's machine, and no name differs from the expected one in capital letters alone, which only some systems would find |
| **Build** | A pull request that changes a library | The tag points at the commit, or the archive has the SHA-256. Each version that changed builds and its example runs on Linux, Windows and macOS, and [its `.pc` files](#pkg-config) name nothing that is not there. So do the libraries that depend on it, as many as fit into half an hour on each system; the result names the others |
| **Old systems**, a part of Build | A pull request that changes a program which a build runs, such as `meson` or `gperf`, or a library whose recipe runs one | It builds and runs in containers of the oldest Linux systems that `mud` supports, with one library that needs it, as [below](#what-is-installed-already) |
| **Update** | A branch with a new release | Both of the above, started by the workflow that made it |
| **Main** | After the merge | The same builds again. What they found goes into `measured/` |
| **Corpus** | Started by a maintainer | Any part of the index, or all of it |

A second table in the result of **Build** names each library that uses something that changed and was not built, with the reason: it would take too long, it failed on that system last time, it was never built there, or it is an older version. A version that the pull request itself changes is always built.

All of them build with the `mud` of the commit in [MUD_REF](MUD_REF). A pull request never changes `measured/`, and none waits for it.

### What is installed already

**A change to the index must not take away from a `mud` that is already installed, on any system it supports, what worked before the change, nor the help it gave.** The jobs **Old systems** of Build hold it for the programs that `mud` takes from here by itself: they build them with the newest published `mud`, and with that of `MUD_REF` when it is another, on Rocky Linux 9, Debian 12, Ubuntu 20.04 and Amazon Linux 2.

A program that a project's own build runs, and no recipe, is named in `PROGRAMS` of `tools/plan.py`.

A pull request from a fork runs with a token that can only read, and has no secrets.

## What a reviewer looks at

- The source is the library's own repository or release page, and the version is a release.
- The name is the one people know the library by.
- Every setting is needed, and a comment gives the reason where it is not plain.
- What stands in `library.toml` is true of every version.
- Nothing is taken from the machine that `library.toml` or the notes do not name.
- The licence is that of the source.
- The example calls the library, and the build is green on the three systems. A library that cannot build on one of them says so with `systems`, and the pull request says why.
- A patch meets the rules above, and does what its first line says and nothing else.

## For maintainers

**New releases.** Open [New versions waiting](https://github.com/flicksell/mudskipper-index/issues?q=is%3Aissue+is%3Aopen+in%3Atitle+%22New+versions+waiting%22) and merge what is ready, after a look at what changed upstream: a new licence or dependency does not fail a build. The workflow also runs by hand, for some libraries or with another number of releases:

```sh
gh workflow run releases.yml -f libraries=fmt,zlib -f most=2
```

Where **Allow GitHub Actions to create and approve pull requests** is set (Settings, Actions, General, of the organisation and then of this repository), the workflow opens the pull requests itself, and the issue links to them.

**Results.** Start the **Corpus** workflow on `main` with names, or `all`. It writes what it finds into `measured/` and the table of the README:

```sh
gh workflow run corpus.yml -f libraries=zlib,fmt@11.2.0
```

**A newer `mud`.** Write its commit, or the tag of its release, into `MUD_REF` in a pull request, which builds two libraries with it.

**A new key.** The `mud` people have is older than the index. From 0.1.1 on it passes over a key it does not know, and 0.1.0 refuses the whole index and stays with the copy it has. So a key comes in one of [two ways](https://github.com/flicksell/mudskipper/blob/main/docs/contracts/index.md#how-the-format-grows):

- **An older `mud` can pass over it**, and does what it did before. It needs a release of `mud` that knows it, in `MUD_REF`, and its name in `KEYS` of `tools/check.py`, which refuses any other.
- **It changes what is built or fetched.** Then [FORMAT](FORMAT) also rises by one, in the same pull request, and every older `mud` stays with the copy it has from then on. The number in `tools/check.py` rises with it.
