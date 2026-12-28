# IslamMob API

The contract between the server, the phone app and the admin panel. It also says how we move from Firebase.

Only `GET /health` is built. Every other route and command is **not built yet**: build against this text, and tell the Backend Developer if something does not fit.

A part marked **Proposed, waits for the founder** can still change. A different answer changes only that part.

## 1. What moves, and what stays

| Today | Moves to the server | Note |
|---|---|---|
| Firestore `version/ios`, `version/android` | Yes: app settings | Update check |
| Firestore `quran_prints` | Yes: Mushaf list | The collection is `quran_prints`; `quranPrints` is only its name in the Dart code |
| Mushaf PDFs and preview images (Firebase) | Yes: files | |
| Firebase Cloud Messaging | **No, never** | |
| Firebase Analytics, Crashlytics | No | Not part of this move |
| `user_contacts`, `posts`, `registered_users` | No | Contacts must stop being uploaded; no screen uses posts or sign-in |
| Remote Config | Nothing to move | Unused. New settings start on the server |

## 2. How the app uses Firebase today

Read from `IslamMob-mobile` on 28 December 2026. The Firebase data itself and its security rules were **not** seen.

**Update check** (`version_usecase.dart`, called from `main_container.dart`)
- Reads `latestVersion` and `minSupportedVersion` from the document for the platform. Below the minimum: forced update. Below the latest: optional update.
- Skipped in debug builds. Offline, missing or failed: no popup.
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

- A PDF is written straight to its final name, and counts as downloaded if a file with that name exists. Nothing checks that it is complete.
- A failed download is only logged: the progress window stays, with nothing but Cancel.
- "Use" saves on the phone the `id`, both page lists and last page `1` (`setQuranCopyInDB`). The page lists are never updated after that.
- The Quran tab opens the chosen file if it exists, without checking it.
- With no internet, both screens show only "no internet" and retry, so first start has no Skip.
- If the list cannot be read while the phone is online, the loading animation never ends. In first start, `quran_copy_view.dart` draws its Skip button only with the loaded list.

## 3. Rules for every route

- Base address: a build setting of the app and the admin panel, never written in the code. One for development, one for production.
- JSON in UTF-8. Times are UTC.
- **Production uses `https` only.** The production server refuses to start unless `ISLAMMOB_PUBLIC_URL` begins with `https://`, and release builds of the app and the panel refuse any other server address. Plain `http` is for development.
- Inside `/v1` we only **add** fields and routes. Apps ignore fields they don't know. A change that would break a published app goes to `/v2`, and `/v1` stays.
- Public routes need no sign-in and take no device id, user id, location or contacts.
- The server stores nothing about app users. The only personal data is the admin's own email. Its request log must not keep IP addresses (to be set when the routes are built). A hosting company may keep its own logs: check when choosing one.

**Errors.** `{"detail": "text"}`. For 422, `detail` is FastAPI's list of the wrong fields. The app treats every error, time-out or unreadable answer the same: "no answer" (downloads have one more rule, section 7).

| Code | Meaning |
|---|---|
| 401 | Sign-in token missing, wrong or expired. At sign-in: wrong email or password |
| 404 | Not found, or not filled in yet |
| 409 | The change needs a confirmation, is not allowed, or was made from an old `revision`. Nothing changes |
| 413 | File too large |
| 415 | File type not allowed, or the content does not match it |
| 416 | The asked byte range does not exist |
| 422 | A field is missing or wrong |
| 429 | Too many wrong sign-in tries |
| 503 | No admin account has been made on the server |

## 4. Public routes

No sign-in. None of them takes a request body.

### `GET /health`

Built. Is the server up, and which environment is it? Errors: none of its own.

```json
{"status": "ok", "environment": "development"}
```

### `GET /v1/app-settings/{platform}`

`platform` is `ios` or `android`. Replaces the `version` documents. Later settings are added to this answer as new fields.

```json
{"platform": "ios", "latest_version": "3.0.0", "min_supported_version": "2.1.0"}
```

The app compares versions **part by part as numbers**, not by removing the dots.

Errors: 404 not filled in yet, 422 unknown platform.

### `GET /v1/mushafs`

The visible Mushafs, in the order to show them. The page lists are shortened here; real answers hold all 114 and all 30.

```json
{
  "mushafs": [
    {
      "id": "example_mushaf",
      "name": "Example Mushaf",
      "description": "Short description",
      "language": "ar",
      "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
      "pdf": {
        "url": "https://api.example.org/v1/files/<sha256>.pdf",
        "size_bytes": 104857600,
        "sha256": "<sha256>"
      },
      "sorah_to_page_numbers": {"quranSorahName1": 1, "quranSorahName2": 2},
      "juz_to_page_numbers": {"1": 1, "2": 22}
    }
  ]
}
```

An empty list is `{"mushafs": []}`. Errors: none of its own.

### `GET /v1/files/{name}`

`name` is the file's SHA-256 and its ending (`pdf`, `jpg`, `png`, `webp`).

```text
GET /v1/files/<sha256>.pdf
Range: bytes=1048576-
```

- Answers with the file (200), or with the asked part (206), so a download can continue.
- A file never changes under its name, so it may be cached for ever. A corrected file gets a new address.
- Full addresses are built from `ISLAMMOB_PUBLIC_URL`, never from the request.

Errors: 404 unknown file, 416 bad range.

## 5. Admin routes

For the admin panel only. Every route here except sign-in needs `Authorization: Bearer <token>`, and can answer 401. Browsers may call these routes only from the addresses in `ISLAMMOB_ADMIN_ORIGINS`.

### Sign-in

**Proposed, waits for the founder:** one admin, with an email and a password. A different way of signing in changes only this part: the other routes still take a Bearer token and answer 401.

- The account is made on the server's computer: `./scripts.sh create-admin` asks for the email and a password of at least 12 characters. Running it again replaces them and ends every sign-in. There is no sign-up or reset page.
- The server keeps only a salted hash of the password and of each token.
- **A token expires 8 hours after sign-in.** Using it does not extend it. An expired or invalid token gets 401, and nothing changes.
- The panel keeps the token in memory only, so reloading signs out. On 401 it asks to sign in again and keeps what was typed.
- Development on the Mac is plain `http`, so others on the same network can read the password and the token. Use a password made only for development, and open the server to the local network only on a trusted Wi-Fi. Sign-in is reviewed again before the server is reachable from the internet.

### `POST /v1/admin/login`

```json
{"email": "admin@example.org", "password": "<password>"}
```

Answers 200 with `{"token": "<token>", "expires_at": "2026-12-28T20:00:00Z"}`.

Errors: 401 wrong email or password (the same text for both), 422, 429 after 5 wrong tries within 15 minutes (every try is then refused until the 15 minutes pass), 503 no account yet.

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
  "ios": {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "updated_at": "2026-12-28T12:00:00Z"},
  "android": null
}
```

Errors: 401.

### `PUT /v1/admin/app-settings/{platform}`

```json
{"latest_version": "3.0.0", "min_supported_version": "2.1.0", "confirm_min_supported_version": "2.1.0"}
```

**A higher minimum forces people to update, so it must be confirmed.** When the minimum is higher than the saved one, or nothing is saved yet, `confirm_min_supported_version` must repeat it. The panel first asks "Is this version in the store? Everyone below it must update.", and sends the field only after yes. Otherwise the field is not needed.

Answers 200 with `platform`, `latest_version`, `min_supported_version` and `updated_at`.

Errors: 401, 409 the higher minimum is not confirmed, 422 unknown platform, a version that is not three single digits, or a minimum above the latest.

### Mushaf copies: states and locks

| `state` | Meaning | `hidden` | What can happen |
|---|---|---|---|
| `draft` | Never published, not checked | `true` | Edit, review, delete |
| `checked` | Never published, review passed | `true` | Edit, review, publish, delete |
| `published` | Phones see it | `false` | Hide |
| `hidden` | Was published, now not shown | `true` | Review, publish again if the last review passed |

- **A new copy starts as `draft`, with `hidden: true`.** A copy that is not checked cannot be published.
- **A copy that has been published is never replaced:** its PDF, page lists, texts, language and preview stay as they are, also while hidden. Only `position` can change. A correction is a new copy with a new `id`; the old one is hidden. It can never be deleted.
- **`revision`** starts at 1 and goes up with every saved change (edit, review, publish, hide). Review and publish send the `revision` they were looking at; an old one gets **409 and changes nothing**. The panel then loads the copy again and the founder looks at it again.

### `GET /v1/admin/mushafs`

No body. Every copy, in `position` order. Each has the fields of the public list, and `preview_file`, `pdf_file`, `position`, `hidden`, `state`, `revision`, `review` (`null` until recorded), `published_at` (first publication, `null` if never) and `updated_at`. This is **the copy object** that the routes below answer with. Page lists are shortened here.

```json
{
  "mushafs": [
    {
      "id": "example_mushaf",
      "name": "Example Mushaf",
      "description": "Short description",
      "language": "ar",
      "preview_url": "https://api.example.org/v1/files/<sha256>.jpg",
      "pdf": {"url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>"},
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
  "position": 1
}
```

- A **new** `id` is 3 to 40 of `a-z 0-9 _ -`, starting with a letter or digit. Phones use it as the file name, and it cannot be changed.
- **Imported** ids stay exactly as today's `fieldName`, or phones will not recognise a Mushaf they already have: letters, digits, `.`, `_`, `-`, starting with a letter or digit, at most 100. If a real `fieldName` does not fit, the rule is widened, not the name changed.
- `language` is `ar` or `en`.
- All 114 sorahs and all 30 juz. Pages are whole numbers, 1 or higher, never going backwards: `"2"` and `2.0` are refused, because they can crash the app's Quran navigation. (The example is shortened and would be refused.)
- There is no `hidden` in the body (422 if sent): only publish and hide change it.
- On a copy never published, any change except `position` removes its review: it is `draft` again. Sending what is already saved changes nothing.

Errors: 401, 409 a change other than `position` to a published or hidden copy, 422 also for an unknown file name or a wrong file type.

### `POST /v1/admin/mushafs/{id}/review`

Records the result of the Islamic Reviewer's check of the whole copy: id, texts, language, preview, PDF and page lists.

**Proposed, waits for the founder:** the founder records the reviewer's result in the panel. A different answer changes only who may call this route.

```json
{"revision": 1, "result": "passed", "date": "2026-12-28", "note": ""}
```

- `result` is `passed` or `failed`. **Only `passed` makes a copy checked.** `failed` leaves a `draft`, turns a `checked` copy back into `draft`, and stops a `hidden` copy from being published again.
- `date` is the day of the check, not after tomorrow (UTC). `note` is optional, at most 500 characters, without people's names.
- A `published` copy cannot be reviewed: hide it first.

Answers 200 with the copy object (new `revision`).

Errors: 401, 404, 409 old `revision` or the copy is published, 422.

### `POST /v1/admin/mushafs/{id}/publish`

Shows a copy to phones, for the first time or again.

```json
{"revision": 2}
```

Answers 200 with the copy object: `published`, `hidden: false`. A copy already published stays as it is.

Errors: 401, 404, 409 old `revision` or the last review is not `passed` (also an imported hidden copy that has no review yet), 422.

### `POST /v1/admin/mushafs/{id}/hide`

No body. Takes a published copy out of the public list. Phones that downloaded it keep it.

```text
POST /v1/admin/mushafs/example_mushaf/hide   ->   200, the copy object (state "hidden")
```

A hidden copy stays as it is. Errors: 401, 404, 409 never published.

### `DELETE /v1/admin/mushafs/{id}`

No body. Removes a copy that was **never published** (`draft` or `checked`). Its uploaded files stay.

```text
DELETE /v1/admin/mushafs/example_mushaf   ->   204
```

Errors: 401, 404, 409 it has been published.

### `POST /v1/admin/files`

The body is the file itself (not a form), with `Content-Type` `application/pdf`, `image/jpeg`, `image/png` or `image/webp`. The server checks that the content matches the type. Size limit: `ISLAMMOB_MAX_UPLOAD_MB`. The answer:

```json
{"name": "<sha256>.pdf", "url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>"}
```

201 for a new file, 200 if the same file is already there. Errors: 401, 413, 415.

## 6. Data on the server

| Table | Columns |
|---|---|
| `app_settings` | `platform` (key), `latest_version`, `min_supported_version`, `updated_at` |
| `mushafs` | `id` (key), `name`, `description`, `language`, `preview_file`, `pdf_file`, `sorah_to_page_numbers`, `juz_to_page_numbers`, `hidden`, `position`, `revision`, `review_result`, `review_date`, `review_note`, `published_at`, `updated_at` |
| `files` | `name` (key), `content_type`, `size_bytes`, `created_at` |
| `admin` | `email`, `password_hash` (part of the proposed sign-in) |
| `admin_tokens` | `token_hash`, `expires_at` (part of the proposed sign-in) |

The file contents are in the folder `ISLAMMOB_FILES_DIR`. Development and production each have their own database, folder, admin account and public address, all from the environment. The database has to be backed up together with the folder.

**Proposed, waits for the founder:** the database is a SQLite file on the Mac now, and PostgreSQL before launch. A different answer changes only this paragraph, not the routes.

## 7. When the server is down, and what the phone checks

The app never waits for the server to start or to show prayer times. Time-out for the two JSON routes, and for reading the Firebase list: 5 seconds.

| What | The app uses |
|---|---|
| Update check | A fresh answer only. No answer: no popup, nobody is locked out. A saved answer never forces an update |
| Mushaf list | 1. The server. 2. The last good server list it saved. 3. **Proposed, waits for the founder:** Firestore `quran_prints`, read as today. 4. A message with "Try again" |
| A downloaded Mushaf | Works with no server and no internet, after the checks below |
| A new download | Needs internet and the file's address |
| Everything else | Inside the app already |

- **Offline, the Mushaf screens show the saved list:** a downloaded Mushaf can be chosen, and a download says that it needs internet. With no saved list: a message and "Try again".
- **First start always has Skip:** while loading, offline, after an error and with an empty list.
- A build with no server address set reads versions and the list from Firebase, as today. The file checks below still apply.

### What counts as a list

- A **valid** server answer is a 200 whose JSON has a `mushafs` array, and every entry has: an `id` that fits the rules of section 5 (check this before using it as a file name), `name`, `language`, `pdf.url`, `pdf.size_bytes`, `pdf.sha256` and both complete page lists with whole numbers. Release builds also require `https` addresses.
- **A valid empty list replaces the saved one.** The app then shows no Mushafs and does not ask Firebase. The chosen, downloaded Mushaf still opens.
- **A failed or invalid answer does not replace the saved list** (no connection, time-out, error code, unreadable, one bad entry).
- Only server answers are saved. A Firebase list is used, not saved.
- So that sizes are known, the app also asks for the list in the background when the Quran tab opens (once per app run). The reader never waits for it.

### Page lists of the chosen Mushaf

When a list loads (server or Firebase) and holds the chosen `id` with both page lists complete and in whole numbers, **replace the two saved page lists**. **Keep the last page, the bookmarks and the choice.** Write only those two values: `setQuranCopyInDB` as used today also sets the last page back to 1. Otherwise keep the saved page lists.

### The Mushaf the user has chosen

Check it before the reader shows it, and again when a list loads. This also covers files downloaded by 2.1.0.

**When the saved or fresh server list has this `id`** (so size and SHA-256 are known):
1. A different size: the file is wrong.
2. The same size: compare the SHA-256 once, before opening, away from the screen's thread. Remember the result with the file's size and change date; compare again only when one of them changes, or when the listed hash does.

Once they are known, a wrong file is **never opened**. If they arrive while the reader already shows it, the reader closes.

**When they are not known** (no saved server list, the `id` is not in it, or only a Firebase list): the app can only detect that the file **cannot be opened as a PDF** (the reader fails, or finds no pages). It **cannot** detect a different or older PDF that opens, damaged pages inside a file that opens, or a cut file that the phone's reader still opens. Such a file is shown.

**A wrong or unopenable file:** do not show it. Show a message with **"Download again"**, which follows "Downloads" below. Keep the old file, the last page and the bookmarks until the new file has passed. If no list gives an address for this `id`, offer to choose a Mushaf instead.

On the Mushaf screen and in first start: a downloaded file with a different size than listed shows "Download again" instead of "Use". "Use" runs the check above. When the size is unknown, show "Download again" next to "Use".

### Downloads

These rules hold for every Mushaf download, whether the address came from the server or from Firebase.

1. Download to a temporary name that no `id` can have (such as `.<id>.part`). Give it the name `id` only when the download finished, it opens as a PDF and, when the list gives them, `size_bytes` and `sha256` match. Otherwise delete the temporary file. The old file, if any, stays until then.
2. A failed download shows a message and "Try again". No data for 30 seconds counts as failed. Cancel just closes.
3. **Proposed, waits for the founder (part of Firebase as backup).** An address from a saved server list, and our server cannot be reached (no connection, time-out, no data for 30 seconds, or a 5xx answer): read Firestore `quran_prints`, take the document whose `fieldName` is the same `id` and is not hidden, and download its `attachmentLocation`. **Keep it only if its size and SHA-256 match the saved server list** (and rule 1 passes). If it does not match, there is no such document, or it fails: rule 2. A 4xx answer means the server was reached: no Firebase; show the message and load the list again.

SHA-256 comes from Dart's `crypto` package, already used in `utilities/firebase_manager`.

## 8. Moving over without breaking version 2.1.0

Version 2.1.0 reads Firebase and will keep doing so. **Remove, rename or move nothing in Firebase**, including file addresses, and never upload over a file that is there.

1. Build the routes in development.
2. **Import** (a command). Nothing is copied by hand, and no Firebase key is used:
   - It reads `version/ios`, `version/android` and every `quran_prints` document without signing in, as the app does (Firestore's public web address; the project name comes from the environment).
   - It downloads each PDF from `attachmentLocation` and each preview image from `previewImage`, `https` only, and saves them on the server.
   - It keeps `fieldName` as `id` and the same order. **A missing `hidden` means visible.**
   - A visible document becomes a `published` copy. A hidden one becomes a `hidden` copy: it needs a passed review before it can be published. Neither can be replaced or deleted.
   - **It fails and saves nothing** when two documents have the same `fieldName`, or a `hidden` is not `true` or `false` (text `"true"`, a number, an empty value). The message names them, for example: `Import failed: quran_prints/<document>: "hidden" must be true or false, found text "true". Nothing was saved.` Correct that value in Firebase and run it again. (Read from the code: text or a number there also stops 2.1.0 from showing any Mushaf.)
   - Any other document that breaks a rule of section 5 is named and not imported, and the import ends as failed. If that document is hidden, it is only named and skipped. Nothing is silently repaired.
3. **Compare** (a script). It reads Firebase again, downloads every file again, and compares every field, every page number and each file's SHA-256 with the server (skipped hidden documents are left out). Any difference is printed and the script fails. Then the Islamic Reviewer looks at every Mushaf.
4. Connect the development app to the development server, and test it with the server switched off.
5. Before any release uses the server: a production host with `https` is chosen, filled by the same import and checked by the same script. The founder's Mac is not a production server.
6. Release. From then on there are two places.

**Write both places at every release**, and for every Mushaf change. Write the version numbers only once the stores show the new version.

| Change | 2.1.0 reads: Firebase | Newer versions read: server |
|---|---|---|
| Every release | `version/ios` and `version/android` | App settings for `ios` and `android` |
| New Mushaf | A new `quran_prints` document and file | New copy: upload, review, publish |
| Corrected PDF or page numbers | A new document with a new `fieldName` and a new file; the old one gets `hidden: true` | A new copy with that same new `id`; the old one is hidden |

Only a copy that passed its review goes into Firebase. Type page numbers as numbers and `hidden` as true/false. After a Mushaf change, run the compare script.

In Firebase, always write versions as three single digits (`3.0.0`), and give releases such numbers while 2.1.0 is in use. Check `minSupportedVersion` twice before saving it in the Firebase console: nothing there knows that it forces people to update.

Switching the Firebase reads off is a later decision, taken when 2.1.0 is no longer used.

## 9. Open points

- **A downloaded copy with a mistake.** A phone keeps it after it is hidden, and nothing tells the user that a corrected one exists. **Proposed, waits for the founder:** warn and offer the corrected copy. Its fields are added after the answer, as new fields only; until then, do not build it.
- **2.1.0 keeps its download faults.** The rules of section 7 reach only newer versions.
- **A file replaced in Firebase in the past** would differ from the imported one. A phone that still has the earlier file is then asked to download again, and cannot read it until it has.
- **The import is not tried.** The app reads without signing in, so Firestore's public web address should answer too. If it refuses, the import stops and we choose another way.
- **Firebase security rules were not seen.** If strangers can write to `version` or `quran_prints`, they could force every user to update, or point the app to a changed Quran file. Somebody with access must check that only the owner can write there.
- The real values of `fieldName` and the page lists are unknown until the import runs. The rules in section 5 are checked against them first.
- Downloads of large PDFs cost bandwidth. That belongs in the choice of host.
- A phone can reach the development server on the Mac only when `./scripts.sh start` listens on the local network and `ISLAMMOB_PUBLIC_URL` is the Mac's address. It listens only on the Mac itself today. Phones also block plain `http` unless the development build allows it.
