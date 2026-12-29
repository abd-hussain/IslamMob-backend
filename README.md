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

Uploaded files are kept outside the project, in `~/IslamMob-data/files_dev` (`ISLAMMOB_FILES_DIR`). `./scripts.sh backup` saves them together with the database.

## Backup and restore

```bash
./scripts.sh backup                      # saves the database and the files, then checks the copy
./scripts.sh restore <folder of backup>  # puts it back; `backup` prints the folder's name
```

**Backup.** Each one is a new folder in `~/IslamMob-data/backups_of_files_dev` (beside the files folder). The server may keep running. The folder gets its name only after it was read back and every file matched its SHA-256. A file that is in the database but missing or damaged stops the backup, with its name: upload that file again, then repeat. Old backups are never deleted.

A backup on the same Mac does not help if the Mac is lost. To write it to another disk: `./scripts.sh backup /Volumes/MyDisk/islammob`. A backup holds the admin's email and password hash, so keep it private and never put it in git.

**Restore.** Stop the server first. Then:

- A broken or changed backup is refused before anything is touched.
- A backup of development is never restored into production, nor the other way round.
- If the server already holds data, you must type `replace <database name>`. The database then holds exactly what the backup held. This happens all at once or not at all. Files are only added or repaired, never deleted.
- A backup made before a Quran copy was withdrawn is refused, so that the copy is not shown again. If there is no newer one: point `ISLAMMOB_DATABASE_URL` at a new, empty database, restore there, and withdraw the copy again before you start the server.
- A copy that was only hidden since the backup **is** shown again. The command names it before you confirm.
- Everyone signs in to the panel again, with the password of the day of the backup. `./scripts.sh create-admin` sets a new one.
- Afterwards, look at the app settings and the Quran list in the panel: they are those of that day.

## Test

```bash
./scripts.sh test
```

The tests use a throwaway SQLite file and never touch your database. The check on GitHub runs them on PostgreSQL (`ISLAMMOB_TEST_DATABASE_URL`). That database is emptied, so the database that really opens must have a name ending in `_test`.

`./scripts.sh check` analyses the code (ruff), builds the server with only the packages it needs, and fails if one of them has a known security problem (pip-audit, which asks the internet). GitHub runs `check` and `test` with Python 3.11 and 3.14.

The security review, and what must be done before the server goes on the internet: `docs/security.md`.

To try the server without PostgreSQL, set `ISLAMMOB_DATABASE_URL=sqlite:///try.db` in `.env`.

## Development and production

Each has its own settings, database and files folder. The server refuses to start when they are mixed up:

- A development database and files folder have a name ending in `_dev` or `_test`; the production ones never do.
- Production needs `https://` for its own address and for the admin panel's.

## Rules

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
- A table changes only through a new file in `migrations/`.
