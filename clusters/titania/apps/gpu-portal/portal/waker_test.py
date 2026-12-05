"""Tests for waker.py. Run from this directory: python3 -m unittest waker_test"""
import unittest

import waker

MAC = waker.parse_mac("bc:24:11:cf:95:5c")
OTHER = waker.parse_mac("bc:24:11:00:00:01")


def magic(mac):
    return b"\xff" * 6 + mac * 16


def state(desired="ornith", phase="ready", locked=None):
    return {"desired": desired, "phase": phase, "locked": locked, "last_good": None}


class MagicPacketTest(unittest.TestCase):
    def test_matches_own_mac(self):
        self.assertTrue(waker.is_magic_packet(magic(MAC), MAC))

    def test_secureon_suffix_is_ignored(self):
        self.assertTrue(waker.is_magic_packet(magic(MAC) + b"\x00" * 6, MAC))

    def test_rejects_other_mac_short_and_garbage(self):
        self.assertFalse(waker.is_magic_packet(magic(OTHER), MAC))
        self.assertFalse(waker.is_magic_packet(magic(MAC)[:101], MAC))
        self.assertFalse(waker.is_magic_packet(b"\x00" * 102, MAC))

    def test_parse_mac_rejects_wrong_length(self):
        with self.assertRaises(ValueError):
            waker.parse_mac("bc:24:11")


class DecideTest(unittest.TestCase):
    def test_wakes_from_ready_llm(self):
        self.assertTrue(waker.decide(state("ornith"), "wolf", {"LLM"})[0])
        self.assertTrue(waker.decide(state("swift"), "wolf", {"LLM"})[0])

    def test_never_interrupts_comfyui_by_default(self):
        self.assertFalse(waker.decide(state("comfyui"), "wolf", {"LLM"})[0])

    def test_noop_when_already_wolf_switching_or_locked(self):
        self.assertFalse(waker.decide(state("wolf"), "wolf", {"LLM"})[0])
        self.assertFalse(waker.decide(state("ornith", phase="switching"), "wolf", {"LLM"})[0])
        self.assertFalse(waker.decide(state("ornith", locked="Flux is suspended"), "wolf", {"LLM"})[0])

    def test_unknown_or_no_desired_entry(self):
        self.assertFalse(waker.decide(state(None, phase="unknown"), "wolf", {"LLM"})[0])


class WakerTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.switches = []
        self.current = state("ornith")
        self.w = waker.Waker(
            MAC,
            clock=lambda: self.now,
            read_state=lambda: self.current,
            switch_to=lambda target: self.switches.append(target) or (202, "Switching."),
        )

    def test_switches_once_for_a_burst(self):
        for _ in range(14):  # Moonlight: several ports times several addresses
            self.w.handle(magic(MAC), "192.168.1.50")
        self.assertEqual(self.switches, ["wolf"])

    def test_cooldown_expires(self):
        self.w.handle(magic(MAC), "192.168.1.50")
        self.now += waker.COOLDOWN_SECONDS + 1
        self.w.handle(magic(MAC), "192.168.1.50")
        self.assertEqual(self.switches, ["wolf", "wolf"])

    def test_ignores_other_packets_without_using_cooldown(self):
        self.assertIsNone(self.w.handle(magic(OTHER), "192.168.1.50"))
        self.assertIsNone(self.w.handle(b"hello", "192.168.1.50"))
        self.w.handle(magic(MAC), "192.168.1.50")
        self.assertEqual(self.switches, ["wolf"])

    def test_portal_errors_do_not_raise(self):
        def broken():
            raise OSError("api down")

        self.w.read_state = broken
        self.assertFalse(self.w.handle(magic(MAC), "192.168.1.50"))
        self.assertEqual(self.switches, [])


if __name__ == "__main__":
    unittest.main()
