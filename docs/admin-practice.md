# Admin practice server check, 29 December 2026

**Keep the trial open.** SQLite setup and backup passed. All starts were blocked.

Admin README `74712f6`, “Practice run with made-up files”. Two disposable backend `b8c4639` copies and homes. A lacked `.env`. B used `.env.example` with a dummy password and conflicting paths and origin. Exports won.

**P** used `~/prior_dev` and `~/prior_files_dev`. **T** selected `~/IslamMob-trial/trial_dev` and `~/IslamMob-trial/files_dev`. Both used disposable SQLite data. I checked settings before account creation.

| Command | Data | Output | A and B |
|---|---|---|---|
| `./scripts.sh backup` | P | `Backup made and checked: …/backups_of_prior_files_dev/…` | Pass |
| `mkdir -p ~/IslamMob-trial` | T | Silent, exit 0 | Pass |
| `export ISLAMMOB_ENVIRONMENT=development` | T | Silent, exit 0 | Pass |
| `export ISLAMMOB_DATABASE_URL="sqlite:///$HOME/IslamMob-trial/trial_dev"` | T | Silent, exit 0 | Pass |
| `export ISLAMMOB_FILES_DIR="$HOME/IslamMob-trial/files_dev"` | T | Silent, exit 0 | Pass |
| `export ISLAMMOB_ADMIN_ORIGINS="http://localhost:8100"` | T | Silent, exit 0 | Pass |
| `./scripts.sh create-admin` twice | T | `Admin account saved.` Both migrations on first use | Pass |
| `ls ~/IslamMob-trial` after first setup | T | `trial_dev` | Pass |
| `./scripts.sh start` after each setup | T configured | `[Errno 1] Operation not permitted`, exit 3 | Fail |
| `./scripts.sh backup` | T | `Backup made and checked: …/backups_of_files_dev/…` | Pass |

SQLite created its own database. Each backup contained one admin and one manually staged test PDF matching all 592 bytes. P stayed unchanged. All processes exited before cleanup. Both temporary trees were removed.

The sandbox denied binding `127.0.0.1:8000`. Live isolation remains unverified. `with-postgres.sh ./scripts.sh test` stopped before pytest at `shmget` (shared memory denied). Approval requests failed. PostgreSQL setup and backup remain unverified. Automatic creation requires database creation privileges (`app/db.py` lines 147–163). Offline `./scripts.sh check` passed lint but lacked FastAPI for the build. The audit did not run.

## Naming

`trial.db` breaks convention but SQLite accepted it twice. Keep `trial_dev`. See `app/settings.py` lines 15, 58, 64 and 70.

```python
PRACTICE_NAMES = ("_dev", "_test")
if not self.database_url.startswith("sqlite:///"):
    if not name or name.endswith(PRACTICE_NAMES) == production:
if not self.files_path.is_absolute() or self.files_path.name.endswith(PRACTICE_NAMES) == production:
```

## Admin README replacement

Replace the untested warning with “Account setup and SQLite backups passed. Server startup remains unverified.” Replace both setup blocks and intervening text below. Repeating this in A and B stopped at `File exists` before changing accounts.

> In one new terminal inside the backend, paste this whole block. Use a made-up email and password. Stop on any error. If the folder exists, leave it alone and close this terminal. Continue only after “Admin account saved” and keep using this terminal.

```bash
mkdir ~/IslamMob-trial &&
export ISLAMMOB_ENVIRONMENT=development &&
export ISLAMMOB_DATABASE_URL="sqlite:///$HOME/IslamMob-trial/trial_dev" &&
export ISLAMMOB_FILES_DIR="$HOME/IslamMob-trial/files_dev" &&
export ISLAMMOB_ADMIN_ORIGINS="http://localhost:8100" &&
./scripts.sh create-admin
```
