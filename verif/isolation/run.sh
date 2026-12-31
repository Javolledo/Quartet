#!/bin/bash
# Proves that a group cannot be disturbed by the others. Ends with an error if anything is not proved.
# Usage: run.sh [--quick | --broken [word]]. The options are explained in isolation.py.
cd "$(dirname "$0")" || exit 1
if ! build/venv/bin/python -c 'import pysat' 2> /dev/null; then
   python3 -m venv build/venv && build/venv/bin/pip install -q --disable-pip-version-check python-sat==1.9.dev28 || exit 1
fi
exec build/venv/bin/python isolation.py "$@"
