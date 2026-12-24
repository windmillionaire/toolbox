#!/bin/sh
set -eu

REPO_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VENV_PYTHON="$REPO_ROOT/.venv/bin/python"
cd -- "$REPO_ROOT"

supported_python() {
    "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' \
        >/dev/null 2>&1
}

if [ ! -x "$VENV_PYTHON" ]; then
    printf '%s\n' "Preparing Personal Toolbox Python environment..." >&2
    if command -v uv >/dev/null 2>&1; then
        uv venv "$REPO_ROOT/.venv" >&2
    else
        BOOTSTRAP_PYTHON=""
        for CANDIDATE in python3.14 python3.13 python3.12 python3 python; do
            if command -v "$CANDIDATE" >/dev/null 2>&1 && supported_python "$CANDIDATE"; then
                BOOTSTRAP_PYTHON="$CANDIDATE"
                break
            fi
        done

        if [ -z "$BOOTSTRAP_PYTHON" ]; then
            printf '%s\n' \
                "[X] Personal Toolbox requires Python 3.12 or newer." \
                "Install Python 3.12+, reopen your terminal, and run ./setup.sh again." >&2
            exit 1
        fi

        "$BOOTSTRAP_PYTHON" -m venv "$REPO_ROOT/.venv"
    fi
    printf '%s\n' "[OK] Created .venv" >&2
fi

if ! "$VENV_PYTHON" -c "import suite, requests, dotenv" >/dev/null 2>&1; then
    printf '%s\n' "Installing Personal Toolbox Python dependencies into .venv..." >&2
    if command -v uv >/dev/null 2>&1; then
        uv pip install --quiet --python "$VENV_PYTHON" -e "$REPO_ROOT" >&2
    else
        "$VENV_PYTHON" -m pip install --quiet --upgrade pip >&2
        "$VENV_PYTHON" -m pip install --quiet -e "$REPO_ROOT" >&2
    fi
    printf '%s\n' "[OK] Python dependencies ready." >&2
fi

exec "$VENV_PYTHON" -m suite "$@"
