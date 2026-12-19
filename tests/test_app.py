"""
Route-level tests for app.py using Flask's test client, plus the request-trust
rules in security.py.
Run with: python -m pytest tests/test_app.py -v
"""

import io
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

_CONTAINER = (
    '<?xml version="1.0"?><container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
    '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
    '</rootfiles></container>'
)


def _make_epub(path: Path, title: str = "Dune", author: str | None = "Frank Herbert") -> Path:
    """Write a minimal raw-ZIP EPUB."""
    creator = f"<dc:creator>{author}</dc:creator>" if author else ""
    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="id">urn:uuid:{uuid.uuid4()}</dc:identifier>'
        f'<dc:title>{title}</dc:title>{creator}<dc:language>en</dc:language></metadata>'
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
        '<spine><itemref idref="c1"/></spine></package>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", _CONTAINER)
        z.writestr("content.opf", opf_xml)
        z.writestr("c1.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head><body><p>x</p></body></html>')
    return path


class _AppCase(unittest.TestCase):
    """Fixture: an app wired to an isolated data dir and library with one book."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        import config as cfg
        self._orig = (cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH)
        cfg.DATA_PATH = root / "data"
        cfg.DB_PATH = cfg.DATA_PATH / "test.db"
        cfg.COVERS_PATH = cfg.DATA_PATH / "covers"
        library = root / "library"
        library.mkdir()
        self.epub = _make_epub(library / "dune.epub")

        from app import create_app
        self.client = create_app().test_client()
        cfg.LIBRARY_PATH = library
        self.client.post("/api/scan")
        self.book = self.client.get("/api/books").get_json()["data"]["books"][0]

    def tearDown(self):
        import config as cfg
        cfg.DATA_PATH, cfg.DB_PATH, cfg.COVERS_PATH, cfg.LIBRARY_PATH = self._orig
        self.tmp.cleanup()

    def _edit(self, **fields):
        return self.client.post(
            f"/api/books/{self.book['id']}/edit",
            data=fields, content_type="multipart/form-data",
        )


# ---------------------------------------------------------------------------
# security.is_trusted_request
# ---------------------------------------------------------------------------

class TestIsTrustedRequest(unittest.TestCase):

    def test_same_origin_requests_allowed(self):
        from security import is_trusted_request
        self.assertTrue(is_trusted_request("GET", "127.0.0.1:5000", None))
        self.assertTrue(is_trusted_request("POST", "127.0.0.1:5000", "http://127.0.0.1:5000"))
        self.assertTrue(is_trusted_request("POST", "localhost:5000", "http://localhost:5000"))
        self.assertTrue(is_trusted_request("DELETE", "[::1]:5000", "http://[::1]:5000"))

    def test_tools_without_origin_allowed(self):
        """curl, the launcher's health check and the test client send no Origin."""
        from security import is_trusted_request
        self.assertTrue(is_trusted_request("POST", "127.0.0.1:5000", None))

    def test_cross_site_write_rejected(self):
        from security import is_trusted_request
        for method in ("POST", "PATCH", "PUT", "DELETE"):
            self.assertFalse(is_trusted_request(method, "127.0.0.1:5000", "https://evil.example"))
        self.assertFalse(is_trusted_request("POST", "127.0.0.1:5000", "null"))
        # A lookalike that merely starts with a loopback name is not loopback
        self.assertFalse(is_trusted_request("POST", "127.0.0.1:5000", "http://127.0.0.1.evil.example"))

    def test_rebound_host_rejected_even_for_reads(self):
        """DNS rebinding: the browser sends the attacker's hostname as Host."""
        from security import is_trusted_request
        self.assertFalse(is_trusted_request("GET", "evil.example:5000", None))
        self.assertFalse(is_trusted_request("POST", "evil.example:5000", "http://evil.example:5000"))
        self.assertFalse(is_trusted_request("GET", None, None))


# ---------------------------------------------------------------------------
# Request guard wired into the app
# ---------------------------------------------------------------------------

class TestRequestGuard(_AppCase):

    def test_cross_site_post_is_forbidden_and_does_nothing(self):
        """Another website cannot repoint the library (the old force=True hole)."""
        import config as cfg
        before = cfg.LIBRARY_PATH
        resp = self.client.post(
            "/api/settings",
            data='{"library_path": "%s"}' % self.tmp.name.replace("\\", "/"),
            content_type="text/plain",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(cfg.LIBRARY_PATH, before)

    def test_cross_site_scan_is_forbidden(self):
        resp = self.client.post("/api/scan", headers={"Origin": "https://evil.example"})
        self.assertEqual(resp.status_code, 403)

    def test_rebound_host_is_forbidden(self):
        resp = self.client.get("/api/books", headers={"Host": "evil.example:5000"})
        self.assertEqual(resp.status_code, 403)

    def test_json_must_be_declared_as_json(self):
        """A text/plain body is not parsed as JSON even without an Origin."""
        resp = self.client.patch(
            f"/api/books/{self.book['id']}/status",
            data='{"read_status": "read"}', content_type="text/plain",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.client.get("/api/books").get_json()["data"]["books"][0]["read_status"], "unread")

    def test_same_origin_json_still_works(self):
        resp = self.client.patch(
            f"/api/books/{self.book['id']}/status",
            json={"read_status": "read"},
            headers={"Origin": "http://127.0.0.1:5000", "Host": "127.0.0.1:5000"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["data"]["read_status"], "read")


# ---------------------------------------------------------------------------
# Misc routes
# ---------------------------------------------------------------------------

class TestRoutes(_AppCase):

    def test_health_identifies_libby(self):
        """The launcher relies on "app" to tell Libby from another local server."""
        data = self.client.get("/api/health").get_json()
        self.assertEqual((data["status"], data["app"]), ("ok", "libby"))

    def test_junk_page_number_does_not_error(self):
        resp = self.client.get("/api/books?page=abc&limit=xyz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["data"]["total"], 1)

    def test_device_delete_rejects_non_epub_name(self):
        from unittest.mock import patch
        from models import Device
        device = Device("KOBOeReader", self.tmp.name, 1, 2, "kobo")
        with patch("device.find_device", return_value=device):
            resp = self.client.delete("/api/device/books/*")
        self.assertEqual(resp.status_code, 400)


# ---------------------------------------------------------------------------
# Edit route
# ---------------------------------------------------------------------------

class TestEditRoute(_AppCase):

    def _bak(self) -> Path:
        return self.epub.with_name(self.epub.name + ".bak")

    def test_unchanged_values_do_not_rewrite_the_epub(self):
        """Regression: Save with nothing changed used to rewrite the file."""
        before = self.epub.read_bytes()
        resp = self._edit(title="Dune", author="Frank Herbert")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.epub.read_bytes(), before)
        self.assertFalse(self._bak().exists())

    def test_title_change_is_written_to_file_and_db(self):
        from opf import read_package
        resp = self._edit(title="Dune Messiah")
        self.assertEqual(resp.get_json()["data"]["title"], "Dune Messiah")
        pkg = read_package(self.epub)
        self.assertEqual((pkg.title, pkg.author), ("Dune Messiah", "Frank Herbert"))

    def test_empty_author_clears_author(self):
        """Regression: the author could not be removed."""
        from opf import read_package
        resp = self._edit(author="")
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.get_json()["data"]["author"])
        self.assertIsNone(read_package(self.epub).author)
        self.assertEqual(self.client.get("/api/authors").get_json()["data"], [])

    def test_empty_title_rejected(self):
        before = self.epub.read_bytes()
        resp = self._edit(title="   ")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.epub.read_bytes(), before)

    def test_cover_upload_adds_cover_and_returns_url(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (300, 450), (10, 200, 10)).save(buf, "JPEG")
        buf.seek(0)
        resp = self._edit(cover=(buf, "new.jpg"))
        self.assertEqual(resp.status_code, 200)
        cover = resp.get_json()["data"]["cover_path"]
        self.assertTrue(cover.startswith(f"/covers/{self.book['id']}.jpg?v="))
        self.assertEqual(self.client.get(cover).status_code, 200)

    def test_unknown_book_is_404(self):
        resp = self.client.post(f"/api/books/{uuid.uuid4()}/edit", data={"title": "X"},
                                content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
