#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Makes the page in web/build: static files for any web server.
#     web/build.sh             build
#     web/build.sh --serve     build, and show it at http://localhost:8000
set -euo pipefail
cd "$(dirname "$0")/.."

EMSDK=emscripten/emsdk:7.0.5@sha256:b65cf3fb6a6737d45401458342164e1e5a1f20b5917bc4dc6c445bae6a0f10c1
NPM=https://registry.npmjs.org
PYODIDE_VERSION=314.0.8
WHEELS=https://cdn.jsdelivr.net/pyodide/v$PYODIDE_VERSION/full
PYTHON=${PYTHON:-.venv/bin/python}
out=web/build
cache=$out.cache

fetch() {   # url, SHA-256, file
    local file=$cache/$3
    if [ ! -f "$file" ]; then
        curl --fail --silent --show-error --location "$1" -o "$file.part"
        mv "$file.part" "$file"
    fi
    echo "$2  $file" | shasum -a 256 --check --quiet || { rm -f "$file"; echo "$3 is not the file that was expected" >&2; exit 1; }
}

mkdir -p "$cache"
rm -rf "$out"
mkdir -p "$out/pyodide" "$out/yosys"

echo "- the model of the chip in WebAssembly, and at the same time the words of the eFPGAs"
"$PYTHON" -B web/build.py "$out" &
words=$!
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD:/src" -w /src -e EM_CACHE=/tmp/cache -e EMCC_LOGGING=0 "$EMSDK" \
    em++ -std=c++17 -O3 -flto -Wall -Wextra web/chip.cpp verif/model/model.cpp -o "$out/chip.mjs" \
    -sMODULARIZE -sEXPORT_ES6 -sENVIRONMENT=web,worker,node -sALLOW_MEMORY_GROWTH -sFILESYSTEM=0 \
    -sEXPORTED_FUNCTIONS=@web/exports.txt \
    -sEXPORTED_RUNTIME_METHODS=HEAPU16,HEAPU32,stringToUTF8,stackAlloc,stackSave,stackRestore

echo "- Python (Pyodide) and the Verilog compiler (Yosys)"
fetch $NPM/pyodide/-/pyodide-$PYODIDE_VERSION.tgz 9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb pyodide.tgz
fetch $NPM/@yowasp/yosys/-/yosys-0.64.1130.tgz f14bf91d94573192ffc41b842ee01ea54666cb6849477c9e2169c7f877171eb2 yosys.tgz
sat=python_sat-1.8.dev26-cp314-cp314-pyemscripten_2026_0_wasm32.whl
six=six-1.17.0-py2.py3-none-any.whl
fetch $WHEELS/$sat 293323b13fcdc9d8af06cfeab0ffe0d2189595e42bef5e2568a9ad33ef5164dd $sat
fetch $WHEELS/$six 228c50f73aa7addf2c2ccf2979c256802a59ab69cad8152b31b9443cc8140f42 $six
tar -xzf "$cache/pyodide.tgz" -C "$out/pyodide" --strip-components 1 \
    package/pyodide.mjs package/pyodide.asm.mjs package/pyodide.asm.wasm package/python_stdlib.zip package/pyodide-lock.json
tar -xzf "$cache/yosys.tgz" -C "$out/yosys" --strip-components 2 package/gen
cp "$cache/$sat" "$cache/$six" "$out/pyodide/"

wait "$words"
cp web/index.html web/style.css web/*.js "$out/"
touch "$out/.nojekyll"
du -sh "$out" | sed 's/^/- /'

if [ "${1:-}" = --serve ]; then
    echo "- http://localhost:${PORT:-8000}"
    exec "$PYTHON" -m http.server "${PORT:-8000}" --bind 127.0.0.1 --directory "$out"
fi
