"""Tests for merge.py. Run from this directory: python3 -m unittest merge_test (or pytest).

The live config below is synthetic: the paired clients and certificates are fake.
"""

import hashlib
import os
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
# Use the vendored tomlkit, the same one the init container loads.
sys.path.insert(0, os.path.join(HERE, "vendor"))
sys.path.insert(0, HERE)

import merge  # noqa: E402
import tomlkit  # noqa: E402

PAIRED = """[[paired_clients]]
app_state_folder = '1234567890'
client_cert = '''-----BEGIN CERTIFICATE-----
RkFLRSBDRVJUSUZJQ0FURSBGT1IgVEVTVFMgT05MWQ==
-----END CERTIFICATE-----
'''

    [paired_clients.settings]
    controllers_override = []
    h_scroll_acceleration = 1.0
    mouse_acceleration = 1.0
    run_gid = 1000
    run_uid = 1000
    v_scroll_acceleration = 1.0

[[paired_clients]]
app_state_folder = '0987654321'
client_cert = '''-----BEGIN CERTIFICATE-----
U0VDT05EIEZBS0UgQ0VSVElGSUNBVEU=
-----END CERTIFICATE-----
'''

    [paired_clients.settings]
    controllers_override = []
    run_gid = 1000
    run_uid = 1000

"""

HEAD = """config_version = 6
hostname = 'Wolf'
uuid = '00000000-0000-0000-0000-000000000000'

[gstreamer.audio]
default_audio_params = 'queue max-size-buffers=3 leaky=downstream ! audiorate ! audioconvert'
default_opus_encoder = '''opusenc bitrate={bitrate} bitrate-type=cbr
frame-size={packet_duration}'''

    [[gstreamer.video.hevc_encoders]]
    encoder_pipeline = '''vah265lpenc
aud=false b-pyramid=false'''
    plugin_name = 'va'

"""

OLD_PROFILES = """[[profiles]]
id = 'moonlight-profile-id'

    [[profiles.apps]]
    title = 'Old app'

        [profiles.apps.runner]
        image = 'ghcr.io/example/old:latest'
        name = 'Old'
        type = 'docker'
"""

LIVE = HEAD + PAIRED + OLD_PROFILES

SEED = """# A comment that stays in Git only.

[[profiles]]
id = 'moonlight-profile-id'

    [[profiles.apps]]
    title = 'Wolf UI'

        [profiles.apps.runner]
        base_create_json = '''{
  "HostConfig": {
    "IpcMode": "host"
  }
}
'''
        env = [ 'A=1', 'B=2' ]
        image = 'ghcr.io/games-on-whales/wolf-ui:main@sha256:aaaa'
        name = 'Wolf-UI'
        type = 'docker'

[[profiles]]
id = 'user'
name = 'User'

    [[profiles.apps]]
    title = 'Steam'

        [profiles.apps.runner]
        image = 'ghcr.io/games-on-whales/steam:fedora@sha256:bbbb'
        name = 'WolfSteam'
        type = 'docker'
"""


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.live = os.path.join(self.dir.name, "config.toml")
        self.seed = os.path.join(self.dir.name, "apps.toml")
        self.write(self.seed, SEED)

    def tearDown(self):
        self.dir.cleanup()

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def run_merge(self):
        return merge.main(["merge.py", self.live, self.seed])

    def test_paired_clients_unchanged_and_profiles_replaced(self):
        self.write(self.live, LIVE)
        self.assertEqual(self.run_merge(), 0)
        out = self.read(self.live)

        # Everything before [[profiles]] (pairings included) is byte-identical.
        self.assertTrue(out.startswith(HEAD + PAIRED))
        start = out.index("[[paired_clients]]")
        end = out.index("[[profiles]]")
        self.assertEqual(sha(out[start:end]), sha(PAIRED))

        parsed = tomlkit.parse(out).unwrap()
        original = tomlkit.parse(LIVE).unwrap()
        self.assertEqual(parsed["paired_clients"], original["paired_clients"])
        self.assertEqual(parsed["profiles"], tomlkit.parse(SEED).unwrap()["profiles"])
        self.assertNotIn("Old app", out)
        self.assertNotIn("A comment that stays in Git only", out)

    def test_other_keys_kept_including_unknown(self):
        self.write(self.live, "future_key = 'kept'\n" + LIVE)
        self.run_merge()
        parsed = tomlkit.parse(self.read(self.live)).unwrap()
        original = tomlkit.parse("future_key = 'kept'\n" + LIVE).unwrap()
        for key in ("future_key", "config_version", "hostname", "uuid", "gstreamer", "paired_clients"):
            self.assertEqual(parsed[key], original[key], key)

    def test_multiline_literal_strings_stay_literal(self):
        self.write(self.live, LIVE)
        self.run_merge()
        out = self.read(self.live)
        self.assertIn("base_create_json = '''{\n", out)
        self.assertIn("default_opus_encoder = '''opusenc", out)
        self.assertIn("client_cert = '''-----BEGIN CERTIFICATE-----\n", out)

    def test_profiles_not_last(self):
        live = HEAD + OLD_PROFILES + "\n" + PAIRED
        self.write(self.live, live)
        self.run_merge()
        parsed = tomlkit.parse(self.read(self.live)).unwrap()
        self.assertEqual(parsed["paired_clients"], tomlkit.parse(live).unwrap()["paired_clients"])
        self.assertEqual([p["id"] for p in parsed["profiles"]], ["moonlight-profile-id", "user"])

    def test_live_without_profiles_gets_them(self):
        self.write(self.live, HEAD + PAIRED)
        self.run_merge()
        parsed = tomlkit.parse(self.read(self.live)).unwrap()
        self.assertEqual(len(parsed["profiles"]), 2)
        self.assertEqual(len(parsed["paired_clients"]), 2)

    def test_missing_live_file_is_left_alone(self):
        self.assertEqual(self.run_merge(), 0)
        self.assertFalse(os.path.exists(self.live))

    def test_idempotent_and_no_temp_files(self):
        self.write(self.live, LIVE)
        self.run_merge()
        first = self.read(self.live)
        mtime = os.stat(self.live).st_mtime_ns
        self.run_merge()
        self.assertEqual(self.read(self.live), first)
        self.assertEqual(os.stat(self.live).st_mtime_ns, mtime)
        self.assertEqual(sorted(os.listdir(self.dir.name)), ["apps.toml", "config.toml"])

    def test_file_mode_kept(self):
        self.write(self.live, LIVE)
        os.chmod(self.live, 0o640)
        self.run_merge()
        self.assertEqual(stat.S_IMODE(os.stat(self.live).st_mode), 0o640)

    def test_seed_with_other_keys_is_rejected(self):
        self.write(self.live, LIVE)
        self.write(self.seed, PAIRED + SEED)
        with self.assertRaises(ValueError):
            self.run_merge()
        self.assertEqual(self.read(self.live), LIVE)

    def test_unparsable_live_file_is_not_touched(self):
        self.write(self.live, LIVE + "\n[[broken\n")
        with self.assertRaises(Exception):
            self.run_merge()
        self.assertEqual(self.read(self.live), LIVE + "\n[[broken\n")

    def test_repository_seed_is_valid(self):
        seed = merge.load_seed(os.path.join(HERE, "apps.toml"))
        ids = [p["id"] for p in seed["profiles"]]
        self.assertEqual(ids, ["moonlight-profile-id", "user"])
        for profile in seed["profiles"]:
            for app in profile.get("apps", []):
                runner = app["runner"]
                if runner["type"] == "docker":
                    self.assertRegex(runner["image"], r"^[^:@]+:[^@]+@sha256:[0-9a-f]{64}$", app["title"])


if __name__ == "__main__":
    unittest.main()
