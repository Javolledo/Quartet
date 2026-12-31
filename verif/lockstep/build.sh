#!/bin/bash
set -eu
cd "$(dirname "$0")"
n=${1:-1}
type=${2:-real}
dir=build/$type$n
mkdir -p "$dir"
export TMPDIR="$PWD/build"
src=../../src
top=core
flags=(--no-timing --output-split-cfuncs 1800)
case $type in
    fast) top=fixture; flags+=(--prefix Vcore -CFLAGS -DFIXTURE fixture.sv);;
    cov) flags=(--no-timing --coverage-line --coverage-toggle --output-split-cfuncs 600 -Wno-UNOPTFLAT);;
    mut) src=build/mutants; flags+=(-CFLAGS -DMUT);;
    alt) flags+=(-CFLAGS -DALT);;
esac
files=()
while read -r f; do
    case "$type:$f" in
      alt:lu_fabric.sv) files+=(replacement.sv);;
      *) files+=("$src/$f");;
    esac
done < "$src/files.f"
../../.venv/bin/python bindings.py "$dir" "$n" "$type"
verilator --cc --top-module "$top" -GN_CLUSTER=$n --Mdir "$dir" \
    --flatten --no-assert -O3 --threads 1 --output-split 0 \
    -CFLAGS "-std=c++17 -DNC=$n -I../../../model" "${flags[@]}" \
    "$dir/keep.vlt" "${files[@]}" --exe ${MAIN:-main.cpp} ../model/model.cpp
if [ "${GEN:-0}" == 0 ]; then
    exec make -s -C "$dir" -f Vcore.mk -j"${JOBS:-2}" OPT_SLOW=-O0 OPT_FAST=${OPT:--O3} Vcore
fi
