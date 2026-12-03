# Plan 0034: Manage Wolf's app list from Git

- Status: In progress (steps 2, 3, 4 and 6 in a PR; steps 1 and 5 are operator steps)
- Owner: operator
- Related ADR: [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md)

## Goal and scope

Wolf's app list (profiles, apps, their images, mounts and environment) lives only in `/etc/wolf/cfg/config.toml` on the `wolf-state` `local-path` PVC. It is edited by hand or through Wolf's API, has no history, and is lost with the node disk. App images use rolling tags that Renovate cannot see (ADR 0010).

Change: Git holds the app list as a seed TOML in a ConfigMap. At pod start an init container merges it into `config.toml`, keeping what Wolf owns at runtime. Renovate then pins and updates app image digests in Git.

In scope: profiles and apps (`[[profiles]]` and their `[[profiles.apps]]`), app image pinning, a Renovate custom manager. Out of scope: pairing data, Wolf's TLS key and certificate, GStreamer encoder tables (Wolf's defaults stay), new apps (added later as ordinary Git changes, for example the NAS game mounts).

## Starting state and prerequisites

Verified on 2026-11-29:

- `config.toml` is about 28 KiB, has a `moonlight-profile-id` profile (Wolf UI only) and a `user` profile with 10 apps (Firefox, RetroArch, Steam, Pegasus, Lutris, Prismlauncher, Desktop xfce, ES-DE, Kodi, plus Test ball). App images use `:fedora` and `:main` rolling tags.
- Wolf rewrites the whole file when apps change through its API (`state::update_profiles` saves the profiles through `rfl::toml::save`). Pairing adds `[[paired_clients]]` entries, which hold client certificates.
- `/etc/wolf/cfg/key.pem` and `cert.pem` are Wolf's server identity. Clients pinned them at pairing.

Not verified:

- Whether Wolf accepts a config file in which it did not write the `[[paired_clients]]` and top-level keys itself (key order, quoting style).
- Which tool the merge should use. Candidates: Python `tomllib` plus `tomli-w` in a pinned image, or `dasel`. It must round-trip TOML arrays of tables and multi-line literal strings (`base_create_json = '''...'''`).

Approvals: merging the PR. Rollout restarts Wolf, which ends running sessions.

Never put `[[paired_clients]]`, `key.pem` or `cert.pem` in Git or in a plan, and never print them while debugging. Inspect with key names or hashes only.

## Steps and gates

1. **Back up the live file.** Copy `config.toml` to a dated file next to it in the PVC (for example `config.toml.pre-0034`), or let [plan 0036](0036-wolf-state-backup.md) run first. Gate: the copy has the same hash as the original.
2. **Seed file.** Write `clusters/titania/apps/wolf/config/apps.toml` with the two profiles and all apps, taken from the live file without secrets. Pin each image as `tag@sha256:digest`. Gate: the profile and app list matches the live one (titles and runner names), checked by key names only.
3. **Merge script and init container.** The script reads the live file and the seed, replaces `profiles` with the seed, keeps every other top-level key (`paired_clients`, `uuid`, `hostname`, `config_version`, `gstreamer` and anything new), and writes atomically (temporary file, then rename). If the live file is missing, Wolf's first start writes its defaults and the seed is merged on the next start. Gate: unit test on a synthetic config with fake paired clients shows them unchanged and the profiles replaced.
4. **Renovate.** A `customManagers` regex for `image = '<repo>:<tag>@sha256:<digest>'` in `clusters/titania/apps/wolf/config/*.toml`, `datasourceTemplate: docker`. Group the Games on Whales app digests into one weekly PR. Gate: `renovate-config-validator` passes, and the Dependency Dashboard lists the app images after the next run.
5. **Roll out.** Merge, reconcile `wolf` while the GPU portal has Wolf selected. Gate: the init container exits 0; existing clients connect without pairing again; Wolf UI shows the same profiles and apps; the hash of the `paired_clients` section is unchanged from step 1.
6. **Document.** Note in ADR 0010's consequences and in `clusters/titania/apps/wolf/` that the app list is in Git, that apps added through Wolf UI or the API last only until the next restart, and how to add an app.

## Validation and rollback

- Local: `kustomize build clusters/titania/apps/wolf | kubectl apply --dry-run=client -f -`, the merge script's tests, and `renovate-config-validator`.
- Rollback: revert the PR. Wolf keeps the last merged `config.toml`, which is still valid. If Wolf will not start, restore the step 1 copy over `config.toml` and restart the pod. This overwrites a file on the PVC, so get approval first.

## Outcome

Log (2026-11-29, branch `feat/wolf-config-in-git`, not merged, nothing applied):

- Step 1 (backup): not done; operator step before rollout. The exact commands are in the PR description.
- Step 2 (seed): `clusters/titania/apps/wolf/config/apps.toml`, extracted from the live file by a script that parsed it and wrote only `profiles`; checked for `paired_clients`, `client_cert` and `-----BEGIN` before use. Correction to the starting state: `moonlight-profile-id` has Wolf UI and Test ball, and `user` has 9 apps (Firefox, RetroArch, Steam, Pegasus, Lutris, Prismlauncher, Desktop (xfce), EmulationStation, Kodi). The live file is 24,963 bytes, owned `0:0`, mode 644, with six paired clients. Images pinned: the registry digest of each tag, except `wolf-ui:main`, pinned to the digest the dind cache holds (`cd6de115...`, five months old; the registry `main` is now `1bdaf38f...`) so the rollout does not change Wolf UI. Renovate proposes the newer one. Steam and Lutris already match the cache; the other images are pulled on their next start. Gate met: profile ids, titles, runner names and every field other than the image digest are equal to the live file (checked by a script that printed booleans only).
- Step 3 (merge): `config/merge.py` with tomlkit 0.15.3, vendored from the PyPI wheel (hash checked against PyPI) and mounted as a second ConfigMap, in an init container (`python:3.15.2-alpine`, root without capabilities, read-only root filesystem) ahead of the dind sidecar. tomlkit rather than `tomllib` plus `tomli-w`: it writes untouched sections back byte for byte and keeps `'''` literal strings, where `tomli-w` would re-serialise the whole file, certificates included. The script refuses a seed with keys other than `profiles`, re-parses its output and refuses to write if any other key changed, and does not write when nothing changed. Gate met: 11 unit tests (`merge_test.py`, synthetic config with fake paired clients: section hash unchanged, profiles replaced, unknown keys kept, missing file left alone, idempotent, mode kept, bad input not touched) pass on Python 3.14 locally and in the pinned image. A dry run against the live file in memory showed every non-profile key equal, the `paired_clients` hash unchanged and the text before `[[profiles]]` byte-identical; the output parses with `tomllib`. A Docker run as root with all capabilities dropped kept owner `0:0` and mode 644 and left no temporary file. Docker 29 accepts `repo:tag@sha256:...` both for `/images/create?fromImage=` and `/containers/create`, which is how Wolf passes the string (checked against Docker 29.9 locally). Still unverified: that Wolf itself starts with the merged file (step 5).
- Step 4 (Renovate): custom regex manager and a "wolf apps" group rule (Monday 00:00-06:59, no automerge, label `wolf`). `renovate-config-validator --strict` passes; the regex extracts all 10 images. The Dependency Dashboard gate waits for the next Renovate run after merge.
- Step 6 (docs): ADR 0010 consequences and `clusters/titania/apps/wolf/README.md`.
