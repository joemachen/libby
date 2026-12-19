"""
Unit tests for editor.py — EPUB metadata writing.
Run with: python -m pytest tests/test_editor.py -v
"""

import io
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def _make_epub(path: Path, title: str = "Test Book", author: str = "Test Author") -> Path:
    """Create a minimal valid EPUB3 at path and return path."""
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.add_author(author)
    book.set_language("en")

    chapter = epub.EpubHtml(title="Ch1", file_name="chap_01.xhtml", lang="en")
    chapter.set_content(f"<html><body><h1>{title}</h1></body></html>")
    book.add_item(chapter)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    epub.write_epub(str(path), book)
    return path


def _make_cover_epub(path: Path, title: str = "Covered Book") -> Path:
    """Create a minimal EPUB that includes a cover image item."""
    from ebooklib import epub
    from PIL import Image

    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title)
    book.add_author("Cover Author")
    book.set_language("en")

    # Build a small JPEG cover
    img = Image.new("RGB", (200, 300), color=(80, 40, 120))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    cover_item = epub.EpubItem(
        uid="cover-image",
        file_name="images/cover.jpg",
        media_type="image/jpeg",
        content=buf.getvalue(),
    )
    cover_item.properties = ["cover-image"]
    book.add_item(cover_item)

    chapter = epub.EpubHtml(title="Ch1", file_name="chap_01.xhtml", lang="en")
    chapter.set_content("<html><body><h1>Covered</h1></body></html>")
    book.add_item(chapter)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]

    epub.write_epub(str(path), book)
    return path


def _make_image_file(path: Path, width: int, height: int, fmt: str = "JPEG") -> Path:
    """Save a solid-colour PIL image to path in the given format."""
    from PIL import Image

    img = Image.new("RGB", (width, height), color=(100, 150, 200))
    img.save(str(path), fmt)
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestWriteMetadata(unittest.TestCase):

    def test_write_metadata_updates_title(self):
        """write_metadata overwrites the dc:title in the EPUB."""
        from ebooklib import epub
        from editor import write_metadata

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub", title="Old Title")
            write_metadata(epub_path, title="New Title", author=None)

            book = epub.read_epub(str(epub_path), options={"ignore_ncx": True})
            titles = book.get_metadata("DC", "title")
            self.assertTrue(titles, "No DC:title found after write_metadata")
            self.assertEqual(titles[0][0], "New Title")

    def test_write_metadata_updates_author(self):
        """write_metadata overwrites the dc:creator in the EPUB."""
        from ebooklib import epub
        from editor import write_metadata

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub", author="Old Author")
            write_metadata(epub_path, title=None, author="New Author")

            book = epub.read_epub(str(epub_path), options={"ignore_ncx": True})
            creators = book.get_metadata("DC", "creator")
            self.assertTrue(creators, "No DC:creator found after write_metadata")
            self.assertEqual(creators[0][0], "New Author")

    def test_write_metadata_creates_backup(self):
        """write_metadata creates a .bak backup before modifying (atomic-safe)."""
        from editor import write_metadata

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub")
            write_metadata(epub_path, title="Changed", author=None)

            bak = Path(str(epub_path) + ".bak")
            self.assertTrue(bak.exists(), "write_metadata did not create a .bak backup")
            self.assertGreater(bak.stat().st_size, 0)

    def test_write_metadata_keeps_valid_zip(self):
        """After write_metadata the EPUB is still a valid, readable zip."""
        import zipfile
        from editor import write_metadata

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub")
            write_metadata(epub_path, title="New", author="Auth")
            with zipfile.ZipFile(epub_path) as z:
                self.assertIsNone(z.testzip(), "EPUB zip is corrupt after write_metadata")
                # mimetype must be the first entry for a valid EPUB
                self.assertEqual(z.namelist()[0], "mimetype")


class TestReplaceCover(unittest.TestCase):

    def test_replace_cover_creates_backup(self):
        """replace_cover creates a .bak copy before modifying the EPUB."""
        from editor import replace_cover

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_cover_epub(Path(tmp) / "book.epub")
            img_path = _make_image_file(Path(tmp) / "cover.jpg", 300, 450)

            replace_cover(epub_path, img_path)

            bak = Path(str(epub_path) + ".bak")
            self.assertTrue(bak.exists(), ".bak backup not created by replace_cover")
            self.assertGreater(bak.stat().st_size, 0)

    def test_replace_cover_resizes_large_image(self):
        """replace_cover resizes an oversized image to fit within 600×900."""
        import zipfile
        from editor import replace_cover, _opf_path, _resolve_cover_entry
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_cover_epub(Path(tmp) / "book.epub")
            # 2000×3000 is larger than 600×900 in both dimensions
            img_path = _make_image_file(Path(tmp) / "big.jpg", 2000, 3000)

            replace_cover(epub_path, img_path)

            cover_entry = _resolve_cover_entry(epub_path, _opf_path(epub_path))
            self.assertIsNotNone(cover_entry, "No cover entry resolved after replace_cover")

            with zipfile.ZipFile(epub_path) as z:
                result_img = Image.open(io.BytesIO(z.read(cover_entry)))
            w, h = result_img.size
            self.assertLessEqual(w, 600, f"Cover width {w} exceeds 600px")
            self.assertLessEqual(h, 900, f"Cover height {h} exceeds 900px")

    def test_replace_cover_raises_for_unsupported_format(self):
        """replace_cover raises ValueError for unsupported image formats (e.g. BMP)."""
        from editor import replace_cover

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_cover_epub(Path(tmp) / "book.epub")

            from PIL import Image
            bmp_path = Path(tmp) / "cover.bmp"
            Image.new("RGB", (100, 100)).save(str(bmp_path), "BMP")

            with self.assertRaises(ValueError):
                replace_cover(epub_path, bmp_path)

    def test_replace_cover_raises_for_missing_book(self):
        """replace_cover raises FileNotFoundError when the EPUB path doesn't exist."""
        from editor import replace_cover

        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nonexistent.epub"
            img_path = _make_image_file(Path(tmp) / "cover.jpg", 200, 300)

            with self.assertRaises(FileNotFoundError):
                replace_cover(missing, img_path)


class TestStripOceanofpdf(unittest.TestCase):

    _OCEAN_BLOCK = (
        '<div style="float: none; margin: 10px 0px 10px 0px; text-align: center;">'
        '<p><a href="https://oceanofpdf.com"><i>OceanofPDF.com</i></a></p></div>'
    )

    def _make_watermarked_epub(self, path: Path) -> Path:
        """Create an EPUB whose chapter contains real content plus an OceanofPDF block."""
        from ebooklib import epub

        book = epub.EpubBook()
        book.set_identifier(str(uuid.uuid4()))
        book.set_title("Watermarked")
        book.add_author("Author")
        book.set_language("en")

        chapter = epub.EpubHtml(title="Ch1", file_name="chap_01.xhtml", lang="en")
        chapter.set_content(
            "<html><body>"
            f"{self._OCEAN_BLOCK}"
            "<p>Real chapter content that must survive.</p>"
            f"{self._OCEAN_BLOCK}"
            "</body></html>"
        )
        book.add_item(chapter)
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ["nav", chapter]

        epub.write_epub(str(path), book)
        return path

    def test_strip_removes_blocks_and_keeps_content(self):
        """strip_oceanofpdf removes every OceanofPDF block but keeps real content."""
        from ebooklib import epub
        from editor import strip_oceanofpdf
        import ebooklib

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = self._make_watermarked_epub(Path(tmp) / "book.epub")
            removed = strip_oceanofpdf(epub_path)
            self.assertEqual(removed, 2)

            book = epub.read_epub(str(epub_path), options={"ignore_ncx": True})
            for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
                body = item.get_content().decode("utf-8", errors="surrogateescape")
                self.assertNotIn("oceanofpdf", body.lower())
                if "chap_01" in item.get_name():
                    self.assertIn("Real chapter content that must survive.", body)

    def test_strip_creates_backup_when_blocks_found(self):
        """strip_oceanofpdf writes a .bak file only when it removes something."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = self._make_watermarked_epub(Path(tmp) / "book.epub")
            strip_oceanofpdf(epub_path)
            self.assertTrue(Path(str(epub_path) + ".bak").exists())

    def test_strip_no_blocks_returns_zero_no_backup(self):
        """strip_oceanofpdf returns 0 and writes no backup when nothing matches."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "clean.epub")
            removed = strip_oceanofpdf(epub_path)
            self.assertEqual(removed, 0)
            self.assertFalse(Path(str(epub_path) + ".bak").exists())

    def test_strip_raises_for_missing_book(self):
        """strip_oceanofpdf raises FileNotFoundError for a missing EPUB."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                strip_oceanofpdf(Path(tmp) / "nope.epub")

    def test_strip_preserves_non_html_entries_byte_for_byte(self):
        """strip_oceanofpdf leaves images/CSS/OPF entries byte-identical."""
        import zipfile
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = self._make_watermarked_epub(Path(tmp) / "book.epub")

            with zipfile.ZipFile(epub_path) as z:
                before = {n: z.read(n) for n in z.namelist()}

            strip_oceanofpdf(epub_path)

            with zipfile.ZipFile(epub_path) as z:
                after = {n: z.read(n) for n in z.namelist()}

            for name, data in before.items():
                if name.lower().endswith((".xhtml", ".html", ".htm")):
                    continue  # HTML legitimately changed
                self.assertIn(name, after, f"entry {name} disappeared")
                self.assertEqual(data, after[name], f"entry {name} changed unexpectedly")


class TestStripKeepsRealContent(unittest.TestCase):
    """A block that merely *contains* the watermark must not be removed whole."""

    _WATERMARK_P = '<p><a href="https://oceanofpdf.com"><i>OceanofPDF.com</i></a></p>'

    def _make(self, path: Path, body: str) -> Path:
        """Write a minimal EPUB (raw ZIP) whose single chapter has the given body."""
        import zipfile

        container = (
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
            '</rootfiles></container>'
        )
        opf = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<dc:identifier id="id">{uuid.uuid4()}</dc:identifier><dc:title>T</dc:title>'
            '</metadata><manifest>'
            '<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="c1"/></spine></package>'
        )
        chapter = (
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head>'
            f'<body>{body}</body></html>'
        )
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", container)
            z.writestr("content.opf", opf)
            z.writestr("c1.xhtml", chapter)
        return path

    def _chapter(self, path: Path) -> str:
        import zipfile
        with zipfile.ZipFile(path) as z:
            return z.read("c1.xhtml").decode("utf-8")

    def test_chapter_wrapper_div_survives(self):
        """Watermark <p> inside a chapter-wide <div>: only the <p> is removed."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            body = (
                '<div class="chapter"><h1>Chapter One</h1>'
                '<p>Real paragraph one.</p><p>Real paragraph two.</p>'
                f'{self._WATERMARK_P}</div>'
            )
            path = self._make(Path(tmp) / "book.epub", body)
            self.assertEqual(strip_oceanofpdf(path), 1)

            after = self._chapter(path)
            self.assertNotIn("oceanofpdf", after.lower())
            self.assertIn('<div class="chapter"><h1>Chapter One</h1>', after)
            self.assertIn("Real paragraph one.", after)
            self.assertIn("Real paragraph two.", after)

    def test_paragraph_mentioning_site_in_prose_survives(self):
        """A real paragraph that links to the site is content, not a watermark."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            prose = (
                '<p>She had found the file on a site called '
                '<a href="https://oceanofpdf.com">oceanofpdf.com</a> years ago, '
                'long before any of this had started to matter to her.</p>'
            )
            path = self._make(Path(tmp) / "book.epub", prose)
            original = path.read_bytes()

            self.assertEqual(strip_oceanofpdf(path), 0)
            self.assertEqual(path.read_bytes(), original)

    def test_watermark_only_div_removed_as_unit(self):
        """A wrapper <div> holding nothing but the watermark leaves no empty shell."""
        from editor import strip_oceanofpdf

        with tempfile.TemporaryDirectory() as tmp:
            body = f'<p>Keep me.</p><div style="text-align: center;">{self._WATERMARK_P}</div>'
            path = self._make(Path(tmp) / "book.epub", body)
            self.assertEqual(strip_oceanofpdf(path), 1)
            self.assertIn("<body><p>Keep me.</p></body>", self._chapter(path))


class TestBackupPreservesOriginal(unittest.TestCase):
    """The .bak must stay the pre-Libby original across any number of edits."""

    def test_second_edit_does_not_overwrite_backup(self):
        from editor import write_metadata

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub", title="Original")
            original = epub_path.read_bytes()
            bak = Path(str(epub_path) + ".bak")

            write_metadata(epub_path, title="First Edit", author=None)
            write_metadata(epub_path, title="Second Edit", author="Someone Else")

            self.assertEqual(bak.read_bytes(), original)
            self.assertNotEqual(epub_path.read_bytes(), original)


class TestAtomicSafety(unittest.TestCase):
    """The original file must never be destroyed when a write fails."""

    def test_failed_transform_leaves_original_intact(self):
        """If the transform raises, the original is unchanged and no .tmp remains."""
        from editor import _rewrite_epub

        with tempfile.TemporaryDirectory() as tmp:
            epub_path = _make_epub(Path(tmp) / "book.epub", title="Keep Me")
            original = epub_path.read_bytes()

            def _boom(name, data):
                raise RuntimeError("simulated failure mid-rewrite")

            with self.assertRaises(RuntimeError):
                _rewrite_epub(epub_path, _boom)

            # Original byte-for-byte intact (never truncated to 0)
            self.assertEqual(epub_path.read_bytes(), original)
            self.assertGreater(epub_path.stat().st_size, 0)
            # No leftover temp file
            self.assertFalse(epub_path.with_name(epub_path.name + ".tmp").exists())
            # No bogus backup from the failed run
            self.assertFalse(Path(str(epub_path) + ".bak").exists())


if __name__ == "__main__":
    unittest.main()
