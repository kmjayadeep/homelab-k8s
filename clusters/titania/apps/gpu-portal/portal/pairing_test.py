"""Tests for the Moonlight pairing calls in app.py. Run from this directory: python3 -m unittest pairing_test"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import app


class FakeBridge(BaseHTTPRequestHandler):
    requests = []
    reply_status = 200
    reply = {"message": "PIN sent."}
    received = []

    def log_message(self, fmt, *args):
        pass

    def send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send(200, {"requests": FakeBridge.requests})

    def do_POST(self):
        FakeBridge.received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send(FakeBridge.reply_status, FakeBridge.reply)


def wolf_state(desired="wolf", phase="ready"):
    return {"desired": desired, "phase": phase}


class PairingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeBridge)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        app.PAIRING_URL = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FakeBridge.requests = [{"id": "0123456789abcdef", "client_ip": "192.168.1.3"}]
        FakeBridge.reply_status, FakeBridge.reply, FakeBridge.received = 200, {"message": "PIN sent."}, []

    def test_lists_requests_only_while_wolf_is_ready(self):
        self.assertEqual(app.pairing_requests(wolf_state()), FakeBridge.requests)
        self.assertIsNone(app.pairing_requests(wolf_state(desired="ornith")))
        self.assertIsNone(app.pairing_requests(wolf_state(phase="switching")))

    def test_sidecar_down_hides_the_card(self):
        saved = app.PAIRING_URL
        app.PAIRING_URL = "http://127.0.0.1:9"
        try:
            self.assertIsNone(app.pairing_requests(wolf_state()))
            self.assertEqual(app.submit_pin("0123456789abcdef", "1234")[0], 502)
        finally:
            app.PAIRING_URL = saved

    def test_submit_forwards_and_passes_messages_through(self):
        self.assertEqual(app.submit_pin("0123456789abcdef", "1234"), (200, "PIN sent."))
        self.assertEqual(FakeBridge.received, [{"id": "0123456789abcdef", "pin": "1234"}])
        FakeBridge.reply_status, FakeBridge.reply = 404, {"error": "That request is gone."}
        self.assertEqual(app.submit_pin("0123456789abcdef", "1234"), (404, "That request is gone."))

    def test_submit_rejects_non_strings(self):
        self.assertEqual(app.submit_pin("0123456789abcdef", 1234)[0], 400)
        self.assertEqual(FakeBridge.received, [])


if __name__ == "__main__":
    unittest.main()
