"""Tests for gpu_stats.py. Run from this directory: python3 -m unittest gpu_stats_test"""
import unittest

import gpu_stats


def fdinfo(client, vram_kib=0, cycles=None):
    lines = ["drm-driver:\txe", f"drm-client-id:\t{client}", f"drm-resident-vram0:\t{vram_kib} KiB"]
    for engine, (busy, total, capacity) in (cycles or {}).items():
        lines += [f"drm-cycles-{engine}:\t{busy}", f"drm-total-cycles-{engine}:\t{total}"]
        if capacity is not None:
            lines.append(f"drm-engine-capacity-{engine}:\t{capacity}")
    return gpu_stats.parse_fdinfo("\n".join(lines))


def stats(**overrides):
    base = {
        "vram_used_bytes": 3072,
        "vram_total_bytes": 25669140480,
        "clients": [{"process": "gst-launch", "vram_bytes": 2048}, {"process": "game.exe", "vram_bytes": 1024}],
        "power_watts": 40.0,
        "temperature_celsius": 55.0,
        "fan_rpm": 1200,
        "_energy_microjoules": 2500000,
        "_drm_clients": 2,
    }
    base.update(overrides)
    return base


class VramTest(unittest.TestCase):
    def test_sums_by_process_name(self):
        clients = {"1": ("wolf", fdinfo("1", 100)), "2": ("wolf", fdinfo("2", 50)), "3": ("llama", fdinfo("3", 1))}
        self.assertEqual(gpu_stats.vram_by_process(clients), {"wolf": 150 * 1024, "llama": 1024})


class EngineSamplesTest(unittest.TestCase):
    def test_reads_cycles_total_and_capacity(self):
        info = fdinfo("1", cycles={"rcs": (10, 1000, None), "vcs": (5, 1000, 2)})
        self.assertEqual(gpu_stats.engine_samples(info), {"rcs": (10, 1000, 1), "vcs": (5, 1000, 2)})

    def test_no_cycle_fields_gives_nothing(self):
        self.assertEqual(gpu_stats.engine_samples(fdinfo("1", 10)), {})


class AccumulateTest(unittest.TestCase):
    def test_first_sample_only_records(self):
        state = {}
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (100, 1000, 1)}))}, 0)
        self.assertEqual(state["busy"], {"rcs": 0.0})

    def test_busy_fraction_times_wall_time(self):
        state = {}
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (0, 0, 1)}))}, 0)
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (250, 1000, 1)}))}, 10)
        self.assertAlmostEqual(state["busy"]["rcs"], 2.5)

    def test_clients_add_up_and_capacity_caps(self):
        state = {}
        first = {"1": ("a", fdinfo("1", cycles={"vcs": (0, 0, 2)})), "2": ("b", fdinfo("2", cycles={"vcs": (0, 0, 2)}))}
        second = {"1": ("a", fdinfo("1", cycles={"vcs": (500, 1000, 2)})), "2": ("b", fdinfo("2", cycles={"vcs": (5000, 1000, 2)}))}
        gpu_stats.accumulate_engines(state, first, 0)
        gpu_stats.accumulate_engines(state, second, 4)
        self.assertAlmostEqual(state["busy"]["vcs"], 0.5 * 4 + 2 * 4)
        self.assertEqual(state["capacity"]["vcs"], 2)

    def test_gone_client_is_forgotten_and_counter_never_drops(self):
        state = {}
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (0, 0, 1)}))}, 0)
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (1000, 1000, 1)}))}, 1)
        gpu_stats.accumulate_engines(state, {}, 1)
        self.assertEqual(state["previous"], {})
        self.assertAlmostEqual(state["busy"]["rcs"], 1.0)

    def test_backwards_counter_is_ignored(self):
        state = {}
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (500, 1000, 1)}))}, 0)
        gpu_stats.accumulate_engines(state, {"1": ("a", fdinfo("1", cycles={"rcs": (100, 2000, 1)}))}, 1)
        self.assertEqual(state["busy"]["rcs"], 0.0)


class MetricsTextTest(unittest.TestCase):
    def test_renders_all_series(self):
        state = {"busy": {"rcs": 1.23456, "vcs": 0.5}, "capacity": {"rcs": 1, "vcs": 2}}
        text = gpu_stats.metrics_text(stats(), state).decode()
        self.assertIn("b60_vram_used_bytes 3072\n", text)
        self.assertIn('b60_process_vram_bytes{process="gst-launch"} 2048\n', text)
        self.assertIn("b60_energy_joules_total 2.5\n", text)
        self.assertIn("# TYPE b60_energy_joules_total counter\n", text)
        self.assertIn("b60_temperature_celsius 55.0\n", text)
        self.assertIn('b60_engine_busy_seconds_total{engine="rcs"} 1.235\n', text)
        self.assertIn('b60_engine_capacity{engine="vcs"} 2\n', text)

    def test_missing_hardware_values_are_left_out(self):
        text = gpu_stats.metrics_text(stats(temperature_celsius=None, fan_rpm=None, _energy_microjoules=None), {}).decode()
        self.assertNotIn("b60_temperature_celsius", text)
        self.assertNotIn("b60_fan_rpm", text)
        self.assertNotIn("b60_energy_joules_total", text)
        self.assertNotIn("b60_engine_busy_seconds_total", text)

    def test_label_values_are_escaped(self):
        text = gpu_stats.metrics_text(stats(clients=[{"process": 'a"b\\c', "vram_bytes": 1}]), {}).decode()
        self.assertIn('b60_process_vram_bytes{process="a\\"b\\\\c"} 1\n', text)


if __name__ == "__main__":
    unittest.main()
