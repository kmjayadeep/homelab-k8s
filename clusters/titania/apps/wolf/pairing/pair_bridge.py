#!/usr/bin/env python3
"""Wolf pairing bridge: lets the GPU portal approve Moonlight pair requests.

Moonlight shows a PIN, and Wolf waits for someone to type it into the page whose link it logs. This
sidecar lets the portal do that instead. Wolf's API is a Unix socket with full control (its session
objects contain stream keys, and it can start apps and unpair clients), so the bridge forwards exactly
two calls and nothing else:

  GET  /pending  -> {"requests": [{"id": ..., "client_ip": ...}]}
  POST /pair     <- {"id": ..., "pin": "1234"}

The id is a hash of Wolf's pair secret. The secret itself never leaves the pod: /pair looks it up
again by id. Only the GPU portal may connect (network policy), and the server binds to the pod IP,
not tailscale0, so tailnet peers cannot reach it. Standard library only.
"""
import hashlib
import http.client
import json
import logging
import os
import re
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WOLF_SOCKET = os.environ.get("WOLF_SOCKET", "/run/user/wolf/wolf.sock")
LISTEN_HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8090"))
TIMEOUT = 5

PENDING_API = "/api/v1/pair/pending"
PAIR_API = "/api/v1/pair/client"
# Moonlight PINs are 4 digits; allow a little more in case a client changes that.
PIN = re.compile(r"\d{4,8}")
ID = re.compile(r"[0-9a-f]{16}")

log = logging.getLogger("wolf-pairing")


class WolfError(Exception):
    pass


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.unix_path)
        self.sock = sock


def wolf(method, path, body=None):
    """Call Wolf's API; return (status, parsed JSON). Raises WolfError when Wolf is unreachable."""
    connection = UnixHTTPConnection(WOLF_SOCKET, TIMEOUT)
    try:
        data = None if body is None else json.dumps(body).encode()
        headers = {} if data is None else {"Content-Type": "application/json"}
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        return response.status, payload
    except OSError as error:
        raise WolfError(str(error)) from error
    finally:
        connection.close()


def request_id(secret):
    return hashlib.sha256(secret.encode()).hexdigest()[:16]


def pending_secrets():
    """Map of id -> (secret, client_ip) for every waiting pair request."""
    status, payload = wolf("GET", PENDING_API)
    if status != 200:
        raise WolfError("pending returned %d" % status)
    result = {}
    for item in payload.get("requests") or []:
        secret, client_ip = item.get("pair_secret"), item.get("client_ip")
        if isinstance(secret, str) and secret:
            result[request_id(secret)] = (secret, str(client_ip or ""))
    return result


def pending():
    return [{"id": rid, "client_ip": ip} for rid, (_, ip) in sorted(pending_secrets().items(), key=lambda kv: kv[1][1])]


def pair(rid, pin):
    """Return (http_status, message)."""
    if not isinstance(rid, str) or not ID.fullmatch(rid):
        return 400, "Bad request."
    if not isinstance(pin, str) or not PIN.fullmatch(pin):
        return 400, "The PIN is the 4 digits Moonlight shows."
    match = pending_secrets().get(rid)
    if match is None:
        return 404, "That request is gone. Start pairing again in Moonlight."
    status, _ = wolf("POST", PAIR_API, {"pair_secret": match[0], "pin": pin})
    if status != 200:
        return 502, "Wolf did not accept the PIN."
    log.info("PIN submitted for a pair request from %s", match[1])
    return 200, "PIN sent. Moonlight shows whether pairing worked."


class Handler(BaseHTTPRequestHandler):
    server_version = "wolf-pairing"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            self.send_json(200, {"ok": True})
        elif self.path == "/pending":
            try:
                self.send_json(200, {"requests": pending()})
            except WolfError as error:
                log.warning("Wolf API unavailable: %s", error)
                self.send_json(503, {"error": "Wolf is not ready."})
        else:
            self.send_json(404, {"error": "Not found."})

    def do_POST(self):
        if self.path != "/pair":
            self.send_json(404, {"error": "Not found."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 512:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            status, message = pair(body.get("id"), body.get("pin"))
        except (ValueError, AttributeError):
            self.send_json(400, {"error": "Bad request."})
            return
        except WolfError as error:
            log.warning("Wolf API unavailable: %s", error)
            self.send_json(503, {"error": "Wolf is not ready."})
            return
        self.send_json(status, {"message": message} if status < 400 else {"error": message})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ThreadingHTTPServer((LISTEN_HOST, PORT), Handler).serve_forever()
