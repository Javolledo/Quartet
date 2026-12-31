#!/bin/bash
set -eu
cd "$(dirname "$0")"
mkdir -p build
export TMPDIR="$PWD/build" PYTHONDONTWRITEBYTECODE=1
exec ../../.venv/bin/python run.py "$@"
