# IslamMob backend

FastAPI server for the IslamMob phone app and its admin panel. It needs Python 3 and PostgreSQL.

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

The tests use a throwaway SQLite file and never touch your database. The check on GitHub runs them on PostgreSQL (`ISLAMMOB_TEST_DATABASE_URL`, a database whose name ends in `_test`, which is emptied).

To try the server without PostgreSQL, set `ISLAMMOB_DATABASE_URL=sqlite:///try.db` in `.env`.

## Rules

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
- A table changes only through a new file in `migrations/`.
