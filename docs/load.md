# Many phones opening together

29 December 2026. A real server process listening on the founder's Mac, the phones in a second process on the same Mac, a temporary **PostgreSQL**, the server started with the Mac's normal limit of 256 open files. Made-up data. No internet, no real phone, no real Quran file. **The Mac was busy with other work** (load average 8 to 19 during the last run), so the figures move from run to run.

## How many people, on this Mac

- **1,600 phones opening the app in the very same instant:** all answered in every run, the last after 2.2 to 3.4 seconds (the app waits 5).
- **3,200 in the same instant: not reliable.** It failed in all four of the last runs (from 2 % to 78 % of answers too late). Earlier the same day it passed, at 4.2 to 4.6 seconds.
- **600 phones a second, for 20 seconds:** all answered, also with a list of 10 Mushafs (the slowest after 0.5 seconds). At 800 a second the test ran out of network ports, and with 10 Mushafs answers also came too late.
- **200 Quran downloads at once,** each breaking off and going on: all answered in all five runs today (an earlier run had one failure). **At 300** two of three runs had cut downloads. **At 400** the runs were mixed.

Somebody who gets no answer in 5 seconds still has the app: it uses what it saved (`api.md`, section 7). A first start cannot download the Quran until a later try.

**These numbers are not DigitalOcean's.** A small rented computer is slower than this Mac, and HTTPS adds work. Measure there before counting on a figure.

## The first limit

| What grows | First limit | What the phone sees |
|---|---|---|
| Phones at the same moment | **The server's processor time.** One app opening (settings and list) costs 1 to 3 thousandths of a second here. It is one process, so a faster core helps far more than more cores | No answer in 5 seconds: the saved list is used, no update popup |
| Downloads at once, on this Mac | **The Mac's network** drops connections, also the server's to the database | A cut download, continued by the resume rule. Now and then an error 500 |
| Downloads, on a real host (**not measured**) | Probably outgoing bandwidth: 50 files of 100 MiB in one minute need about 700 megabits a second | Downloads get slower |

Every failed download in the last run had its line cut early: none arrived whole with wrong content. (The first run did not tell these two apart.) The app checks the SHA-256 before it uses a file anyway.

**Why the Mac drops connections:** an earlier run of the same day traced it to the Mac running out of network memory (`ENOBUFS`) at 400 downloads. It was not traced again. Linux manages this differently, so nothing was changed for it.

## What failed and was corrected

The "before" figures of the first three rows come from an earlier run of the same day and were not measured again.

| Found | Before | Now | Test in `tests/test_load.py` |
|---|---|---|---|
| The server ran out of open files (256 on a Mac) | 200 phones at once failed, and 100 downloads | It raises its own limit to 8,192 at start (`app/limits.py`) | `test_a_server_started_with_few_open_files…` |
| Up to 40 database connections, from 25 phones on | More than a small hosted database takes | 10 at most, `ISLAMMOB_DATABASE_CONNECTIONS` (`app/db.py`); the rest wait their turn | `test_no_more_database_connections…`, `test_phones_open_while_downloads…` |
| A new database connection for every request used up the network ports | With the two corrections above, 400 phones a second got errors | Connections are reused (`app/db.py`). A dropped, failed or old one is not | `test_the_next_request_gets_the_same_connection` and the three after it |
| A download broken off while the server was reading the disk left the file open | Up to 35 files still open after a row | The file is closed when the answer ends (`app/files.py`); 0 in every row | `test_a_download_that_breaks_off_closes_its_file_at_once` |

## Database connections and DigitalOcean

The most seen at once: **40 before, 10 now.** A network can drop a kept connection without a word, so the computer now notices in seconds, not minutes (`app/db.py`): a quiet connection after about 30 seconds (TCP keepalive), and a question that gets no receipt after about 5 (`tcp_user_timeout`, which works on Linux only). A real network drop was not tried: the test reads the settings on the connection.

What each DigitalOcean product allows: `hosting.md`.

## Results

One run of each row unless said. "Seconds" is the slowest answer; "failed" means at least one phone got no right answer in time. Lists of 2 and of 10 Mushafs.

| Phones at the same instant | 25 | 100 | 400 | 800 | 1,600 | 3,200 |
|---|---:|---:|---:|---:|---:|---:|
| 2 Mushafs, two runs | 0.05 | 0.13–0.15 | 0.53–0.62 | 1.04–1.46 | 2.21–2.30 | failed |
| 10 Mushafs, two runs | 0.05 | 0.16–0.17 | 0.66–0.76 | 1.24–1.49 | 2.57–3.36 | failed |

| Phones a second, for 20 seconds | 50 | 100 | 200 | 300 | 400 | 600 | 800 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2 Mushafs | 0.02 | 0.01 | 0.03 | 0.01 | 0.02 | 0.05 | failed (ports) |
| 10 Mushafs | 0.01 | 0.01 | 0.01 | 0.04 | 0.04 | 0.50 | failed |

**Phones that open while downloads are being sent** (10 Mushafs; 1,000 phones over 10 seconds; each download 8 MiB at 1 MiB a second):

| Downloads at once | 10 | 50 | 100 | 200 | 300 | 400 |
|---|---:|---:|---:|---:|---:|---:|
| Slowest answer to the phones | 0.04 | 0.04–0.06 | 0.12–0.23 | 0.56–0.59 | 0.57–0.68 | 0.41 |
| Sent in total, MiB a second | 10 | 49 | 97 | 186 | 270 | 370 |
| Runs without a failure | 3 of 3 | 3 of 3 | 3 of 3 | 3 of 3 | **1 of 3** | 1 of 1 |

**Downloads that stand still while 25 phones open,** then break off and go on: 10 to 200 passed in both runs (the last download done after 3 seconds at 200). 400 failed in the first run and passed in the second.

## Repeat

About 22 minutes. From the backend folder, in a Terminal:

```bash
export PATH="/Library/PostgreSQL/18/bin:$PATH"   # where createdb and dropdb are on this Mac
ulimit -n          # what this Terminal allows: 256 on an unchanged Mac
ulimit -n 10000    # room for the phones' side; the server is started with 256 whatever this says

createdb -h localhost -U postgres islammob_load_test
ISLAMMOB_TEST_DATABASE_URL=postgresql://postgres@localhost:5432/islammob_load_test \
  ./scripts.sh test -s tests/load.py
dropdb -h localhost -U postgres islammob_load_test
```

Use your own PostgreSQL user and port if they differ. If it asks for a password, put it in `~/.pgpass`, not in the command. **The test empties this database**, so its name must end in `_test`. Close other large programs first. `-k downloads` or `-k steady` runs a part of it.

`./scripts.sh test` alone runs a small version of this against a real server in a few seconds.

## Not tested

The internet, HTTPS, a proxy, mobile networks, DigitalOcean, a database on another computer, load for longer than 20 seconds, real Quran files (their size and number are unknown), slower downloads that last many minutes, preview pictures, and the admin routes under load.
