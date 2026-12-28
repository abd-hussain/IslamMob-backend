# IslamMob API

The contract between the server, the phone app and the admin panel. It also says how we move from Firebase.

Only `GET /health` is built. Every other route is marked **Not built yet**: build against this text, and tell the Backend Developer if something does not fit.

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
| `hidden` | Not shown | The server leaves it out |
| `addedPagesAttachmentLocation` | Read, never used | Dropped |

- A PDF counts as downloaded if a file with that name exists. Nothing checks that it is complete.
- If the list cannot be read while the phone is online, the loading animation never ends. In first start, `quran_copy_view.dart` draws its Skip button only with the loaded list.

## 3. Rules for every route

- Base address: a build setting of the app and the admin panel, never written in the code. One for development, one for production.
- JSON in UTF-8. Times are UTC.
- Inside `/v1` we only **add** fields and routes. Apps ignore fields they don't know. A change that would break a published app goes to `/v2`, and `/v1` stays.
- Public routes need no sign-in and take no device id, user id, location or contacts.
- The server stores no personal data. Its request log must not keep IP addresses (to be set when the routes are built). A hosting company may keep its own logs: check when choosing one.

**Errors.** `{"detail": "text"}`. For 422, `detail` is FastAPI's list of the wrong fields. The app treats every error, time-out or unreadable answer the same: "no answer".

| Code | Meaning |
|---|---|
| 401 | Admin token missing or wrong |
| 404 | Not found, or not filled in yet |
| 413 | File too large |
| 415 | File type not allowed, or the content does not match it |
| 416 | The asked byte range does not exist |
| 422 | A field is missing or wrong |
| 503 | Admin routes are switched off: no token is set on the server |

## 4. Public routes

### `GET /health`

Built. Is the server up, and which environment is it?

```json
{"status": "ok", "environment": "development"}
```

### `GET /v1/app-settings/{platform}`

**Not built yet.** `platform` is `ios` or `android`. Replaces the `version` documents. Later settings are added to this answer as new fields.

```json
{"platform": "ios", "latest_version": "3.0.0", "min_supported_version": "2.1.0"}
```

The app compares versions **part by part as numbers** (2.10.0 is older than 3.0.0), not the way 2.1.0 does.

Errors: 404 not filled in yet, 422 unknown platform.

### `GET /v1/mushafs`

**Not built yet.** The visible Mushafs, in the order to show them. The page lists are shortened here; real answers hold all 114 and all 30.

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

An empty list is `{"mushafs": []}`.

### `GET /v1/files/{name}`

**Not built yet.** `name` is the file's SHA-256 and its ending (`pdf`, `jpg`, `png`, `webp`).

- Answers with the file. Supports `Range`, so a download can continue.
- A file never changes under its name, so it may be cached for ever. A corrected file gets a new address.
- Full addresses are built from `ISLAMMOB_PUBLIC_URL`, never from the request.

Errors: 404 unknown file, 416 bad range.

## 5. Admin routes

For the admin panel only. Header on every request: `Authorization: Bearer <token>`.

- The token is one long random value in `ISLAMMOB_ADMIN_TOKEN` on the server, different in development and production. The founder types it into the panel. It is never built into the panel or committed, and the panel keeps it only until the tab is closed.
- This is enough for development. Sign-in is reviewed again before the server is reachable from the internet.
- Browsers may call these routes only from the addresses in `ISLAMMOB_ADMIN_ORIGINS`.

Every admin route can answer 401 or 503.

### `GET /v1/admin/app-settings`

**Not built yet.** Both platforms; `null` if not filled in.

```json
{
  "ios": {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "updated_at": "2026-12-28T12:00:00Z"},
  "android": null
}
```

### `PUT /v1/admin/app-settings/{platform}`

**Not built yet.**

```json
{"latest_version": "3.0.0", "min_supported_version": "2.1.0"}
```

Both are three numbers (`major.minor.patch`), and the minimum is not above the latest. Answers 200 with the saved values. Errors: 422.

### `GET /v1/admin/mushafs`

**Not built yet.** `{"mushafs": [...]}` with hidden ones too. Each has the fields of the public list, plus `preview_file`, `pdf_file` (file names), `hidden`, `position` and `updated_at`.

### `PUT /v1/admin/mushafs/{id}`

**Not built yet.** Creates (201) or replaces (200) one Mushaf. Upload its files first.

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
  "hidden": true
}
```

- `id` must be exactly today's `fieldName`, or phones will not recognise a Mushaf they already have. Letters, digits, `.`, `_`, `-`; starts with a letter or digit; at most 100. It cannot be changed later. If a real `fieldName` does not fit, the rule is widened, not the name changed.
- `language` is `ar` or `en`.
- All 114 sorahs and all 30 juz, pages 1 or higher, never going backwards. (The example is shortened and would be refused.)
- `hidden` is `true` if left out, so nothing appears by accident.
- There is no delete. Hide instead.

Errors: 422, also when a file name is unknown or has the wrong type.

### `POST /v1/admin/files`

**Not built yet.** The body is the file itself (not a form), with `Content-Type` `application/pdf`, `image/jpeg`, `image/png` or `image/webp`. The server checks that the content matches the type. Size limit: `ISLAMMOB_MAX_UPLOAD_MB`.

```json
{"name": "<sha256>.pdf", "url": "https://api.example.org/v1/files/<sha256>.pdf", "size_bytes": 104857600, "sha256": "<sha256>"}
```

201 for a new file, 200 if the same file is already there. Errors: 413, 415.

## 6. Data on the server

| Table | Columns |
|---|---|
| `app_settings` | `platform` (key), `latest_version`, `min_supported_version`, `updated_at` |
| `mushafs` | `id` (key), `name`, `description`, `language`, `preview_file`, `pdf_file`, `sorah_to_page_numbers`, `juz_to_page_numbers`, `hidden`, `position`, `updated_at` |
| `files` | `name` (key), `content_type`, `size_bytes`, `created_at` |

The file contents are in the folder `ISLAMMOB_FILES_DIR`. Development and production each have their own database, folder, token and public address, all from the environment. The database has to be backed up together with the folder.

## 7. When the server is down

The app never waits for the server to start or to show prayer times. Time-out for the two JSON routes: 5 seconds.

| What | The app uses |
|---|---|
| Update check | A fresh answer only. No answer: no popup, nobody is locked out. A saved answer never forces an update |
| Mushaf list | 1. The server. 2. The last good list it saved. 3. **Proposed, waits for the founder:** Firestore `quran_prints`, read as today. 4. A message with "try again", and Skip in first start |
| A downloaded Mushaf | Works with no server and no internet, as today |
| A new download | Needs the address in the list to answer. With a Firebase list it downloads from Firebase |
| Everything else | Inside the app already |

- An empty or unreadable answer never replaces a saved good list.
- A build with no server address set behaves exactly as today.
- Download to a temporary file, check `size_bytes` and `sha256`, and only then give it the name `id`. A Quran file that fails the check is deleted, never shown.
- Mushafs already on a phone are kept and not downloaded again. As today, a corrected PDF does not reach them by itself.

## 8. Moving over without breaking version 2.1.0

Version 2.1.0 reads Firebase and will keep doing so. **Remove, rename or move nothing in Firebase**, including file addresses.

1. Build the routes in development.
2. Copy the data. The founder takes the two `version` documents, the `quran_prints` documents, the PDFs and the preview images from the Firebase console; no Firebase key is given to the server. An import command loads them.
3. Check the copy: each PDF has the same SHA-256 as the original, the page numbers are identical, and the Islamic Reviewer has looked at every Mushaf.
4. Connect the development app to the development server, and test it with the server switched off.
5. Before any release uses the server: a production host with HTTPS is chosen and filled with data. The founder's Mac is not a production server.
6. Release. From then on there are two places:

| Change | 2.1.0 reads | Newer versions read |
|---|---|---|
| New version number | Firebase `version` | Server app settings |
| New or corrected Mushaf | Firebase `quran_prints` and its file | Server (and Firebase too, while it is the backup) |

In Firebase, always write versions as three single digits (`3.0.0`), because of how 2.1.0 compares them. Until no 2.1.0 is left in use, avoid two-digit parts such as `2.10.0` for releases.

Switching the Firebase reads off is a later decision, taken when 2.1.0 is no longer used.

## 9. Open points

- **Firebase security rules were not seen.** If strangers can write to `version` or `quran_prints`, they could force every user to update, or point the app to a changed Quran file. Somebody with access must check that only the owner can write there.
- The real values of `fieldName` and the page lists are unknown until the data is copied. The rules in section 5 are checked against them first.
- Downloads of large PDFs cost bandwidth. That belongs in the choice of host.
- A phone can reach the development server on the Mac only when `./scripts.sh start` listens on the local network and `ISLAMMOB_PUBLIC_URL` is the Mac's address. It listens only on the Mac itself today.
