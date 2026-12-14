"""Local HTTP fixture. No robot or USB camera required."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from camera import Camera

JPEG = b"\xff\xd8fixture\xff\xd9"


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, code=200):
        self.send_response(code)
        self.send_header("X-Frame-Seq", "7")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/media/status":
            self.reply(json.dumps({"camera": {"running": self.server.running}}).encode())
        elif self.path.startswith("/api/media/camera/frame") and self.server.running:
            self.server.frames += 1
            if self.server.frames == 1:
                self.reply(b"{}", 503)
            elif self.server.frames == 2:
                self.reply(b"", 204)
            else:
                self.reply(self.server.image)
        else:
            self.send_error(404)

    def do_POST(self):
        name = self.path.split("/")[-1]
        if (self.headers.get("X-Device-Test") != "1" or name not in ("start", "stop")
                or self.path != "/api/media/camera/" + name):
            return self.send_error(403)
        self.server.calls.append(name)
        self.server.running = name == "start"
        self.reply(b"{}")


class TestCamera(unittest.TestCase):
    def setUp(self):
        s = self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        s.running, s.calls, s.frames, s.image = False, [], 0, JPEG
        self.camera = Camera(*s.server_address)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "frame.jpg"
            subprocess.run([sys.executable, str(Path(__file__).with_name("camera.py")),
                            "127.0.0.1", "photo", "--port", str(self.server.server_port),
                            "--out", str(path)], check=True)
            self.assertEqual(path.read_bytes(), JPEG)
        self.assertEqual(self.server.calls, ["start", "stop"])

    def test_shared_camera(self):
        self.server.running = True
        with self.camera.opened():
            self.assertEqual(self.camera.frame(6), (JPEG, 7))
        self.assertEqual(self.server.calls, [])

    def test_bad_frame(self):
        self.server.image = b"broken"
        with self.assertRaises(ValueError), self.camera.opened():
            self.camera.frame()
        self.assertEqual(self.server.calls, ["start", "stop"])


if __name__ == "__main__":
    unittest.main()
