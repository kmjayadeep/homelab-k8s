#!/usr/bin/env python3
"""Wolf waker: switches the B60 to Wolf when Moonlight sends Wake-on-LAN (plan 0035).

Wolf advertises WOLF_INTERNAL_MAC to Moonlight. When the host is offline, Moonlight's "Wake PC"
broadcasts a magic packet for that MAC. Moonlight-qt, Android and iOS send to UDP 9 and 47009, among
others; Moonlight TV (webOS, Tizen) sends only to 255.255.255.255 on UDP 9. This process runs on
the host network and listens on every port in WAKE_PORTS (default 9 and 47009), and on a match it calls the
portal's own switch_to("wolf"). It imports app.py from the same ConfigMap, so the switch follows
exactly the portal's rules: refused while Flux is suspended or another switch runs, and recorded
with the last-good annotation that the Wolf idle watcher switches back to.

It wakes Wolf only when an entry of a kind in WAKE_FROM_KINDS (default LLM) is active, so a
magic packet never interrupts an image job on ComfyUI. Standard library only.
"""
import logging
import os
import select
import socket
import time
import urllib.error

import app

PORTS = [int(p) for p in os.environ.get("WAKE_PORTS", "9,47009").split(",") if p.strip()]
TARGET = os.environ.get("WAKE_TARGET", "wolf")
COOLDOWN_SECONDS = int(os.environ.get("WAKE_COOLDOWN_SECONDS", "300"))
WAKE_FROM_KINDS = {k.strip() for k in os.environ.get("WAKE_FROM_KINDS", "LLM").split(",") if k.strip()}
HEARTBEAT = os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat")
SOCKET_TIMEOUT = 30

log = logging.getLogger("wolf-waker")


def parse_mac(text):
    raw = bytes.fromhex(text.replace(":", "").replace("-", ""))
    if len(raw) != 6:
        raise ValueError("a MAC address has 6 bytes")
    return raw


def is_magic_packet(data, mac):
    """A magic packet is 6 bytes of 0xFF followed by the MAC 16 times. Extra bytes (SecureOn) are ignored."""
    return len(data) >= 102 and data[:6] == b"\xff" * 6 and data[6:102] == mac * 16


def decide(state, target, wake_from_kinds):
    """Return (switch, reason) for a portal state as returned by app.read_state()."""
    if state["locked"]:
        return False, "portal locked: " + state["locked"]
    desired = state["desired"]
    if desired == target:
        return False, target + " is already the active entry"
    if state["phase"] != "ready":
        return False, "a switch is in progress or failed (phase " + state["phase"] + ")"
    kind = app.BY_ID[desired]["kind"] if desired in app.BY_ID else None
    if kind not in wake_from_kinds:
        return False, "active entry " + str(desired) + " is not of a kind that may be interrupted"
    return True, "switching from " + desired


class Waker:
    def __init__(self, mac, clock=time.monotonic, read_state=None, switch_to=None):
        self.mac = mac
        self.clock = clock
        self.read_state = read_state or app.read_state
        self.switch_to = switch_to or app.switch_to
        self.last_trigger = None

    def handle(self, data, sender):
        if not is_magic_packet(data, self.mac):
            return None
        now = self.clock()
        # Moonlight sends the packet to several ports and addresses at once: act on the first.
        if self.last_trigger is not None and now - self.last_trigger < COOLDOWN_SECONDS:
            return None
        self.last_trigger = now
        try:
            switch, reason = decide(self.read_state(), TARGET, WAKE_FROM_KINDS)
            if not switch:
                log.info("wake from %s ignored: %s", sender, reason)
                return False
            status, message = self.switch_to(TARGET)
            log.info("wake from %s: %s; portal answered %s %s", sender, reason, status, message)
            return 200 <= status < 300
        except (OSError, urllib.error.URLError, KeyError, ValueError):
            log.exception("wake from %s failed", sender)
            return False


def touch(path):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(int(time.time())))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    waker = Waker(parse_mac(os.environ["WAKE_MAC"]))
    sockets = []
    for port in PORTS:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", port))
        sockets.append(sock)
    log.info("listening on udp/%s for %s; wakes %s from kinds %s", ",".join(map(str, PORTS)), os.environ["WAKE_MAC"], TARGET, sorted(WAKE_FROM_KINDS))
    while True:
        touch(HEARTBEAT)
        readable, _, _ = select.select(sockets, [], [], SOCKET_TIMEOUT)
        for sock in readable:
            data, (address, _port) = sock.recvfrom(1024)
            waker.handle(data, address)

if __name__ == "__main__":
    main()
