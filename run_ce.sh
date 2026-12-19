#!/usr/bin/env bash

set -e

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

cd "$SCRIPT_DIR"

if [[ ! -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
    echo "Configuration Engine virtual environment not found."
    echo "Run install_ce.sh to install or repair the application."
    exit 1
fi

"$SCRIPT_DIR/.venv/bin/python" -m configuration_engine.tui
