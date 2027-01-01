# IslamMob backend

FastAPI server for the IslamMob phone app and its admin panel. It needs **Python 3.11 or newer** (the `python3` that runs in your terminal; the one that comes with macOS tools can be older) and PostgreSQL.

## Once on a new computer

1. Copy `.env.example` to `.env` and write your PostgreSQL password after `ISLAMMOB_DATABASE_PASSWORD=`.
2. `./scripts.sh create-admin` asks for the admin's email and a new password. Use one made only for development.

## Start

```bash
./scripts.sh start
```

Then open http://localhost:8000/docs. Both `create-admin` and `start` install missing packages and bring the tables up to date. In development, either command creates `islammob_dev` if missing, provided PostgreSQL is running and your account can create databases.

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

For PDF page counts the Mac uses its built-in PDFKit. On Linux the server needs `qpdf` (included in the container image). If the reader or file is unavailable, the panel receives a null count. Check the file and both page lists manually before recording a review.

Uploaded files are kept outside the project, in `~/IslamMob-data/files_dev` (`ISLAMMOB_FILES_DIR`). `./scripts.sh backup` saves them together with the database. For testers' server they can be kept in a private Cloudflare R2 bucket instead: [docs/r2.md](docs/r2.md) has the steps, the free limits and how to move the files (`./scripts.sh copy-files`).

When the server can count a PDF's pages, a `passed` review is refused if a sorah or juz starts past the last one.

**Entering a Hijri month**. Read the country and authority ID from `GET /v1/hijri` (such as `JO` and `general-iftaa-department` on a new server). Once signed in, use `PUT /v1/admin/hijri/{country}/{authority}/months/{month}` with the Gregorian day the month starts. An example is `1448-09` and `{"starts_on": "2027-02-08"}`. Enter only what was announced. The rules are in `docs/api.md`, section 5.

**How many installs each invite link brought:** signed in the same way, run `GET /v1/admin/referrals`. The invitation routes are in `docs/api.md`, section 4.

## Backup and restore

```bash
./scripts.sh backup                      # saves the database and the files, then checks the copy
./scripts.sh restore <folder of backup>  # puts it back; `backup` prints the folder's name
```

With the files in Cloudflare R2 (`ISLAMMOB_STORAGE=r2`, [docs/r2.md](docs/r2.md)) the same two commands download them from R2 and put them back there.

**Backup.** Each one is a new folder in `~/IslamMob-data/backups_of_files_dev` (beside the files folder). The server may keep running. The folder gets its name only after it was read back and every file matched its SHA-256. A file on the server that is missing or damaged stops the backup, with its name and the files folder: upload that file again, or copy it into the files folder from the `files` folder of an older backup, then repeat. Old backups are never deleted.

A backup on the same Mac does not help if the Mac is lost. To write it to another disk: `./scripts.sh backup /Volumes/MyDisk/islammob`. A backup holds the admin's email and password hash, so keep it private and never put it in git.

**Restore.** Stop the server first. Then:

- A broken or changed backup is refused before anything is touched.
- A backup of development is never restored into production, nor the other way round.
- If the server already holds data, you must type `replace <database name>`. The database then holds exactly what the backup held, except the history of changes. This happens all at once or not at all. Files are only added or repaired, never deleted.
- **The history of changes is never emptied by a restore** ([docs/api.md](docs/api.md), "History"): what the server holds and what the backup holds are kept together. When it is done, the command lists every Quran copy whose state, review result, riwayah or replacement, and every Hijri date, that it changed, and the history keeps the same list. A restore into a **new** database has only the backup's history: keep the old database if you need what came after.
- A backup made before a Quran copy was withdrawn is refused, so that the copy is not shown again. See below.
- Before you confirm, the command names the Quran copies that would be shown again (such as one hidden since), those published since that would vanish from the server, those whose later "failed" review would be undone, and those whose riwayah would go back to an earlier one. It also names the Hijri authorities that differ from the backup's and the announced months that would change. A starting authority that is newer than the backup is named too, and is added again after the restore.
- Everyone signs in to the panel again, with the password of the day of the backup. `./scripts.sh create-admin` sets a new one.
- Afterwards, look at the app settings and the Quran list in the panel: they are those of that day.

### When the backup is older than a withdrawal

Use a newer backup if there is one. If there is none, restore into a new database and withdraw the copy again. A server can only withdraw while it runs, so nobody else may reach it meanwhile.

1. Turn off any tunnel or forwarding to this server. `./scripts.sh start` by itself listens only on this Mac.
2. Start the server, sign in at http://localhost:8000/docs (press **Authorize**, as above), run `GET /v1/admin/mushafs` and keep the answer in a file: it has what you need below. Stop the server.
   - With the files in Cloudflare R2 (`ISLAMMOB_STORAGE=r2`), now run `ISLAMMOB_STORAGE=local ./scripts.sh copy-files`, **before** step 3, while `.env` still names the old database. It brings the files into the files folder, where step 5 looks for them. Read any `NOT copied` line.
3. In `.env`, change the database name in `ISLAMMOB_DATABASE_URL` to one that does not exist yet and ends in `_dev`, such as `islammob_restored_dev` (without that line: `postgresql://postgres@localhost:5432/islammob_restored_dev`). The old database stays as it is.
4. `./scripts.sh restore <folder of backup>`, and type the words it asks for.
5. `./scripts.sh start`, sign in, and **at once** withdraw every copy the refusal named, with `POST /v1/admin/mushafs/{id}/withdraw` (`confirm_id` is the id again; `replaced_by` and `replacement_coming` as before; a replacement must be published first). The `revision` to send is in `GET /v1/admin/mushafs`, and in the answer to each step.
   - **A copy that is not in the backup, or was not yet published in it,** needs more first. Upload its PDF and preview picture with `POST /v1/admin/files` (they are still in the files folder, under the names in your file). Save it with `PUT /v1/admin/mushafs/{id}` under **the same id**, then `.../review`, `.../publish`, and `.../withdraw`. Here "passed" only lets you withdraw it: write that in the review's note.
   - If saving refuses the id (only a copy brought from Firebase can have such an id), `./scripts.sh import` adds it again under that id, if Firebase still lists it. Then withdraw it.
6. Compare the Quran list with your file: add the newer copies again, hide what was hidden, and record every "failed" review again.
7. Only now turn the tunnel or forwarding back on.

If the old database is lost, you have no file from step 2, and the server cannot know what was withdrawn since the backup: it restores without refusing. Turn off the tunnel first, restore, and withdraw those copies again as in step 5 before anyone else can reach the server.

## Test

```bash
./scripts.sh test
```

The tests use a throwaway SQLite file and never touch your database. The check on GitHub runs them on PostgreSQL (`ISLAMMOB_TEST_DATABASE_URL`). That database is emptied, so the database that really opens must have a name ending in `_test`.

How many phones the server can serve at once, and how to measure it again: `docs/load.md`.

`./scripts.sh check` analyses the code (ruff), builds the server with only the packages it needs, and fails if one of them has a known security problem (pip-audit, which asks the internet). GitHub runs `check` and `test` with Python 3.11 and 3.14.

The security review, and what must be done before the server goes on the internet: `docs/security.md`.

To try the admin panel on made-up data, without PostgreSQL, run `bash scripts.sh practice` in `IslamMob-admin`. It sets its own database and files folder, which win over `.env`. See [the admin practice check](docs/admin-practice.md).

## On a host

Keep using the Mac. [Fly.io for testers](docs/fly.md) is conditional on verifying zero cost for a new account, including PostgreSQL and storage. The [container guide](docs/hosting.md) covers the shared image. GitHub checks it without publishing.

## Development and production

Each has its own settings, database and files folder. The server refuses to start when they are mixed up:

- Use names ending in `_dev` or `_test` for development databases and files folders. Production refuses those names. The server checks PostgreSQL names and files folders. SQLite is development only and its filename is unchecked.
- Production needs `https://` for its own address and for the admin panel's.

## Rules

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
- A table changes only through a new file in `migrations/`.
