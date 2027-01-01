# Security review before the server goes on the internet

29 December 2026. Sign-in, tokens, uploads, files, CORS, headers, errors and packages. The server still runs only on the founder's Mac, in development.

## Corrected (tests: `tests/test_security.py`, `tests/test_setup.py`)

| Was | Now |
|---|---|
| **High.** A stranger's 5 wrong passwords blocked the founder's sign-in, again every 15 minutes | 5 per address, 50 for all together. The address is held in memory only. Only two passwords are checked at once, so the higher total cannot use up the memory |
| **Medium.** `/docs` and the list of routes would be open in production, and `/docs` loads another company's script | Local development only. The [tester template](fly.md) disables them too |
| **Low.** An added last `/` redirected to whatever host name the caller sent, as `http` behind a proxy | 404, no redirect |
| **Low.** No security headers; the server said which program it runs | `nosniff` always, `Strict-Transport-Security` on a host, no `Server` header |
| **Low.** Only `.env` was kept out of git | Every `.env.*` too, except the example |
| Nothing looked for known problems in the packages | `./scripts.sh check` (and so GitHub) runs pip-audit. It found none on 29 December |

Looked at and left as it is: tokens (random, only their hash is saved, 8 hours, logout), password storage (scrypt), upload checks (sign-in, type and size before the body is read; size also while it arrives), file names (only a SHA-256 and a known ending; no path can leave the folder), CORS (only listed addresses; the one exception, added later, is the public `GET /v1/hijri`, which any page may read without cookies or sign-in), SQL (values are never pasted into a query), errors (no typed value sent back, a 500 says nothing).

## Invitations (added after that review, `tests/test_referrals.py`)

The first routes where anybody can write to the database (`docs/api.md`, section 4).

- **Kept:** codes, counts, times, and SHA-256 hashes of random numbers the app made up. No name, number, contact, device id or address. A counted install is saved without its code.
- **The key has one exact shape** (64 hex characters), so a phone number, email or device id sent by mistake is refused and not saved.
- **Limits:** one count for each key, none for one's own code, and from one address 30 new codes and 30 counted installs in a clock hour. Addresses are held in memory only.
- **Counts can be faked:** anybody can make up keys, and many addresses get many times the limit. Nothing may be rewarded for them. Stopping that needs the stores' app checks (App Attest, Play Integrity).
- **Rows can pile up** the same way. No name or file is in them, and nothing deletes them.
- Behind a proxy without `FORWARDED_ALLOW_IPS` (point 3 below), all phones share these limits.

## Left: before the server goes on the internet

**High: without these it must not go online.** They belong to choosing and preparing the host.

1. **HTTPS.** The server itself speaks plain `http`. The host or a proxy must add HTTPS.
2. **Production start: built** (`Dockerfile`, `python -m app.serve`, `docs/hosting.md`): no restart on code changes, no `Server` header, no request log. Never run `./scripts.sh start` on a host. Serve it at the root of its own address (not under a sub-path).
3. **The proxy must pass on the visitor's address.** uvicorn believes `X-Forwarded-For` only from `127.0.0.1`. For a proxy elsewhere, set `FORWARDED_ALLOW_IPS` to its address, as a real environment variable (`.env` does not work for it). Without this, every visitor looks the same and a stranger can block sign-in again. A tester server (`ISLAMMOB_HOSTED=true`) refuses to start without it, or with `*`. In production never set `*` unless the proxy replaces the header. Whether the value is right shows only behind the real proxy: [step 7 for Fly](fly.md#steps-for-the-founder).

**Medium**

4. **One password is the only lock** on the admin routes, which can force an update and publish Quran files. A second step is the founder's decision. Until then: a long random password, made only for production.
5. **Sign-in can still be blocked** by somebody with 10 or more addresses (50 tries). People already signed in stay. `create-admin` on the server ends the wait.
6. **No limit on how often the other routes are called**, or on slow senders. A flood can stop the server, and the apps then use what they saved (`docs/api.md`, section 7). The proxy needs limits and time-outs.
7. **Database:** its own account without administrator rights, and `sslmode=require` if it is on another computer. A tester server demands TLS, also on the same computer, and checks that the connection really has it. Production does not check: whoever sets it up must. `require` encrypts but does not prove who the database is; `verify-full` does, and needs the provider's certificate, which the image does not hold.
   **The Fly image starts as `root`**, only to give its disk to user 10001 (`app/volume.py`), then runs no server code as `root`. The host's shell is `root`: give commands through that file.

**With the files in Cloudflare R2** ([r2.md](r2.md), added 1 January 2027): the bucket stays private, the token is for that one bucket, and the keys are only in the environment. Phones never get an address or a signed link of R2. Not tried against a real account.

**Low**

8. An upload is checked only by how it begins. Only the admin can upload, and the reviewer checks each Quran copy.
9. A file not yet published can be downloaded by somebody who already knows its SHA-256.
10. A server killed during an upload, or while fetching a file from R2 to count its pages, leaves a `.upload-…` file or folder in the files folder. It is never served.
11. **Package versions: fixed** in `requirements.txt`. Rebuild the image to take system fixes for `python:3.14-slim` and its `qpdf` package. pip-audit checks only Python packages. The server reads page counts with PDFKit on the Mac and qpdf on Linux. Each reader runs without a shell or the server's settings and has a 10-second limit. The admin list waits up to 20 seconds for all counts together.
12. Backups (`./scripts.sh backup`) are not encrypted and hold the admin's email and password hash. Only their folder's permissions protect them. In production, keep a copy on another machine, encrypted, and make backups on a schedule: nothing does that yet.

**Outside this server:** version 2.1.0 keeps reading Firebase, whose security rules nobody has seen (`docs/api.md`, section 9).

**Not covered by this review:** the host, a test from the internet and the admin panel's own code.
The [local load test](load.md) measures how many phones the server answers; it does not test attacks.
