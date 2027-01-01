# Fly.io for development testers

**1 January 2027. Stay on the Mac with `./scripts.sh start`.** The offline workspace has no current Fly.io terms. No account, deployment or payment has been made. The template is for a possible trial. Production stays separate.

## Before opening an account

Confirm the following for a **new** account and the chosen region. Record the date, currency, limits, expiry and total for the full tester period, including idle days. These are places to check, not verified quotes.

| Check | What to include |
|---|---|
| [Trial](https://fly.io/docs/about/free-trial/) and [billing](https://fly.io/docs/about/billing/) | Card at signup or later, temporary hold, trial hours and days, automatic charges, hard spending limit. Exclude old customer allowances. |
| [Pricing](https://fly.io/docs/about/pricing/) | One shared CPU with 512 MB, running and stopped costs, builds, IP addresses, outgoing downloads, persistent volume and snapshots. |
| [Managed PostgreSQL](https://fly.io/docs/mpg/) | Smallest compatible PostgreSQL 17 plan, minimum monthly charge, data disk, backups and transfer. Running PostgreSQL ourselves would also need a machine, persistent disk and recovery plan. |
| [R2](https://developers.cloudflare.com/r2/pricing/) | Later, check storage, operations, backups and any traffic still passing through Fly. R2 cannot run PostgreSQL. |

**Stop if any cost is unknown or above $0.** A short credit or sleeping app cannot establish free hosting. If paid, take the itemized quote back to the founder alongside the existing Mac ($0 extra hosting). No replacement host has been chosen.

## Founder only, after the cost check

1. Use a passing `dev` revision. Set `FLY_APP` and `FLY_REGION` locally for a new tester app. Check the commands against the installed Fly CLI. Create the empty app with `fly apps create "$FLY_APP"`. Keep it private until the checks below pass.
2. Provision a separate private PostgreSQL 17 database ending in `_dev`. Give its non-admin owner schema creation rights in that database only. Use the direct connection for migrations. In the Fly dashboard set the following for this app alone. Keep values out of git, build arguments, command history and logs.

   | Name | Purpose |
   |---|---|
   | `ISLAMMOB_DATABASE_URL` | Password-free `postgresql://` address with database name and TLS. Prefer `sslmode=verify-full` with the provider's CA, minimum `sslmode=require`. Fly's generic `DATABASE_URL` is ignored. |
   | `ISLAMMOB_DATABASE_PASSWORD` | Database secret |
   | `ISLAMMOB_DATABASE_CONNECTIONS` | Default 10. Leave room under the provider limit for migrations and backups. |
   | `ISLAMMOB_PUBLIC_URL` | Tester API's HTTPS origin |
   | `ISLAMMOB_ADMIN_ORIGINS`, `ISLAMMOB_INVITE_URL` | Dedicated HTTPS panel origin and invitation page. Leave unset until available. |
   | `FORWARDED_ALLOW_IPS` | Verified proxy sources only. Never use a wildcard. Follow the [proxy checks](hosting.md#first-start) before admitting testers. |

3. Size the persistent volume for uploads and backups. Set `FILES_GB` to that size and run `fly volumes create files_dev --size "$FILES_GB" --region "$FLY_REGION" --app "$FLY_APP"`. Ensure UID 10001 can write to the mounted `/data`. If a maintenance machine is needed to set ownership, include its cost. **R2 is pending.** Use only sample files until R2 storage and recovery are tested.
4. Validate the template and start one machine without public addresses. The image checks storage and applies migrations before serving. One machine keeps files and in-memory limits together.

   ```sh
   fly config validate --config fly.dev.toml --app "$FLY_APP"
   fly deploy --config fly.dev.toml --app "$FLY_APP" --primary-region "$FLY_REGION" --ha=false --no-public-ips
   ```

5. Check one machine is running. In its interactive shell as the app user in `/srv/islammob`, run `python -m app.manage create-admin` with a new tester login. Check `/health/ready` returns 200 and `development`, `/docs` returns 404 and a sample file survives a restart. Test recovery below.
6. Before enabling public traffic, complete the [security checklist](security.md), including proxy trust and log retention. Only the founder may enable the approved addresses. Verify HTTPS, sign-in limits from two networks and a resumed download through the proxy before distributing a tester build.

## Recovery and checks

Daily and before updates, run `python -m app.manage backup` as the app user. Securely export the checked folder under `/data/backups_of_files_dev` to encrypted storage off Fly. Check available space. Scheduling and export are manual. Test `python -m app.manage restore <folder>` on an isolated, stopped development copy. Follow the [withdrawal safeguards](../README.md#backup-and-restore). Verify the files, withdrawals and Hijri authorities before letting anyone connect. For a failed update, restart the previous image against the same volume and database.

The [workflow](../.github/workflows/check.yml) runs pytest including `tests/test_fly.py`, analysis, build, dependency audit and the Docker smoke test. No deploy token or release trigger. Local tests check TOML and application behavior. Fly CLI validation, cold starts and remote recovery still require a real trial. Waking can exceed five seconds. [Offline rules](api.md#7-when-the-server-is-down-and-what-the-phone-checks) keep saved copies readable, skip update prompts and defer new downloads.
