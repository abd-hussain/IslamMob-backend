#!/bin/bash
# The one place that knows where the Python packages are.  ./scripts.sh test | start
# Packages live outside the project, one folder per version of the requirements, so every copy of the code shares them.
set -e
cd "$(dirname "$0")"
KEY=$(cat requirements.txt requirements-dev.txt | shasum | cut -c1-12)
ENV="${ISLAMMOB_ENVS:-$HOME/.cache/islammob-backend}/$KEY"
if [ ! -f "$ENV/ready" ]; then
  python3 -m venv "$ENV"
  "$ENV/bin/pip" install -q --disable-pip-version-check -r requirements-dev.txt
  touch "$ENV/ready"
fi
case "$1" in
  test) shift; exec "$ENV/bin/python" -m pytest -q "$@" ;;
  start) exec "$ENV/bin/python" -m uvicorn app.main:app --reload --port "${PORT:-8000}" ;;
  *) echo "./scripts.sh test   or   ./scripts.sh start"; exit 1 ;;
esac
