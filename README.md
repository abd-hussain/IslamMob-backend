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

## Test

```bash
./scripts.sh test
```

The tests use a throwaway SQLite file and never touch your database. The check on GitHub runs them on PostgreSQL (`ISLAMMOB_TEST_DATABASE_URL`). That database is emptied, so the database that really opens must have a name ending in `_test`.

`./scripts.sh check` analyses the code (ruff) and builds the server with only the packages it needs. GitHub runs `check` and `test` with Python 3.11 and 3.14.

To try the server without PostgreSQL, set `ISLAMMOB_DATABASE_URL=sqlite:///try.db` in `.env`.

## Development and production

Each has its own settings and its own database. The server refuses to start when they are mixed up:

- A development database has a name ending in `_dev` or `_test`; the production database never does.
- Production needs `https://` for its own address and for the admin panel's.

## Rules

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
- A table changes only through a new file in `migrations/`.
