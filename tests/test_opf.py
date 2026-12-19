"""
Unit tests for opf.py — package metadata and cover resolution — and for the
guarantee that the scanner's thumbnail and the editor's cover replacement
always act on the same image.
Run with: python -m pytest tests/test_opf.py -v
"""

import io
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

RED = (220, 20, 20)
BLUE = (20, 20, 220)
GREEN = (20, 200, 20)

_CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    '</rootfiles></container>'
)


def _image(color: tuple, fmt: str = "PNG", size: tuple = (60, 90)) -> bytes:
    """Return encoded bytes of a solid-colour image."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


def _make_epub(
    path: Path,
    manifest: str = "",
    meta: str = "",
    files: dict | None = None,
    version: str = "3.0",
    title: str = "A Title",
) -> Path:
    """Write a minimal raw-ZIP EPUB with the given extra manifest/metadata XML."""
    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="id">urn:uuid:{uuid.uuid4()}</dc:identifier>'
        f'<dc:title>{title}</dc:title><dc:creator>An Author</dc:creator>'
        f'<dc:language>en</dc:language>{meta}</metadata>'
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
        f'{manifest}</manifest><spine><itemref idref="c1"/></spine></package>'
    )
    chapter = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head>'
        '<body><p>Text.</p></body></html>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("OEBPS/content.opf", opf_xml)
        z.writestr("OEBPS/c1.xhtml", chapter)
        for name, data in (files or {}).items():
            z.writestr(name, data)
    return path


def _item(item_id: str, href: str, props: str = "", media: str = "image/png") -> str:
    """Return a manifest <item> element string."""
    extra = f' properties="{props}"' if props else ""
    return f'<item id="{item_id}" href="{href}" media-type="{media}"{extra}/>'


class _TmpCase(unittest.TestCase):
    """Fixture: temp dir with an isolated covers folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        import config as cfg
        self._orig = (cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH)
        cfg.DATA_PATH = self.dir / "data"
        cfg.DB_PATH = cfg.DATA_PATH / "test.db"
        cfg.COVERS_PATH = cfg.DATA_PATH / "covers"
        cfg.COVERS_PATH.mkdir(parents=True)

    def tearDown(self):
        import config as cfg
        cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH = self._orig
        self.tmp.cleanup()

    def _thumbnail_color(self, epub_path: Path) -> tuple | None:
        """Scan one EPUB and return a pixel of its saved thumbnail (None if no cover)."""
        import config as cfg
        from PIL import Image
        from scanner import _process_epub
        book = _process_epub(epub_path)
        if book.cover_path is None:
            return None
        return Image.open(cfg.COVERS_PATH / f"{book.id}.jpg").getpixel((5, 5))

    def assertColor(self, pixel: tuple | None, expected: tuple) -> None:
        """Assert a (JPEG-lossy) pixel is the expected solid colour."""
        self.assertIsNotNone(pixel, "no cover was extracted")
        for got, want in zip(pixel, expected):
            self.assertAlmostEqual(got, want, delta=12)


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

class TestReadPackage(_TmpCase):

    def test_reads_dublin_core_fields(self):
        from opf import read_package
        path = _make_epub(self.dir / "b.epub", meta="<dc:publisher>Ace</dc:publisher>")
        pkg = read_package(path)
        self.assertEqual(pkg.opf_name, "OEBPS/content.opf")
        self.assertEqual(pkg.title, "A Title")
        self.assertEqual(pkg.author, "An Author")
        self.assertEqual(pkg.publisher, "Ace")
        self.assertEqual(pkg.language, "en")
        self.assertTrue(pkg.identifier.startswith("urn:uuid:"))
        self.assertIsNone(pkg.cover_entry)

    def test_not_a_zip_raises_epub_read_error(self):
        from opf import EpubReadError, read_package
        bad = self.dir / "bad.epub"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(EpubReadError):
            read_package(bad)

    def test_zip_without_container_raises_epub_read_error(self):
        from opf import EpubReadError, read_package
        bad = self.dir / "bad.epub"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("hello.txt", "hi")
        with self.assertRaises(EpubReadError):
            read_package(bad)

    def test_missing_file_raises_file_not_found(self):
        from opf import read_package
        with self.assertRaises(FileNotFoundError):
            read_package(self.dir / "nope.epub")


# ---------------------------------------------------------------------------
# Cover resolution
# ---------------------------------------------------------------------------

class TestCoverResolution(_TmpCase):

    def test_epub3_cover_image_that_is_the_only_image(self):
        """Regression: a lone properties="cover-image" item used to yield no cover."""
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("cov", "images/front.png", "cover-image"),
            files={"OEBPS/images/front.png": _image(RED)},
        )
        self.assertColor(self._thumbnail_color(path), RED)

    def test_cover_image_property_beats_earlier_image(self):
        """Regression: the first manifest image used to be picked instead."""
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("fig", "images/fig.png") + _item("cov", "images/front.png", "cover-image"),
            files={"OEBPS/images/fig.png": _image(BLUE), "OEBPS/images/front.png": _image(RED)},
        )
        self.assertColor(self._thumbnail_color(path), RED)

    def test_epub2_meta_cover_is_honoured(self):
        """Regression: <meta name="cover"> was ignored by the scanner."""
        path = _make_epub(
            self.dir / "b.epub",
            version="2.0",
            meta='<meta name="cover" content="img2"/>',
            manifest=_item("img1", "images/a.png") + _item("img2", "images/b.png"),
            files={"OEBPS/images/a.png": _image(BLUE), "OEBPS/images/b.png": _image(RED)},
        )
        self.assertColor(self._thumbnail_color(path), RED)

    def test_name_containing_cover_beats_first_image(self):
        from opf import read_package
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("i1", "images/a.png") + _item("i2", "images/my_cover.png"),
            files={"OEBPS/images/a.png": _image(BLUE), "OEBPS/images/my_cover.png": _image(RED)},
        )
        self.assertEqual(read_package(path).cover_entry, "OEBPS/images/my_cover.png")

    def test_first_image_is_last_resort(self):
        from opf import read_package
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("i1", "images/a.png") + _item("i2", "images/b.png"),
            files={"OEBPS/images/a.png": _image(BLUE), "OEBPS/images/b.png": _image(RED)},
        )
        self.assertEqual(read_package(path).cover_entry, "OEBPS/images/a.png")

    def test_percent_encoded_href_is_decoded(self):
        from opf import read_package
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("cov", "images/front%20cover.png", "cover-image"),
            files={"OEBPS/images/front cover.png": _image(RED)},
        )
        self.assertEqual(read_package(path).cover_entry, "OEBPS/images/front cover.png")

    def test_declared_cover_missing_from_archive_falls_through(self):
        """A cover-image item whose file isn't in the ZIP is skipped, not returned."""
        from opf import read_package
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("cov", "images/gone.png", "cover-image") + _item("i1", "images/a.png"),
            files={"OEBPS/images/a.png": _image(BLUE)},
        )
        self.assertEqual(read_package(path).cover_entry, "OEBPS/images/a.png")

    def test_svg_and_non_image_items_are_never_the_cover(self):
        from opf import read_package
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("cover", "cover.svg", "cover-image", media="image/svg+xml")
                     + _item("coverpage", "cover.xhtml", media="application/xhtml+xml"),
            files={"OEBPS/cover.svg": "<svg/>", "OEBPS/cover.xhtml": "<html/>"},
        )
        self.assertIsNone(read_package(path).cover_entry)


# ---------------------------------------------------------------------------
# Scanner and editor act on the same image
# ---------------------------------------------------------------------------

class TestEditorAndScannerAgree(_TmpCase):

    def _new_cover(self, color: tuple, fmt: str = "JPEG") -> Path:
        ext = {"JPEG": "jpg", "PNG": "png"}[fmt]
        path = self.dir / f"new.{ext}"
        path.write_bytes(_image(color, fmt, size=(300, 450)))
        return path

    def test_replaced_cover_is_the_thumbnail(self):
        """Editing the cover of an EPUB 2 book changes the image the library shows."""
        from editor import replace_cover
        path = _make_epub(
            self.dir / "b.epub",
            version="2.0",
            meta='<meta name="cover" content="img2"/>',
            manifest=_item("img1", "images/a.png") + _item("img2", "images/b.png"),
            files={"OEBPS/images/a.png": _image(BLUE), "OEBPS/images/b.png": _image(RED)},
        )
        replace_cover(path, self._new_cover(GREEN))
        self.assertColor(self._thumbnail_color(path), GREEN)
        # The other image was not touched
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.read("OEBPS/images/a.png"), _image(BLUE))

    def test_png_cover_entry_stays_png(self):
        """Regression: JPEG bytes used to be written into a .png entry."""
        from PIL import Image
        from editor import replace_cover
        path = _make_epub(
            self.dir / "b.epub",
            manifest=_item("cov", "images/front.png", "cover-image"),
            files={"OEBPS/images/front.png": _image(RED)},
        )
        replace_cover(path, self._new_cover(GREEN, "JPEG"))
        with zipfile.ZipFile(path) as z:
            img = Image.open(io.BytesIO(z.read("OEBPS/images/front.png")))
        self.assertEqual(img.format, "PNG")
        self.assertColor(img.convert("RGB").getpixel((5, 5)), GREEN)

    def test_cover_can_be_added_to_coverless_epub3(self):
        """Regression: a book with no cover used to reject cover edits."""
        from editor import replace_cover
        from opf import read_package
        path = _make_epub(self.dir / "b.epub")
        self.assertIsNone(read_package(path).cover_entry)

        replace_cover(path, self._new_cover(GREEN))

        self.assertEqual(read_package(path).cover_entry, "OEBPS/libby-cover.jpg")
        self.assertColor(self._thumbnail_color(path), GREEN)
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist()[0], "mimetype")
            opf_xml = z.read("OEBPS/content.opf").decode("utf-8")
        self.assertIn('properties="cover-image"', opf_xml)
        self.assertIn('name="cover"', opf_xml)

    def test_cover_can_be_added_to_coverless_epub2(self):
        """EPUB 2 gets the <meta name="cover"> declaration but no EPUB 3 property."""
        from editor import replace_cover
        path = _make_epub(self.dir / "b.epub", version="2.0")
        replace_cover(path, self._new_cover(GREEN))
        self.assertColor(self._thumbnail_color(path), GREEN)
        with zipfile.ZipFile(path) as z:
            opf_xml = z.read("OEBPS/content.opf").decode("utf-8")
        self.assertNotIn("cover-image", opf_xml)
        self.assertIn('name="cover"', opf_xml)

    def test_replacing_twice_reuses_the_added_entry(self):
        """A second cover edit replaces the added cover instead of adding another."""
        from editor import replace_cover
        path = _make_epub(self.dir / "b.epub")
        replace_cover(path, self._new_cover(GREEN))
        replace_cover(path, self._new_cover(RED))
        with zipfile.ZipFile(path) as z:
            covers = [n for n in z.namelist() if "libby-cover" in n]
        self.assertEqual(covers, ["OEBPS/libby-cover.jpg"])
        self.assertColor(self._thumbnail_color(path), RED)


class TestAuthorSortKey(unittest.TestCase):

    def test_surname_first(self):
        from opf import author_sort_key
        self.assertEqual(author_sort_key("Frank Herbert"), "Herbert, Frank")
        self.assertEqual(author_sort_key("J. R. R. Tolkien"), "Tolkien, J. R. R.")

    def test_particles_stay_with_the_surname(self):
        from opf import author_sort_key
        self.assertEqual(author_sort_key("Ursula K. Le Guin"), "Le Guin, Ursula K.")
        self.assertEqual(author_sort_key("Ludwig van Beethoven"), "van Beethoven, Ludwig")
        self.assertEqual(author_sort_key("Le Corbusier"), "Corbusier, Le")

    def test_names_left_alone(self):
        from opf import author_sort_key
        self.assertEqual(author_sort_key("Herbert, Frank"), "Herbert, Frank")
        self.assertEqual(author_sort_key("Voltaire"), "Voltaire")
        self.assertIsNone(author_sort_key(None))
        self.assertIsNone(author_sort_key("  "))

    def test_suffix_and_co_authors(self):
        from opf import author_sort_key
        self.assertEqual(author_sort_key("Kurt Vonnegut Jr."), "Vonnegut, Kurt Jr.")
        self.assertEqual(author_sort_key("Terry Pratchett & Neil Gaiman"), "Pratchett, Terry")
        self.assertEqual(author_sort_key("Sandra Anderson"), "Anderson, Sandra")



if __name__ == "__main__":
    unittest.main()
