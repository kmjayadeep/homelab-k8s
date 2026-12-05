"""Tests for idle_watcher.py. Run from this directory: python3 -m unittest idle_watcher_test"""
import unittest

import idle_watcher as iw

PROC_NET_DEV = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo:     100       1    0    0    0     0          0         0      100       1    0    0    0     0       0          0
  eth0: 5000000    4000    0    0    0     0          0         0 90000000   70000    0    0    0     0       0          0
docker0:      0       0    0    0    0     0          0         0        0       0    0    0    0     0       0          0
"""

CONFIGS = [{"id": i} for i in ("ornith", "swift", "comfyui", "wolf")]


def state(**overrides):
    base = {"desired": "wolf", "phase": "ready", "locked": None, "last_good": "ornith", "configs": CONFIGS}
    base.update(overrides)
    return base


class ReadBytesTest(unittest.TestCase):
    def test_sums_rx_and_tx(self):
        self.assertEqual(iw.read_bytes(PROC_NET_DEV, "eth0"), 95000000)

    def test_missing_interface(self):
        with self.assertRaises(KeyError):
            iw.read_bytes(PROC_NET_DEV, "eth1")


class PickTargetTest(unittest.TestCase):
    def test_returns_last_good(self):
        self.assertEqual(iw.pick_target(state(last_good="swift")), "swift")
        self.assertEqual(iw.pick_target(state(last_good="comfyui")), "comfyui")

    def test_falls_back_when_last_good_missing_wolf_or_unknown(self):
        for last_good in (None, "wolf", "removed-entry"):
            self.assertEqual(iw.pick_target(state(last_good=last_good)), iw.FALLBACK_TARGET)

    def test_does_nothing_unless_wolf_is_ready_and_unlocked(self):
        self.assertIsNone(iw.pick_target(state(desired="ornith")))
        self.assertIsNone(iw.pick_target(state(phase="switching")))
        self.assertIsNone(iw.pick_target(state(locked="Flux is suspended for wolf.")))


class WatcherTest(unittest.TestCase):
    STREAM = 2_000_000  # bytes per second, a 16 Mbit/s stream
    QUIET = 100  # bytes per second, Moonlight polling serverinfo

    def run_minutes(self, watcher, start, minutes, rate, total):
        now = start
        idle = False
        for _ in range(minutes):
            now += 60
            total += rate * 60
            idle = watcher.observe(now, total)
        return now, total, idle

    def test_fresh_pod_gets_full_grace_period(self):
        w = iw.Watcher(0, 0)
        now, total, idle = self.run_minutes(w, 0, iw.IDLE_SECONDS // 60 - 1, self.QUIET, 0)
        self.assertFalse(idle)
        _, _, idle = self.run_minutes(w, now, 1, self.QUIET, total)
        self.assertTrue(idle)

    def test_streaming_keeps_it_awake(self):
        w = iw.Watcher(0, 0)
        _, _, idle = self.run_minutes(w, 0, 240, self.STREAM, 0)
        self.assertFalse(idle)

    def test_idle_timer_starts_when_stream_stops(self):
        w = iw.Watcher(0, 0)
        now, total, _ = self.run_minutes(w, 0, 90, self.STREAM, 0)
        now, total, idle = self.run_minutes(w, now, iw.IDLE_SECONDS // 60 - 1, self.QUIET, total)
        self.assertFalse(idle)
        _, _, idle = self.run_minutes(w, now, 1, self.QUIET, total)
        self.assertTrue(idle)

    def test_counter_reset_counts_as_activity(self):
        w = iw.Watcher(0, 10_000_000)
        now, total, _ = self.run_minutes(w, 0, iw.IDLE_SECONDS // 60 - 1, 0, 10_000_000)
        self.assertFalse(w.observe(now + 60, 0))

    def test_postpone_waits_retry_seconds(self):
        w = iw.Watcher(0, 0)
        now, total, idle = self.run_minutes(w, 0, iw.IDLE_SECONDS // 60, 0, 0)
        self.assertTrue(idle)
        w.postpone(now, iw.RETRY_SECONDS)
        self.assertFalse(w.observe(now + iw.RETRY_SECONDS - 1, total))
        self.assertTrue(w.observe(now + iw.RETRY_SECONDS, total))


if __name__ == "__main__":
    unittest.main()
