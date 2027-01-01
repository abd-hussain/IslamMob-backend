#!/bin/bash
# The one place that knows where the Python packages are.
# ./scripts.sh test | start | create-admin | import | compare | copy-files | backup | restore | check
# Packages live outside the project, one folder per version of the requirements, so every copy of the code shares them.
set -e
CALLED_FROM="$PWD"
cd "$(dirname "$0")"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is needed."; exit 1; }
KEY=$(cat requirements.txt requirements-dev.txt | shasum | cut -c1-12)
ENV="${ISLAMMOB_ENVS:-$HOME/.cache/islammob-backend}/$KEY"
if [ ! -f "$ENV/ready" ]; then
  python3 -m venv "$ENV"
  "$ENV/bin/pip" install -q --disable-pip-version-check -r requirements-dev.txt
  touch "$ENV/ready"
fi
case "$1" in
  test) shift; exec "$ENV/bin/python" -m pytest -q "$@" ;;
  start)
    "$ENV/bin/python" -m app.manage migrate
    exec "$ENV/bin/python" -m uvicorn app.main:app --reload --no-server-header --port "${PORT:-8000}" ;;
  create-admin | import | compare | copy-files) exec "$ENV/bin/python" -m app.manage "$1" ;;
  backup | restore)
    COMMAND="$1"
    shift
    # A folder is meant from where the command was typed, not from the project.
    case "$1" in "" | /* | "~"*) ;; *) set -- "$CALLED_FROM/$1" "${@:2}" ;; esac
    exec "$ENV/bin/python" -m app.manage "$COMMAND" "$@" ;;
  check)  # analysis, a build with only the packages the server itself needs, and their known problems
    "$ENV/bin/pip" install -q --disable-pip-version-check -r requirements-check.txt
    "$ENV/bin/ruff" check .
    BUILD=$(mktemp -d)
    trap 'rm -rf "$BUILD"' EXIT
    python3 -m venv "$BUILD"
    "$BUILD/bin/pip" install -q --disable-pip-version-check -r requirements.txt
    "$BUILD/bin/python" -c "import app.manage; from app.main import app; app.openapi()"
    # The server needs neither, and the old ones that some Pythons bring have problems of their own.
    "$BUILD/bin/python" -m pip uninstall -q -y --disable-pip-version-check setuptools pip
    "$ENV/bin/pip-audit" --progress-spinner off --path "$BUILD"/lib/python*/site-packages
    echo "Analysis, build and package check passed." ;;
  *) echo "./scripts.sh test   or   start   or   create-admin   or   import   or   compare   or   copy-files   or   backup [folder]   or   restore <folder>   or   check"; exit 1 ;;
esac
