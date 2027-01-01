# Moving the server to a host

**1 January 2027. Keep using the Mac.** The founder corrected the hosting plan on 30 December. There is no existing DigitalOcean hosting to reuse. See [Fly.io for testers](fly.md) for the zero-cost condition and development settings. The comparison at the end is historical. GitHub builds and starts the image on pushes to `dev` and pull requests.

## The container image

`Dockerfile` makes one image of the production server. It holds the code, the database changes and exact package versions, and no secret and no `.env`. The pipeline builds it and publishes nothing. With `--build-arg RUNTIME=fly` it makes the [Fly variant](fly.md), which starts as `root` only to give a new disk to user 10001.

On every start it:
1. Checks that the files folder can be written to.
2. Runs the database changes that have not run yet: all together or not at all, and one server at a time.
3. Serves on port `PORT` (8000 if not set), without a request log. If anything is wrong it stops and says what.

### Production settings

Set them as environment variables in the host's settings, never in the repository.

| Variable | Value |
|---|---|
| `ISLAMMOB_DATABASE_URL` | `postgresql://USER@HOST:5432/islammob`, without the password. The name must not end in `_dev` or `_test`. Over a network add `?sslmode=require`. A host that writes `postgres://`: change it to `postgresql://` |
| `ISLAMMOB_DATABASE_PASSWORD` | The database password. Secret |
| `ISLAMMOB_DATABASE_CONNECTIONS` | The most connections the server opens at once, 10 if not set. See "DigitalOcean" |
| `ISLAMMOB_PUBLIC_URL` | The server's own `https://` address |
| `ISLAMMOB_ADMIN_ORIGINS` | The admin panel's `https://` address. Empty until the panel is online |
| `ISLAMMOB_INVITE_URL` | The invitation page's `https://` address, without `?` or `#`. Empty until that page is online. Links already shared keep this address, so choose one that will stay |
| `FORWARDED_ALLOW_IPS` | The address of the host's proxy, see below |
| `ISLAMMOB_FIREBASE_PROJECT` | Only while importing |

`ISLAMMOB_ENVIRONMENT=production` and `ISLAMMOB_FILES_DIR=/data/files` are already in the image.

### What any host must give

- **HTTPS** in front of the server.
- **A disk at `/data` that stays** when the server is updated, writable by user number 10001. Without it the Quran files are lost at the next update.
- **PostgreSQL 17**, with an account that owns only this database and is not an administrator.
- **Health check path** `/health/ready` (database, tables, files folder). For an uptime alarm use the same.
- **One copy of the server only:** the files are on its disk, and it counts wrong sign-ins and new invite codes and installs in memory.
- **No automatic deploy from a branch** until the founder asks for it: only the founder releases.

### First start

In the host's shell, inside the running server:

```bash
python -m app.manage create-admin   # a long password made only for production
python -m app.manage import         # then: python -m app.manage compare
```

Then follow `docs/api.md`, section 8, step 5 (reviews and withdrawals). Then test the proxy: make 6 wrong sign-ins from one network, and sign in from another (such as mobile data). The second must work. If it doesn't, `FORWARDED_ALLOW_IPS` is wrong. Never set it to `*` unless the proxy replaces `X-Forwarded-For`.

### Updating, going back, moving

- **A database change only adds.** It never removes or renames, so the image before still works and going back means starting it again.
- **Moving to another host:** copy the database (`pg_dump`) and `/data/files`, start the same image there, then point the address to it.
- **Backups.** The image includes `python -m app.manage backup` and `python -m app.manage restore <folder>`. They use the database driver directly. Follow the [restore precautions](../README.md#backup-and-restore) and test recovery off the host.

## An address of our own (needed with every host)

The server's address is built into each published app. If it is the host's address (such as `….onrender.com`), leaving that host breaks those apps' connection. **Buy a domain name (about $10 to $15 a year) before the first release that uses the server.**

## Historical comparison from 29 December 2026

### DigitalOcean

- **A Droplet** (a rented computer) keeps the Quran files on its disk and runs this image. PostgreSQL on the same Droplet allows 100 connections by default.
- **A Managed Database** allows few connections on the small plans. From memory, **not checked**: about 22 with 1 GB of memory, 47 with 2 GB, 97 with 4 GB. The server's default of 10 stays under all of them, also when an update briefly runs the old and the new server side by side.
- **App Platform** has no disk that stays (from memory, **not checked**), so it could not hold the Quran files as the server is built today.

The server runs as one process, so a faster processor core helps far more than more cores. Measure there before counting on a number: `docs/load.md`.

### Other hosts

**Prices and limits are from memory, not checked today. Confirm them on the host's price page before buying.** Distances are rough estimates, not measured. Whether each host accepts your card and country is **not verified**.

| | A. Render (Frankfurt) | B. Hetzner (Germany) | C. AWS (Bahrain or UAE) |
|---|---|---|---|
| What it is | The host runs our image, the database and a disk | One rented computer; we run everything on it | A rented computer as in B, with more parts to set up |
| Per month | About $14 (server $7, database $6, 1 GB disk) | About €5 to €8, with its backup | About $15 to $25; with AWS running the database, $35 to $45 |
| Download traffic | About 100 GB included, then about $15 to $30 per 100 GB | About 20 TB included | About 100 GB included, then about $11 per 100 GB |
| Round trip to Cairo, Casablanca | About 40 to 70 ms | The same | About 100 to 150 ms |
| Round trip to Riyadh, Dubai | About 90 to 130 ms | The same | About 10 to 40 ms |
| Backups | Database: go back to any moment of the last 3 days. Disk: daily | Whole computer daily, 7 kept. A copy elsewhere is ours to set up | Ours to set up (automatic for an AWS-run database) |
| HTTPS, system updates | The host | We | We |
| Effort | Low | High: set up once, then care every month | Highest |

**Distance matters little here.** The apps never wait for the server, the answers are tiny, and a Quran file is downloaded once.

**Traffic matters more.** If one Quran copy is 100 MB (the real sizes are not known yet), 100 GB is about 1,000 downloads in a month. 10,000 downloads would cost about $135 to $270 extra on Render, about $100 on AWS and nothing on Hetzner.

### Earlier recommendation, superseded on 30 December

Nobody on the team watches a server day and night, and the developer agents can't sign in to one. With Render there is no system to patch, and HTTPS and database backups come with it. It costs about $100 a year more than Hetzner.

**Look at the traffic each month, daily in Ramadan.** If downloads pass about 1,000 a month, either move to Hetzner (same image, same domain) or put a file cache in front; a cache must then be emptied when a Quran copy is withdrawn.

Check on the first deploy (not verified):
- the disk can be written by user 10001 (the start stops and says so if not);
- what `FORWARDED_ALLOW_IPS` must be (the test under "First start");
- the largest Quran file uploads through its proxy;
- how long it keeps its own logs of visitors' addresses. Turn off or shorten what can be, and name the host on the privacy page.

A disk on Render also means each update stops the server for a short moment. The apps then use what they saved.
