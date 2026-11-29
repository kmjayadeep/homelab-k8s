"""Merge Wolf's app list from Git into its live config.toml (plan 0034).

Usage: merge.py LIVE_CONFIG SEED

Replaces the top-level `profiles` key of LIVE_CONFIG with the one in SEED and keeps every other
top-level key (paired_clients, uuid, hostname, config_version, gstreamer, anything new) exactly as
Wolf wrote it. tomlkit is used because it round-trips formatting: the untouched sections are
written back byte for byte, and multi-line literal strings stay literal.

The live file holds client certificates. This script never prints values, only counts, profile
ids and app titles.
"""

import os
import sys
import tempfile

import tomlkit

KEY = "profiles"


def log(msg):
    print(f"wolf-config: {msg}", flush=True)


def load_seed(path):
    with open(path, encoding="utf-8") as f:
        seed = tomlkit.parse(f.read())
    extra = sorted(k for k in seed.keys() if k != KEY)
    if extra:
        # The seed is in Git; refuse anything but the app list so pairing data never lands there.
        raise ValueError(f"seed may only contain '{KEY}', found extra keys {extra}")
    profiles = seed.get(KEY)
    if not isinstance(profiles, list) or not profiles:
        raise ValueError(f"seed has no [[{KEY}]] entries")
    for p in profiles:
        if "id" not in p:
            raise ValueError("every seed profile needs an id")
    return seed


def merge(live_text, seed):
    """Return the merged TOML text. Raises if the result would lose or change other keys."""
    live = tomlkit.parse(live_text)
    before = {k: v for k, v in live.unwrap().items() if k != KEY}
    live[KEY] = seed[KEY]
    out = tomlkit.dumps(live)

    check = tomlkit.parse(out).unwrap()
    after = {k: v for k, v in check.items() if k != KEY}
    if after != before:
        raise RuntimeError("merge changed keys other than profiles; refusing to write")
    if check.get(KEY) != seed.unwrap()[KEY]:
        raise RuntimeError("merged profiles differ from the seed; refusing to write")
    return out


def write_atomic(path, text):
    st = os.stat(path)
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".config.toml.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fchmod(f.fileno(), st.st_mode & 0o7777)
            if (os.fstat(f.fileno()).st_uid, os.fstat(f.fileno()).st_gid) != (st.st_uid, st.st_gid):
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    dfd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def summary(seed):
    return "; ".join(
        f"{p['id']}: {', '.join(str(a.get('title', '?')) for a in p.get('apps', []))}"
        for p in seed[KEY]
    )


def main(argv):
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    live_path, seed_path = argv[1], argv[2]
    seed = load_seed(seed_path)
    if not os.path.exists(live_path):
        log(f"{live_path} does not exist; Wolf writes its defaults on first start, merging next start")
        return 0
    with open(live_path, encoding="utf-8") as f:
        live_text = f.read()
    out = merge(live_text, seed)
    if out == live_text:
        log("profiles already match the seed; nothing to write")
        return 0
    write_atomic(live_path, out)
    log(f"replaced profiles from the seed ({summary(seed)})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
