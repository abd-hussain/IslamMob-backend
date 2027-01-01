# IslamMob API

The contract between the server, the phone app, the admin panel and the website. It also says how we move from Firebase.

**Built** routes answer today, on a development server only. **Planned** routes do not exist yet (a call answers 404): build against this text, and tell the Backend Developer if something does not fit.

| Route | Who calls it | State |
|---|---|---|
| `GET /health` | App, panel | Built |
| `GET /health/ready` | The server's host | Built |
| `GET /v1/app-settings/{platform}` | App | Built |
| `GET /v1/mushafs` | App | Built |
| `GET /v1/files/{name}` | App, panel | Built |
| `GET /v1/hijri` | App, website, panel | Built |
| `POST /v1/referrals/code` | App | Built |
| `GET /v1/referrals/{code}` | App | Built |
| `POST /v1/referrals/installs` | App | Built |
| `GET /v1/admin/referrals` | Panel | Built |
| `POST /v1/admin/login` | Panel | Built |
| `POST /v1/admin/logout` | Panel | Built |
| `GET /v1/admin/app-settings` | Panel | Built |
| `PUT /v1/admin/app-settings/{platform}` | Panel | Built |
| `GET /v1/admin/mushafs` | Panel | Built |
| `PUT /v1/admin/mushafs/{id}` | Panel | Built |
| `POST /v1/admin/mushafs/{id}/review` | Panel | Built |
| `POST /v1/admin/mushafs/{id}/publish` | Panel | Built |
| `POST /v1/admin/mushafs/{id}/hide` | Panel | Built |
| `POST /v1/admin/mushafs/{id}/withdraw` | Panel | Built |
| `DELETE /v1/admin/mushafs/{id}` | Panel | Built |
| `POST /v1/admin/files` | Panel | Built |
| `PUT /v1/admin/hijri/{country}/{authority}` | Panel | Built |
| `DELETE /v1/admin/hijri/{country}/{authority}` | Panel | Built |
| `PUT /v1/admin/hijri/{country}/{authority}/months/{month}` | Panel | Built |
| `DELETE /v1/admin/hijri/{country}/{authority}/months/{month}` | Panel | Built |
| `GET /v1/admin/history` | Panel | Built |

The commands `./scripts.sh start`, `create-admin`, `import` and `compare` are built (the last two: section 8).

## 1. What moves, and what stays

| Today | Moves to the server | Note |
|---|---|---|
| Firestore `version/ios`, `version/android` | Yes: app settings | Update check |
| Firestore `quran_prints` | Yes: Mushaf list | The collection is `quran_prints`; `quranPrints` is only its name in the Dart code |
| Mushaf PDFs and preview images (Firebase) | Yes: files | |
| Firebase Cloud Messaging | **No, never** | |
| Firebase Analytics, Crashlytics | No | Not part of this move |
| `user_contacts` | No | Not part of this move. The founder's decision (29 December 2026): the new app saves contacts only when the user ticks a box that says why and for how long (not built yet). The server never stores them |
| `posts`, `registered_users` | No | No screen uses posts or sign-in |
| Remote Config | Nothing to move | Unused. New settings start on the server |

## 2. How the app uses Firebase today

This section describes **version 2.1.0**, the one in the stores. It was read from the code of `IslamMob-mobile`, last on 30 December 2026 from the newer code on `dev`; where `dev` is known to behave differently, that is said. Nothing was run, and the Firebase data itself and its security rules were **not** seen.

**Update check** (`version_usecase.dart`, called from `main_container.dart`)
- Reads `latestVersion` and `minSupportedVersion` from the document for the platform. Below the minimum: a pop-up without "Skip" (the "forced" update). Below the latest: the same pop-up with "Skip for now".
- **"Forced" can be avoided on Android.** A tap outside the pop-up does not close it, but **Android's Back button does**: nothing blocks it (`version_dialog.dart`, `version_update_widget.dart`). The app can then be used until the check shows the pop-up again. Read from the code, not tried on a phone.
- Skipped in debug builds. Offline or a failed read: no pop-up. A missing version, or one that is not text: no pop-up. A version with letters counts as 0.
- It removes the dots and compares whole numbers, so `3.0` (30) counts as older than `2.1.0` (210).

**Mushaf list** (`quran_prints_usecase.dart`, used by first start and by the Mushaf screen)

| Firestore field | Used for | In this API |
|---|---|---|
| `fieldName` | Identifier, **and the file name on the phone** | `id` |
| `name_referance` | Title | `name` |
| `description` | Text under the title | `description` |
| `language` | `ar` or `en` | `language` |
| `previewImage` | Image URL | `preview_url` |
| `attachmentLocation` | PDF URL, downloaded as a plain web address (no Firebase Storage SDK) | `pdf.url` |
| `sorahToPageNumbers` | Keys `quranSorahName1` to `quranSorahName114`. The page of `quranSorahName114` is also used as the page count | `sorah_to_page_numbers`, same keys |
| `juz2ToPageNumbers` | Keys `1` to `30` | `juz_to_page_numbers`, same keys |
| `hidden` | Not shown. Missing means visible | The server leaves hidden copies out |
| `addedPagesAttachmentLocation` | Read, never used | Dropped |

- The list is read without a sort order, so Mushafs appear in the order of their Firestore document names.
- One field of an unexpected type in **any** document, hidden or not (a number as `name_referance`, text as `hidden`), makes 2.1.0 show no Mushaf at all.
- The numbers **inside** the page lists are not checked. Text or a decimal where a whole number belongs leaves the copy listed, but once it is chosen its Index no longer opens from the reader, and the last page read is not saved.
- A PDF is written straight to its final name, and counts as downloaded if a file with that name exists. Nothing checks that it is complete.
- A failed download is only logged: the progress window stays, with nothing but Cancel.
- "Use" saves on the phone the `id`, both page lists and last page `1` (`setQuranCopyInDB`). The saved page lists change only if the user presses "Use" again, which also resets the last page to 1.
- The last page read and the bookmarks are page numbers, kept once for all Mushafs, not per copy.
- The Quran tab opens the chosen file if it exists, without checking it.
- With no internet, both screens show only "no internet" and retry.
- **The loading animation never ends** when the list cannot be read while the phone is online, **and also when the list is empty or every copy in it is hidden**.
- **First start has no Skip in any of these cases**: 2.1.0 draws it only with a loaded list. This also traps people who already use the app, because **Change Location** and **Factory Reset** open first start again: they cannot get past the Mushaf step until a list loads. (`dev` already always shows Skip.)

## 3. Rules for every route

- Base address: a build setting of the app, the admin panel and the website, never written in the code. One for development, one for production.
- JSON in UTF-8. Times are UTC.
- **Production and hosted development use `https` only.** Both require an HTTPS public address. Panel origins and invitation links must also use HTTPS when configured. Release builds of the app and panel refuse other server addresses. Plain `http` is for local development. The [Fly.io tester configuration](fly.md) keeps `environment` equal to `development` on both health routes and uses separate development data.
- Inside `/v1` we only **add** fields and routes. Apps ignore fields they don't know. A change that would break a published app goes to `/v2`, and `/v1` stays.
- Public routes need no sign-in and take no device id, user id, location or contacts. The one identifier any of them takes is the `install_key` of the two `POST /v1/referrals/…` routes: a random number the app makes up for invitations (section 4, "Invitations").
- **Update, Mushaf list, Hijri, invitation and admin answers are never cached:** every answer under `/v1/app-settings`, `/v1/mushafs`, `/v1/hijri`, `/v1/referrals` and `/v1/admin` carries `Cache-Control: no-store`, errors too (not a 500, which has nothing to keep).
- A request body over **64 KB** is refused with 413. Only the file upload takes more (`POST /v1/admin/files`).
- Call every route exactly as written. One with an added last `/` is 404: the server never redirects.
- Every answer carries `X-Content-Type-Options: nosniff`, and on a host `Strict-Transport-Security` (a 500 has neither).
- `/docs`, `/redoc` and `/openapi.json` exist only in local development. Hosted development (`ISLAMMOB_HOSTED=true`) and production return 404 for these paths.
- **Keep development and production data separate.** Use names ending in `_dev` or `_test` for development databases and files folders. The server checks PostgreSQL database names and all files folder names. SQLite is for local development only and its filename is unchecked. Hosted development requires PostgreSQL with TLS. Production requires PostgreSQL, names without either suffix and HTTPS for the server and panel.
- The server stores no name, phone number, email, contact, device id or location of app users. For invitations it keeps only codes, counts, times and hashes of random numbers the app made up (section 6). The only other personal data is the admin's own email. It writes no request log and saves no IP address. It holds addresses in memory only, never written down, for two limits: which address tried the admin sign-in (dropped at the first sign-in try after 15 minutes), and which made new invite codes or had installs counted (dropped at the first such request in a later hour). A restart drops both. A hosting company may keep its own logs: check when choosing one.

**Errors.** `{"detail": "text"}`. For 422, `detail` is a list of the wrong fields, each with `type`, `loc` and `msg` only: what was typed is not sent back. A 500 (for example the database is down) has no JSON. The app treats every error, time-out or unreadable answer the same: "no answer" (downloads have one more rule, section 7).

| Code | Meaning |
|---|---|
| 400 | A file upload was cut off. Nothing is kept |
| 401 | Sign-in token missing, wrong or expired. At sign-in: wrong email or password |
| 404 | Not found, or not filled in yet |
| 409 | The change needs a confirmation, is not allowed, or was made from an old `revision`. Nothing changes |
| 413 | The request body or file is too large |
| 415 | File type not allowed, or the content does not match it |
| 416 | The asked byte range does not exist |
| 422 | A field is missing or wrong |
| 429 | Too many wrong sign-in tries, or too many new invite codes or counted installs from one address |
| 502 | Only on the two file routes, and only when the files are in Cloudflare R2 (section 6): R2 does not answer as it should. Try again later |
| 503 | No admin account has been made on the server. On `/health/ready`: the server is not ready |

## 4. Public routes

No sign-in. Only the two `POST /v1/referrals/…` routes take a request body.

### `GET /health`

Built. Is the server up, and which environment is it? It does not look at the database. Errors: none of its own.

**From a browser** (the admin panel): only a page at an address listed in `ISLAMMOB_ADMIN_ORIGINS` can read the answer (CORS). Development: `http://localhost:8100`, exactly as written, so open the panel under `localhost`, not `127.0.0.1`.

```json
{"status": "ok", "environment": "development"}
```

### `GET /health/ready`

Built. Can the server do its work: the database answers, its tables are up to date and the files folder can be written to? For the host's health check. **The apps don't call it.**

```json
{"status": "ok", "environment": "development"}
```

Errors: 503 not ready. The answer does not say why; the server's own log does.

```json
{"detail": "Not ready"}
```

### `GET /v1/app-settings/{platform}`

`platform` is `ios` or `android`: the app asks for its own. Replaces the `version` documents. Later settings are added to this answer as new fields.

```json
{"platform": "ios", "latest_version": "3.0.0", "min_supported_version": "2.1.0", "corrects_prayer_times": true}
```

The app compares versions **part by part as numbers**, not by removing the dots.

`corrects_prayer_times` is a boolean for this platform. It defaults to `false`, including for existing settings and versions imported from Firebase. Treat a missing field from an older server as `false`.

Hide prayer times in the update message **only** when the installed version is below `min_supported_version` and `corrects_prayer_times` is `true`. The flag alone never forces an update. Ignore it for optional updates. Without a fresh answer, show no update message and keep prayer times available (section 7).

Errors: 404 not filled in yet, 422 unknown platform.

### `GET /v1/mushafs`

`mushafs`: the visible Mushafs, in the order to show them. `withdrawn`: every copy that had a mistake, which phones must remove (section 7). The page lists are shortened here; real answers hold all 114 and all 30.

Every field below is always there, and both arrays may be empty. Only imported copies can have `description: ""` or `preview_url: null`: show no text or no picture.

- **`riwayah`** (text or `null`): the copy's riwayah as the founder typed it, such as `رواية حفص عن عاصم`, written in the copy's `language`. `null` until it is entered: show nothing. **Never guess one** from the name or the file.
- **`pdf.size_bytes`** (whole number): the file size in bytes. The server counts it from the file it stored; nobody types it.

```text
GET /v1/mushafs
```

```json
{
  "mushafs": [
    {
      "id": "example_mushaf",
      "name": "Example Mushaf",
      "description": "Short description",
      "language": "ar",
      "riwayah": "رواية حفص عن عاصم",
      "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
      "pdf": {
        "url": "https://api.example.org/v1/files/<sha256>.pdf",
        "size_bytes": 104857600,
        "sha256": "<sha256>"
      },
      "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
      "juz_to_page_numbers": {"1": 1, "2": 22}
    }
  ],
  "withdrawn": [
    {"id": "old_mushaf", "replaced_by": "example_mushaf", "replacement_coming": true},
    {"id": "waiting_mushaf", "replaced_by": null, "replacement_coming": true},
    {"id": "gone_mushaf", "replaced_by": null, "replacement_coming": false}
  ]
}
```

- A withdrawn copy is never in `mushafs`, and stays in `withdrawn` for ever: a phone may connect a year later.
- Each `withdrawn` entry says what comes instead. `replaced_by` is the `id` of a copy that is in `mushafs`, or `null`:

| `replaced_by` | `replacement_coming` | What it means |
|---|---|---|
| an `id` | `true` | The corrected copy is ready |
| `null` | `true` | The fix is coming |
| `null` | `false` | This copy is gone: nothing will replace it |

- **A replacement that was withdrawn too:** the server goes on to what was named for that one, and gives the `replaced_by` and `replacement_coming` found at the end.
- **A replacement that is hidden:** `replaced_by: null` and `replacement_coming: true`, until it is published again, or the founder names another copy or says this one is gone.
- The answer carries `Cache-Control: no-store`, so no saved answer can hide a withdrawal.

With nothing to show: `{"mushafs": [], "withdrawn": []}`. Errors: none of its own.

### `GET /v1/files/{name}`

`name` is the file's SHA-256 and its ending (`pdf`, `jpg`, `png`, `webp`).

```text
GET /v1/files/<sha256>.pdf
Range: bytes=1048576-
```

- Answers with the file (200), or with the asked part (206), so a download can continue. The answer says its `Content-Type`, `Content-Length`, `Accept-Ranges: bytes` and `ETag` (the SHA-256 in quotes); a part also says `Content-Range`.
- One range at a time: `bytes=a-b`, `bytes=a-` or `bytes=-n`. Several ranges, or a header the server cannot read, get the whole file (200). The same with an `If-Range` that is not this `ETag`.
- A file that is missing or cut short where the server keeps it is never sent (404).
- **Where the server keeps files changes nothing for the caller** (section 6). The app and the panel always ask this route and are never sent to Cloudflare. With R2, if it does not answer: **502**, not 404, so a phone keeps its half-done download (section 7, "Downloads", rule 2). If R2 stops in the middle, the connection closes early and the phone continues from there the same way.
- A file never changes under its name, so it may be cached for ever. A corrected file gets a new address.
- **A file that only withdrawn copies use is no longer served** (404). A file that another copy also uses, or that no copy uses yet, is served.
- Full addresses are built from `ISLAMMOB_PUBLIC_URL`, never from the request.

How the phone continues a download that broke off: the resume rule in section 7, "Downloads".

**From a browser** (the admin panel's previews). A page at any address listed in `ISLAMMOB_ADMIN_ORIGINS`, written exactly as listed, can read every answer of this route: 200, 206, 404 and 416. Its `Access-Control-Allow-Origin` is that one address, never `*`, and every answer carries `Vary: Origin`, so a cache never hands one address the permission of another.

- **Request:** a plain `GET` needs no sign-in, and the browser asks nothing first (no preflight). When it does ask, `GET` is allowed with `Authorization` and `Content-Type`. A preflight that names `Range` or `If-Range` is refused (400), so don't set them from a page; a preview needs neither. Send no cookies (`credentials: "include"` is refused).
- **Answer:** a script can read `Content-Type`, `Content-Length` and `Cache-Control`. It cannot read `ETag`, `Content-Range` or `Accept-Ranges`.
- **Other addresses** get the same status and file but no `Access-Control-Allow-Origin`, so their browser keeps the answer from the page; a preflight gets 400. This does not make a file private: anyone who has its address can still download it, or show a picture with a plain `<img>`.
- A 500 carries no `Access-Control-Allow-Origin`: the page sees a network error.

Errors: 404 unknown or withdrawn file, 416 the asked part begins after the end of the file, 502 R2 does not answer.

```json
{"detail": "Not found"}
```

### Invitations

Each app install can have one **invite code**, and the server counts the new installs each code brought. There are no accounts, and **no contacts, names or phone numbers**: the user sends the link from their own phone, with the phone's own share sheet.

**`install_key`** is how the server knows one install from another without knowing anything about it:

- The app makes it: 32 random bytes from a secure generator (`Random.secure()`), written as 64 characters `0-9 a-f`. Never a device id, advertising id, phone number or anything made from one.
- One per install, made only when first needed. The app saves it and sends it to these two routes only, never to analytics, logs or a share. It keeps it through "Factory Reset", and in a place that outlives a reinstall where the phone offers one. A reinstall that loses it counts as a new install.
- The server keeps only hashes of it. The hash beside a code and the hash of a counted install differ, and a counted install is saved without its code, so the tables do not say who invited whom.

### `POST /v1/referrals/code`

The code of this install: made at the first call, the same ever after.

```json
{"install_key": "<64 hex characters>"}
```

Answers 201 for a new code, 200 for the one it already has:

```json
{"code": "K7M2QX9F", "link": "https://example.org/invite/?c=K7M2QX9F", "installs": 0}
```

- `code` is 8 characters from `23456789BCDFGHJKMNPQRSTVWXYZ`: no vowels, and no `0`, `1` or `L`, which are easily mistaken.
- `link` is what the user shares: `ISLAMMOB_INVITE_URL` with `?c=` and the code. **`null` while no address is set.** See "The invite link" below.
- `installs` is how many new installs have been counted for this code.

Errors: 422, 429 more than 30 new codes from one address within a clock hour (asking again for a code already made is never refused).

### `GET /v1/referrals/{code}`

Is this a real code? For a code a new user typed, or that the app received. Capitals and outer spaces don't matter.

```json
{"code": "K7M2QX9F"}
```

Nothing about the owner is answered: the server knows no name, and never gives out anything of the `install_key`.

Errors: 404 no such code.

### `POST /v1/referrals/installs`

Counts a **new install** for a code. Each `install_key` is counted once in its life, for one code.

```json
{"install_key": "<64 hex characters>", "code": "K7M2QX9F"}
```

201 when it was counted now:

```json
{"counted": true}
```

200 with `{"counted": false}` when this install had been counted before (for this code or another). Both mean "done": don't send it again. `code` is accepted as in the route above.

Errors: 404 no such code, 409 this is the install's own code, 422, 429 more than 30 counted installs from one address within a clock hour (nothing was counted: try again later).

**What the app does:**

- Sends it **only for a new install**: a first start with no earlier settings on the phone. **Never after an update from 2.1.0**, and not for somebody who already had the app and tapped a link.
- Nothing waits for it. On no answer, 429 or 5xx it keeps the code and tries again at a later start, for up to 30 days. On 200, 201, 404, 409 or 422 it forgets the code.

#### The invite link (AppsFlyer OneLink)

The founder chose OneLink (30 December 2026). `ISLAMMOB_INVITE_URL` is the OneLink template's address.

**Not verified:** AppsFlyer's documentation could not be opened and no real link was tried. What is said here about AppsFlyer is from memory.

**Which field.** `deep_link_value` is OneLink's own field for a value the app should receive, also on a new install ("deferred deep linking"). `c` only names the campaign, which the app gets back as `campaign`.

| Link | Sample |
|---|---|
| Sent by the server today | `https://example.onelink.me/AbCd?c=K7M2QX9F` |
| Wanted, **not built** | `https://example.onelink.me/AbCd?pid=user_invite&c=K7M2QX9F&deep_link_value=K7M2QX9F` |

**Mismatch:** the server adds only `c`, not `deep_link_value` or `pid` (the link's source, which AppsFlyer lists as required). It refuses a `?` in `ISLAMMOB_INVITE_URL`, so a setting cannot add them. Don't release before a real link has been tried.

**How the app receives the code** (new install only):

1. The friend taps the link, installs from the store and opens the app.
2. AppsFlyer answers through `onInstallConversionData`.
3. If `af_status` is `Non-organic`, the app takes the first valid code in `deep_link_value`, `c` or `campaign`.
4. It sends the code to `POST /v1/referrals/installs`.

Some installs can be missed, above all on iPhone without the advertising ID.

**When `link` is `null`,** send the invitation with the two store links, as in section 7, and **leave the code out**. No app screen lets the friend type it, so it would bring no credit.

```text
<Arabic invitation>

<English invitation>

Android: <Google Play link>
iOS: <App Store link>
```

**AppsFlyer's pages to check** (addresses from memory, not opened):

- https://dev.appsflyer.com/hc/docs/dl_android_unified_deep_linking
- https://dev.appsflyer.com/hc/docs/conversion-data
- https://support.appsflyer.com/hc/en-us/articles/207447163

**What the counts are worth.** They are a guide, not proof. Somebody with a script can make up `install_key`s and add installs, within the limit above. **Never give money, a subscription or any reward for them** without first adding the stores' own check that a request comes from the real app.

### `GET /v1/hijri`

The announced start of the Hijri months: for each country, its authorities, and for each authority the months the founder has entered. No sign-in. **It takes no country**, so the server never learns where anybody is: the reader picks its country from the answer.

```text
GET /v1/hijri
```

The names and dates below are made up, to show the shape. They are not announcements.

```json
{
  "countries": [
    {
      "country": "IQ",
      "authorities": [
        {
          "id": "example_a",
          "name_ar": "جهة للمثال",
          "name_en": "Example authority",
          "months": [
            {"month": "1448-08", "starts_on": "2027-01-09"},
            {"month": "1448-09", "starts_on": "2027-02-08"}
          ]
        },
        {"id": "example_b", "name_ar": "جهة أخرى للمثال", "name_en": "Another example authority", "months": []}
      ]
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `country` | Two capital letters (ISO 3166-1), such as `JO` |
| `id` | The authority, unique in its country. It never changes, so the app can save the person's choice by it |
| `name_ar`, `name_en` | The authority's name, to show in the choice |
| `month` | The Hijri year and month, such as `1448-09` |
| `starts_on` | The Gregorian day that is the 1st of that month, `YYYY-MM-DD` |

- A new database includes [20 authorities in 18 countries](../drafts/hijri-authority-names.md), each with both names and `months: []`. Only Iraq and Lebanon have two authorities each. A name alone does not announce a date.
- Countries without authorities are absent. If all authorities are removed the answer is `{"countries": []}`. When no announcement applies, show the calculated Umm al-Qura date with its label (section 7, "The Hijri date").
- Countries are ordered by `country`, authorities by `id`, months from the oldest to the newest. **The order says nothing about which authority to show first.**
- A correction or a removal by the founder shows here at once. The answer carries `Cache-Control: no-store`.
- **From a browser:** any page may read it (`Access-Control-Allow-Origin: *`; for an address in `ISLAMMOB_ADMIN_ORIGINS`, that address). It is public, and no cookie or sign-in is involved. Send a plain `GET` without extra headers.

Errors: none of its own.

## 5. Admin routes

For the admin panel only. Every route here except sign-in needs `Authorization: Bearer <token>`, and can answer 401. Browsers may call these routes only from the addresses in `ISLAMMOB_ADMIN_ORIGINS`.

### Sign-in

Decided by the founder: one admin, with an email and a password made on the server's computer (for now the founder's Mac).

- The account is made on the server's computer: `./scripts.sh create-admin` asks for the email and a password of 12 to 1024 characters. Running it again replaces them and ends every sign-in. There is no sign-up or reset page.
- The server never keeps the password or a token itself. It keeps a salted scrypt hash of the password, and a plain SHA-256 hash of each token (a token is 32 random bytes, so it needs no salt).
- **A token expires 8 hours after sign-in.** Using it does not extend it. `logout` ends it sooner, and `create-admin` ends all of them; a sign-in still on its way when the account is replaced gets 401. An expired or invalid token gets 401, and nothing changes.
- The panel keeps the token in memory only, so reloading signs out. On 401 it asks to sign in again and keeps what was typed.
- Development on the Mac is plain `http`, so others on the same network can read the password and the token. Use a password made only for development, and open the server to the local network only on a trusted Wi-Fi. What must be in place before the server is reachable from the internet is in `docs/security.md`.
- **The limit on wrong tries:** 5 from one address, and 50 from all addresses together, within 15 minutes. IPv6 addresses of one `/64` count as one. So a stranger's wrong tries do not lock the founder out, unless many addresses work together.

### `POST /v1/admin/login`

```json
{"email": "admin@example.org", "password": "<password>"}
```

Answers 200 with `{"token": "<token>", "expires_at": "2026-12-28T20:00:00Z"}`.

Capitals and outer spaces in the email don't matter. Both fields are required and not empty; any other field is a 422.

Errors: 401 wrong email or password (the same text for both), 422, 429 after 5 wrong tries from this address, or 50 from all addresses, within 15 minutes (every try, also with the right password, is then refused until the oldest of the counted tries is 15 minutes old; `create-admin` also ends the wait), 503 no account yet.

### `POST /v1/admin/logout`

No body. Ends this token.

```text
POST /v1/admin/logout   ->   204
```

Errors: 401.

### App settings

- A version is **three single digits**, such as `2.1.0`, because 2.1.0 compares versions without the dots. `2.10.0` and `3.0` are refused. After `2.9.9` comes `3.0.0`.
- The minimum is never above the latest version.
- The minimum is never above the version in the stores. The server cannot see the stores, so: `latest_version` is set only once the store shows it, and the founder confirms every higher minimum.

### `GET /v1/admin/app-settings`

No body. Both platforms; `null` if not filled in.

```json
{
  "ios": {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "corrects_prayer_times": true, "updated_at": "2026-12-28T12:00:00Z"},
  "android": null
}
```

Errors: 401.

### `PUT /v1/admin/app-settings/{platform}`

```json
{"latest_version": "3.0.0", "min_supported_version": "2.1.0", "corrects_prayer_times": true, "confirm_min_supported_version": "2.1.0"}
```

**A higher minimum forces people to update, so it must be confirmed.** When the minimum is higher than the saved one, or nothing is saved yet, `confirm_min_supported_version` must repeat it. The panel first asks "Is this version in the store? Everyone below it must update.", and sends the field only after yes. Otherwise the field is not needed (leave it out or send `null`; if sent, it is written like a version). Any other field is a 422. Two saves at the same moment cannot get round the confirmation: the minimum is compared with the one saved at the instant of writing.

Set `corrects_prayer_times` to `true` when the required update corrects prayer times. Send the switch value on every save for that platform. Omitting it saves `false`, even if it was previously `true`. Only JSON booleans are accepted.

Answers 200 with `platform`, `latest_version`, `min_supported_version`, `corrects_prayer_times` and `updated_at`.

Errors: 401, 409 the higher minimum is not confirmed, 422 unknown platform, a version that is not three single digits, a minimum above the latest, or a non-boolean `corrects_prayer_times` (including `null`).

### Mushaf copies: states and locks

| `state` | Meaning | `hidden` | What can happen |
|---|---|---|---|
| `draft` | Never published, not checked | `true` | Edit, review, delete |
| `checked` | Never published, review passed | `true` | Edit, review, publish, delete |
| `published` | Phones see it | `false` | Hide, withdraw. An imported copy with no review also takes its first review |
| `hidden` | Was published, or imported without being shown. Phones that have it keep it | `true` | Enter or correct the `riwayah`, review, publish again if the last review passed, withdraw |
| `withdrawn` | It had a mistake. **Phones remove it** | `true` | Nothing, for good. Only its `position`, `replaced_by` and `replacement_coming` can change |

- **A new copy starts as `draft`, with `hidden: true`.**
- **Nothing new is published without the reviewer's result:** publish answers 409 unless the copy's last review is `passed`, and no other route shows a copy to phones. The one exception is the first import into an empty list, which takes over what version 2.1.0 already shows (section 8).
- **A copy that has been published is never replaced:** its PDF, page lists, texts, language and preview stay as they are, also while hidden or withdrawn. Only `position` can change (and, while hidden, `riwayah`, below; once withdrawn, `replaced_by` and `replacement_coming`). A correction is a new copy with a new `id`; the old one is hidden or withdrawn. It can never be deleted.
- **`riwayah` of a copy that was published** (also an imported one): it is a label beside the Quran file, so no new copy is needed. While the copy is `hidden`, it can be entered, corrected or cleared (`null`). That removes the review, like any change the reviewer has not seen: **hide, save the `riwayah`, record the review, publish**. Phones that have the copy keep it meanwhile. While `published`, a change is 409; a `withdrawn` copy never changes. Hiding the replacement of a withdrawn copy has an effect on phones: see "hide".
- **`revision`** starts at 1 and goes up with every saved change (edit, review, publish, hide, withdraw). Review, publish and withdraw send the `revision` they were looking at; an old one gets **409 and changes nothing**. The panel then loads the copy again and the founder looks at it again.

### When a downloaded copy has a mistake

Decided by the founder: phones remove it and require the corrected copy.

- **A mistake in the Quran file or its page numbers:** upload the corrected file (page numbers alone need no new file), save a new copy, record its review, publish it, then **withdraw** the old copy and name the new one in `replaced_by`. If the correction is not ready, withdraw at once with `replaced_by: null` and `replacement_coming: true`, and name it later. If there will be none, send `replacement_coming: false`.
- **A mistake only in the name, description or preview:** the downloaded Quran is right. Publish a new copy and **hide** the old one.
- **A mistake only in the `riwayah` label:** no new copy. Hide, correct it, record the review, publish again (above). If the Quran file itself is of another riwayah than it should be, that is a mistake in the file.
- **The same PDF under two ids:** before a withdrawal, the panel shows the other copies with the same `pdf.sha256` and asks about each. If the Quran file itself is wrong, withdraw them all. If only the page numbers were wrong, the corrected copy rightly uses the same PDF: **never withdraw by the file alone**.
- **Publishing a PDF that a withdrawn copy had** needs a confirmation (publish, below).
- Version 2.1.0 reads Firebase, so withdrawing does not reach it (section 8).

### `GET /v1/admin/mushafs`

Every admin copy response includes `pdf.page_count`, a positive whole number read from the PDF, including files stored before this change. The field is read-only and the public list is unchanged.

A missing or damaged file, an unreadable count or a timeout gives `"page_count": null` on that copy. The list still loads. Reload to retry. A save, review, publish, hide or withdraw is saved before the PDF is read, so a slow file delays only the answer, never the change. Warn the reviewer when the count is unknown. This alone does not block a `passed` review. Never infer the count from the last surah or juz.

**With the files in Cloudflare R2** (section 6) the fields are the same, and:
- the answers of `hide` and `withdraw` never ask R2: they give the count the server has saved, or `null`;
- when R2 does not answer, a `passed` review uses the saved count, so a start page past the end is still refused. A file that R2 says it does not have gives `null`;
- a PDF that could not be counted stays `null`, also after a reload: upload the same file again to count it again.

No body. Every copy, withdrawn ones too, in `position` order. Each has the fields of a `mushafs` entry of the public list, and `preview_file` (`null` when `preview_url` is), `pdf_file`, `position`, `hidden`, `state`, `revision`, `review` (`null` until recorded), `published_at` (first publication; for an imported copy, the time of the import; `null` if never), `withdrawn_at`, `replaced_by` and `replacement_coming` (all three `null` unless withdrawn; a withdrawn copy can have `replaced_by: null`) and `updated_at`. This is **the copy object** that the routes below answer with. Page lists are shortened here.

**Except a `passed` review,** which the sentence above about saving first does not cover: it reads the PDF **before** saving, to check the start pages, so a slow file can delay that change (see `POST /v1/admin/mushafs/{id}/review`). Every other change, a `failed` review too, is saved first.

```text
GET /v1/admin/mushafs
```

```json
{
  "mushafs": [
    {
      "id": "example_mushaf",
      "name": "Example Mushaf",
      "description": "Short description",
      "language": "ar",
      "riwayah": null,
      "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
      "pdf": {"url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>", "page_count": 612},
      "preview_file": "<sha256>.jpg",
      "pdf_file": "<sha256>.pdf",
      "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
      "juz_to_page_numbers": {"1": 1, "2": 22},
      "position": 1,
      "hidden": true,
      "state": "checked",
      "revision": 2,
      "review": {"result": "passed", "date": "2026-12-28", "note": ""},
      "published_at": null,
      "withdrawn_at": null,
      "replaced_by": null,
      "replacement_coming": null,
      "updated_at": "2026-12-28T12:00:00Z"
    }
  ]
}
```

Errors: 401.

### `PUT /v1/admin/mushafs/{id}`

Creates (201) or replaces (200) one copy, and answers with the copy object. Upload its files first. The panel checks the list before creating, so that an existing copy is not replaced by mistake.

```json
{
  "name": "Example Mushaf",
  "description": "Short description",
  "language": "ar",
  "preview_file": "<sha256>.jpg",
  "pdf_file": "<sha256>.pdf",
  "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
  "juz_to_page_numbers": {"1": 1, "2": 22},
  "position": 1,
  "riwayah": "رواية حفص عن عاصم"
}
```

**The first eight fields are required**, and none may be `null`. `riwayah` is the ninth and may be left out. Any other field is a 422, also `hidden` (only publish, hide, withdraw and a failed review change it) and any file size (the server counts it from the stored file). Numbers are not accepted as text, nor text as numbers.

One exception: a value equal to the saved one is always accepted, also an imported `description: ""` or `preview_file: null`. So the `position` of an imported copy can still change.

**`riwayah`:** left out, the saved one stays (a new copy has `null`). `null` clears it. An empty text is refused: send `null`. The server never fills it in. A change removes the review.

| Field | Rule |
|---|---|
| `name` | Text, 1 to 100 characters, not only spaces |
| `description` | Text, 1 to 500 characters, not only spaces |
| `language` | `ar` or `en` |
| `preview_file` | Name of an uploaded `jpg`, `png` or `webp` |
| `pdf_file` | Name of an uploaded `pdf` |
| `sorah_to_page_numbers` | Exactly the keys `quranSorahName1` to `quranSorahName114` |
| `juz_to_page_numbers` | Exactly the keys `1` to `30` |
| `position` | Whole number, 1 to 1000. Lower is shown first. It need not be unique: equal numbers are ordered by `id` |
| `riwayah` | Optional. Text, 1 to 100 characters, not only spaces, or `null`. In the copy's `language` |

- A **new** `id` is 3 to 40 of `a-z 0-9 _ -`, starting with a letter or digit. Phones use it as the file name, and it cannot be changed.
- **Imported** ids stay exactly as today's `fieldName`, or phones will not recognise a Mushaf they already have. They follow the wider phone rule (section 7).
- Pages are whole numbers, 1 or higher, never going backwards: `"2"` and `2.0` are refused, because they can crash the app's Quran navigation. (The example is shortened and would be refused.)
- On a copy never published, any change except `position` removes its review: it is `draft` again. Sending what is already saved changes nothing.

Errors: 401, 409 a change other than `position` to a published, hidden or withdrawn copy (except `riwayah` while hidden), or the copy was changed by another request at the same moment (review, publish, withdraw and delete can answer this too: load the list again), 422 also for an unknown file name or a wrong file type.

### `POST /v1/admin/mushafs/{id}/review`

Records the result of the Islamic Reviewer's check of the whole copy: id, texts, language, print (which printed edition it is), riwayah, preview, PDF and page lists.

Decided by the founder: the founder records the reviewer's result in the panel. Without a `passed` result the copy cannot be published.

```json
{"revision": 1, "result": "passed", "date": "2026-12-28", "note": "", "no_page_missing_or_repeated": true}
```

| Field | Rule |
|---|---|
| `revision` | Required. Whole number: the revision the reviewer's result belongs to |
| `result` | Required. `passed` or `failed` |
| `date` | Required. The day of the check, `YYYY-MM-DD`, not after tomorrow (UTC) |
| `note` | Optional (`""`). At most 500 characters, without people's names. The history keeps it for good |
| `no_page_missing_or_repeated` | Optional. `true` or `false`: the panel's tick "No page of the Quran is missing or repeated". Only the history keeps it. Left out or `null`: recorded as not sent. It changes no rule |

- The copy object keeps `review` with `result`, `date` and `note`. On a copy never published, any change except `position` removes it.
- **Only `passed` makes a copy checked.** `failed` leaves a `draft`, turns a `checked` copy back into `draft`, and stops a `hidden` copy from being published again.
- **First review of an imported copy:** a `published` copy with `review: null` is reviewed while it stays published. `passed`: phones see no change. `failed`: the result is saved and the copy becomes `hidden` in the same step (the panel asks before sending it). Then hide it in Firebase too (section 8).
- After a `failed` review of a copy that was published, hiding does not remove it from phones: the panel asks whether the Quran file or page numbers are wrong, and if so offers **Withdraw**.
- Any other `published` copy cannot be reviewed: hide it first.

Answers 200 with the copy object (new `revision`):

```json
{
  "id": "example_mushaf",
  "name": "Example Mushaf",
  "description": "Short description",
  "language": "ar",
  "riwayah": "رواية حفص عن عاصم",
  "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
  "pdf": {"url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>", "page_count": 612},
  "preview_file": "<sha256>.jpg",
  "pdf_file": "<sha256>.pdf",
  "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
  "juz_to_page_numbers": {"1": 1, "2": 22},
  "position": 1,
  "hidden": true,
  "state": "checked",
  "revision": 2,
  "review": {"result": "passed", "date": "2026-12-28", "note": ""},
  "published_at": null,
  "withdrawn_at": null,
  "replaced_by": null,
  "replacement_coming": null,
  "updated_at": "2026-12-28T12:00:00Z"
}
```

**A start page past the end of the file** refuses `passed`. When the server can count the pages (`pdf.page_count`, see `GET /v1/admin/mushafs`) and any sorah or juz starts after the last one, the answer is **409 and nothing is saved** (same `revision`, same `review`):

```json
{"detail": "A start page is past the end of the PDF, which has 604 pages: surah 112 starts on page 605 (and 2 more surahs); juz 30 starts on page 610"}
```

- `detail` names the **first** surah (1 to 114) and the **first** juz (1 to 30) that start after the last page, and counts the others in brackets, such as `(and 1 more surah)` or `(and 2 more juz)`. When only surahs or only juz are wrong, only those are named.
- The text is for the founder to read: show it as it is, and do not take it apart. The panel has both page lists and `pdf.page_count` if it needs the numbers.

A start on the last page itself is accepted. `failed` is recorded as usual. **A page count that cannot be read does not refuse `passed`** (the founder, 1 January 2027: allow it with a warning): with `pdf.page_count: null` the panel warns and the reviewer checks the start pages by hand. This check is made only by this route: publish does not repeat it.

**When the PDF is read.** A `passed` review reads the PDF **before** saving, to check the start pages, so a slow file can delay that change. This is the one exception to the rule under `GET /v1/admin/mushafs`: every other change (a save, a `failed` review, publish, hide or withdraw) is saved first, and the PDF is read only for the answer.

Errors: 401, 404, 409 old `revision`, the copy is withdrawn, it is published and already has a review, `passed` with a start page past the end of the file, or the copy was changed by another request at the same moment, 422.

### `POST /v1/admin/mushafs/{id}/publish`

Shows a copy to phones, for the first time or again.

The usual request:

```json
{"revision": 2}
```

Only when a **withdrawn** copy has the same `pdf.sha256`:

```json
{"revision": 2, "confirm_pdf_sha256": "<sha256>"}
```

| Field | Rule |
|---|---|
| `revision` | Required. The revision the panel was showing |
| `confirm_pdf_sha256` | Needed only in the second case: it repeats that value. Otherwise leave it out (`null` counts as left out). Sent when not needed, also for a copy already published: 409, nothing changes |

Any other field is a 422. Before sending `confirm_pdf_sha256`, the panel asks: "This PDF belongs to a withdrawn copy. Is the file itself correct?" It sends the field only after yes.

Answers 200 with the copy object: `published`, `hidden: false`. A copy already published stays as it is and needs no confirmation.

```json
{
  "id": "example_mushaf",
  "name": "Example Mushaf",
  "description": "Short description",
  "language": "ar",
  "riwayah": "رواية حفص عن عاصم",
  "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
  "pdf": {"url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>", "page_count": 612},
  "preview_file": "<sha256>.jpg",
  "pdf_file": "<sha256>.pdf",
  "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
  "juz_to_page_numbers": {"1": 1, "2": 22},
  "position": 1,
  "hidden": false,
  "state": "published",
  "revision": 3,
  "review": {"result": "passed", "date": "2026-12-28", "note": ""},
  "published_at": "2026-12-28T12:05:00Z",
  "withdrawn_at": null,
  "replaced_by": null,
  "replacement_coming": null,
  "updated_at": "2026-12-28T12:05:00Z"
}
```

Errors: 401, 404, 409 old `revision`, the copy is withdrawn, the last review is not `passed` (also an imported hidden copy that has no review yet), or `confirm_pdf_sha256` is missing when needed, different, or sent when not needed, 422.

### `POST /v1/admin/mushafs/{id}/hide`

No body. Takes a published copy out of the public list. **Phones that downloaded it keep it:** for a mistake in the Quran, use withdraw.

```text
POST /v1/admin/mushafs/example_mushaf/hide   ->   200, the copy object (state "hidden")
```

A hidden or withdrawn copy stays as it is.

**Hiding the replacement of a withdrawn copy** leaves phones with no corrected copy to download: they are told the fix is coming. So before sending hide, the panel reads the list, follows each withdrawn copy's `replaced_by` (through other withdrawn copies too), and warns if one ends at this copy. It offers to send **withdraw** again for that old copy, naming another published copy or saying the copy is gone. It warns the same way before a `failed` review that would hide such a copy.

Errors: 401, 404, 409 never published.

### `POST /v1/admin/mushafs/{id}/withdraw`

Marks a copy that was published (`published` or `hidden`) as having a mistake. It leaves the public list, and **every phone that learns of it removes its file**. It cannot be undone. The panel first asks "Phones will delete this Quran copy. This cannot be undone."

```text
POST /v1/admin/mushafs/old_mushaf/withdraw
```

```json
{"revision": 3, "confirm_id": "old_mushaf", "replaced_by": "example_mushaf", "replacement_coming": true}
```

All four fields are required; any other is a 422.

| Field | Rule |
|---|---|
| `revision` | The revision the panel was showing |
| `confirm_id` | Repeats the `id` in the address; sent only after the founder says yes |
| `replaced_by` | The `id` of a `published` copy whose last review is `passed`, or `null` |
| `replacement_coming` | `true` or `false`. With an `id` in `replaced_by` it must be `true`. With `null`: `true` is "the fix is coming", `false` is "this copy is gone" |

Sent again for a withdrawn copy, it changes only `replaced_by` and `replacement_coming`, in either direction. The copy object shows the saved values; the public list can show others (section 4). Saying that a copy is gone also says it for the copies it replaced, so the panel names them before sending. A withdrawn copy's `pdf.url` answers 404 unless another copy uses the file. Withdrawn by mistake: save the same files as a new copy with a new `id`, review it, and publish it with the confirmation.

Answers 200 with the copy object:

```json
{
  "id": "old_mushaf",
  "name": "Example Mushaf",
  "description": "Short description",
  "language": "ar",
  "riwayah": "رواية حفص عن عاصم",
  "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
  "pdf": {"url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>", "page_count": 612},
  "preview_file": "<sha256>.jpg",
  "pdf_file": "<sha256>.pdf",
  "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
  "juz_to_page_numbers": {"1": 1, "2": 22},
  "position": 1,
  "hidden": true,
  "state": "withdrawn",
  "revision": 4,
  "review": {"result": "passed", "date": "2026-12-28", "note": ""},
  "published_at": "2026-12-28T12:05:00Z",
  "withdrawn_at": "2026-12-28T12:30:00Z",
  "replaced_by": "example_mushaf",
  "replacement_coming": true,
  "updated_at": "2026-12-28T12:30:00Z"
}
```

Errors: 401, 404, 409 old `revision`, never published, `confirm_id` is not this `id`, or the replacement is not published with a passed review, 422 also for an unknown `replaced_by`, the copy itself, or an `id` with `replacement_coming: false`.

### `DELETE /v1/admin/mushafs/{id}`

No body. Removes a copy that was **never published** (`draft` or `checked`). Its uploaded files stay.

```text
DELETE /v1/admin/mushafs/example_mushaf   ->   204
```

Errors: 401, 404, 409 it has been published.

### `POST /v1/admin/files`

The body is the file itself (not a form), with `Content-Type` `application/pdf`, `image/jpeg`, `image/png` or `image/webp`. The server checks that the content begins as that type does (not that the whole file is sound: that is part of the reviewer's check). Size limit: `ISLAMMOB_MAX_UPLOAD_MB`, 500 if not set. The sign-in, the type and the announced size are checked before the body is read. Until the panel exists, a file can be uploaded on `/docs`. The answer:

```json
{"name": "<sha256>.pdf", "url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>", "page_count": 612}
```

Both new and repeated PDF uploads include `page_count` at the top level, with the same meaning as `pdf.page_count` above. A PDF with an unreadable count returns `null` and keeps its usual upload status. Image responses are unchanged.

201 for a new file, 200 if the same file is already there (sending it again also repairs a lost or damaged one). Errors: 400 cut off, 401, 413, 415, 502 R2 did not take the file (nothing is recorded: send it again).

### `GET /v1/admin/referrals`

No body. How many installs each invite link brought.

```json
{
  "total_codes": 120,
  "total_installs": 14,
  "links": [{"code": "K7M2QX9F", "installs": 3, "created_at": "2026-12-28T12:00:00Z"}]
}
```

- `total_codes` counts every code made, `total_installs` every install counted.
- `links` holds only codes with at least one install, the most installs first (equal numbers by `code`), **at most 1000**. The totals cover all.

Errors: 401.

### Hijri months

The panel reads `GET /v1/hijri` and uses the returned IDs. The founder enters each month once an authority has announced it. The server never supplies a date on its own.

Use the Islamic Reviewer's [Arabic and English names and panel IDs](../drafts/hijri-authority-names.md). Migrations `007` (17 pairs) and `008` (Bahrain, Sudan and Mauritania) each add their pairs once, only in countries with no saved authority. They leave existing countries, IDs, names and months untouched. The server never renames a saved authority by itself: a name in a country these migrations skipped was entered by a signed-in admin. To correct one, save it again with `PUT` below (the panel's "Change names"), under the same ID, and its months stay. Restoring a backup preserves the edits and removals made up to that backup. A backup made before one of these migrations receives it after its rows are restored. Before it replaces anything, the restore names the authorities and the months that would change.

The [list of calendars by country](hijri-calendars.md) records sources and certainty. It names the 20 authorities as the names table linked above does. Leave out the following entries.
- Saudi Arabia's «Umm al-Qura» row. It is the calculated calendar inside the app, and as an authority its date would be labelled «حسب إعلان بلدك».
- The five left out until confirmed (note 1 at the end of the list): Sanaa, Kurdistan Region, Libya's second fatwa committee, Djibouti, Comoros.

**Yemen and Libya: add neither of their authorities yet** (the founder's decision, 30 December 2026). Without those five, each has one in the list, and the app would use it for everyone in that country without asking (section 7). With none added, the app shows the calculated date there, with its label. The server does not refuse them: whoever enters authorities has to leave them out.

In the address: `country` is two capital letters; `authority` is 2 to 40 of `a-z 0-9 _ -`, starting with a letter or digit; `month` is the Hijri year and month, such as `1448-09`. Any other form is a 422.

### `PUT /v1/admin/hijri/{country}/{authority}`

Adds an authority to a country (201), or changes its names (200). Its months stay. Its `id` cannot be changed, because phones save the person's choice by it.

```json
{"name_ar": "جهة للمثال", "name_en": "Example authority"}
```

Both names are required: 1 to 100 characters, with at least one letter. Spaces, punctuation or invisible direction marks alone are not a name, so every authority in `GET /v1/hijri` has two names to show. They are saved and served exactly as sent. Any other field is a 422.

**Where one of the two names isn't confirmed yet, don't add that authority, and never type a stand-in.** For Bahrain, Sudan and Mauritania, the English names are the plain translations the founder chose on 30 December 2026.

The answer:

```json
{"country": "IQ", "id": "example_a", "name_ar": "جهة للمثال", "name_en": "Example authority"}
```

Errors: 401, 422.

### `DELETE /v1/admin/hijri/{country}/{authority}`

No body. Removes an authority that has no months: one made by mistake.

```text
DELETE /v1/admin/hijri/IQ/example_b   ->   204
```

Errors: 401, 404, 409 it still has months, 422.

### `PUT /v1/admin/hijri/{country}/{authority}/months/{month}`

Saves the Gregorian day on which this month starts (201), or corrects it (200).

```json
{"starts_on": "2027-02-08"}
```

`starts_on` is required, and any other field is a 422. Three checks catch typing mistakes. They refuse; they never choose a date:

| Check | Refused with |
|---|---|
| It is a real day, written `YYYY-MM-DD`, at most 2 days after today (UTC): a month is announced on the evening before it starts, or two | 422 |
| It is at most 3 days from where the arithmetic calendar puts that month, so a wrong year or month is not saved | 422 |
| Where the month before or after is saved, the two starts are 29 or 30 days apart | 409 |

If two neighbouring months are both wrong, remove one and enter both again. The panel shows the month's name and the whole date, and asks "Has this authority announced it?" before sending. The answer:

```json
{"country": "IQ", "authority": "example_a", "month": "1448-09", "starts_on": "2027-02-08"}
```

Errors: 401, 404 no such authority, 409, 422.

### `DELETE /v1/admin/hijri/{country}/{authority}/months/{month}`

No body. Removes a month that was entered by mistake. Readers then show the calculated date for it.

```text
DELETE /v1/admin/hijri/IQ/example_a/months/1448-09   ->   204
```

Errors: 401, 404 nothing saved for this month, 422.

### History

Every change **saved through the admin panel** from now on is kept, one entry for each: app settings, Quran copies, Hijri months and authorities. A restore from a backup adds one too. A request that is refused, or that changes no field, adds none. A review is always recorded, also when it repeats the last one.

Not kept: who made the change or from which address; uploads and sign-ins; changes made by hand in Firebase; `./scripts.sh import`; and anything saved before the history started (`started_at`).

**History is read-only.** No route adds, edits or removes an entry, and there is no undo route: to use an old version or date again, the panel sends the normal `PUT`, with its normal confirmation and rules.

**A restore keeps the history.** The entries the server holds and those in the backup are kept together, and "Restored from backup" is added. One limit: a restore into a **new** database (README.md, "When the backup is older than a withdrawal") has only the backup's entries. Those made after the backup stay in the old database.

### `GET /v1/admin/history`

No body. Newest first, in pages.

| Query | Rule |
|---|---|
| `limit` | Optional. 1 to 100 entries, 50 if left out |
| `before` | Optional. For "Show older changes": the `older` of the page before |

```text
GET /v1/admin/history
GET /v1/admin/history?before=41
```

The values below are made up.

```json
{
  "started_at": "2027-01-02T09:00:00Z",
  "older": null,
  "entries": [
    {
      "id": 5, "at": "2027-01-06T09:00:00Z", "kind": "mushaf", "action": "withdrawn",
      "platform": null,
      "mushaf": {"id": "wrong_mushaf", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"},
      "country": null, "authority": null, "month": null, "name_ar": null, "name_en": null,
      "changes": [
        {"field": "state", "old": "published", "new": "withdrawn"},
        {"field": "replaced_by", "old": null, "new": "example_mushaf"},
        {"field": "replacement_coming", "old": null, "new": true}
      ],
      "replacement": {
        "old": null,
        "new": {"id": "example_mushaf", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"}
      },
      "review": null, "restore": null,
      "current": null
    },
    {
      "id": 4, "at": "2027-01-05T10:00:00Z", "kind": "restore", "action": "restored",
      "platform": null, "mushaf": null, "country": null, "authority": null, "month": null, "name_ar": null, "name_en": null,
      "changes": [], "replacement": null, "review": null,
      "restore": {
        "backup_made_at": "2027-01-04T20:00:00Z",
        "mushafs": [{
          "id": "old_mushaf", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم",
          "changes": [{"field": "replaced_by", "old": "example_mushaf", "new": "other_mushaf"}],
          "replacement": {
            "old": {"id": "example_mushaf", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"},
            "new": {"id": "other_mushaf", "name": "Other Mushaf", "riwayah": null}
          }
        }],
        "hijri_months": [{"country": "IQ", "authority": "example_a", "month": "1448-09", "name_ar": "جهة للمثال", "name_en": "Example authority", "old": "2027-02-08", "new": null}]
      },
      "current": null
    },
    {
      "id": 3, "at": "2027-01-04T12:00:00Z", "kind": "mushaf", "action": "reviewed",
      "platform": null,
      "mushaf": {"id": "example_mushaf", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"},
      "country": null, "authority": null, "month": null, "name_ar": null, "name_en": null,
      "changes": [
        {"field": "state", "old": "draft", "new": "checked"},
        {"field": "review_result", "old": null, "new": "passed"},
        {"field": "review_date", "old": null, "new": "2027-01-04"},
        {"field": "review_note", "old": null, "new": ""}
      ],
      "replacement": null,
      "review": {"result": "passed", "date": "2027-01-04", "note": "", "warnings": ["page_count_unknown"], "no_page_missing_or_repeated": true},
      "restore": null,
      "current": null
    },
    {
      "id": 2, "at": "2027-01-03T08:00:00Z", "kind": "hijri_month", "action": "corrected",
      "platform": null, "mushaf": null,
      "country": "IQ", "authority": "example_a", "month": "1448-09", "name_ar": "جهة للمثال", "name_en": "Example authority",
      "changes": [{"field": "starts_on", "old": "2027-02-09", "new": "2027-02-08"}],
      "replacement": null, "review": null, "restore": null,
      "current": {"authority_exists": true, "starts_on": "2027-02-08"}
    },
    {
      "id": 1, "at": "2027-01-02T09:30:00Z", "kind": "app_settings", "action": "saved",
      "platform": "ios", "mushaf": null, "country": null, "authority": null, "month": null, "name_ar": null, "name_en": null,
      "changes": [{"field": "latest_version", "old": "2.1.0", "new": "3.0.0"}],
      "replacement": null, "review": null, "restore": null,
      "current": {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "corrects_prayer_times": false}
    }
  ]
}
```

- `started_at`: when the history started. `at`: when the change was saved (UTC).
- `older`: send it as `before` to get the entries before these; `null` when there are none.
- `id` is only for the order and for `older`. A restore can number entries again, so don't save it.
- Every entry has every key above; what does not apply is `null`, and `changes` can be empty.
- `changes` holds only the fields that changed. `old` is `null` for something new, `new` is `null` for something removed.
- `name_ar` and `name_en` are the authority's names at that moment; `mushaf` is the copy's `id`, `name` and `riwayah` at that moment (for `deleted`, as they were before it).

| `kind` | `action` | `changes[].field` |
|---|---|---|
| `app_settings` | `saved` | `latest_version`, `min_supported_version`, `corrects_prayer_times`. With `platform` |
| `mushaf` | `added`, `edited`, `reviewed`, `published`, `hidden`, `moved` (only the position), `withdrawn`, `replacement_changed`, `deleted` | `name`, `description`, `language`, `riwayah`, `preview_file`, `pdf_file`, `position`, `state`, `review_result`, `review_date`, `review_note`, `replaced_by`, `replacement_coming`, and one for each start page, such as `sorah_to_page_numbers.quranSorahName2` or `juz_to_page_numbers.2` |
| `hijri_month` | `entered`, `corrected`, `removed` | `starts_on`. With `country`, `authority`, `month` |
| `hijri_authority` | `added`, `renamed`, `removed` | `name_ar`, `name_en`. With `country`, `authority` |
| `restore` | `restored` | none: see `restore` |

**`review`** (only for `reviewed`) is what was recorded, with:
- `warnings`: what the server found about the start pages. `page_count_unknown` (the PDF's pages could not be counted) or `start_page_past_end` (possible only with `failed`). `[]`: none. `null`: not determined, only if the server stopped right after saving a `failed` review.
- `no_page_missing_or_repeated`: the tick as sent, `null` if the panel sent none.

**`replacement`** (only for `withdrawn` and `replacement_changed`, otherwise `null`): `old` and `new`, the replacement copy before and after, each with `id`, `name` and `riwayah` **at that moment**; `null` inside means no copy was named. The panel shows these, not the bare ids of `replaced_by`.

**`restore`** (only for `restored`): `backup_made_at` and two lists. The panel shows both in full: this is how a copy that is shown again does not go unnoticed. Into a new database everything in the backup appears as new.
- `mushafs`: every copy where the restore changed `state`, `review_result`, `riwayah`, `replaced_by` or `replacement_coming`, also when its state stayed the same. Each has `id`, `name` and `riwayah` (after the restore; as before it for a copy that is gone), `changes` (only those of the five that differ, shaped as above; for `state`, `null` means the server did not have the copy) and `replacement` (as above when `replaced_by` or `replacement_coming` changed, otherwise `null`). Other fields, such as the name or a draft's files, are not listed.
- `hijri_months`: every date the restore changed, with `country`, `authority`, `month`, the authority's `name_ar` and `name_en` (after the restore; as before it if the restore removed the authority), and `old` and `new` (`null`: no date saved).

**`current`: can an old value be used again?** It is what is saved **now**, not at the time of the entry.
- `app_settings`: the platform's three values, or `null` if it has none. Send the normal `PUT` with these three, with the old value put in the place of the one to use again. A higher minimum still needs `confirm_min_supported_version`, and a minimum above the latest is still refused.
- `hijri_month`: `authority_exists` and `starts_on` (`null`: nothing saved for the month). With `authority_exists: false`, don't offer it (the normal `PUT` answers 404). The normal month rules still apply.
- Every other kind: `null`.

Errors: 401, 422 a `limit` or `before` outside the rules.

## 6. Data on the server

| Table | Columns |
|---|---|
| `app_settings` | `platform` (key), `latest_version`, `min_supported_version`, `updated_at`, `corrects_prayer_times` |
| `mushafs` | `id` (key), `name`, `description`, `language`, `preview_file`, `pdf_file`, `sorah_to_page_numbers`, `juz_to_page_numbers`, `hidden`, `position`, `revision`, `review_result`, `review_date`, `review_note`, `published_at`, `withdrawn_at`, `replaced_by`, `replacement_coming`, `updated_at`, `riwayah` |
| `files` | `name` (key), `content_type`, `size_bytes`, `created_at` |
| `hijri_authorities` | `country` and `id` (key together), `name_ar`, `name_en` |
| `hijri_months` | `country`, `authority` and `month` (key together), `starts_on` |
| `admin` | `email`, `password_hash` |
| `admin_tokens` | `token_hash`, `expires_at` |
| `login_failures` | `id`, `tried_at` (wrong sign-in tries: only when, nothing about who) |
| `referral_codes` | `code` (key), `owner_hash` (SHA-256 made from the owner's random key), `installs`, `created_at` |
| `referred_installs` | `install_hash` (SHA-256 made from a counted install's random key), `counted_at`. No code: who invited it is not kept |
| `history` | `id` (key), `uid` (random, tells entries apart in a restore), `happened_at`, `entry` (the change, as JSON: nothing about who made it) |
| `history_state` | `id` (one row), `started_at`, `last_id` |

The tables are made by the files in `migrations/`, which `start` and `create-admin` run.

`state` is not stored. With `withdrawn_at` filled a copy is `withdrawn`. Else with `published_at` empty it is `draft` or `checked` (by `review_result`); otherwise it is `published` or `hidden` (by `hidden`). So **every imported copy gets `published_at`**, the time of the import, hidden ones too, and is locked from the start.

The file contents are in the folder `ISLAMMOB_FILES_DIR` (development, if not set: `~/IslamMob-data/files_dev`; production has to set it), which is the default, or in a private Cloudflare R2 bucket with `ISLAMMOB_STORAGE=r2` ([setup, moving and limits](r2.md)). With R2 the folder is still needed: uploads pass through it, and it keeps the PDF page counts. Development and production each have their own database, folder or bucket, admin account and public address, all from the environment. The database has to be backed up together with the files. No route deletes a file.

The Mac uses local PostgreSQL. The database address is `ISLAMMOB_DATABASE_URL`. **The password goes in `ISLAMMOB_DATABASE_PASSWORD`, never in the address.** Production and hosted development need an explicit address. With `ISLAMMOB_HOSTED=true` the server rejects embedded passwords and requires TLS, even on the same computer. It checks the negotiated connection before using it. See the [Fly.io steps](fly.md) before giving anyone a tester address.

## 7. When the server is down, and what the phone checks

The app never waits for the server to start or to show prayer times or the date. Time-out for the update check, the Mushaf list and the Hijri months: 5 seconds.

Decided by the founder: **only our server.** Newer app versions **never read Firebase** for the update check, the Mushaf list or the files, also not as a fallback. When the server is down, new downloads wait. Version 2.1.0 still reads Firebase (section 8).

| What | The app uses |
|---|---|
| Update check | A fresh answer only (the app uses no HTTP cache for it). No answer: no popup, nobody is locked out. A saved answer never forces an update |
| Mushaf list | 1. The server. 2. The last good server list it saved. 3. A message with "Try again" |
| A downloaded Mushaf | Works with no server and no internet, after the checks below |
| A new download | Waits for internet and our server: a message and "Try again" |
| A withdrawal | Learned only from the server. Until then the phone goes on showing the copy |
| Hijri date | 1. The server's announced months. 2. The last good answer it saved. 3. The calculated Umm al-Qura date inside the app, with its label |
| The invite link | 1. A fresh answer of `POST /v1/referrals/code`, asked each time the share screen opens (time-out 5 seconds, sharing doesn't wait longer). 2. The saved `code` and `link`. 3. The store links alone, as 2.1.0 shares today. Asking again also replaces a code the server lost, such as after an older backup is restored |
| Counting an install | Waits: the app tries again at a later start (section 4). The user sees nothing |
| Everything else | Inside the app already |

- **Offline, the Mushaf screens show the saved list:** a downloaded Mushaf can be chosen, and a download says that it needs internet. With no saved list: a message and "Try again".
- **First start always has Skip:** while loading, offline, after an error and with an empty list, also when Change Location or Factory Reset opened it again.
- Every build has a server address (section 3).

### The Hijri date

For the app and the website. The **selected country** sets the date (the founder's decision), also when another country's calculation method is chosen. Where the app uses Palestine's prayer times, also on a phone whose country code is Israel's, the date is Palestine's (`PS`; the founder's decision, 30 December 2026). Everything is worked out on the phone or in the browser; nothing about the person is sent.

1. Read `GET /v1/hijri`: the app at every start and return, in the background. Save the last good answer. A good answer **replaces** the saved one whole, also when it is empty, so a correction or a removal takes effect. A failed or unreadable answer keeps the saved one.
2. Take the selected country, then its authority. With one authority, that one. With more than one, the person chooses, and the choice is saved by `id`. **Ask them once to choose** (the founder's decision); never choose for them. Until they have chosen, show the calculated Umm al-Qura date with «تقويم أم القرى».
3. For a day, take the authority's newest month whose `starts_on` is that day or earlier. Count `n` = day − `starts_on` + 1.
4. **It is day `n` of that announced month** when `n` is 29 or less, or when `n` is 30 and the month right after it is also in the list (it then starts later).
5. **Otherwise the date is calculated:** no such month, `n` above 30, or `n` = 30 with the next month not entered yet (that day may already be the 1st). Show the app's Umm al-Qura date.

An announced date is labelled «حسب إعلان بلدك», a calculated one «تقويم أم القرى» (the founder's decision). The two never mix: a month name, day and year shown together come from the same one. A calculated day may repeat or skip a number next to an announced one; its label says why. The founder's other decisions about calculated dates (the note on رمضان, شوال and ذو الحجة, and reminders) apply to every calculated date (steps 2 and 5).

### The phone's `id` rule

One rule for every `id`, **checked before it is used as a file name**. The whole text must match:

```text
^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$
```

The stricter rule for new ids (section 5) is the server's business; the app does not check it. If the import finds a real `fieldName` that does not fit, this rule is widened before any release. The name is never changed.

### What counts as a list

- A **valid** server answer is a 200 whose JSON has a `mushafs` and a `withdrawn` array. Every `mushafs` entry has: an `id` that fits the phone rule and appears once, `name`, `description` and `language` as text, `preview_url` as text or `null`, `pdf.url`, `pdf.size_bytes` (whole number), `pdf.sha256` (64 of `0-9 a-f`) and both complete page lists with whole numbers of 1 or higher. Release builds also require `https` in `pdf.url` and in a `preview_url` that is not `null`. Every `withdrawn` entry has an `id` that fits the phone rule, `replaced_by` (such an id or `null`) and `replacement_coming` (`true` or `false`).
- **A valid empty list replaces the saved one.** The app then shows no Mushafs. The chosen, downloaded Mushaf still opens, unless it is withdrawn.
- **A failed or invalid answer does not replace the saved list** (no connection, time-out, error code, unreadable, one bad entry). But in any 200 JSON answer, every `withdrawn` entry whose `id` fits the phone rule is still obeyed, even when something else in that answer is bad.
- So that sizes and withdrawals are known, the app also asks for the list in the background at every start, every return to the app and when the Quran tab opens. Nothing waits for it.

### A withdrawn Mushaf

The first app version that reads the server must do all of this, or withdrawing cannot reach its phones.

1. **Remember the `id` for good.** Add it to a list on the phone that is only added to: a later answer without it changes nothing. A withdrawn `id` is never downloaded or opened again, also if a list shows it in `mushafs`.
2. **Remove the file** and its temporary download, and forget its size and SHA-256. A download of it that is running stops. If the reader is showing it, the reader closes.
3. **If it was the chosen Mushaf:** say that this copy had a mistake and was removed. The old copy cannot be used instead. The user may choose another Mushaf. Then go by its entry in the newest saved list, because both values can change later:
   - `replaced_by` has an `id`: offer **"Download the corrected copy"**.
   - `null` and `replacement_coming: true`: say that the fix is coming.
   - `null` and `replacement_coming: false`: say that this copy is gone. Promise nothing.
   - No saved entry (the removal came from a bad answer): say only that it was removed.
4. **Keep the last page and the bookmarks** when the corrected copy takes over, also through "Use" (which today sets page 1). A page beyond its end opens the last page.

The corrected copy downloads only when the user taps (it is large), by the rules of "Downloads". The words of these messages are not written yet.

### The size and SHA-256 the phone keeps

The app saves `size_bytes` and `sha256` by `id`, for the chosen Mushaf and for every Mushaf file on the phone:
- **Write them** when a server list holds the `id` (fresh values replace older ones), and when a download passes.
- **Never erase them** because a list no longer has the `id`, is empty or failed. So a wrong file stays blocked after its copy is hidden. Only a withdrawal removes them, with the file.

A Mushaf's values are **known** when the fresh or saved server list has its `id`, or else when the phone has kept them.

### The riwayah

- `riwayah` is **never needed for a valid list**: missing (a list saved before the field existed), `null` or not text means "show none", and nothing else changes.
- Show it only from the newest saved list: when that list has no such `id`, show none. So a wrong label is gone once its copy is hidden to correct it.

### Page lists of the chosen Mushaf

When a list loads and holds the chosen `id` with both page lists complete and in whole numbers, **replace the two saved page lists**. **Keep the last page, the bookmarks and the choice.** Write only those two values: `setQuranCopyInDB` as used today also sets the last page back to 1. Otherwise keep the saved page lists.

### The Mushaf the user has chosen

Check it before the reader shows it, and again when a list loads. This also covers files downloaded by 2.1.0.

**When its size and SHA-256 are known** (above):
1. A different size: the file is wrong.
2. The same size: compare the SHA-256 once, before opening, away from the screen's thread. Remember the result with the file's size and change date; compare again only when one of them changes, or when the listed hash does.

Once they are known, a wrong file is **never opened**. If they arrive while the reader already shows it, the reader closes.

**When they are not known** (no server list with this `id` has ever reached the phone, for example when the copy was hidden first): the app can only detect that the file **cannot be opened as a PDF** (the reader fails, or finds no pages). It **cannot** detect a different or older PDF that opens, damaged pages inside a file that opens, or a cut file that the phone's reader still opens. Such a file is shown.

**A wrong or unopenable file:** do not show it. Show a message with **"Download again"**, which follows "Downloads" below. Keep the old file, the last page and the bookmarks until the new file has passed. If no list gives an address for this `id`, offer to choose a Mushaf instead.

On the Mushaf screen and in first start: a downloaded file with a different size than the known one shows "Download again" instead of "Use". "Use" runs the check above. When the size is unknown, show "Download again" next to "Use".

### Downloads

These rules hold for every Mushaf download.

1. A download takes `pdf.url`, `size_bytes` and `sha256` from the newest good list. It writes to the temporary file `.<id>.<sha256>.part` (no `id` can have such a name). The old file, if any, stays until the new one has passed.
2. **The resume rule.** A download that stops before all `size_bytes` are there (connection lost, no data for 30 seconds, a 5xx, the app closed) **keeps** the temporary file. The next try for the same `id` and `sha256` continues it. With `N` = bytes in that file, the phone sends:
   ```text
   Range: bytes=N-
   If-Range: "<sha256>"
   ```
   The quotes belong to the value. **206** with `Content-Range: bytes N-…`: add the bytes to the end. **200:** empty the temporary file and write the whole answer. Any other 206: delete the temporary file and start from zero. With `N` = 0, or `N` above `size_bytes`, start from zero without these headers. With `N` equal to `size_bytes`, send nothing and go to rule 3.
3. **A complete file** gets the name `id` only when the `id` is not withdrawn, its size and SHA-256 match, and it opens as a PDF. Otherwise delete it: the next try starts from zero.
4. A failed download shows a message and "Try again". Cancel just closes. A **4xx** answer for a file also deletes the temporary file and loads the list again, because the address may have changed.
5. The temporary file is also deleted on **Cancel**, on a withdrawal of its `id`, and when a new good list no longer has this `id` with this `sha256`.

SHA-256 comes from Dart's `crypto` package, already used in `utilities/firebase_manager`.

## 8. Moving over without breaking version 2.1.0

Version 2.1.0 reads Firebase and will keep doing so. **Remove, rename or move nothing in Firebase**, including file addresses, and never upload over a file that is there.

1. Build the routes in development.
2. **Import** (`./scripts.sh import`, built: see "Running the import" below). In the import nothing is copied by hand, and no Firebase key is used:
   - It reads `version/ios`, `version/android` and every `quran_prints` document without signing in, as the app does (Firestore's public web address; the project name comes from the environment).
   - It downloads each PDF from `attachmentLocation` and each preview image from `previewImage`, `https` only, and saves them on the server.
   - It keeps `fieldName` as `id`. `position` is 1, 2, 3 and so on in the order of the Firestore document names, the order 2.1.0 shows. **A missing `hidden` means visible.**
   - **Only a first run publishes.** When the server has no Mushaf copy at all, a visible document becomes a `published` copy and a hidden one a `hidden` copy. Every copy a later run adds is `hidden`, also if Firebase shows it. A `hidden` copy needs a passed review before it can be published. All of them get `published_at` (the time of the import), `revision: 1` and `review: null`. Neither can be replaced or deleted.
   - **`riwayah` is not imported:** Firebase holds none, so every imported copy has `null` until the founder enters it (hide, save, review, publish: section 5). It is not guessed from the name, and the comparison does not look at it.
   - **Missing values** (allowed for imported copies only). `description` missing or blank: `""`. `previewImage` missing or empty: no preview (`null`). A missing or empty `fieldName`, `name_referance`, `language`, `attachmentLocation` or page list breaks a rule (below). A `previewImage` that is there but cannot be downloaded or is not an image breaks one too.
   - A `version` document whose two versions are not both there and valid (section 5) is named and not imported; that platform answers 404, so no popup.
   - A real value longer than a limit of section 5: the limit is widened, not the value cut.
   - Running it again adds only what the server does not have. It never changes a saved copy, review or setting. So a document that failed on a first run that saved the others, and is then corrected in Firebase, arrives `hidden`: record its review and publish it.
   - **It fails and saves nothing** when two documents have the same `fieldName`, or a `hidden` is not `true` or `false` (text `"true"`, a number, an empty value). The message names them, for example: `Import failed: quran_prints/<document>: "hidden" must be true or false, found text "true". Nothing was saved.` Correct that value in Firebase and run it again. (Read from the code: text or a number there also stops 2.1.0 from showing any Mushaf.)
   - Any other document that breaks a rule of section 5 is named and not imported, and the import ends as failed. If that document is hidden, it is only named and skipped. Nothing is silently repaired.
3. **Compare** (a script). It reads Firebase again, downloads every file again, and compares every field, every page number and each file's SHA-256 with the server (skipped hidden documents are left out; missing values count as the import fills them; a withdrawn copy must only be hidden in Firebase; a copy that a later import added differs until it is published). Any difference is printed and the script fails. Then the Islamic Reviewer looks at every Mushaf, and each result is recorded as its first review; a published copy stays published while it is checked (section 5).

   - **Who and when:** the Backend Developer builds it, with tests, together with the import, after the file and Quran routes and before step 4.
   - **Run:** `./scripts.sh compare` on the server's computer. It checks that server (database and saved files) against live Firebase, without a Firebase key, and changes nothing in either.
   - **Both ways:** a published copy missing from Firebase is a difference; any other server copy with no Firebase document is not. `position` is not compared (Firebase has no such field).
   - **Result:** the server's environment, then `Compare passed: N copies.` (exit code 0), or one line per difference (`<id>: <what differs>`) and `Compare failed.` (exit code 1). An unreadable document or file, or an empty Firebase list, is a failure.
   - **For the panel:** no route and no screen. It only reminds the founder to run it. A pass is not the reviewer's result: the founder still records that in the panel (section 5), and publishing depends on that record.

4. Connect the development app to the development server, and test it with the server switched off.
5. Before any release uses the server: a production host with `https` is chosen, filled by the same import and checked by the same script. The founder's Mac is not a production server. **The import brings no reviews and no withdrawals** (a copy withdrawn in development arrives only `hidden`), so before the release, in production:
   - enter every copy's `riwayah` first (hide the copy, save it), so that one review covers it;
   - record the reviewer's result for every copy again, and publish the copies hidden for the `riwayah`;
   - then withdraw again every copy withdrawn in development, with the same `replaced_by` and `replacement_coming`;
   - check that `GET /v1/mushafs` gives the same `withdrawn` entries on both servers.
6. Release. From then on there are two places.

**Write both places at every release**, and for every Mushaf change. Write the version numbers only once the stores show the new version.

| Change | 2.1.0 reads: Firebase | Newer versions read: server |
|---|---|---|
| Every release | `version/ios` and `version/android` | App settings for `ios` and `android` |
| New Mushaf | A new `quran_prints` document and file | New copy: upload, review, publish |
| Corrected PDF or page numbers | A new document with a new `fieldName`, and a new file if the PDF was wrong; the old one gets `hidden: true` | A new copy with that same new `id`; the old one is withdrawn |
| A Mushaf fails its check | `hidden: true`, with a checked copy visible (below) | Hidden (by the failed review, or by Hide); withdrawn if the Quran file or page numbers are wrong |

**Nothing can remove a copy from a 2.1.0 phone.** `hidden: true` only stops new downloads: a phone that has the file goes on reading it.

**When a copy that 2.1.0 shows is wrong** (the founder's decisions, 29 December 2026):

1. **Have one fully checked copy ready first, then hide the wrong one at once.** In `quran_prints`, make sure a checked copy is visible, then set `hidden: true` on the wrong one. Never leave no copy visible: 2.1.0 then loads forever and traps people in first start (section 2). Prepare the checked copy before any problem appears.
2. **Ask for the update:** a higher `minSupportedVersion` in Firebase, to a version that handles withdrawals. Only once the stores show that version: before that there is nothing to update to.
3. **Also send a notification that names the wrong copy** (Firebase Cloud Messaging), after testing that it arrives on a phone with 2.1.0.

This does not reach everyone for certain: Android's Back button closes the update pop-up, a notification reaches only phones that allow notifications, and **no step removes the file**.

Only a copy that passed its review goes into Firebase. Type page numbers as numbers and `hidden` as true/false. After a Mushaf change, run the compare script.

In Firebase, always write versions as three single digits (`3.0.0`), and give releases such numbers while 2.1.0 is in use. Check `minSupportedVersion` twice before saving it in the Firebase console: nothing there knows that it forces people to update, and an iPhone cannot close that pop-up.

Newer versions never read it. Removing the data in Firebase is a later decision, taken when 2.1.0 is no longer used.

### Running the import and the comparison

Both run on the server's computer and need one setting in `.env`: `ISLAMMOB_FIREBASE_PROJECT`, the Project ID shown in the Firebase console. They read only `version/ios`, `version/android`, `quran_prints` and the files those documents point to, and write nothing to Firebase. A file's address is never printed: it can hold a download token.

- Run the import **before** adding any copy by hand: only a server with no copy at all publishes what 2.1.0 shows.
- A file address must be `https`, and so must every redirect. A download that breaks off is tried 3 times. The content, not the label Firebase gives it, decides the file's type. Files over `ISLAMMOB_MAX_UPLOAD_MB` are refused.
- Nothing is saved when Firebase cannot be read, when the `quran_prints` list is empty (most likely the wrong project), or in the two cases of step 2.
- A `version` document that is missing or not valid is named and does not make the import fail. A platform already filled in on the server is left as it is.
- Exit code 0: finished. 1: something was not imported, and the lines above say what and why.
- The comparison also compares the two app settings (`version/ios: …`, `version/android: …`), so versions filled in by hand to try something out show as differences. Missing or not valid on both sides is no difference.

## 9. Open points

- **2.1.0 keeps its download faults, and any wrong copy.** The rules of section 7 reach only newer versions.
- **A file replaced in Firebase in the past** would differ from the imported one. A phone that still has the earlier file is then asked to download again, and cannot read it until it has.
- **The import has only been tried against a stand-in for Firebase.** The app reads without signing in, so Firestore's public web address should answer too. If it refuses, the import stops and we choose another way.
- **Firebase security rules were not seen.** If strangers can write to `version` or `quran_prints`, they could force every user to update, or point the app to a changed Quran file. The founder's answer: serve these from our server and stop using Firebase for them. Newer versions do; **2.1.0 phones stay exposed** as long as they are used.
- The real values of `fieldName` and the page lists are unknown until the import runs. The rules in section 5 are checked against them first.
- Downloads of large PDFs cost bandwidth. That belongs in the choice of host.
- A phone can reach the development server on the Mac only when `./scripts.sh start` listens on the local network and `ISLAMMOB_PUBLIC_URL` is the Mac's address. It listens only on the Mac itself today. Phones also block plain `http` unless the development build allows it.
