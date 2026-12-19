"""Tests for pair_bridge.py against a fake Wolf API socket. Run from this directory: python3 -m unittest pair_bridge_test"""
import json
import os
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler

import pair_bridge


class FakeWolf(BaseHTTPRequestHandler):
    pending = []
    paired = []
    pair_status = 200

    def log_message(self, fmt, *args):
        pass

    def address_string(self):
        return "unix"

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == pair_bridge.PENDING_API:
            self.reply(200, {"success": True, "requests": FakeWolf.pending})
        else:
            self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == pair_bridge.PAIR_API:
            FakeWolf.paired.append(body)
            self.reply(FakeWolf.pair_status, {"success": FakeWolf.pair_status == 200})
        else:
            self.reply(404, {})


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        path = os.path.join(cls.dir.name, "wolf.sock")
        cls.server = socketserver.ThreadingUnixStreamServer(path, FakeWolf)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        pair_bridge.WOLF_SOCKET = path

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.dir.cleanup()

    def setUp(self):
        FakeWolf.pending = [{"pair_secret": "SECRETA", "client_ip": "192.168.1.3"}, {"pair_secret": "SECRETB", "client_ip": "100.64.150.1"}]
        FakeWolf.paired = []
        FakeWolf.pair_status = 200

    def test_pending_hides_secrets(self):
        listed = pair_bridge.pending()
        self.assertEqual([item["client_ip"] for item in listed], ["100.64.150.1", "192.168.1.3"])
        self.assertNotIn("SECRET", json.dumps(listed))
        self.assertTrue(all(pair_bridge.ID.fullmatch(item["id"]) for item in listed))

    def test_pair_submits_secret_and_pin(self):
        rid = pair_bridge.request_id("SECRETA")
        status, _ = pair_bridge.pair(rid, "1234")
        self.assertEqual(status, 200)
        self.assertEqual(FakeWolf.paired, [{"pair_secret": "SECRETA", "pin": "1234"}])

    def test_unknown_or_gone_request(self):
        status, _ = pair_bridge.pair(pair_bridge.request_id("OLD"), "1234")
        self.assertEqual(status, 404)
        self.assertEqual(FakeWolf.paired, [])

    def test_rejects_bad_pin_and_id_before_calling_wolf(self):
        rid = pair_bridge.request_id("SECRETA")
        for pin in ("12", "abcd", "1234\n", 1234, None):
            self.assertEqual(pair_bridge.pair(rid, pin)[0], 400)
        for bad in ("SECRETA", "../x", None, rid.upper()):
            self.assertEqual(pair_bridge.pair(bad, "1234")[0], 400)
        self.assertEqual(FakeWolf.paired, [])

    def test_wolf_refusal_is_reported(self):
        FakeWolf.pair_status = 500
        status, _ = pair_bridge.pair(pair_bridge.request_id("SECRETA"), "1234")
        self.assertEqual(status, 502)

    def test_wolf_down_raises(self):
        saved = pair_bridge.WOLF_SOCKET
        pair_bridge.WOLF_SOCKET = os.path.join(self.dir.name, "missing.sock")
        try:
            with self.assertRaises(pair_bridge.WolfError):
                pair_bridge.pending()
        finally:
            pair_bridge.WOLF_SOCKET = saved


if __name__ == "__main__":
    unittest.main()
