# IslamMob backend

FastAPI server for the IslamMob phone app and its admin panel. It needs **Python 3.11 or newer** (the `python3` that runs in your terminal; the one that comes with macOS tools can be older) and PostgreSQL.

## Once on a new computer

1. Copy `.env.example` to `.env` and write your PostgreSQL password after `ISLAMMOB_DATABASE_PASSWORD=`.
2. `./scripts.sh create-admin` asks for the admin's email and a new password. Use one made only for development.

## Start

```bash
./scripts.sh start
```

Then open http://localhost:8000/docs. The first start installs the packages, creates the development database `islammob_dev` if it is missing, and brings its tables up to date.

**Changing the app settings without the admin panel:** on that page, run `POST /v1/admin/login`, copy the `token`, press **Authorize** and paste it. Then use `PUT /v1/admin/app-settings/{platform}`.

## Copy what is in Firebase to the server

Put `ISLAMMOB_FIREBASE_PROJECT=` in `.env`, followed by the Project ID from the Firebase console (Project settings). No key is needed, and nothing in Firebase changes.

```bash
./scripts.sh import    # copies the versions, the Mushaf list and its files
./scripts.sh compare   # checks that the server says what Firebase says
```

Run `import` before adding any copy by hand. It says what it could not take, and why. After it, the Islamic Reviewer checks every Mushaf and each result is recorded. Run `compare` after every Mushaf change. The rules are in `docs/api.md`, section 8.

## Without the panel

**Adding a Quran copy without the panel**, signed in the same way: upload the PDF and its preview picture with `POST /v1/admin/files`, save the copy with `PUT /v1/admin/mushafs/{id}`, record the Islamic Reviewer's result with `.../review`, then `.../publish`. The rules are in `docs/api.md`, section 5. Phones read `GET /v1/mushafs`.

Uploaded files are kept outside the project, in `~/IslamMob-data/files_dev` (`ISLAMMOB_FILES_DIR`). Back that folder up together with the database.

## Test

```bash
./scripts.sh test
```

The tests use a throwaway SQLite file and never touch your database. The check on GitHub runs them on PostgreSQL (`ISLAMMOB_TEST_DATABASE_URL`). That database is emptied, so the database that really opens must have a name ending in `_test`.

`./scripts.sh check` analyses the code (ruff), builds the server with only the packages it needs, and fails if one of them has a known security problem (pip-audit, which asks the internet). GitHub runs `check` and `test` with Python 3.11 and 3.14.

The security review, and what must be done before the server goes on the internet: `docs/security.md`.

To try the server without PostgreSQL, set `ISLAMMOB_DATABASE_URL=sqlite:///try.db` in `.env`.

## On a host

`Dockerfile` is the production server in one image; the check on GitHub builds it, starts it once and publishes nothing. The settings it needs, and the comparison of hosts: `docs/hosting.md`.

## Development and production

Each has its own settings, database and files folder. The server refuses to start when they are mixed up:

- A development database and files folder have a name ending in `_dev` or `_test`; the production ones never do.
- Production needs `https://` for its own address and for the admin panel's.

## Rules

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
- A table changes only through a new file in `migrations/`.
