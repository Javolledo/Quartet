#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Tests the page of web/build in a browser without a window, and compares its chip with the native model.
#     web/test.sh [folder for pictures]
#     web/test.sh --all        also in Firefox and WebKit, which are fetched the first time (200 MB)
set -euo pipefail
engines=chromium
if [ "${1:-}" = --all ]; then engines="chromium firefox webkit"; shift; fi
pictures=${1:+$(cd "$1" && pwd)}
cd "$(dirname "$0")/.."
PYTHON=${PYTHON:-.venv/bin/python}
PLAYWRIGHT=1.60.0
SUM=8b1df81ba75e90a41eb5c996350ea7ecc1c915ea643ec55138f91c949c5a25bf
cache=web/build.cache
browser=$cache/playwright-$PLAYWRIGHT

[ -f web/build/index.html ] || web/build.sh
if [ ! -f "$browser/index.js" ]; then
    mkdir -p "$browser"
    curl --fail --silent --show-error https://registry.npmjs.org/playwright-core/-/playwright-core-$PLAYWRIGHT.tgz -o "$browser.tgz"
    echo "$SUM  $browser.tgz" | shasum -a 256 --check --quiet
    tar -xzf "$browser.tgz" -C "$browser" --strip-components 1
fi
node "$browser/cli.js" install ${engines/chromium/chromium-headless-shell}
for engine in $engines; do
    echo "- $engine"
    node web/tests/page.mjs web/build "$browser" "$engine" "$cache/$engine.json" ${pictures:+"$pictures"}
    "$PYTHON" -B web/tests/native.py "$cache/$engine.json"
    pictures=
done
echo "- the page passes"
