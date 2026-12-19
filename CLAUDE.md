# Libby — CLAUDE.md

Read this file at the start of every session before writing any code.

## Project overview

**Libby** is a local-only Windows desktop app for managing a personal EPUB library
and copying books to an e-reader (Kobo, PocketBook, Tolino, ONYX Boox).  
No cloud sync, no DRM handling, no format conversion.

Delivered as a single `Libby.exe` (PyInstaller one-file, console-less).  
In dev mode it's a plain Flask server at `http://127.0.0.1:5000`
(`launcher.py` falls back to another free port if 5000 is taken).

## Current version: 0.3.12

## Phase history

| Phase | Description                     | Status      |
|-------|---------------------------------|-------------|
| 1     | Foundation (Flask + SQLite)     | ✅ Complete |
| 2     | EPUB Scanner                    | ✅ Complete |
| 3     | Frontend Library View           | ✅ Complete |
| 4     | Device Integration (Kobo first) | ✅ Complete |
| 5     | Polish (search, sort, settings) | ✅ Complete |
| 6     | Metadata Editing                | ✅ Complete |
| 7     | Device-agnostic support         | ✅ Complete |
| 8     | System tray + app-mode window   | ✅ Complete |
| 9     | App icon (PNG + ICO)            | ✅ Complete |
| 10    | Delete books from device shelf  | ✅ Complete |
| 11    | Strip OceanofPDF watermark      | ✅ Complete |
| 12    | Atomic ZIP-level EPUB editing   | ✅ Complete |
| 13    | Cache-busted cover URLs          | ✅ Complete |

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.10+, Flask 3.x, SQLite (stdlib) |
| Frontend | Vanilla JS (ES modules), HTML, CSS — **no build step, no npm** |
| EPUB parsing | `lxml` + `zipfile` via `backend/opf.py`, `Pillow` for covers (`ebooklib` is test-only) |
| Device detection | `psutil` |
| Config | `python-dotenv` → `backend/config.py` |
| WSGI server | `waitress` (production), Flask dev server (fallback) |
| System tray | `pystray` (Windows Win32 message loop, runs on main thread) |
| Packaging | PyInstaller 6.x, one-file exe, `console=False` |

## Project structure

```
kobo-library/
├── assets/
│   ├── icon.png          256×256 RGBA — tray icon source (Pillow-drawn, committed)
│   └── icon.ico          Multi-size ICO (16–256 px) — exe/taskbar icon
├── backend/
│   ├── app.py            Flask factory + route wiring only
│   ├── config.py         All config (reads .env)
│   ├── database.py       SQLite init, migrations, get_db() context manager
│   ├── models.py         Book and Device dataclasses
│   ├── opf.py            Shared OPF reader: metadata + cover resolution
│   ├── scanner.py        EPUB scanner (incremental: skips unchanged files)
│   ├── security.py       Request trust rules (loopback Host, same-origin writes)
│   ├── editor.py         ZIP-level EPUB editor (title, author, cover, OceanofPDF strip)
│   └── device.py         Device detection + transfer (all brands)
├── frontend/
│   ├── public/index.html SPA shell
│   └── src/
│       ├── api.js                All fetch() calls
│       ├── app.js                Entry point + state
│       └── components/
│           ├── bookCard.js
│           ├── bookGrid.js
│           ├── bookList.js
│           ├── searchBar.js
│           ├── sidebar.js
│           ├── devicePanel.js    Header status pill + send/eject buttons
│           ├── deviceShelf.js    Slide-out drawer listing books on device
│           ├── editModal.js      Metadata edit dialog
│           ├── detailModal.js    Book detail view (opened from a card)
│           ├── confirmDialog.js  In-app confirm — use instead of window.confirm()
│           └── settingsModal.js
│       └── styles/
│           ├── main.css
│           ├── grid.css
│           ├── modal.css
│           ├── settings.css
│           ├── detail.css        Detail view + confirm dialog
│           ├── device.css        Connected-device state on #app
│           └── device-shelf.css  Shelf drawer styles
├── tests/
│   ├── test_app.py       Route tests (Flask test client)
│   ├── test_launcher.py
│   ├── test_database.py
│   ├── test_device.py
│   ├── test_editor.py
│   ├── test_opf.py
│   └── test_scanner.py
├── .github/workflows/
│   ├── ci.yml            ubuntu-latest, pytest on push to main + PRs into main
│   └── release.yml       windows-latest, pytest + pyinstaller on version tags
├── assets/               icon.png + icon.ico (committed)
├── data/                 DB and covers (gitignored)
├── docs/api.md           Endpoint reference
├── launcher.py           Entry point (dev + frozen exe)
├── libby.spec            PyInstaller spec
├── requirements.txt      Runtime deps (what the exe ships)
├── requirements-dev.txt  + pytest and test-fixture deps
├── VERSION               Plain semver file — must match git tag on release
├── run.bat / run.sh
└── .env                  (copy from .env.example, never commit)
```

## Device support (backend/device.py)

```python
DEVICE_PROFILES = {
    "kobo":       markers=[".kobo"],   system_dirs={".kobo"},
    "pocketbook": markers=[".adds"],   system_dirs={".adds","System","thumbnails"},
    "tolino":     markers=[".tolino"], system_dirs={".tolino"},
    "boox":       markers=["Android"], system_dirs={"Android",".android_secure",...},
}
```

Detection: `find_device()` iterates `psutil.disk_partitions()` and checks
markers in the order above (first match wins).  
The `Device` dataclass uses `device_type: str = "unknown"` (not `is_kobo: bool`).

## API routes (all under /api/)

Full request/response shapes are in `docs/api.md` — update it with any route change.

| Method | Route | Description |
|---|---|---|
| GET | `/api/health` | Liveness; `"app": "libby"` identifies the server to the launcher |
| GET | `/api/books` | Paginated library list (search, author, status, sort) |
| GET | `/api/authors` | Authors with book counts |
| POST | `/api/scan` | Scan the library folder (`?force=1` re-reads every file) |
| PATCH | `/api/books/<id>/status` | Set read status |
| POST | `/api/books/<id>/edit` | Edit metadata (multipart) |
| POST | `/api/books/<id>/strip-watermark` | Strip OceanofPDF blocks from one book |
| POST | `/api/books/strip-watermark/bulk` | Strip OceanofPDF blocks from many |
| GET | `/api/device/status` | Device connection status |
| GET | `/api/device/books` | List EPUBs on device |
| POST | `/api/device/send` | Send one book |
| POST | `/api/device/send/bulk` | Send multiple books |
| DELETE | `/api/device/books/<filename>` | Remove one book from device |
| POST | `/api/device/eject` | Safely eject device |
| GET | `/api/settings` | Read settings |
| POST | `/api/settings` | Update `library_path` / `device_books_folder` |
| GET | `/api/settings/browse` | Native folder picker |

Every request passes the guard in `security.py` (loopback `Host`; same-origin
for writes). JSON bodies must be sent as `application/json` — never read a body
with `get_json(force=True)`.

## API envelope

```json
{ "status": "ok",    "data": <payload> }
{ "status": "error", "message": "...", "code": 404 }
```

## launcher.py — how the exe works

```
Frozen exe:
  main thread → _run_tray()           # blocks; Quit menu calls os._exit(0)
  daemon thread → _run_server()       # waitress WSGI
  daemon thread → _open_app_window()  # Edge/Chrome --app=URL, or webbrowser fallback

Dev mode:
  main thread → _run_server()         # blocks until Ctrl-C
  daemon thread → _open_browser()
```

- Port: `PORT` (default 5000) is preferred; `_pick_port` falls back to a free
  one. The port in use is written to `<DATA_PATH>/libby.port`.
- Single instance (frozen): a second launch finds the running Libby (via
  `/api/health` on the preferred port or the port file), opens a window onto
  it and exits.
- The window/browser opens once `/api/health` answers, not after a fixed delay.

- `console=False` in spec → stdout/stderr appended to `libby.log` next to exe
- `DATA_PATH` env var controls where DB + covers go (defaults to `<exe dir>/data`)
- Icon loaded from `sys._MEIPASS/assets/icon.png` in frozen, `./assets/icon.png` in dev

## CI / Release workflow

- **CI** (`ci.yml`): runs pytest on ubuntu-latest on pushes to main and on pull
  requests that target main (a PR stacked on another branch gets no CI run)
- **Release** (`release.yml`): triggered by a `v*` tag
  1. Runs pytest
  2. Verifies `git tag == v$(cat VERSION)` — they must match
  3. Builds `dist/Libby.exe` with pyinstaller
  4. Creates a GitHub Release and uploads the exe

**To release a new version:**
```
# 1. Bump VERSION file
echo "0.4.0" > VERSION
# 2. Commit, push, tag — in that order
git add VERSION && git commit -m "feat: ..."
git push
git tag v0.4.0 && git push origin v0.4.0
```

## Rules — never break these

1. **No hardcoded paths.** All paths from `config.py`.
2. **No inline styles.** CSS lives in `frontend/src/styles/`.
3. **`app.py` is a router only.** All logic in module files.
4. **Every function gets a docstring.** One-liners are fine.
5. **No silent failures.** All exceptions → JSON error responses.
6. **Use `pathlib.Path` everywhere.** Never `os.path`.
7. **Database access via `with get_db() as conn:` only.** Never leave connections open.
8. **All API calls go through `api.js`.** No raw `fetch()` in component files.
9. **VERSION file must match git tag** before pushing a release tag.
10. **EPUB writes are ZIP-level and atomic.** `editor.py` never calls
    ebooklib's `write_epub` (it truncates the target then can fail on
    real-world EPUBs, destroying the file). Instead, edit entries via
    `_rewrite_epub`: transform only the entries that change, write a sibling
    `.tmp`, back up to `.bak` (only if no `.bak` exists yet — the first backup
    is the pristine original and is never overwritten), then `os.replace`. `mimetype` stays first and
    stored. Never reintroduce whole-book `write_epub`.

11. **One cover resolver.** Which archive entry is "the cover" is decided only
    by `opf.find_cover_entry`. Scanner thumbnails and `editor.replace_cover`
    both go through `opf.read_package`, so they can never disagree. Don't add
    a second cover-picking heuristic anywhere else.
12. **No ebooklib at runtime.** It loads every chapter into memory and mistypes
    EPUB 3 covers. Runtime code reads EPUBs through `opf.py`; ebooklib exists
    only in `requirements-dev.txt` to build test fixtures.

## Frontend conventions

- Confirmations use `confirmDialog()` — never `window.confirm()` / `alert()`.
- A component that needs a toast or a scan dispatches a `toast` /
  `scan-requested` event on `document`; `app.js` owns both.
- Anything clickable is a real `<button>` or has `tabindex="0"` and responds
  to Enter/Space. Hover-only actions need a non-hover route (the detail view).
- Text from an EPUB (title, author, description) is untrusted: escape it with
  `esc()`, never insert it as HTML.

## Python conventions

- Python 3.10+ features: `match`, `|` union types
- Type hints on every function signature
- `from __future__ import annotations` not required — 3.10+ handles it natively

## Running the app

```bat
run.bat                   # Windows: set up venv, install deps, start server
pip install -r requirements-dev.txt   # pytest + fixture deps
python -m pytest tests/   # Run all tests
python launcher.py        # Dev mode (console + Ctrl-C)
```
