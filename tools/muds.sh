#!/usr/bin/env bash
# Puts the mud of MUD_REF and the newest published one into <folder>, each as <name>/mud, for any Linux:
# one when they are the same. Also a copy of mud's repository at MUD_REF as `mudskipper`.
# Usage: tools/muds.sh <folder>
set -euo pipefail

home=https://github.com/flicksell/mudskipper
ref="$(tr -d '\r\n' < MUD_REF)"
# GitHub's own releases/latest leaves pre-releases out, so mud's repository names its newest release.
newest="$(curl -fsSL https://raw.githubusercontent.com/flicksell/mudskipper/main/.github/release/newest.txt)"
[[ "$newest" == v* ]] || { echo "error: no newest release of mud: '$newest'" >&2; exit 1; }

git init --quiet mudskipper
git -C mudskipper fetch --quiet --depth 1 "$home" "$ref"
git -C mudskipper checkout --quiet FETCH_HEAD

archive="mud-$(uname -m)-unknown-linux-musl.tar.gz"
released() {
  mkdir -p "$1/$2"
  curl -fsSL "$home/releases/download/$2/$archive" -o "$archive"
  curl -fsSL "$home/releases/download/$2/$archive.sha256" -o "$archive.sha256"
  sha256sum -c "$archive.sha256"
  tar -xzf "$archive" -C "$1/$2"
}

released "$1" "$newest"
if [[ "$ref" == "$newest" ]]; then
  :
elif [[ "$ref" == v* ]]; then
  released "$1" "$ref"
else # as mud's release.yml builds it
  mkdir -p "$1/$ref"
  docker run --rm -v "$PWD/mudskipper:/src:ro" -v "$(cd "$1" && pwd)/$ref:/out" \
    alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f sh -euc '
      apk add --no-cache build-base cmake samurai linux-headers > /dev/null
      cmake -S /src -B /tmp/build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_MAKE_PROGRAM="$(command -v samu)" \
        -DCMAKE_EXE_LINKER_FLAGS="-static -Wl,-z,stack-size=8388608" > /dev/null
      cmake --build /tmp/build --target mud
      cp /tmp/build/mud /out/mud'
fi
