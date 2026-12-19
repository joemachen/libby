"""
EPUB folder scanner and metadata extractor.
Entry point: scan_library(). Processes EPUBs one-by-one and upserts into the DB.

Metadata and the cover come from opf.py, which reads only the package document
and the cover image out of the ZIP. Files whose size and modification time are
unchanged since the last scan are skipped entirely.
"""

import hashlib
import io
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from PIL import Image

import config
import opf
from models import Book

MAX_COVER_WIDTH = 400
MAX_COVER_HEIGHT = 600


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def scan_library(library_path: Path, force: bool = False) -> dict[str, int]:
    """
    Recursively scan library_path for EPUBs, extract metadata, and upsert into DB.

    A file already in the DB with the same size and modification time is
    counted as unchanged and not reopened (unless force is True, which
    re-reads every file — e.g. after cover-detection logic changes).

    After upserting, deletes any DB records whose file_path is no longer present
    on disk (the folder is the source of truth). A renamed or moved file keeps
    its record (and read status), and the read status of a pruned book is
    archived so it is restored if the book reappears.

    Byte-identical copies of a file (the same book saved in two folders) are
    shown as one book: one copy is kept, the rest are counted as duplicates.
    No file on disk is ever touched.

    Returns a dict with keys: scanned (distinct books found), added, updated,
    unchanged, removed, duplicates, errors.
    Raises FileNotFoundError if library_path does not exist.
    """
    if not library_path.exists():
        raise FileNotFoundError(f"Library path does not exist: {library_path}")

    records = _known_files()
    epub_paths, duplicate_paths = _drop_identical_copies(_find_epubs(library_path), records)
    counts: dict[str, int] = {
        "scanned": 0, "added": 0, "updated": 0, "unchanged": 0,
        "removed": 0, "duplicates": len(duplicate_paths), "errors": 0,
    }
    known = {} if force else records
    # Records of copies now folded into another book are dropped below, but
    # that is not a book leaving the library, so it is not counted as removed.
    folded_records = sum(1 for p in duplicate_paths if p in records)

    scanned_paths: set[str] = set()
    for path in epub_paths:
        counts["scanned"] += 1
        resolved = str(path.resolve())
        scanned_paths.add(resolved)
        try:
            if _is_unchanged(path, known.get(resolved)):
                counts["unchanged"] += 1
                continue
            book = _process_epub(path, resolve_id=_resolve_book_id)
            if book is None:
                counts["errors"] += 1
                continue
            added, updated = _upsert_book(book)
            if added:
                counts["added"] += 1
            elif updated:
                counts["updated"] += 1
        except Exception as exc:
            counts["errors"] += 1
            logging.warning("Failed to process %s: %s", path.name, exc)

    counts["removed"] = max(0, _delete_stale_books(scanned_paths) - folded_records)
    return counts


def refresh_cover(book_path: Path, book_id: str) -> str | None:
    """Re-extract a book's cover thumbnail from its EPUB; return the new cover URL.

    Called after a cover edit. Uses the same cover selection as the editor, so
    the thumbnail is always the image that was just replaced. Returns None if
    the EPUB has no usable cover.
    """
    package = opf.read_package(book_path)
    return cover_url_for(book_id, _extract_cover(book_path, package, book_id))


def _find_epubs(path: Path) -> list[Path]:
    """Return all .epub files found recursively under path."""
    return sorted(path.rglob("*.epub"))


# ---------------------------------------------------------------------------
# Single-book processing
# ---------------------------------------------------------------------------


def _drop_identical_copies(
    epub_paths: list[Path], records: dict[str, dict]
) -> tuple[list[Path], set[str]]:
    """Split epub_paths into (files to scan, resolved paths of redundant copies).

    Files are duplicates only when their contents are byte-for-byte identical;
    different editions of one title are both kept. Only files that share a
    size are hashed, so a library without duplicates costs nothing extra.

    Of each identical set, the copy kept is (in order of preference): one whose
    library record carries a read status, so marking a book read is never lost;
    then the most deeply nested one (the copy filed under an author folder
    rather than a loose one); then the first by path.
    """
    by_size: dict[int, list[Path]] = {}
    for path in epub_paths:
        try:
            by_size.setdefault(path.stat().st_size, []).append(path)
        except OSError:
            by_size.setdefault(-1 - len(by_size), []).append(path)   # unreadable: never a duplicate

    duplicates: set[str] = set()
    for same_size in by_size.values():
        if len(same_size) < 2:
            continue
        by_hash: dict[str, list[Path]] = {}
        for path in same_size:
            digest = _file_digest(path)
            if digest is not None:
                by_hash.setdefault(digest, []).append(path)
        for copies in by_hash.values():
            if len(copies) < 2:
                continue

            def preference(path: Path) -> tuple[bool, int, str]:
                """Sort key: lower sorts first, and the first is kept."""
                record = records.get(str(path.resolve()))
                has_status = bool(record) and record.get("read_status", "unread") != "unread"
                return (not has_status, -len(path.parts), str(path).lower())

            copies.sort(key=preference)
            duplicates.update(str(p.resolve()) for p in copies[1:])

    keep = [p for p in epub_paths if str(p.resolve()) not in duplicates]
    return keep, duplicates


def _file_digest(path: Path) -> str | None:
    """Return the SHA-256 of a file's contents, or None if it cannot be read."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        logging.warning("Could not read %s to check for duplicates: %s", path.name, exc)
        return None
    return digest.hexdigest()


# resolve_id(candidate_id, file_path, title, author, file_size) -> final id
IdResolver = Callable[[str, str, str, "str | None", int], str]


def _known_files() -> dict[str, dict]:
    """Return {file_path: {file_size, file_mtime, cover_path, read_status}} for every DB record."""
    from database import get_db

    with get_db() as conn:
        rows = conn.execute(
            "SELECT file_path, file_size, file_mtime, cover_path, read_status FROM books"
        ).fetchall()
    return {row["file_path"]: dict(row) for row in rows}


def _is_unchanged(epub_path: Path, known: dict | None) -> bool:
    """True if the file matches its DB record and its cover thumbnail still exists."""
    if known is None or known["file_mtime"] is None:
        return False
    stat = epub_path.stat()
    if stat.st_size != known["file_size"] or stat.st_mtime_ns != known["file_mtime"]:
        return False
    cover_path: str | None = known["cover_path"]
    if cover_path:
        return (config.COVERS_PATH / Path(cover_path.split("?")[0]).name).exists()
    return True


def _process_epub(epub_path: Path, resolve_id: IdResolver | None = None) -> Book | None:
    """
    Open a single EPUB and extract all metadata and cover image.
    Returns None if the file cannot be read as an EPUB.

    resolve_id, when given, maps the id derived from the file to the id the
    library should use for it (see _resolve_book_id). It runs before the cover
    is extracted so the cover is saved under the final id.
    """
    try:
        package = opf.read_package(epub_path)
    except opf.EpubReadError as exc:
        logging.warning("Could not read %s: %s", epub_path.name, exc)
        return None

    stat = epub_path.stat()
    file_path = str(epub_path.resolve())
    title = package.title or epub_path.stem
    book_id = _extract_identifier(package.identifier, epub_path)
    if resolve_id is not None:
        book_id = resolve_id(book_id, file_path, title, package.author, stat.st_size)

    cover_file = _extract_cover(epub_path, package, book_id)

    return Book(
        id=book_id,
        title=title,
        author=package.author,
        author_sort=opf.author_sort_key(package.author),
        publisher=package.publisher,
        language=package.language,
        description=package.description,
        file_path=file_path,
        cover_path=cover_url_for(book_id, cover_file),
        file_size=stat.st_size,
        file_mtime=stat.st_mtime_ns,
        date_added=file_added_time(epub_path),
    )


def file_added_time(path: Path) -> str:
    """Return when a file arrived in the library, as an ISO 8601 UTC timestamp.

    Uses the file's creation time where the OS records one (on Windows that is
    when the file was copied into the folder), else its modification time. This
    makes "recently added" meaningful even when many books are first scanned
    at once.
    """
    stat = path.stat()
    seconds = getattr(stat, "st_birthtime", None) or stat.st_mtime
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _extract_identifier(raw: str | None, epub_path: Path) -> str:
    """
    Return a stable UUID string for the book.
    Priority:
      1. Well-formed UUID from dc:identifier (strips urn:uuid: prefix)
      2. Deterministic UUID5 derived from the resolved file path URI
    """
    if raw:
        candidate = raw.strip().removeprefix("urn:uuid:").strip()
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


def _extract_cover(epub_path: Path, package: opf.Package, book_id: str) -> Path | None:
    """
    Read the package's cover image, resize to at most 400×600, save as JPEG.
    Returns the saved Path or None if there is no cover / the image is unreadable.
    """
    if package.cover_entry is None:
        return None

    try:
        img = Image.open(io.BytesIO(opf.read_entry(epub_path, package.cover_entry)))
        img.thumbnail((MAX_COVER_WIDTH, MAX_COVER_HEIGHT), Image.LANCZOS)
        img = img.convert("RGB")
        dest = config.COVERS_PATH / f"{book_id}.jpg"
        img.save(str(dest), "JPEG", quality=85, optimize=True)
        return dest
    except Exception as exc:
        logging.warning("Cover extraction failed for %s: %s", epub_path.name, exc)
        return None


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
                           file_path = ?, title = ?, author = ?, author_sort = ?, publisher = ?,
                           language = ?, description = ?, cover_path = ?,
                           file_size = ?, file_mtime = ?
                       WHERE id = ?""",
                    (
                        book.file_path, book.title, book.author, book.author_sort,
                        book.publisher, book.language, book.description,
                        book.cover_path, book.file_size, book.file_mtime, book.id,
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
                       (id, title, author, author_sort, publisher, language,
                        description, file_path, cover_path, file_size, file_mtime,
                        date_added, read_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    book.id, book.title, book.author, book.author_sort, book.publisher,
                    book.language, book.description, book.file_path,
                    book.cover_path, book.file_size, book.file_mtime,
                    book.date_added, book.read_status,
                ),
            )
            return True, False

        # Update mutable metadata fields; preserve id, date_added, read_status
        conn.execute(
            """UPDATE books SET
                   title = ?, author = ?, author_sort = ?, publisher = ?, language = ?,
                   description = ?, cover_path = ?, file_size = ?, file_mtime = ?
               WHERE file_path = ?""",
            (
                book.title, book.author, book.author_sort, book.publisher, book.language,
                book.description, book.cover_path, book.file_size,
                book.file_mtime, book.file_path,
            ),
        )
        return False, True
