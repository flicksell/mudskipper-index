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

## What a library looks like

Each library has a folder. This is all of [libraries/tinyxml2](libraries/tinyxml2): `library.toml` says what is true of every version,

```toml
name = "tinyxml2"
description = "XML parser and writer in two C++ files"
licence = "Zlib"
categories = ["Serialization"]
git = "https://github.com/leethomason/tinyxml2"
```

`versions/11.0.0/source.toml` where one version comes from,

```toml
version = "11.0.0"
tag = "11.0.0"
rev = "9148bdf719e997d1f474be6bcc7943881046dba1"
```

and `example/main.cpp` is a program that uses it.

A library whose own CMake build works needs no more, and another version of it is one more file of three lines. Others have a line for each thing that differs: an option to set, the name other projects look it up by, or a short recipe when the library has no CMake build.

## How the libraries are proven

The example of a library includes its headers and calls it. A library works on a system when `mud` builds it from source there, together with its dependencies, and the example links and exits with 0. Linux builds run in a bare Ubuntu image, so that a library cannot quietly use one the machine has. The compiler of each system is in the table.

<!-- numbers: written by tools/measured.py -->
381 libraries and 6 older versions. The newest version of each, measured between 2026-12-21 and 2026-12-27:

| System | Build and run | Fail | Not for this system | Not tested yet |
|---|---:|---|---:|---:|
| Linux, GNU 13.3.0 | 375 | 0 | 6 | 0 |
| Windows, MSVC 19.52.37032.0 | 360 | 1: qtdeclarative | 20 | 0 |
| macOS, AppleClang 17.0.0 | 367 | 2: cairo, jemalloc | 11 | 1 |
<!-- /numbers -->

A pull request that changes a library builds it, and the libraries that depend on it, on all three systems. When it is merged, the same is built again and what came of it is written into [measured/results.json](measured/results.json): the newest result of each version on each system, with the run it comes from, the compiler, the time and the disk space it took.

## Add a library

A folder with two small files and a program of a few lines: [CONTRIBUTING.md](CONTRIBUTING.md) goes through all of it with an example.

## Keep a library current

Once a day a workflow looks for new releases and opens a pull request for each, which builds it on the three systems. One that builds waits for a maintainer. One that fails needs somebody to change the library's settings, and you can be that somebody: [New releases](CONTRIBUTING.md#new-releases) says how.

## What is here

| Folder | Holds |
|---|---|
| [libraries/](libraries/) | A folder for each library: `library.toml`, a folder for each version, an example, and notes on what a user should know |
| [measured/](measured/) | What the builds found. Written by the workflows and never by hand |
| [tools/](tools/) | What the workflows run, which also runs on your machine |

## Use an index of your own

`MUD_INDEX` names the repository and branch that `mud` fetches the index from. Its default is this one:

```sh
MUD_INDEX="https://github.com/flicksell/mudskipper-index#main"
```
