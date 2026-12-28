#!/bin/bash
# The one place that knows where the Python packages are.
# ./scripts.sh test | start | create-admin | import | compare | check
# Packages live outside the project, one folder per version of the requirements, so every copy of the code shares them.
set -e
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
    exec "$ENV/bin/python" -m uvicorn app.main:app --reload --port "${PORT:-8000}" ;;
  create-admin | import | compare) exec "$ENV/bin/python" -m app.manage "$1" ;;
  check)  # analysis, then a build with only the packages the server itself needs
    "$ENV/bin/pip" install -q --disable-pip-version-check -r requirements-check.txt
    "$ENV/bin/ruff" check .
    BUILD=$(mktemp -d)
    trap 'rm -rf "$BUILD"' EXIT
    python3 -m venv "$BUILD"
    "$BUILD/bin/pip" install -q --disable-pip-version-check -r requirements.txt
    "$BUILD/bin/python" -c "import app.manage; from app.main import app; app.openapi()"
    echo "Analysis and build passed." ;;
  *) echo "./scripts.sh test   or   start   or   create-admin   or   import   or   compare   or   check"; exit 1 ;;
esac
