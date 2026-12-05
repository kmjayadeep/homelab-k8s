#!/usr/bin/env python3
"""Wolf idle watcher: switches the B60 back when nobody has streamed for a while (plan 0035).

Wolf's /api/v1/sessions is not a usable signal: a session stays listed after Moonlight quits or the
client sleeps, as long as its app container runs (seen 2026-12-05: two sessions, zero traffic).
A client that is actually streaming receives video, so this sidecar reads the pod's own network
counters (/proc/net/dev, shared with every container in the pod). Below IDLE_BYTES_PER_SECOND for
IDLE_SECONDS, it asks the GPU portal to switch to the entry that was active before Wolf
(last_good), or FALLBACK_TARGET. Downloads and image pulls count as activity, so a running Steam
download keeps Wolf up.

It never reads Wolf's API, whose session objects contain stream keys. Standard library only.
"""
import json
import logging
import os
import time
import urllib.error
import urllib.request

PORTAL_URL = os.environ.get("PORTAL_URL", "http://gpu-portal.gpu-portal.svc.cluster.local:8080")
INTERFACE = os.environ.get("INTERFACE", "eth0")
IDLE_SECONDS = int(os.environ.get("IDLE_SECONDS", "1800"))
IDLE_BYTES_PER_SECOND = int(os.environ.get("IDLE_BYTES_PER_SECOND", "32768"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "60"))
RETRY_SECONDS = int(os.environ.get("RETRY_SECONDS", "300"))
SELF_ID = os.environ.get("SELF_ID", "wolf")
FALLBACK_TARGET = os.environ.get("FALLBACK_TARGET", "ornith")
HEARTBEAT = os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat")

log = logging.getLogger("wolf-idle")


def read_bytes(text, interface):
    """Total rx + tx bytes of one interface from /proc/net/dev content."""
    for line in text.splitlines()[2:]:
        name, _, rest = line.partition(":")
        if name.strip() == interface:
            fields = rest.split()
            return int(fields[0]) + int(fields[8])
    raise KeyError(interface)


def pick_target(state):
    """Entry to switch back to, or None when the portal is not in a state to leave Wolf."""
    if state.get("locked") or state.get("desired") != SELF_ID or state.get("phase") != "ready":
        return None
    known = {c["id"] for c in state.get("configs", [])}
    last_good = state.get("last_good")
    if last_good and last_good != SELF_ID and last_good in known:
        return last_good
    return FALLBACK_TARGET


class Watcher:
    def __init__(self, now, total_bytes):
        # A fresh pod counts as active: the client that woke Wolf is about to connect.
        self.last_active = now
        self.last_sample = (now, total_bytes)

    def observe(self, now, total_bytes):
        """Record a sample; return True when the idle timeout has passed."""
        then, before = self.last_sample
        self.last_sample = (now, total_bytes)
        elapsed = now - then
        # A counter reset (interface recreated) is treated as activity, never as idle.
        if total_bytes < before or (elapsed > 0 and (total_bytes - before) / elapsed >= IDLE_BYTES_PER_SECOND):
            self.last_active = now
        return now - self.last_active >= IDLE_SECONDS

    def postpone(self, now, seconds):
        """After a switch attempt, wait before trying again (the pod is normally stopped first)."""
        self.last_active = now - IDLE_SECONDS + seconds


def portal(method, path, body=None):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        # The portal refuses a POST whose Origin does not match its Host.
        headers.update({"Content-Type": "application/json", "Origin": PORTAL_URL})
    request = urllib.request.Request(PORTAL_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, {}


def switch_back():
    status, state = portal("GET", "/api/state")
    if status != 200:
        log.warning("portal state returned %s", status)
        return
    target = pick_target(state)
    if target is None:
        log.info("idle, but the portal is not on a ready %s entry (desired %s, phase %s, locked %s); not switching",
                 SELF_ID, state.get("desired"), state.get("phase"), bool(state.get("locked")))
        return
    status, answer = portal("POST", "/api/switch", {"config": target})
    log.info("idle for %d s: switch to %s answered %s %s", IDLE_SECONDS, target, status, answer.get("message") or answer.get("error"))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    def sample():
        with open("/proc/net/dev", encoding="utf-8") as handle:
            return read_bytes(handle.read(), INTERFACE)

    watcher = Watcher(time.monotonic(), sample())
    log.info("idle after %d s below %d B/s on %s; portal %s", IDLE_SECONDS, IDLE_BYTES_PER_SECOND, INTERFACE, PORTAL_URL)
    while True:
        with open(HEARTBEAT, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
        time.sleep(POLL_SECONDS)
        now = time.monotonic()
        if watcher.observe(now, sample()):
            try:
                switch_back()
            except (OSError, urllib.error.URLError, ValueError):
                log.exception("switch back failed")
            watcher.postpone(now, RETRY_SECONDS)


if __name__ == "__main__":
    main()
