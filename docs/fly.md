# Fly.io for development testers

**1 January 2027. Not deployed. Stay on the Mac with `./scripts.sh start`.** No account, payment or deployment was made. Production stays separate and is not covered here.

## Is it free? As far as I remember, no

**Everything below is from memory. Nothing was checked today** (the agents have no internet). Confirm on the price pages before deciding.

| What | Remembered price (US dollars) |
|---|---|
| Free plan for a new account | None. Only a trial: 2 machine-hours or 7 days, whichever ends first, and trial machines stop after a few minutes. A card is needed to go on |
| Server: 1 shared CPU, 512 MB | About $3.20 a month if it runs all month. Stopped, only its system disk: about $0.15 per GB a month |
| Disk (volume), 3 GB | $0.15 per GB a month: about $0.45, also while the server is stopped |
| Disk snapshots | First 10 GB free, then about $0.08 per GB a month |
| Public address | Shared IPv4 and IPv6 free. A dedicated IPv4 about $2 a month |
| Downloads by users | About $0.02 per GB in Europe and North America, $0.04 to $0.12 elsewhere |
| Deploys | A build machine can add small charges |
| Managed PostgreSQL, smallest | About $38 a month, plus about $0.28 per GB |
| PostgreSQL that we run ourselves on a 256 MB machine | About $2 a month plus its disk. We then look after it and set up its TLS (not built) |
| Cloudflare R2 (later, Quran files only) | 10 GB free, no charge for downloads. It cannot hold PostgreSQL |

Check: [trial](https://fly.io/docs/about/free-trial/), [prices](https://fly.io/docs/about/pricing/), [billing](https://fly.io/docs/about/billing/), [Managed PostgreSQL](https://fly.io/docs/mpg/), [R2](https://developers.cloudflare.com/r2/pricing/). Look also for a spending limit: I know of none.

## Options while it is not free

| | Per month (from memory) | The catch |
|---|---|---|
| **A. Mac only, as today (recommended)** | $0 | Testers elsewhere cannot reach the server. The apps use what they saved |
| B. Mac with a Cloudflare Tunnel | $0. An address that stays needs a domain, about $10 to $15 a year | The Mac must stay awake. Needs a code change first: `ISLAMMOB_HOSTED=true` demands TLS even to a database on the same computer |
| C. Fly with our own PostgreSQL | About $6 | A card. We run and secure the database ourselves |
| D. Fly with Managed PostgreSQL | About $42 or more | A card |

**Go on only if the founder accepts the confirmed cost.**

## Steps for the founder

The `fly` commands are from memory. If one is refused, run it with `--help` and stop if unsure. All run on the Mac, in the `IslamMob-backend` folder, from a version whose check on GitHub passed.

**1. Install, sign in, make the app**

```sh
brew install flyctl
fly auth signup                     # or: fly auth login
export FLY_APP=islammob-dev-xxxx    # your own name; the address becomes https://NAME.fly.dev
export FLY_REGION=fra               # Frankfurt
fly apps create "$FLY_APP"
```

The two `export` lines are needed again in every new Terminal window.

**2. Database.** In the Fly dashboard make a private PostgreSQL 17 in the same region (paid, see above). In it make the database `islammob_dev` and a user that may create tables in that database only, not an administrator.

**3. Settings.** Run this, type the lines with your own values, then press Ctrl-D. The values do not go into the command history, the code or git.

```sh
fly secrets import --app "$FLY_APP" --stage
```

```
ISLAMMOB_DATABASE_URL=postgresql://USER@HOST:5432/islammob_dev?sslmode=require
ISLAMMOB_DATABASE_PASSWORD=
ISLAMMOB_PUBLIC_URL=https://NAME.fly.dev
FORWARDED_ALLOW_IPS=172.16.0.0/12
```

| Name | What it is |
|---|---|
| `ISLAMMOB_DATABASE_URL` | Without the password. `sslmode=require` at least. Fly's own `DATABASE_URL` is ignored |
| `ISLAMMOB_DATABASE_PASSWORD` | **The secret** |
| `ISLAMMOB_PUBLIC_URL` | The server's `https://` address |
| `FORWARDED_ALLOW_IPS` | Whom to believe about a visitor's address. `172.16.0.0/12` is where I remember Fly's proxy connecting from; step 7 tests it. Never `*`: the server refuses to start |
| `ISLAMMOB_ADMIN_ORIGINS`, `ISLAMMOB_INVITE_URL` | Only once the panel and the invitation page are online, both `https://` |
| `ISLAMMOB_DATABASE_CONNECTIONS` | Only if the database allows few. Default 10 |

`ISLAMMOB_ENVIRONMENT`, `ISLAMMOB_HOSTED`, the files folder and the port are already in `fly.dev.toml`.

**4. Disk: 3 GB.** With the files in the folder it holds them and one backup of them, so keep uploaded files under about 1 GB. To keep them in Cloudflare R2 instead, follow [r2.md](r2.md) and add its five settings in step 3. The disk is still used for uploads and backups.

```sh
fly volumes create files_dev --size 3 --region "$FLY_REGION" --app "$FLY_APP"
```

**5. Deploy without a public address**

```sh
fly config validate --config fly.dev.toml --app "$FLY_APP"
fly deploy --config fly.dev.toml --app "$FLY_APP" --primary-region "$FLY_REGION" --ha=false --no-public-ips
fly logs --app "$FLY_APP"           # Ctrl-C to leave
```

**6. Wake it, open its shell, check, make the admin**

```sh
fly machine list --app "$FLY_APP"          # there must be exactly one; note its ID
fly machine start ID --app "$FLY_APP"      # it stops by itself when idle; run this again if so
fly ssh console --app "$FLY_APP"
```

You are now the administrator (`root`) on the server. The server itself runs as user `islammob` (10001). **Give every command through `$run`**, which switches to that user. Never run `python -m app.manage` here: it would leave files the server cannot change. Type the first line again in every new shell.

```sh
run='python -I -S /srv/islammob/app/volume.py'
printenv ISLAMMOB_HOSTED ISLAMMOB_ENVIRONMENT      # must say: true, development
$run --check && echo ready                         # health: database, tables, files folder
python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/docs')"   # must end in: 404
$run manage create-admin                           # a new long password, only for testers
```

**Database TLS.** `ready` appears only if the connection really uses TLS. If the log says the secure connection failed, **stop**. Do not lower `sslmode`. I have not verified that Fly's database offers TLS on its private network.

**7. Public address, then the visitor's address, before anyone is given it**

```sh
fly ips allocate-v4 --shared --app "$FLY_APP"
fly ips allocate-v6 --app "$FLY_APP"
fly ips list --app "$FLY_APP"
fly secrets set --app "$FLY_APP" "FORWARDED_ALLOW_IPS=172.16.0.0/12,THE_IPV4,THE_IPV6"
curl "https://$FLY_APP.fly.dev/health/ready"
```

The app's own two addresses are listed because I remember Fly adding them after the visitor's. Now try wrong sign-ins. Do all three lines within a few minutes (a server that stopped in between forgets who tried). Your own sign-in is then blocked for 15 minutes.

```sh
curl -s -o /dev/null -w '%{http_code}\n' "https://$FLY_APP.fly.dev/v1/admin/login" \
  -H 'Content-Type: application/json' -d '{"email":"x@example.org","password":"wrong"}'
```

| Do | It must print |
|---|---|
| On home internet, 6 times | `401` five times, then `429` |
| Connect the Mac to your phone's hotspot, once | `401` |
| Back on home internet, once, with `-H 'X-Forwarded-For: 192.0.2.1'` added | `429` |

If any line differs, take the address away (`fly ips release ADDRESS --app "$FLY_APP"`, for each) and give the result to the Backend Developer. Also finish the [security checklist](security.md), and find out how long Fly keeps visitors' addresses in its own logs.

## Backup: make, copy off, prove, delete

Do this before every deploy and after uploading files. Nothing does it by itself. In the server's shell (step 6):

```sh
$run manage backup                                 # it prints the new folder's name: FOLDER below
tar -C /data/backups_of_files_dev -czf /tmp/backup.tgz FOLDER
```

On the Mac. A backup holds the admin's email and password hash: keep it on a Mac with FileVault on, never in git.

```sh
mkdir -p -m 700 ~/IslamMob-data/from_fly
fly ssh sftp get /tmp/backup.tgz ~/IslamMob-data/from_fly/backup.tgz --app "$FLY_APP"
tar -xzf ~/IslamMob-data/from_fly/backup.tgz -C ~/IslamMob-data/from_fly && rm ~/IslamMob-data/from_fly/backup.tgz
```

Prove it by restoring into a separate practice database on the Mac:

```sh
ISLAMMOB_DATABASE_URL=postgresql://postgres@localhost:5432/islammob_flycheck_dev \
ISLAMMOB_FILES_DIR=$HOME/IslamMob-data/files_flycheck_dev \
./scripts.sh restore "$HOME/IslamMob-data/from_fly/FOLDER"
```

Only after it says `Restored into development`, delete the copy on the server, in its shell, so the disk does not fill. Delete older ones there too, once each was copied and proved the same way (`ls /data/backups_of_files_dev`).

```sh
rm -r /data/backups_of_files_dev/FOLDER /tmp/backup.tgz
```

## Restore onto the server

Read the [restore precautions](../README.md#backup-and-restore) first, above all about withdrawn Quran copies. Take the public address away (`fly ips release`, step 7), so nobody reaches the server meanwhile. Then on the Mac:

```sh
tar -czf /tmp/restore.tgz -C ~/IslamMob-data/from_fly FOLDER
fly ssh sftp shell --app "$FLY_APP"      # then type:  put /tmp/restore.tgz /tmp/restore.tgz
```

In the server's shell:

```sh
mkdir /data/restore && tar -xzf /tmp/restore.tgz -C /data/restore && chown -R islammob /data/restore
$run manage restore /data/restore/FOLDER           # type the words it asks for
rm -r /data/restore /tmp/restore.tgz
```

Then check what phones would be told, still in the server's shell:

```sh
python -c "import urllib.request as u; [print(u.urlopen('http://127.0.0.1:8000/v1/' + p).read().decode()) for p in ('mushafs', 'hijri')]"
```

Only if both are right, do step 7 again. Delete `/tmp/restore.tgz` on the Mac.

## Go back to the version before

```sh
fly releases --image --app "$FLY_APP"    # copy the image of the last good release
fly deploy --config fly.dev.toml --app "$FLY_APP" --image THAT_IMAGE --ha=false --no-public-ips
```

The disk and database stay. Database changes only add, so the older server runs on them; it refuses to make or restore a backup of the newer database. Back up **before** each deploy.

## Stop paying

A stopped server and its disk are still billed. `fly apps destroy "$FLY_APP"`, and delete the database in the dashboard.

## What is checked, and what is not

The [check on GitHub](../.github/workflows/check.yml) is set to build the Fly image, start it on an empty disk owned by `root` against a PostgreSQL with TLS, and check that the server runs as 10001 and that the health and backup commands work. It deploys nothing and holds no deploy token. **These container steps have not run yet:** they first run at the next push to `dev`. **Not tested:** anything on Fly itself, its commands, database, proxy and cold start. Waking can take more than the app waits; [what the apps then do](api.md#7-when-the-server-is-down-and-what-the-phone-checks): saved copies stay readable, no update window appears, and new downloads wait.
