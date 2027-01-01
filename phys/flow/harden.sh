#!/usr/bin/env bash
# harden.sh <folder with src/ and info.yaml> <run name>
#
# RTL to GDS, Tiny Tapeout precheck and summary: the steps of tt-gds-action@ttihp27a,
# with the versions of setup.sh. The folder is copied to runs/<run name>/ and never
# written to. An existing run of that name is not overwritten. If the folder has a
# files.txt, the files it lists are copied into the run too, instead of keeping copies.
# The folder can be the root of the repository: then only the files that git does not ignore.
#
# Environment:
#   CPUS=0-13    CPUs of the run (default: all but the last two)
#   MEM=11G      memory limit of the whole run, without swap (default: free now - 2 GB)
#   OVERLAY=dir  files that replace those of the project, for example dir/src/lu_fabric.sv
#   PREPARE=1    only assemble runs/<run name>/, harden nothing
#   PRECHECK=0   skip the precheck (the summary then says "not run")
# Exit code: 0 only if the flow and the precheck finished without errors.
set -uo pipefail

[ $# -eq 2 ] || { sed -n '2,17p' "$0"; exit 2; }
FLOW=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
ROOT=$(dirname "$FLOW")
T=$ROOT/tools
SRC=$(readlink -f "$1")
[ -z "${OVERLAY:-}" ] || export OVERLAY=$(readlink -e "$OVERLAY") || { echo "no such overlay"; exit 2; }
RUN=$ROOT/runs/$2
PDK=ihp-sg13cmos5l

[ -s "$T/precheck-path" ] || { echo "run flow/setup.sh first"; exit 2; }
[ -f "$SRC/info.yaml" ] && { [ -f "$SRC/src/config.json" ] || [ -f "$SRC/files.txt" ]; } ||
  { echo "$SRC needs info.yaml, and src/config.json or files.txt"; exit 2; }
if [ -f "$SRC/files.txt" ]; then
  while read -r from to; do
    case $from in ''|'#'*) continue ;; esac
    [ -e "$SRC/$from" ] || { echo "files.txt: $from does not exist"; exit 2; }
  done < "$SRC/files.txt"
fi

# Limits: run this same script again inside a cgroup, on a subset of the CPUs
if [ -z "${HARDEN_INNER:-}" ]; then
  [ ! -e "$RUN" ] || { echo "$RUN already exists: choose another name or delete it"; exit 2; }
  N=$(nproc --all)
  CPUS=${CPUS:-0-$((N > 3 ? N - 3 : 0))}
  MEM=${MEM:-$(awk '/MemAvailable/ {print int($2/1024) - 2048 "M"}' /proc/meminfo)}
  export HARDEN_INNER=1
  cmd=(taskset -c "$CPUS" nice -n 5 bash "$0" "$@")
  if systemctl --user show-environment >/dev/null 2>&1; then
    exec systemd-run --user --scope --quiet -p "MemoryMax=$MEM" -p MemorySwapMax=0 "${cmd[@]}"
  fi
  echo "WARNING: no systemd user session: running without a memory limit"
  exec "${cmd[@]}"
fi

export PDK_ROOT=$T/pdk PDK CI=1 PYTHONNOUSERSITE=1 PYTHON_CPU_COUNT=$(nproc)
export PATH=$T/shim:$T/venv-tt/bin:$PATH
CG=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)

mkdir -p "$RUN"
[ -f "$ROOT/runs/.gitignore" ] || echo '*' > "$ROOT/runs/.gitignore"
if [ -e "$SRC/.git" ]; then
  (cd "$SRC" && git ls-files -coz --exclude-standard | while IFS= read -r -d '' f; do [ -f "$f" ] && printf '%s\0' "$f"; done |
    tar -c --null -T - -f -) | tar -x -C "$RUN" -f - || exit 2
  git -C "$SRC" describe --always --dirty > "$RUN/commit.txt" 2>/dev/null || true
else
  cp -rL "$SRC"/. "$RUN"/
fi
rm -rf "$RUN"/{.git,runs,tt,tt_submission}
if [ -f "$SRC/files.txt" ]; then
  while read -r from to; do
    case $from in ''|'#'*) continue ;; esac
    mkdir -p "$RUN/$to" && cp -rL "$SRC/$from" "$RUN/$to/" || exit 2
  done < "$SRC/files.txt"
fi
if [ -n "${OVERLAY:-}" ]; then
  cp -rL "$OVERLAY"/. "$RUN"/ && (cd "$OVERLAY" && find . -type f) > "$RUN/overlay.txt" || exit 2
fi
[ "${PREPARE:-0}" = 0 ] || { echo "assembled: $RUN"; exit 0; }
git clone -q --shared "$T/tt" "$RUN/tt" && git -C "$RUN/tt" checkout -q --detach "$(git -C "$T/tt" rev-parse HEAD)"
cd "$RUN" || exit 2

# tt_tool.py wants the project to be a git repository, only to write its remote and
# commit in commit_id.json. A local run has neither.
cat > tt/tt_local.py <<'PY'
import runpy, sys
sys.path.insert(0, "tt")
import project
project.Project.get_git_remote = lambda self: "local"
project.Project.get_git_commit_hash = lambda self: "local"
runpy.run_path("tt/tt_tool.py", run_name="__main__")
PY

stamp() { echo "$1 $(date +%s)" >> times.txt; }
tt() { python tt/tt_local.py "$@" --pdk $PDK; }

# Memory of all the processes of the run, once a second (without the file cache)
( while a=$(awk '$1 == "anon" {print $2}' "$CG/memory.stat" 2>/dev/null) && [ -n "$a" ]; do
    echo "$(date +%s) $a"; sleep 1
  done ) > memory.txt &
SAMPLER=$!
trap 'kill $SAMPLER 2>/dev/null' EXIT

stamp start
status=0
{
  tt --create-user-config && tt --harden
} > harden.log 2>&1 || status=1
stamp hardened
[ $status = 0 ] || { echo "HARDENING FAILED: $RUN/harden.log"; tail -25 harden.log; }

pre=skipped
if [ $status = 0 ]; then
  tt --create-tt-submission > submission.log 2>&1 || { status=1; echo "tt_submission failed: $RUN/submission.log"; }
fi
if [ $status = 0 ] && [ "${PRECHECK:-1}" = 1 ]; then
  # Same call as the precheck action; it converts the OAS or GDS of the submission
  GDS=$(ls "$RUN"/tt_submission/*.gds | head -1)
  if (cd tt/precheck && "$T/bin/nixrun" env PDK_ROOT="$PDK_ROOT" PDK=$PDK \
      PATH="$T/venv-precheck/bin:$(cat "$T/precheck-path"):/usr/bin:/bin" \
      python precheck.py --gds "$GDS" --tech $PDK) > precheck.log 2>&1; then
    pre=passed
  else
    pre=FAILED; status=1
  fi
  cp -r tt/precheck/reports precheck_reports
  stamp prechecked
fi
echo "$pre" > precheck_status.txt
# Configuration latches: the STA of the flow does not time them
if ls runs/wokwi/*-openroad-rcx/nom/*.spef > /dev/null 2>&1; then
  "$FLOW/latch_check.sh" "$RUN" > latch.txt 2>&1 || status=1
  # Wires 15 % better and worse: information, so a violation there is not a failure
  "$FLOW/wires.sh" "$RUN" > wires.txt 2>&1 || status=1
fi
# The power stripes over the memories, on the shapes of the GDS: LVS cannot see them
if ls runs/wokwi/final/gds/*.gds > /dev/null 2>&1; then
  python "$FLOW/stripes.py" "$RUN" > stripes.txt 2>&1 || status=1
fi
python "$FLOW/summary.py" "$RUN" --json "$RUN/summary.json" | tee "$RUN/summary.txt"
exit $status
