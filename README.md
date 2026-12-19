# Libby

A local EPUB library manager for Windows with e-reader device integration (Kobo, PocketBook, Tolino, ONYX Boox).

**No cloud. No DRM. No format conversion. Just EPUBs.**

![Libby screenshot](docs/screenshot.png)

---

## Features

- **Browse your library** — dark/light theme, search, filter by read status and author, sort by title, author surname or recently added
- **Book details** — click a book for its cover, description, publisher and file details
- **Read-status tracking** — mark books Unread, Reading or Read
- **Metadata editing** — edit title, author, and cover image; changes write back to the EPUB file (the original is kept as a `.bak`)
- **Clean up EPUBs** — one-click removal of OceanofPDF watermark blocks, per-book or in bulk (a `.bak` backup is kept)
- **Device integration** — auto-detects a connected e-reader (Kobo, PocketBook, Tolino, ONYX Boox) and copies books over, one at a time or in bulk
- **Device shelf** — view what's on the device, delete books from it and eject it safely
- **Library sync** — a scan picks up new and changed files and removes records for EPUBs deleted from disk; read status survives renames and moves. Identical copies of a file in different folders show as one book
- **Keyboard friendly** — every action is reachable without a mouse
- **Responsive UI** — works at any window width

---

## Download (Windows exe)

Grab the latest `Libby.exe` from the **[Releases page](https://github.com/joemachen/libby/releases)**.

1. Download `Libby.exe` and place it anywhere (e.g. your Desktop)
2. Double-click to run — Libby opens in its own window and adds an icon to the system tray
3. Click ⚙ **Settings** and point Libby at your EPUB folder; the first scan starts when you save
4. Later, click **Scan Library** to pick up new books

Closing the window leaves Libby running in the tray. Click the tray icon to reopen it, or right-click it and choose **Quit Libby** to stop.

A `data/` folder is created next to `Libby.exe` to store the database and cover images, along with a `libby.log` file for troubleshooting.

> **Windows SmartScreen** may warn about an unsigned executable. Click *More info → Run anyway*.

---

## Run from source

Requires **Python 3.10+**.

```bat
git clone https://github.com/joemachen/libby.git
cd libby
run.bat
```

`run.bat` creates a venv, installs dependencies, and starts the server at `http://127.0.0.1:5000`. Open that URL in your browser, then set your library folder via ⚙ Settings.

---

## Configuration

The library folder and the e-reader folder are set in ⚙ **Settings** and saved in the database. Everything else is optional and lives in a `.env` file next to `Libby.exe` (or in the project root when running from source) — copy `.env.example` to start.

| Variable                    | Default   | Description                                                       |
|-----------------------------|-----------|-------------------------------------------------------------------|
| `LIBRARY_PATH`              | *(none)*  | Folder containing your `.epub` files, until one is chosen in Settings |
| `DATA_PATH`                 | `./data`  | Where the database and cover images are saved                     |
| `DEVICE_BOOKS_FOLDER`       | *(empty)* | Folder on the e-reader for sent books, until one is chosen in Settings. Blank means the top level |
| `DEVICE_ALLOW_FIXED_DRIVES` | `false`   | Set to `true` if your e-reader shows up as a fixed disk and is not detected |
| `PORT`                      | `5000`    | Preferred port. The exe picks another free port if this one is taken |
| `DEBUG`                     | `false`   | Enable Flask debug mode (running from source only)                |

A value chosen in Settings takes precedence over the same value in `.env`.

---

## Development

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements-dev.txt

python -m pytest tests/ -v   # run tests
python backend\app.py        # start dev server (fixed port, auto-reload with DEBUG=true)
python launcher.py           # or: start the way the exe does (port fallback, opens a browser)
```

The HTTP API is documented in [docs/api.md](docs/api.md).

### Build the exe locally

```bat
pip install pyinstaller
pyinstaller libby.spec
# Output: dist\Libby.exe
```

---

## Releasing a new version

1. Update `VERSION` (e.g. `0.4.0`)
2. Commit and push to `main`
3. Tag and push: `git tag v0.4.0 && git push origin v0.4.0`

GitHub Actions runs the tests, checks that the tag matches `VERSION`, builds `Libby.exe` and publishes a release.

---

## Tech stack

- **Backend:** Python 3.10+, Flask 3, SQLite, lxml, Pillow, psutil, waitress
- **Frontend:** Vanilla JS (ES modules), HTML, CSS — no build step
- **Packager:** PyInstaller (single-file Windows exe)

---

## License

[MIT](LICENSE)
