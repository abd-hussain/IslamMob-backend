# IslamMob backend

FastAPI server for the IslamMob phone app and its admin panel.

```bash
./scripts.sh start
```

Then open http://localhost:8000/docs. The first start installs the packages.

```bash
./scripts.sh test
```

- Settings come from the environment, see `.env.example`. Never commit `.env`.
- Branches: `dev` for development, `main` for production.
- The API is described in `docs/api.md` before it is built.
