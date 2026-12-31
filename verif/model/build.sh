#!/bin/sh
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export TMPDIR="$tmp"
cxx=${CXX:-c++}
compile_quartet() {
    "$cxx" -std=c++17 -O3 -Wall -Wextra -Wpedantic -Werror -fPIC "$@"
}
compile_quartet -c model.cpp -o "$tmp/model.o"
compile_quartet -c generate.cpp -o "$tmp/generate.o"
case "$(uname)" in
    Darwin) shared=-dynamiclib ;;
    *) shared=-shared ;;
esac
compile_quartet "$shared" "$tmp/model.o" "$tmp/generate.o" -o libquartet.so
compile_quartet tests.cpp "$tmp/model.o" "$tmp/generate.o" -o quartet_test
./quartet_test "$@"
