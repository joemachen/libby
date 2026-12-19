# Libby — API Reference

The API is local-only and exists to serve Libby's own page. Route definitions
live in `backend/app.py`; the frontend calls them through `frontend/src/api.js`.

Base URL: `http://127.0.0.1:5000` (the launcher picks another free port if
5000 is taken — see [Health](#health)).

## Conventions

**Envelope.** Every endpoint returns JSON:

```json
{ "status": "ok",    "data": <payload> }
{ "status": "error", "message": "<description>", "code": <http_status> }
```

A few action endpoints (eject, delete from device) return `{"status": "ok"}`
with no `data`.

**Request guard.** Every request passes through `backend/security.py`:

- The `Host` header must be a loopback name (`127.0.0.1`, `localhost`, `::1`).
  Anything else gets `403`.
- A state-changing request (`POST`, `PATCH`, `PUT`, `DELETE`) that carries an
  `Origin` header must have a loopback origin. A request with no `Origin`
  (curl, the launcher) is allowed.

**JSON bodies** must be sent with `Content-Type: application/json`. A body sent
as any other type is treated as empty.

**Common errors**

| Code | Meaning                                                        |
|------|----------------------------------------------------------------|
| 400  | Invalid input (bad status, empty title, unsafe filename, …)    |
| 403  | Rejected by the request guard                                  |
| 404  | Book not found, file missing, or no device connected           |
| 507  | The device has too little free space, or the copy failed       |
| 500  | Anything else                                                  |

---

## Health

### `GET /api/health`

Liveness check. Unlike other endpoints it has no `data` wrapper.

```json
{ "status": "ok", "app": "libby" }
```

The launcher uses `"app": "libby"` to tell a running Libby apart from another
program that happens to be listening on the same port.

---

## Library

### `GET /api/books`

A paginated, filterable list of books.

| Param    | Type   | Default | Description                                         |
|----------|--------|---------|-----------------------------------------------------|
| `page`   | int    | 1       | Page number (1-based)                               |
| `limit`  | int    | 50      | Books per page, clamped to 1–200                    |
| `search` | string | —       | Case-insensitive substring match on title or author |
| `author` | string | —       | Exact author name                                   |
| `status` | string | —       | `unread` \| `reading` \| `read`                     |
| `sort`   | string | `title` | `title` \| `author` \| `date_added`                 |

Non-numeric `page` / `limit` values and unknown `sort` values fall back to the
defaults.

Sort behaviour:

- `title` — A–Z.
- `author` — by surname (`author_sort`), then title. Books with no author are last.
- `date_added` — newest first.

**Response `data`**

```json
{ "books": [ <Book>, ... ], "total": 142, "page": 1, "pages": 3 }
```

**Book object**

```json
{
  "id": "0b0e8c1e-6a4f-4d6e-9a53-2f1c7d6b8e11",
  "title": "Dune",
  "author": "Frank Herbert",
  "author_sort": "Herbert, Frank",
  "publisher": "Chilton Books",
  "language": "en",
  "description": "...",
  "file_path": "C:\\Books\\Dune - Frank Herbert.epub",
  "cover_path": "/covers/0b0e8c1e-6a4f-4d6e-9a53-2f1c7d6b8e11.jpg?v=1766102400000000000",
  "file_size": 1048576,
  "file_mtime": 1766102400000000000,
  "date_added": "2026-06-01T12:00:00+00:00",
  "read_status": "unread"
}
```

- `author`, `author_sort`, `publisher`, `language`, `description` and
  `cover_path` may be `null`.
- `cover_path` is a URL served by Libby. The `?v=` token changes whenever the
  cover does, so it can be cached indefinitely.
- `description` comes straight from the EPUB and may contain HTML. Treat it as
  untrusted text.
- `date_added` is when the file arrived in the library folder (its creation
  time), not when it was scanned.

### `GET /api/authors`

Every author with a book count, sorted by name.

```json
[ { "name": "Frank Herbert", "count": 2 }, { "name": "Isaac Asimov", "count": 1 } ]
```

### `POST /api/scan`

Scan the library folder. New files are added, changed files are re-read, and
records whose file has gone are removed. Read status survives a file being
renamed, moved, or removed and later restored.

| Param   | Description                                                             |
|---------|-------------------------------------------------------------------------|
| `force` | `1` to re-read every file. By default, files whose size and modified time are unchanged are skipped. |

**Response `data`**

```json
{ "scanned": 87, "added": 5, "updated": 2, "unchanged": 79, "removed": 1, "duplicates": 3, "errors": 1 }
```

`scanned` is the number of distinct books found. `duplicates` counts files that
are byte-for-byte copies of another file in the library; they are shown as one
book and left untouched on disk. `errors` counts files that could not be read. `404` if the library folder does not exist.

### `PATCH /api/books/<id>/status`

Set a book's read status.

```json
{ "read_status": "reading" }
```

Returns the updated Book. `400` for a status other than `unread`, `reading` or
`read`.

### `POST /api/books/<id>/edit`

Edit metadata. `multipart/form-data`; every field is optional.

| Field    | Type   | Description                                                 |
|----------|--------|-------------------------------------------------------------|
| `title`  | string | New title. Empty is rejected with `400`.                    |
| `author` | string | New author. Empty clears the author.                        |
| `cover`  | file   | Replacement cover image (any format Pillow can open)        |

Changes are written into the EPUB file itself. A field that is absent or equal
to the current value is ignored, so a request that changes nothing does not
touch the file. The first time a file is modified, the original is kept next to
it as `<name>.epub.bak`.

Returns the updated Book.

### `POST /api/books/<id>/strip-watermark`

Remove OceanofPDF watermark blocks from one book.

```json
{ "removed": 12 }
```

### `POST /api/books/strip-watermark/bulk`

```json
{ "book_ids": ["<id>", "<id>"] }
```

Returns a result per book, so partial success is visible:

```json
{ "results": [
  { "id": "<id>", "title": "Dune", "ok": true,  "removed": 12 },
  { "id": "<id>", "title": "Emma", "ok": false, "error": "…" }
] }
```

---

## Device

A device is a connected e-reader: Kobo, PocketBook, Tolino or ONYX Boox.
Endpoints that need one return `404` when none is connected.

### `GET /api/device/status`

```json
{
  "connected": true,
  "device": {
    "name": "KOBOeReader",
    "mount_point": "E:\\",
    "free_space": 26843545600,
    "total_space": 32212254720,
    "device_type": "kobo"
  }
}
```

`device` is `null` when nothing is connected. `device_type` is `kobo`,
`pocketbook`, `tolino` or `boox`.

### `GET /api/device/books`

Every EPUB on the device, matched to the library by filename.

```json
[ {
  "filename": "Dune - Frank Herbert.epub",
  "path": "E:\\Dune - Frank Herbert.epub",
  "in_library": true,
  "book_id": "<id>",
  "title": "Dune",
  "author": "Frank Herbert",
  "cover_path": "/covers/<id>.jpg?v=…"
} ]
```

`book_id`, `title`, `author` and `cover_path` are `null` when `in_library` is
false.

### `POST /api/device/send`

Copy a book to the device, into the configured device folder.

```json
{ "book_id": "<id>" }
```

**Response `data`**

```json
{ "bytes_transferred": 1048576, "destination": "E:\\Books\\Dune - Frank Herbert.epub" }
```

### `POST /api/device/send/bulk`

```json
{ "book_ids": ["<id>", "<id>"] }
```

```json
{ "results": [
  { "id": "<id>", "title": "Dune", "ok": true },
  { "id": "<id>", "title": null,   "ok": false, "error": "Book not found" }
] }
```

### `DELETE /api/device/books/<filename>`

Delete one EPUB from the device. `filename` must be a bare `.epub` filename —
no folders, no wildcards — or the request is rejected with `400`. `404` if no
file with exactly that name is on the device.

### `POST /api/device/eject`

Safely eject the device. Returns an error if the device is still mounted
afterwards, for example because a file on it is open in another program.

---

## Settings

### `GET /api/settings`

```json
{ "library_path": "C:\\Books", "device_books_folder": "Books" }
```

### `POST /api/settings`

Send only the settings to change.

```json
{ "library_path": "D:\\Ebooks", "device_books_folder": "Books/Fiction" }
```

- `library_path` must be an existing folder.
- `device_books_folder` is relative to the device root; `""` means the root.
  Absolute paths, drive letters and `..` are rejected.

Returns the settings that were changed, as stored. `400` on invalid input.

### `GET /api/settings/browse`

Opens the operating system's folder picker on the machine running Libby and
waits for the user.

```json
{ "path": "C:\\Books" }
```

`path` is `null` if the dialog was cancelled.

---

## Non-API routes

| Route               | Serves                                  |
|---------------------|-----------------------------------------|
| `/`                 | The single-page app (`index.html`)      |
| `/src/<path>`       | Frontend JS and CSS                     |
| `/covers/<file>`    | Extracted cover thumbnails              |
| `/favicon.ico`      | App icon                                |
