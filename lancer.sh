#!/bin/sh
# Mac et Linux : sh lancer.sh
set -e
cd "$(dirname "$0")"
if ! python3 -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>/dev/null; then
    echo "Python 3.11 ou plus récent est nécessaire : https://www.python.org/downloads/"
    exit 1
fi
[ -x .venv/bin/python ] || { echo "Première utilisation : installation…"; python3 -m venv .venv; }
if ! cmp -s requirements.txt .venv/installe.txt; then
    .venv/bin/python -m pip install --disable-pip-version-check --quiet -r requirements.txt
    cp requirements.txt .venv/installe.txt
fi
exec .venv/bin/python -m app "$@"
