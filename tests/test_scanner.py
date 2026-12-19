"""
Unit tests for scanner.py — EPUB discovery, metadata extraction, and cover handling.
Run with: python -m pytest tests/test_scanner.py -v
"""

import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_epub(
    path: Path,
    title: str = "Fixture Book",
    author: str = "Fixture Author",
    identifier: str | None = None,
    publisher: str | None = None,
    language: str = "en",
) -> Path:
    """
    Create a minimal but valid EPUB3 file at path.
    Returns path for convenience.
    """
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier(identifier or str(uuid.uuid4()))
    book.set_title(title)
    book.add_author(author)
    book.set_language(language)
    if publisher:
        book.add_metadata("DC", "publisher", publisher)

    chapter = epub.EpubHtml(title="Ch1", file_name="chap_01.xhtml", lang=language)
    chapter.set_content(f"<html><body><h1>{title}</h1></body></html>")
    book.add_item(chapter)

    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    epub.write_epub(str(path), book)
    return path


# ---------------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------------

class TestFindEpubs(unittest.TestCase):
    """Tests for _find_epubs()."""

    def test_finds_epub_in_flat_folder(self):
        """A single .epub file in a directory is found."""
        from scanner import _find_epubs
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "book.epub"
            p.touch()
            result = _find_epubs(Path(tmp))
        self.assertEqual(len(result), 1)

    def test_finds_epubs_recursively(self):
        """EPUBs in subdirectories are discovered."""
        from scanner import _find_epubs
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "subdir"
            sub.mkdir()
            (sub / "deep.epub").touch()
            (Path(tmp) / "top.epub").touch()
            result = _find_epubs(Path(tmp))
        self.assertEqual(len(result), 2)

    def test_ignores_non_epub_files(self):
        """Non-.epub files are not returned."""
        from scanner import _find_epubs
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "book.pdf").touch()
            (Path(tmp) / "book.epub").touch()
            result = _find_epubs(Path(tmp))
        self.assertEqual(len(result), 1)


class TestExtractIdentifier(unittest.TestCase):
    """Tests for _extract_identifier()."""

    def _epub_with_id(self, raw_id: str) -> str:
        """Return the raw dc:identifier value as read from an EPUB's OPF."""
        return raw_id

    def test_valid_uuid_identifier(self):
        """A plain UUID in DC:identifier is returned as-is."""
        from scanner import _extract_identifier
        uid = str(uuid.uuid4())
        book = self._epub_with_id(uid)
        with tempfile.NamedTemporaryFile(suffix=".epub") as f:
            result = _extract_identifier(book, Path(f.name))
        self.assertEqual(result, uid)

    def test_urn_uuid_prefix_stripped(self):
        """urn:uuid: prefix is stripped before validation."""
        from scanner import _extract_identifier
        uid = str(uuid.uuid4())
        book = self._epub_with_id(f"urn:uuid:{uid}")
        with tempfile.NamedTemporaryFile(suffix=".epub") as f:
            result = _extract_identifier(book, Path(f.name))
        self.assertEqual(result, uid)

    def test_non_uuid_identifier_falls_back_to_uuid5(self):
        """A non-UUID identifier causes a UUID5 fallback."""
        from scanner import _extract_identifier
        book = self._epub_with_id("isbn:978-3-16-148410-0")
        with tempfile.NamedTemporaryFile(suffix=".epub") as f:
            result = _extract_identifier(book, Path(f.name))
        # Must be a valid UUID
        parsed = uuid.UUID(result)
        self.assertEqual(parsed.version, 5)

    def test_uuid5_is_deterministic(self):
        """Same file path always produces the same UUID5 fallback."""
        from scanner import _extract_identifier
        book = self._epub_with_id("not-a-uuid")
        with tempfile.NamedTemporaryFile(suffix=".epub", delete=False) as f:
            path = Path(f.name)
        r1 = _extract_identifier(book, path)
        r2 = _extract_identifier(book, path)
        self.assertEqual(r1, r2)


class TestProcessEpub(unittest.TestCase):
    """End-to-end tests for _process_epub()."""

    def setUp(self):
        # ignore_cleanup_errors avoids Windows file-lock failures on teardown
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        tmp_path = Path(self.tmp.name)
        import config as cfg
        self._orig = (cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH)
        cfg.DATA_PATH = tmp_path
        cfg.DB_PATH = tmp_path / "test.db"
        cfg.COVERS_PATH = tmp_path / "covers"
        cfg.COVERS_PATH.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        import config as cfg
        cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH = self._orig
        self.tmp.cleanup()

    def test_returns_book_with_correct_metadata(self):
        """_process_epub() extracts title and author correctly."""
        from scanner import _process_epub
        uid = str(uuid.uuid4())
        epub_path = Path(self.tmp.name) / "test.epub"
        _make_epub(epub_path, title="Dune", author="Frank Herbert", identifier=uid)

        book = _process_epub(epub_path)
        self.assertIsNotNone(book)
        self.assertEqual(book.title, "Dune")
        self.assertEqual(book.author, "Frank Herbert")
        self.assertEqual(book.id, uid)

    def test_uses_filename_when_title_missing(self):
        """Falls back to the stem of the filename when DC:title is absent."""
        from scanner import _process_epub
        from ebooklib import epub as eblib

        book_obj = eblib.EpubBook()
        book_obj.set_identifier(str(uuid.uuid4()))
        # Intentionally no title — ebooklib still needs a non-empty body for nav
        chapter = eblib.EpubHtml(title="C", file_name="c.xhtml")
        chapter.set_content(
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            "<head><title>C</title></head>"
            "<body><p>Content</p></body></html>"
        )
        book_obj.add_item(chapter)
        book_obj.add_item(eblib.EpubNcx())
        book_obj.add_item(eblib.EpubNav())
        book_obj.spine = ["nav", chapter]

        epub_path = Path(self.tmp.name) / "my_great_book.epub"
        eblib.write_epub(str(epub_path), book_obj)

        book = _process_epub(epub_path)
        self.assertIsNotNone(book)
        self.assertEqual(book.title, "my_great_book")

    def test_returns_none_for_corrupt_file(self):
        """_process_epub() returns None for a non-EPUB file."""
        from scanner import _process_epub
        bad = Path(self.tmp.name) / "corrupt.epub"
        bad.write_bytes(b"this is not an epub file at all")
        result = _process_epub(bad)
        self.assertIsNone(result)

    def test_file_size_recorded(self):
        """Book object has a positive file_size."""
        from scanner import _process_epub
        epub_path = Path(self.tmp.name) / "sized.epub"
        _make_epub(epub_path)
        book = _process_epub(epub_path)
        self.assertIsNotNone(book)
        self.assertGreater(book.file_size, 0)


class TestScanLibraryBase(unittest.TestCase):
    """Shared fixture: isolated data dir, DB and empty library folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        import config as cfg
        self._orig = (cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH)
        cfg.DATA_PATH = tmp_path / "data"
        cfg.DB_PATH = tmp_path / "data" / "test.db"
        cfg.COVERS_PATH = tmp_path / "data" / "covers"
        cfg.LIBRARY_PATH = tmp_path / "library"
        cfg.LIBRARY_PATH.mkdir()
        from database import init_db
        init_db()

    def tearDown(self):
        import config as cfg
        cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH = self._orig
        self.tmp.cleanup()


class TestScanLibrary(TestScanLibraryBase):
    """Integration tests for scan_library()."""

    def test_raises_for_missing_library_path(self):
        """scan_library() raises FileNotFoundError for a non-existent path."""
        from scanner import scan_library
        with self.assertRaises(FileNotFoundError):
            scan_library(Path("/nonexistent/path/xyz"))

    def test_scan_empty_folder_returns_zero_counts(self):
        """Scanning an empty folder returns all-zero counts."""
        import config as cfg
        from scanner import scan_library
        result = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual(result["scanned"], 0)
        self.assertEqual(result["added"], 0)

    def test_scan_adds_books_to_db(self):
        """Books found during scan are present in the database afterward."""
        import config as cfg
        from scanner import scan_library
        from database import get_books

        epub_path = cfg.LIBRARY_PATH / "book.epub"
        _make_epub(epub_path, title="Neuromancer", author="William Gibson")

        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual(counts["added"], 1)

        result = get_books()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["books"][0]["title"], "Neuromancer")

    def test_rescan_updates_not_duplicates(self):
        """Re-scanning the same file increments updated, not added."""
        import config as cfg
        from scanner import scan_library
        from database import get_books

        epub_path = cfg.LIBRARY_PATH / "book.epub"
        _make_epub(epub_path, title="Foundation")

        scan_library(cfg.LIBRARY_PATH)
        counts = scan_library(cfg.LIBRARY_PATH, force=True)

        self.assertEqual(counts["added"], 0)
        self.assertEqual(counts["updated"], 1)
        # Still only one record in DB
        self.assertEqual(get_books()["total"], 1)

    def test_rescan_skips_unchanged_files(self):
        """A file with the same size and mtime is not reopened."""
        import config as cfg
        from unittest.mock import patch
        from scanner import scan_library

        _make_epub(cfg.LIBRARY_PATH / "book.epub", title="Foundation")
        scan_library(cfg.LIBRARY_PATH)

        with patch("scanner._process_epub") as process:
            counts = scan_library(cfg.LIBRARY_PATH)

        process.assert_not_called()
        self.assertEqual(counts["scanned"], 1)
        self.assertEqual(counts["unchanged"], 1)
        self.assertEqual((counts["added"], counts["updated"], counts["errors"]), (0, 0, 0))

    def test_rescan_picks_up_modified_file(self):
        """A file whose contents changed on disk is re-read and updated."""
        import os
        import config as cfg
        from scanner import scan_library
        from database import get_books

        epub_path = cfg.LIBRARY_PATH / "book.epub"
        ident = str(uuid.uuid4())
        _make_epub(epub_path, title="Old Title", identifier=ident)
        scan_library(cfg.LIBRARY_PATH)

        _make_epub(epub_path, title="New Title", identifier=ident)
        stat = epub_path.stat()
        os.utime(epub_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual((counts["updated"], counts["unchanged"]), (1, 0))
        self.assertEqual(get_books()["books"][0]["title"], "New Title")

    def test_rescan_rebuilds_missing_thumbnail(self):
        """An unchanged file is still re-read if its cover thumbnail was deleted."""
        import config as cfg
        from scanner import scan_library

        import io, zipfile
        from PIL import Image
        epub_path = cfg.LIBRARY_PATH / "book.epub"
        _make_epub(epub_path, title="Covered")
        # Give the fixture a cover by appending an image + manifest item
        buf = io.BytesIO()
        Image.new("RGB", (60, 90), (200, 30, 30)).save(buf, "PNG")
        with zipfile.ZipFile(epub_path) as z:
            entries = {n: z.read(n) for n in z.namelist()}
        opf_name = next(n for n in entries if n.endswith(".opf"))
        entries[opf_name] = entries[opf_name].replace(
            b"</manifest>",
            b'<item id="cover" href="cover.png" media-type="image/png"/></manifest>',
        )
        entries[opf_name.rsplit("/", 1)[0] + "/cover.png"] = buf.getvalue()
        with zipfile.ZipFile(epub_path, "w") as z:
            for name, data in entries.items():
                z.writestr(name, data)

        scan_library(cfg.LIBRARY_PATH)
        thumbs = list(cfg.COVERS_PATH.glob("*.jpg"))
        self.assertEqual(len(thumbs), 1)
        thumbs[0].unlink()

        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual(counts["updated"], 1)
        self.assertTrue(thumbs[0].exists())

    def test_unreadable_file_counted_as_error(self):
        """A corrupt .epub is reported in the error count, not silently ignored."""
        import config as cfg
        from scanner import scan_library

        (cfg.LIBRARY_PATH / "corrupt.epub").write_bytes(b"not an epub")
        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual((counts["scanned"], counts["errors"], counts["added"]), (1, 1, 0))

    def test_removed_count_is_zero_when_nothing_deleted(self):
        """scan_library() returns removed=0 when all files still exist."""
        import config as cfg
        from scanner import scan_library

        _make_epub(cfg.LIBRARY_PATH / "book.epub", title="Dune")
        scan_library(cfg.LIBRARY_PATH)
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual(counts["removed"], 0)

    def test_deleted_file_removed_from_db(self):
        """A book whose EPUB is deleted is pruned from the DB on next scan."""
        import config as cfg
        from scanner import scan_library
        from database import get_books

        epub_path = cfg.LIBRARY_PATH / "gone.epub"
        _make_epub(epub_path, title="Gone Book")
        scan_library(cfg.LIBRARY_PATH)
        self.assertEqual(get_books()["total"], 1)

        epub_path.unlink()
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual(counts["removed"], 1)
        self.assertEqual(get_books()["total"], 0)

    def test_only_stale_books_are_removed(self):
        """Pruning deletes only the record whose file was removed, not others."""
        import config as cfg
        from scanner import scan_library
        from database import get_books

        keep = cfg.LIBRARY_PATH / "keep.epub"
        remove = cfg.LIBRARY_PATH / "remove.epub"
        _make_epub(keep, title="Keeper")
        _make_epub(remove, title="Goner")
        scan_library(cfg.LIBRARY_PATH)

        remove.unlink()
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual(counts["removed"], 1)
        result = get_books()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["books"][0]["title"], "Keeper")

    def test_stale_cover_file_deleted(self):
        """The cover JPEG is removed from disk when its book record is pruned."""
        import config as cfg
        from scanner import scan_library
        from database import get_db

        epub_path = cfg.LIBRARY_PATH / "withcover.epub"
        _make_epub(epub_path, title="Covered")
        scan_library(cfg.LIBRARY_PATH)

        # Find the cover_path stored for this book
        with get_db() as conn:
            row = conn.execute("SELECT cover_path FROM books").fetchone()
        cover_path_url: str | None = row["cover_path"] if row else None

        epub_path.unlink()
        scan_library(cfg.LIBRARY_PATH)

        if cover_path_url:
            cover_file = cfg.COVERS_PATH / Path(cover_path_url).name
            self.assertFalse(cover_file.exists(), "Orphaned cover file should be deleted")


class TestScanKeepsUserData(TestScanLibraryBase):
    """Renames, duplicates and pruning must not lose books or read status."""

    def _only_book(self) -> dict:
        from database import get_books
        result = get_books()
        self.assertEqual(result["total"], 1)
        return result["books"][0]

    def _rename_roundtrip(self, identifier: str | None) -> None:
        import config as cfg
        from scanner import scan_library
        from database import update_read_status

        old = cfg.LIBRARY_PATH / "old-name.epub"
        _make_epub(old, title="Hyperion", author="Dan Simmons", identifier=identifier)
        scan_library(cfg.LIBRARY_PATH)
        before = self._only_book()
        update_read_status(before["id"], "read")

        new = cfg.LIBRARY_PATH / "sub" / "new-name.epub"
        new.parent.mkdir()
        old.rename(new)
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual(counts["errors"], 0)
        self.assertEqual(counts["removed"], 0)
        after = self._only_book()
        self.assertEqual(after["id"], before["id"])
        self.assertEqual(after["read_status"], "read")
        self.assertEqual(after["date_added"], before["date_added"])
        self.assertEqual(after["file_path"], str(new.resolve()))

    def test_renamed_file_keeps_record_and_status(self):
        """A renamed EPUB with a UUID identifier is repointed in one scan."""
        self._rename_roundtrip(identifier=str(uuid.uuid4()))

    def test_renamed_file_with_path_derived_id_keeps_status(self):
        """Same for an EPUB whose id came from its (old) path."""
        self._rename_roundtrip(identifier="isbn:9780553283686")

    def test_editions_sharing_an_identifier_both_listed(self):
        """Two different files sharing one dc:identifier are both in the library."""
        import config as cfg
        from scanner import scan_library
        from database import get_books

        identifier = str(uuid.uuid4())
        _make_epub(cfg.LIBRARY_PATH / "a.epub", title="Dune", identifier=identifier)
        _make_epub(cfg.LIBRARY_PATH / "b.epub", title="Dune (revised)", identifier=identifier)

        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual((counts["errors"], counts["added"], counts["duplicates"]), (0, 2, 0))

        # Stable on rescan: no errors, no churn, still two distinct records
        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual((counts["errors"], counts["added"], counts["removed"]), (0, 0, 0))
        books = get_books()["books"]
        self.assertEqual(len({b["id"] for b in books}), 2)

    def _two_identical_copies(self) -> tuple[Path, Path]:
        """Create one book filed under an author folder plus a loose copy of it."""
        import shutil
        import config as cfg

        filed = cfg.LIBRARY_PATH / "Frank Herbert" / "Dune (1)" / "Dune - Frank Herbert.epub"
        filed.parent.mkdir(parents=True)
        _make_epub(filed, title="Dune", author="Frank Herbert", identifier=str(uuid.uuid4()))
        loose = cfg.LIBRARY_PATH / "Unsorted" / "Dune_-_Frank_Herbert.epub"
        loose.parent.mkdir()
        shutil.copy(filed, loose)
        return filed, loose

    def test_identical_copies_show_as_one_book(self):
        """Regression: the same file in two folders appeared as two books."""
        import config as cfg
        from scanner import scan_library

        filed, loose = self._two_identical_copies()
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual((counts["scanned"], counts["added"], counts["duplicates"]), (1, 1, 1))
        # The copy filed under the author folder is the one kept
        self.assertEqual(self._only_book()["file_path"], str(filed.resolve()))
        # Neither file is touched
        self.assertTrue(filed.exists() and loose.exists())

        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual((counts["unchanged"], counts["added"], counts["removed"], counts["duplicates"]),
                         (1, 0, 0, 1))

    def test_existing_duplicate_records_are_folded_without_losing_status(self):
        """A library scanned before this rule had both copies; the read one wins."""
        import config as cfg
        from scanner import scan_library, _drop_identical_copies
        from database import get_books, update_read_status
        from unittest.mock import patch

        filed, loose = self._two_identical_copies()
        # Reproduce the old behaviour: every file becomes a record
        with patch("scanner._drop_identical_copies", side_effect=lambda paths, _: (paths, set())):
            scan_library(cfg.LIBRARY_PATH)
        books = get_books()["books"]
        self.assertEqual(len(books), 2)
        loose_record = next(b for b in books if b["file_path"] == str(loose.resolve()))
        update_read_status(loose_record["id"], "read")

        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual((counts["duplicates"], counts["removed"], counts["errors"]), (1, 0, 0))
        survivor = self._only_book()
        self.assertEqual(survivor["id"], loose_record["id"])
        self.assertEqual(survivor["read_status"], "read")

    def test_deleting_the_kept_copy_keeps_the_book(self):
        """Removing one of two copies from disk leaves the book in the library."""
        import config as cfg
        from scanner import scan_library
        from database import update_read_status

        filed, loose = self._two_identical_copies()
        scan_library(cfg.LIBRARY_PATH)
        before = self._only_book()
        update_read_status(before["id"], "reading")

        filed.unlink()
        counts = scan_library(cfg.LIBRARY_PATH)

        self.assertEqual((counts["duplicates"], counts["removed"], counts["errors"]), (0, 0, 0))
        after = self._only_book()
        self.assertEqual(after["file_path"], str(loose.resolve()))
        self.assertEqual((after["id"], after["read_status"]), (before["id"], "reading"))

    def test_same_size_different_content_is_not_a_duplicate(self):
        import config as cfg
        from scanner import _drop_identical_copies

        one = cfg.LIBRARY_PATH / "one.epub"
        two = cfg.LIBRARY_PATH / "two.epub"
        one.write_bytes(b"A" * 1000)
        two.write_bytes(b"B" * 1000)
        keep, duplicates = _drop_identical_copies([one, two], {})
        self.assertEqual((keep, duplicates), ([one, two], set()))

    def test_status_restored_after_library_emptied(self):
        """Scanning an empty folder prunes books but their status comes back."""
        import config as cfg
        from scanner import scan_library
        from database import get_books, update_read_status

        book = cfg.LIBRARY_PATH / "book.epub"
        _make_epub(book, title="Foundation", identifier=str(uuid.uuid4()))
        scan_library(cfg.LIBRARY_PATH)
        book_id = self._only_book()["id"]
        update_read_status(book_id, "reading")

        elsewhere = Path(self.tmp.name) / "elsewhere.epub"
        book.rename(elsewhere)
        counts = scan_library(cfg.LIBRARY_PATH)
        self.assertEqual(counts["removed"], 1)
        self.assertEqual(get_books()["total"], 0)

        elsewhere.rename(book)
        scan_library(cfg.LIBRARY_PATH)
        restored = self._only_book()
        self.assertEqual(restored["id"], book_id)
        self.assertEqual(restored["read_status"], "reading")


class TestGetBooks(unittest.TestCase):
    """Unit tests for the get_books() database query function."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        import config as cfg
        self._orig = (cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH)
        cfg.DATA_PATH = tmp_path
        cfg.DB_PATH = tmp_path / "test.db"
        cfg.COVERS_PATH = tmp_path / "covers"
        cfg.LIBRARY_PATH = tmp_path / "lib"
        cfg.LIBRARY_PATH.mkdir()
        from database import init_db
        init_db()
        # Seed a few books directly
        from database import get_db
        books_data = [
            ("id-1", "Dune", "Frank Herbert", "/f1.epub"),
            ("id-2", "Foundation", "Isaac Asimov", "/f2.epub"),
            ("id-3", "Neuromancer", "William Gibson", "/f3.epub"),
        ]
        with get_db() as conn:
            for bid, title, author, path in books_data:
                conn.execute(
                    "INSERT INTO books (id, title, author, file_path, date_added)"
                    " VALUES (?, ?, ?, ?, '2024-01-01')",
                    (bid, title, author, path),
                )

    def tearDown(self):
        import config as cfg
        cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH = self._orig
        self.tmp.cleanup()

    def test_returns_all_books(self):
        from database import get_books
        result = get_books()
        self.assertEqual(result["total"], 3)
        self.assertEqual(len(result["books"]), 3)

    def test_search_filters_by_title(self):
        from database import get_books
        result = get_books(search="dune")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["books"][0]["title"], "Dune")

    def test_search_filters_by_author(self):
        from database import get_books
        result = get_books(search="asimov")
        self.assertEqual(result["total"], 1)

    def test_author_filter(self):
        from database import get_books
        result = get_books(author="Frank Herbert")
        self.assertEqual(result["total"], 1)

    def test_pagination(self):
        from database import get_books
        result = get_books(page=1, limit=2)
        self.assertEqual(len(result["books"]), 2)
        self.assertEqual(result["pages"], 2)

    def test_sort_by_title(self):
        from database import get_books
        result = get_books(sort="title")
        titles = [b["title"] for b in result["books"]]
        self.assertEqual(titles, sorted(titles, key=str.lower))


if __name__ == "__main__":
    unittest.main()
