"""
EPUB folder scanner and metadata extractor.
Entry point: scan_library(). Processes EPUBs one-by-one and upserts into the DB.
"""

import io
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import ebooklib
from ebooklib import epub
from PIL import Image, UnidentifiedImageError

import config
from models import Book

# ebooklib is verbose about missing/optional elements — silence below ERROR
logging.getLogger("ebooklib").setLevel(logging.ERROR)
logging.getLogger("ebooklib.epub").setLevel(logging.ERROR)

MAX_COVER_WIDTH = 400
MAX_COVER_HEIGHT = 600


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def scan_library(library_path: Path) -> dict[str, int]:
    """
    Recursively scan library_path for EPUBs, extract metadata, and upsert into DB.

    After upserting, deletes any DB records whose file_path is no longer present
    on disk (the folder is the source of truth). A renamed or moved file keeps
    its record (and read status), and the read status of a pruned book is
    archived so it is restored if the book reappears.

    Returns a dict with keys: scanned, added, updated, removed, errors.
    Raises FileNotFoundError if library_path does not exist.
    """
    if not library_path.exists():
        raise FileNotFoundError(f"Library path does not exist: {library_path}")

    epub_paths = _find_epubs(library_path)
    counts: dict[str, int] = {"scanned": 0, "added": 0, "updated": 0, "removed": 0, "errors": 0}

    scanned_paths: set[str] = set()
    for path in epub_paths:
        counts["scanned"] += 1
        scanned_paths.add(str(path.resolve()))
        try:
            book = _process_epub(path, resolve_id=_resolve_book_id)
            if book is not None:
                added, updated = _upsert_book(book)
                if added:
                    counts["added"] += 1
                elif updated:
                    counts["updated"] += 1
        except Exception as exc:
            counts["errors"] += 1
            logging.warning("Failed to process %s: %s", path.name, exc)

    counts["removed"] = _delete_stale_books(scanned_paths)
    return counts


def _find_epubs(path: Path) -> list[Path]:
    """Return all .epub files found recursively under path."""
    return sorted(path.rglob("*.epub"))


# ---------------------------------------------------------------------------
# Single-book processing
# ---------------------------------------------------------------------------


# resolve_id(candidate_id, file_path, title, author, file_size) -> final id
IdResolver = Callable[[str, str, str, "str | None", int], str]


def _process_epub(epub_path: Path, resolve_id: IdResolver | None = None) -> Book | None:
    """
    Open a single EPUB and extract all metadata and cover image.
    Returns None if the file cannot be read by ebooklib.

    resolve_id, when given, maps the id derived from the file to the id the
    library should use for it (see _resolve_book_id). It runs before the cover
    is extracted so the cover is saved under the final id.
    """
    try:
        epub_book = epub.read_epub(str(epub_path), options={"ignore_ncx": True})
    except Exception as exc:
        logging.warning("ebooklib could not read %s: %s", epub_path.name, exc)
        return None

    file_path = str(epub_path.resolve())
    file_size = epub_path.stat().st_size
    title = _get_dc(epub_book, "title") or epub_path.stem
    author = _get_dc(epub_book, "creator")
    book_id = _extract_identifier(epub_book, epub_path)
    if resolve_id is not None:
        book_id = resolve_id(book_id, file_path, title, author, file_size)
    publisher = _get_dc(epub_book, "publisher")
    language = _get_dc(epub_book, "language")
    description = _get_dc(epub_book, "description")

    cover_file = _extract_cover(epub_book, book_id)
    cover_url = cover_url_for(book_id, cover_file)

    return Book(
        id=book_id,
        title=title,
        author=author,
        publisher=publisher,
        language=language,
        description=description,
        file_path=file_path,
        cover_path=cover_url,
        file_size=file_size,
        date_added=datetime.now(timezone.utc).isoformat(),
    )


def _get_dc(epub_book: epub.EpubBook, field: str) -> str | None:
    """Extract the first DC metadata value for field, or None if absent."""
    values = epub_book.get_metadata("DC", field)
    if values:
        val = values[0][0]
        return val.strip() if isinstance(val, str) and val.strip() else None
    return None


def _extract_identifier(epub_book: epub.EpubBook, epub_path: Path) -> str:
    """
    Return a stable UUID string for the book.
    Priority:
      1. Well-formed UUID from DC:identifier (strips urn:uuid: prefix)
      2. Deterministic UUID5 derived from the resolved file path URI
    """
    raw = _get_dc(epub_book, "identifier")
    if raw:
        candidate = raw.removeprefix("urn:uuid:").strip()
        try:
            return str(uuid.UUID(candidate))
        except ValueError:
            pass
    return _path_uuid(str(epub_path.resolve()))


# ---------------------------------------------------------------------------
# Cover extraction
# ---------------------------------------------------------------------------


def cover_url_for(book_id: str, cover_file: Path | None) -> str | None:
    """Build the cover URL with a cache-busting version token, or None.

    The token is the cover file's modification time (nanosecond resolution), so
    the URL changes whenever the cover is re-extracted (edit or re-scan). Without
    it the URL is stable and the browser serves a stale cached image even after
    the underlying file is replaced.
    """
    if not cover_file:
        return None
    return f"/covers/{book_id}.jpg?v={cover_file.stat().st_mtime_ns}"


def _extract_cover(epub_book: epub.EpubBook, book_id: str) -> Path | None:
    """
    Find the cover image in the EPUB, resize to at most 400×600, save as JPEG.
    Returns the saved Path or None if no cover is found / image is unreadable.
    """
    item = _find_cover_item(epub_book)
    if item is None:
        return None

    try:
        img = Image.open(io.BytesIO(item.get_content()))
        img.thumbnail((MAX_COVER_WIDTH, MAX_COVER_HEIGHT), Image.LANCZOS)
        img = img.convert("RGB")
        dest = config.COVERS_PATH / f"{book_id}.jpg"
        img.save(str(dest), "JPEG", quality=85, optimize=True)
        return dest
    except (UnidentifiedImageError, OSError, Exception) as exc:
        logging.warning("Cover extraction failed for %s: %s", book_id, exc)
        return None


def _find_cover_item(epub_book: epub.EpubBook):
    """
    Locate the cover image item using three strategies in priority order:
      1. Image item whose properties include 'cover-image' (EPUB 3)
      2. Image item whose ID or filename contains 'cover' (EPUB 2)
      3. First image in the manifest (last-resort fallback)
    Returns the item object or None if the manifest has no images.
    """
    images = list(epub_book.get_items_of_type(ebooklib.ITEM_IMAGE))
    if not images:
        return None

    for item in images:
        props = getattr(item, "properties", []) or []
        if "cover-image" in props:
            return item

    for item in images:
        name = (item.get_name() or "").lower()
        item_id = (item.id or "").lower()
        if "cover" in name or "cover" in item_id:
            return item

    return images[0]


# ---------------------------------------------------------------------------
# DB helpers (kept here to avoid circular import; thin wrappers around database)
# ---------------------------------------------------------------------------


def _path_uuid(file_path: str) -> str:
    """Return the deterministic UUID5 for a resolved file path."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, Path(file_path).as_uri()))


def _resolve_book_id(
    candidate_id: str,
    file_path: str,
    title: str,
    author: str | None,
    file_size: int,
) -> str:
    """
    Decide which id a scanned file should be stored under.

      1. The file is already in the DB at this path → keep that record's id.
      2. Another record has candidate_id:
           - its file is gone  → this is that book, renamed/moved: reuse the id
             (the upsert then repoints the record, keeping read status).
           - its file exists   → this is a second copy of the same book: give
             it a path-derived id so both copies can coexist.
      3. A record with identical title/author/size has lost its file → treat as
         a rename too (covers books whose id was derived from the old path).
      4. Otherwise the candidate id is free to use.
    """
    from database import get_db

    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM books WHERE file_path = ?", (file_path,)
        ).fetchone()
        if row:
            return row["id"]

        row = conn.execute(
            "SELECT file_path FROM books WHERE id = ?", (candidate_id,)
        ).fetchone()
        if row:
            if Path(row["file_path"]).exists():
                return _path_uuid(file_path)
            return candidate_id

        lookalikes = conn.execute(
            "SELECT id, file_path FROM books"
            " WHERE title = ? AND COALESCE(author, '') = ? AND file_size = ?",
            (title, author or "", file_size),
        ).fetchall()

    for row in lookalikes:
        if not Path(row["file_path"]).exists():
            return row["id"]
    return candidate_id


def _delete_stale_books(scanned_paths: set[str]) -> int:
    """
    Remove DB records whose file_path is not in scanned_paths.

    Before deleting, any non-default read status is saved to archived_status
    (keyed by book id) so it can be restored if the book is scanned again —
    e.g. after the library was briefly pointed at the wrong folder.
    Also deletes the corresponding cover file from COVERS_PATH when present.
    Returns the number of records deleted.
    """
    from database import get_db

    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, file_path, cover_path, read_status FROM books"
        ).fetchall()
        stale = [row for row in rows if row["file_path"] not in scanned_paths]
        if not stale:
            return 0

        now = datetime.now(timezone.utc).isoformat()
        conn.executemany(
            "INSERT OR REPLACE INTO archived_status (id, read_status, archived_at)"
            " VALUES (?, ?, ?)",
            [
                (row["id"], row["read_status"], now)
                for row in stale
                if row["read_status"] != "unread"
            ],
        )

        stale_ids = [row["id"] for row in stale]
        placeholders = ",".join("?" * len(stale_ids))
        conn.execute(f"DELETE FROM books WHERE id IN ({placeholders})", stale_ids)

    for row in stale:
        cover_path: str | None = row["cover_path"]
        if cover_path:
            # Strip any cache-busting ?v=<mtime> token before resolving the file
            cover_file = config.COVERS_PATH / Path(cover_path.split("?")[0]).name
            try:
                cover_file.unlink(missing_ok=True)
            except OSError as exc:
                logging.warning("Could not delete cover %s: %s", cover_file, exc)

    return len(stale)


def _upsert_book(book: Book) -> tuple[bool, bool]:
    """
    Insert or update a book record in the database.
    Returns (was_inserted, was_updated).
    On update, read_status is preserved. A record that shares the book's id but
    sits at another path is a renamed/moved file: it is repointed, not
    duplicated. A brand-new record picks up any archived read status.
    """
    from database import get_db

    with get_db() as conn:
        existing = conn.execute(
            "SELECT id FROM books WHERE file_path = ?", (book.file_path,)
        ).fetchone()

        if existing is None:
            moved = conn.execute(
                "SELECT id FROM books WHERE id = ?", (book.id,)
            ).fetchone()
            if moved is not None:
                # Same book at a new path — keep id, date_added, read_status
                conn.execute(
                    """UPDATE books SET
                           file_path = ?, title = ?, author = ?, publisher = ?,
                           language = ?, description = ?, cover_path = ?,
                           file_size = ?
                       WHERE id = ?""",
                    (
                        book.file_path, book.title, book.author, book.publisher,
                        book.language, book.description, book.cover_path,
                        book.file_size, book.id,
                    ),
                )
                return False, True

            archived = conn.execute(
                "SELECT read_status FROM archived_status WHERE id = ?", (book.id,)
            ).fetchone()
            if archived is not None:
                book.read_status = archived["read_status"]
                conn.execute("DELETE FROM archived_status WHERE id = ?", (book.id,))

            conn.execute(
                """INSERT INTO books
                       (id, title, author, publisher, language, description,
                        file_path, cover_path, file_size, date_added, read_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    book.id, book.title, book.author, book.publisher,
                    book.language, book.description, book.file_path,
                    book.cover_path, book.file_size, book.date_added,
                    book.read_status,
                ),
            )
            return True, False

        # Update mutable metadata fields; preserve id, date_added, read_status
        conn.execute(
            """UPDATE books SET
                   title = ?, author = ?, publisher = ?, language = ?,
                   description = ?, cover_path = ?, file_size = ?
               WHERE file_path = ?""",
            (
                book.title, book.author, book.publisher, book.language,
                book.description, book.cover_path, book.file_size,
                book.file_path,
            ),
        )
        return False, True
