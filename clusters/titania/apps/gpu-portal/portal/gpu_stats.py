#!/usr/bin/env python3
"""Reports B60 VRAM, engine busy time, power, temperature and fan from the host's /proc and sysfs,
as JSON for the portal (/stats) and in Prometheus format (/metrics).

VRAM comes from the xe driver's per-client fdinfo, which is why this pod needs hostPID and
SYS_PTRACE. It exposes totals and process names only.
"""
import glob
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

PROC = os.environ.get("PROC_ROOT", "/proc")
DRM = os.environ.get("DRM_ROOT", "/sys/class/drm")
VRAM_TOTAL = int(os.environ.get("VRAM_TOTAL_BYTES", "25669140480"))
PORT = int(os.environ.get("PORT", "9400"))
CACHE_SECONDS = 2

lock = Lock()
cache = {"at": 0.0, "body": b"{}", "metrics": b"", "stats": None, "energy": None, "energy_at": 0.0}
engines = {}


def read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def parse_fdinfo(text):
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def drm_clients():
    """Return {client_id: (process name, fdinfo fields)} for xe clients. One DRM client can appear on
    several fds, so each is counted once."""
    clients = {}
    for pid in os.listdir(PROC):
        if not pid.isdigit():
            continue
        fd_dir = os.path.join(PROC, pid, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                if not os.readlink(os.path.join(fd_dir, fd)).startswith("/dev/dri/"):
                    continue
            except OSError:
                continue
            text = read(os.path.join(PROC, pid, "fdinfo", fd))
            if not text:
                continue
            info = parse_fdinfo(text)
            client = info.get("drm-client-id")
            if info.get("drm-driver") != "xe" or client in clients:
                continue
            clients[client] = (read(os.path.join(PROC, pid, "comm")) or "unknown", info)
    return clients


def vram_by_process(clients):
    """Sum resident VRAM per process name."""
    totals = {}
    for name, info in clients.values():
        amount = info.get("drm-resident-vram0", "0 KiB").split()[0]
        totals[name] = totals.get(name, 0) + int(amount) * 1024
    return totals


def engine_samples(info):
    """{engine: (busy cycles, GPU timestamp cycles, capacity)} from xe's drm-cycles-* fields."""
    samples = {}
    for key, value in info.items():
        if not key.startswith("drm-cycles-"):
            continue
        engine = key[len("drm-cycles-"):]
        total = info.get("drm-total-cycles-" + engine)
        try:
            samples[engine] = (int(value.split()[0]), int(total.split()[0]), int(info.get("drm-engine-capacity-" + engine, "1").split()[0]))
        except (AttributeError, ValueError):
            continue
    return samples


def accumulate_engines(state, clients, elapsed):
    """Add each engine's busy time since the previous call to state["busy"].

    A client's share of an interval is its busy-cycle delta over its GPU-timestamp delta, which xe
    defines as utilisation; times the wall-clock interval that gives busy seconds. An engine class
    with N instances can be busy up to N seconds per second, so state["capacity"] keeps N.
    """
    previous = state.setdefault("previous", {})
    busy = state.setdefault("busy", {})
    capacity = state.setdefault("capacity", {})
    current = {}
    for client, (_, info) in clients.items():
        samples = engine_samples(info)
        current[client] = samples
        for engine, (cycles, total, slots) in samples.items():
            busy.setdefault(engine, 0.0)
            capacity[engine] = slots
            before = previous.get(client, {}).get(engine)
            if before is None or elapsed <= 0:
                continue
            spent, window = cycles - before[0], total - before[1]
            if spent < 0 or window <= 0:
                continue
            busy[engine] += min(spent / window, slots) * elapsed
    state["previous"] = current


def hwmon_dir():
    for path in sorted(glob.glob(os.path.join(DRM, "card*/device/hwmon/hwmon*"))):
        if read(os.path.join(path, "name")) == "xe" and os.path.exists(os.path.join(path, "energy1_input")):
            return path
    return None


def package_temperature(path):
    for label in glob.glob(os.path.join(path, "temp*_label")):
        if read(label) == "pkg":
            value = read(label.replace("_label", "_input"))
            return int(value) / 1000 if value else None
    return None


def collect():
    now = time.monotonic()
    clients = drm_clients()
    vram = vram_by_process(clients)
    accumulate_engines(engines, clients, now - engines.get("at", now))
    engines["at"] = now
    power = temperature = fan = energy = None
    path = hwmon_dir()
    if path:
        temperature = package_temperature(path)
        value = read(os.path.join(path, "fan1_input"))
        fan = int(value) if value else None
        value = read(os.path.join(path, "energy1_input"))
        if value:
            energy = int(value)
            if cache["energy"] is not None and now > cache["energy_at"] and energy >= cache["energy"]:
                power = round((energy - cache["energy"]) / 1e6 / (now - cache["energy_at"]), 1)
            cache["energy"], cache["energy_at"] = energy, now
    return {
        "vram_used_bytes": sum(vram.values()),
        "vram_total_bytes": VRAM_TOTAL,
        "clients": [{"process": name, "vram_bytes": size} for name, size in sorted(vram.items(), key=lambda item: -item[1])],
        "power_watts": power,
        "temperature_celsius": temperature,
        "fan_rpm": fan,
        "_energy_microjoules": energy,
        "_drm_clients": len(clients),
    }


def label(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def metrics_text(stats, state):
    """Prometheus text format. Gauges are left out when the hardware did not report them."""
    lines = []

    def metric(name, kind, help_text, samples):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")
        for labels, value in samples:
            lines.append(f"{name}{labels} {value}")

    metric("b60_vram_used_bytes", "gauge", "Resident VRAM of all xe clients.", [("", stats["vram_used_bytes"])])
    metric("b60_vram_total_bytes", "gauge", "VRAM on the card.", [("", stats["vram_total_bytes"])])
    metric("b60_process_vram_bytes", "gauge", "Resident VRAM by process name.",
           [(f'{{process="{label(c["process"])}"}}', c["vram_bytes"]) for c in stats["clients"]])
    metric("b60_drm_clients", "gauge", "Open xe DRM clients.", [("", stats["_drm_clients"])])
    if stats["_energy_microjoules"] is not None:
        metric("b60_energy_joules_total", "counter", "Card energy counter; rate() is power in watts.",
               [("", stats["_energy_microjoules"] / 1e6)])
    if stats["temperature_celsius"] is not None:
        metric("b60_temperature_celsius", "gauge", "Package temperature.", [("", stats["temperature_celsius"])])
    if stats["fan_rpm"] is not None:
        metric("b60_fan_rpm", "gauge", "Fan speed.", [("", stats["fan_rpm"])])
    busy = state.get("busy", {})
    if busy:
        metric("b60_engine_busy_seconds_total", "counter",
               "Busy time per engine class, summed over clients; up to capacity seconds per second.",
               [(f'{{engine="{label(e)}"}}', round(v, 3)) for e, v in sorted(busy.items())])
        metric("b60_engine_capacity", "gauge", "Engine instances per class.",
               [(f'{{engine="{label(e)}"}}', state["capacity"][e]) for e in sorted(busy)])
    return ("\n".join(lines) + "\n").encode()


def current():
    with lock:
        if time.monotonic() - cache["at"] >= CACHE_SECONDS or cache["stats"] is None:
            cache["stats"] = collect()
            cache["body"] = json.dumps({k: v for k, v in cache["stats"].items() if not k.startswith("_")}).encode()
            cache["metrics"] = metrics_text(cache["stats"], engines)
            cache["at"] = time.monotonic()
        return cache["body"], cache["metrics"]


class Handler(BaseHTTPRequestHandler):
    server_version = "gpu-stats"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path == "/stats":
            body, kind, status = current()[0], "application/json", 200
        elif self.path == "/metrics":
            body, kind, status = current()[1], "text/plain; version=0.0.4", 200
        elif self.path == "/healthz":
            body, kind, status = b"ok\n", "text/plain", 200
        else:
            body, kind, status = b"not found\n", "text/plain", 404
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
