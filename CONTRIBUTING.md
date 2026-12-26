# Contributing

You can add a library you wrote or one you use. A pull request adds three things:

| File | What it is |
|---|---|
| `registry/<name>.toml` | The entry: where the source is and how to build it |
| `consumers/<name>.cpp`, `consumers/<name>.c`, or a table in `consumers/consumers.toml` | A program that uses the library and returns 0 |
| `notes/<name>.md` | A note: what the library is, its licence and its categories |

The checks build the library on Linux, Windows and macOS, so you can open a pull request without having `mud` or all three systems.

## An example, from nothing to a pull request

The library is [tinyxml2](https://github.com/leethomason/tinyxml2), which has a CMake build.

### 1. Write the entry

Find the commit of the release:

```sh
$ git ls-remote https://github.com/leethomason/tinyxml2 'refs/tags/11.0.0*'
9148bdf719e997d1f474be6bcc7943881046dba1	refs/tags/11.0.0
```

When a second line ends in `^{}`, take the commit of that line. Then write `registry/tinyxml2.toml`:

```toml
name = "tinyxml2"
version = "11.0.0"

git = "https://github.com/leethomason/tinyxml2"
tag = "11.0.0"
rev = "9148bdf719e997d1f474be6bcc7943881046dba1"
```

Start with no settings. `mud` builds static libraries and switches off a library's tests, examples and documentation by itself.

### 2. Write the program

For a few lines, add a table to `consumers/consumers.toml`. `use` is the body of `main`:

```toml
[consumers.tinyxml2]
target = "tinyxml2::tinyxml2"
includes = ["<tinyxml2.h>"]
use = """
tinyxml2::XMLDocument document;
return document.Parse("<a/>") == tinyxml2::XML_SUCCESS ? 0 : 1;
"""
```

`target` is the CMake target the library exports. For a longer program, write `consumers/tinyxml2.cpp` (or `.c`) instead. Call a function that is compiled into the library, not only one from a header, so that the program proves the link. It must not open a window, use the network, or wait for input.

### 3. Write the note

`notes/tinyxml2.md`:

```markdown
---
description: XML parser and writer in two C++ files
licence: Zlib
categories: Serialization
---
```

[What else a note can say](#the-note) is below.

### 4. Try it

The first command needs Python 3.11 or newer. The second also needs [`mud`](https://github.com/flicksell/mudskipper#install), and builds the library on your machine:

```sh
python3 tools/check.py
python3 tools/corpus.py --mud mud --only tinyxml2 --out out
```

When the build fails, the message says what is missing, and `out/logs/` has the whole output. [Settings](#the-entry) lists what an entry can say about it.

### 5. Open a pull request

The checks start by themselves. The run called **Build** ends in a table with a row for your library:

| Entry | Why | Source | Linux | Windows | macOS |
|---|---|---|---|---|---|
| tinyxml2 | changed | tag `11.0.0` | builds and runs, 2 s | builds and runs, 5 s | builds and runs, 3 s |

Once the pull request is merged, `mud add tinyxml2` works for everyone. No release of `mud` is needed.

## The entry

These are the keys most entries use:

| Key | What it says |
|---|---|
| `name` | What people type after `mud add`. The same as the file's name: lower-case letters, digits and `_ . + -` |
| `version` | The release as one to four numbers with dots between them: `1.6.59` |
| `git`, `rev`, `tag` | The repository, the full commit, and the tag that points at it |
| `url`, `sha256` | In place of `git`: a release archive and its SHA-256 |
| `repositories` | Other addresses of the same library, such as mirrors and old homes |
| `find` | Other names that projects use for it in `find_package` |
| `options` | CMake options of the library: `options = { PNG_SHARED = false }` |
| `targets` | The targets to link, when the library exports several and none is named after it |
| `subdir` | The folder of its `CMakeLists.txt`, when that is not the top one |
| `deps` | Libraries of the index it needs and does not ask for with `find_package` |
| `systems` | The systems it builds on, when not all three: `systems = ["linux", "macos"]` |
| `[linux]`, `[windows]`, `[macos]` | Settings for one system |

A library with no CMake build says so with `build`:

| `build` | For | Example |
|---|---|---|
| `"autotools"`, `"meson"` | A `configure` script or a Meson build. Often this one line is all of it | [gmp](registry/gmp.toml), [pixman](registry/pixman.toml) |
| `"sources"` | Files to compile, or headers alone | [sqlite3](registry/sqlite3.toml), [stb](registry/stb.toml) |
| `"commands"` | The commands of the library's own build, when nothing else fits | [luajit](registry/luajit.toml) |

The complete reference is part of `mud`'s documentation: [every key of an entry](https://github.com/flicksell/mudskipper/blob/main/docs/contracts/index.md#file-format), and [how to write a recipe](https://github.com/flicksell/mudskipper/blob/main/docs/adding-libraries.md).

An entry says as little as possible:

- **One line for each thing that differs.** Leave out what the library does by itself.
- **A comment says why**, where a reader cannot see it from the line.
- **At most 40 lines**, blank lines and comments not counted. One that needs more begins with a line `# Long because: ` and the reason.
- **Dependencies come from the index.** A library must not build its own copy of one that is here.

## The note

The block at the top has these lines. The first three are required:

| Line | What it holds |
|---|---|
| `description` | What the library is, in at most 95 characters. No praise. In double quotes when it holds a colon |
| `licence` | The [SPDX expression](https://spdx.org/licenses/) of this version, from its source |
| `categories` | One to three, the best fitting first: Audio, Compression, Concurrency, Cryptography, Databases, Game development, Graphics, Images, Logging, Math, Networking, Scripting, Serialization, Testing, Text and formats, User interface, Utilities, Web |
| `homepage`, `documentation` | Addresses |
| `apt`, `dnf`, `pacman`, `brew`, `winget`, `pip` | What to install on the machine first, when the build needs it |

Below it, add any of these sections a user of the library would miss: `## Use it`, `## What you get`, `## If you need more`, `## Platforms`, `## Warnings`. [notes/openssl.md](notes/openssl.md) has most of them.

`## If you need more` begins with a table. `For` is the use case, `Add` names libraries of the index, `Set` holds settings in backticks, and `Note` is free text:

```markdown
| For | Add | Set | Note |
|---|---|---|---|
| Logging | spdlog | | Uses this fmt, not a copy of its own. |
| `import fmt;` | | `FMT_MODULE = true` | Needs a compiler that supports modules. |
```

Links in a note are written as from `registry/`: `zlib.toml` leads to another library's page. Whatever is not in this repository has its full address.

## Changing an entry

To move a library to a new release, change `version`, `tag` and `rev` (or `url` and `sha256`), and read the note again: a default or the licence may have changed.

`registry/installs.txt` lists what each library installs at its version, and is written by a script. After the **Build** run of your pull request, take its results:

```sh
gh run download <run id> --repo flicksell/mudskipper-index --pattern 'results-*' --dir out
python3 tools/installs.py out
```

A new library can be merged without its row. For a changed version, the check asks for the new row or for the old one to be removed.

## What the checks do

| Check | When | What |
|---|---|---|
| **Check** | Every push and pull request | Every entry parses, is pinned, is named like its file, and is short or says why not. Each has a program and a note with a description, a licence and categories. `installs.txt` names the versions of the entries |
| **Build** | A pull request that changes an entry or its program | The tag points at the commit, or the archive has the SHA-256. The library builds and its program runs on Linux, Windows and macOS. So do the libraries that depend on it, as many as fit into half an hour on each system; the result names the others |
| **Corpus** | Started by a maintainer | Any part of the index, or all of it |

All of them build with the `mud` of the commit in [MUD_REF](MUD_REF).

A pull request from a fork runs with a token that can only read, and has no secrets.

## What a reviewer looks at

- The source is the library's own repository or release page, and the version is a release.
- The name is the one people know the library by.
- Every setting is needed, and a comment gives the reason where it is not plain.
- Nothing is taken from the machine that the entry or the note does not name.
- The licence in the note is that of the source.
- The program calls the library, and the build is green on the three systems. A library that cannot build on one of them says so with `systems`, and the pull request says why.

## For maintainers

**Results.** Start the **Corpus** workflow on `main` with names, or `all`. When it is done, take its results into `status/status.json` and the table of the README:

```sh
gh workflow run corpus.yml -f libraries=zlib,fmt
python3 status/update.py <run id>
```

**A newer `mud`.** Write its commit into `MUD_REF` in a pull request, which builds two libraries with it. An entry may use a new key only once the `mud` that people have can read it: one that cannot load the index keeps the copy it has.
