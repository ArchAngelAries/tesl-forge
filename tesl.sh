#!/bin/sh
# TESL Forge on macOS. `sh tesl.sh` opens the app; with arguments it is the command line (`sh tesl.sh --json info`).
# The first run makes TESL Forge's own Python environment (.venv) in this folder. Needs Python 3.10 or newer.
cd "$(dirname "$0")" || exit 1
if [ ! -f .venv/ready ]; then
    for py in python3 python3.14 python3.13 python3.12 python3.11 python3.10 ""; do
        "$py" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null && break
    done
    if [ -z "$py" ]; then
        echo "Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ and run this again." >&2
        exit 1
    fi
    "$py" -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt >&2 && touch .venv/ready || {
        echo "Setup did not finish. Check your internet connection and run this again." >&2
        exit 1
    }
fi
[ $# -eq 0 ] && set -- window
exec .venv/bin/python -X utf8 -m tesl_suite.cli "$@"
