# The mud index

[![Main](https://github.com/flicksell/mudskipper-index/actions/workflows/main.yml/badge.svg)](https://github.com/flicksell/mudskipper-index/actions/workflows/main.yml)

The libraries that [`mud`](https://github.com/flicksell/mudskipper), a build and package tool for C and C++, knows by name. For each library this repository holds where its source is, which release to build, and the few settings it needs to build as a static library on Linux, Windows and macOS.

## Use it

There is nothing to set up. In a project that `mud` builds:

```sh
mud add zlib
```

`mud` fetches this index, writes `zlib` into the project's `mud.toml`, and pins the exact source in `mud.lock`. The next `mud build` compiles the library from that source and links it. When something in the build calls `find_package(ZLIB)` or fetches zlib's repository, `mud` answers with the same library.

`mud search <word>` looks through the index, `mud info <name>` shows one library, and `mud index update` fetches the newest index at once.

## What an entry looks like

This is all of [registry/tinyxml2.toml](registry/tinyxml2.toml):

```toml
name = "tinyxml2"
version = "11.0.0"

git = "https://github.com/leethomason/tinyxml2"
tag = "11.0.0"
rev = "9148bdf719e997d1f474be6bcc7943881046dba1"
```

A library whose own CMake build works needs no more. Others have a line for each thing that differs: an option to set, the name other projects look it up by, or a short recipe when the library has no CMake build.

## How the libraries are proven

Every library has a small program in [consumers/](consumers/) that includes its headers and calls it. A library works on a system when `mud` builds it from source there, together with its dependencies, and that program links and exits with 0. Linux builds run in a bare Ubuntu image, so that a library cannot quietly use one the machine has. The compiler of each system is in the table.

<!-- numbers: written by status/update.py -->
381 libraries, measured between 2026-12-21 and 2026-12-25:

| System | Build and run | Fail | Not for this system | Not measured yet |
|---|---:|---|---:|---:|
| Linux, GNU 13.3.0 | 374 | 1: pybind11 | 6 | 0 |
| Windows, MSVC 19.52.37032.0 | 358 | 3: pybind11, qtdeclarative, qtgraphs | 20 | 0 |
| macOS, AppleClang 17.0.0.17000013 | 366 | 4: cairo, jemalloc, pybind11, qttools | 11 | 0 |
<!-- /numbers -->

A pull request that changes an entry builds it, and the libraries that depend on it, on all three systems. [status/status.json](status/status.json) holds the newest result of each library on each system, with the run it comes from, the compiler, the time and the disk space it took.

## Add a library

An entry, a program of a few lines, and a note of three: [CONTRIBUTING.md](CONTRIBUTING.md) goes through all of it with an example.

## What is here

| Folder | Holds |
|---|---|
| [registry/](registry/) | One file per library, `<name>.toml`, and `installs.txt`, the headers and pkg-config modules each library installs |
| [notes/](notes/) | One page per library: what it is, its licence, what is switched on and off, what to add for a use case, and what to look out for |
| [consumers/](consumers/) | The programs that prove the libraries |
| [status/](status/) | The results, and the script that takes them from the runs |
| [tools/](tools/) | What the workflows run, which also runs on your machine |

## Use an index of your own

`MUD_INDEX` names the repository, branch and folder that `mud` fetches the index from. Its default is this one:

```sh
MUD_INDEX="https://github.com/flicksell/mudskipper-index#main:registry"
```
