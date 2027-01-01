# Admin practice server, 29 December 2026

**Run this one command inside `IslamMob-admin`.** Type no settings by hand.

```bash
bash scripts.sh practice
```

**Not yet tried against the real server as one command.** The admin project tests it with a stand-in backend (`test/practice_script_test.dart`).

## What the command does

It is in `IslamMob-admin/scripts.sh`, lines 30-47. It stops if a server may already answer on port 8000. It sets these for itself, and they win over the backend's `.env`:

| Setting | Value |
|---|---|
| `ISLAMMOB_ENVIRONMENT` | `development` |
| `ISLAMMOB_DATABASE_URL` | `sqlite:///$HOME/IslamMob-trial/trial_dev` |
| `ISLAMMOB_FILES_DIR` | `$HOME/IslamMob-trial/files_dev` |
| `ISLAMMOB_ADMIN_ORIGINS` | `http://localhost:8100` |
| `ISLAMMOB_PUBLIC_URL` | `http://localhost:8000` |
| `PORT` | `8000` |

**If the backend's `.env` says `ISLAMMOB_STORAGE=r2`,** the practice server refuses to start, so made-up files never reach the real bucket. The command above must then also set `ISLAMMOB_STORAGE=local` (not added to the admin script yet).

Then it runs the backend's `scripts.sh create-admin`, checks port 8000 again, and runs `scripts.sh start`. Both folders must sit side by side, named `IslamMob-backend` and `IslamMob-admin`.

## The backend code it relies on

Copied word for word from `IslamMob-backend`. The lines are the same on `dev` at commit `ef1310b`. `tests/test_practice_doc.py` fails if a quote stops matching.

### Before either command

`scripts.sh`, lines 5-16:

~~~bash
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
~~~

**Does:** goes to the backend folder, checks Python and installs missing packages. **The practice needs:** `python3` 3.11 or newer, and internet the first time.

`README.md`, line 3:

~~~markdown
FastAPI server for the IslamMob phone app and its admin panel. It needs **Python 3.11 or newer** (the `python3` that runs in your terminal; the one that comes with macOS tools can be older) and PostgreSQL.
~~~

**Explains:** the Python needed. The practice uses SQLite, so it needs no PostgreSQL.

### `create-admin`

`scripts.sh`, line 21:

~~~bash
  create-admin | import | compare | copy-files) exec "$ENV/bin/python" -m app.manage "$1" ;;
~~~

**Does:** makes the tables, then asks for an email and a password (12 characters or more, typed twice). **The practice needs:** success, or it does not start the server.

`README.md`, line 8:

~~~markdown
2. `./scripts.sh create-admin` asks for the admin's email and a new password. Use one made only for development.
~~~

**Explains:** what it asks. For the practice, make up both.

### `start`

`scripts.sh`, lines 18-20:

~~~bash
  start)
    "$ENV/bin/python" -m app.manage migrate
    exec "$ENV/bin/python" -m uvicorn app.main:app --reload --no-server-header --port "${PORT:-8000}" ;;
~~~

**Does:** updates the tables and serves on this computer only. **The practice needs:** port 8000, where the development panel looks.

`README.md`, lines 10-16:

~~~markdown
## Start

```bash
./scripts.sh start
```

Then open http://localhost:8000/docs. Both `create-admin` and `start` install missing packages and bring the tables up to date. In development, either command creates `islammob_dev` if missing, provided PostgreSQL is running and your account can create databases.
~~~

**Explains:** both commands prepare packages and tables. The `islammob_dev` sentence is about PostgreSQL, not the practice.

## Do they match?

**Yes, by reading the code.** Both commands exist, and all six settings are ones the server or `scripts.sh` reads. Other lines in the backend's `.env` still apply, such as the upload size limit. None of them changes where the practice data goes.

The backend's tests start a real server with `create-admin`, then `start`, on PostgreSQL, and pass (`tests/test_setup.py`). That is not the practice command, and not its SQLite database.

## Tried earlier, with settings typed by hand

Backend `b8c4639`, two made-up `.env` set-ups. Account setup and SQLite backup passed, and the typed settings won over `.env`. Every server start was blocked by the checking tool (`[Errno 1] Operation not permitted`). The one command did not exist yet.
