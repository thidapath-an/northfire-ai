#!/bin/bash
# Checks every requirement in REQUIREMENTS.md. Run before each release.
cd "$(dirname "$0")"
[ -d .venv ] && source .venv/bin/activate
python -m pip -q install pytest >/dev/null 2>&1
python -m pytest -q tests "$@"
