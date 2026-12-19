"""
Tests for launcher.py's port selection and running-instance detection.
Uses real loopback sockets and a throwaway HTTP server; no GUI, tray or browser.
Run with: python -m pytest tests/test_launcher.py -v
"""

import json
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(_ROOT / "backend"))
sys.path.insert(0, str(_ROOT))

import launcher  # noqa: E402


def _serve(payload: dict) -> HTTPServer:
    """Start a loopback HTTP server answering every GET with payload as JSON."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server API)
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _free_port() -> int:
    """Return a port that is free right now."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class TestPickPort(unittest.TestCase):

    def test_preferred_port_used_when_free(self):
        port = _free_port()
        self.assertEqual(launcher._pick_port(port), port)

    def test_falls_back_when_preferred_port_is_taken(self):
        """Regression: Libby used to open a window onto whatever held port 5000."""
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            taken = busy.getsockname()[1]
            picked = launcher._pick_port(taken)
            self.assertNotEqual(picked, taken)
            self.assertGreater(picked, 0)


class TestInstanceDetection(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.port_file = Path(self.tmp.name) / "libby.port"
        self.servers: list[HTTPServer] = []
        patcher = patch.object(launcher, "_port_file", return_value=self.port_file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def _start(self, payload: dict) -> int:
        server = _serve(payload)
        self.servers.append(server)
        return server.server_address[1]

    def test_is_libby_true_for_libby(self):
        self.assertTrue(launcher._is_libby(self._start({"status": "ok", "app": "libby"})))

    def test_is_libby_false_for_other_server(self):
        """Regression: any server answering /api/health counted as Libby."""
        self.assertFalse(launcher._is_libby(self._start({"status": "ok"})))

    def test_is_libby_false_when_nothing_listens(self):
        self.assertFalse(launcher._is_libby(_free_port(), timeout=0.2))

    def test_finds_instance_on_preferred_port(self):
        port = self._start({"status": "ok", "app": "libby"})
        with patch.object(launcher, "PREFERRED_PORT", port):
            self.assertEqual(launcher._find_running_instance(), port)

    def test_finds_instance_on_fallback_port_via_port_file(self):
        """A Libby that had to move off the preferred port is still found."""
        other = self._start({"status": "ok"})               # squatter on the preferred port
        libby = self._start({"status": "ok", "app": "libby"})
        self.port_file.write_text(str(libby), encoding="utf-8")
        with patch.object(launcher, "PREFERRED_PORT", other):
            self.assertEqual(launcher._find_running_instance(), libby)

    def test_stale_port_file_is_ignored(self):
        self.port_file.write_text(str(_free_port()), encoding="utf-8")
        with patch.object(launcher, "PREFERRED_PORT", _free_port()):
            self.assertIsNone(launcher._find_running_instance())

    def test_garbage_port_file_is_ignored(self):
        self.port_file.write_text("not a port", encoding="utf-8")
        with patch.object(launcher, "PREFERRED_PORT", _free_port()):
            self.assertIsNone(launcher._find_running_instance())

    def test_wait_until_ready(self):
        port = self._start({"status": "ok", "app": "libby"})
        with patch.object(launcher, "_port", port):
            self.assertTrue(launcher._wait_until_ready(timeout=3))
        with patch.object(launcher, "_port", _free_port()):
            self.assertFalse(launcher._wait_until_ready(timeout=0.5))


if __name__ == "__main__":
    unittest.main()
