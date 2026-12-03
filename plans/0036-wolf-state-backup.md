# Plan 0036: Back up Wolf's state to TrueNAS

- Status: Abandoned 2026-12-03
- Owner: operator
- Related ADR: [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md)

## Goal and scope

`wolf-state` (`/etc/wolf`) is a `local-path` volume on `titania-gpu`'s disk with no backup. It holds Wolf's server identity and pairings, the app list, Steam and Lutris settings, Proton prefixes (where many Windows games keep saves) and the game installs. Losing the disk means pairing every client again, logging in again and losing saves that are not in Steam Cloud.

Change: a nightly CronJob copies the state, without game installs and caches, to an NFS share on TrueNAS. History comes from TrueNAS ZFS snapshots.

Out of scope: game installs (they can be downloaded again), the `wolf-docker` image cache, and moving Wolf to Longhorn.

## Starting state and prerequisites

Verified on 2026-11-29:

- `/etc/wolf` is about 158 GB, almost all of it the Steam library: Mass Effect Legendary Edition 111 GB, GTA IV 23 GB, Valheim 3.7 GB, `shadercache` 9.7 GB, Proton and runtimes about 3 GB.
- What matters is small: `cfg/` (76 KB: `config.toml`, `key.pem`, `cert.pem`), per-client app homes (about 1 MB), Steam's `userdata` and `config`, and `steamapps/compatdata` (5.5 GB of Proton prefixes).
- The PVC requests 150Gi, but `local-path` does not enforce sizes; the node disk is 64% full.
- Lutris keeps its data in a Docker named volume `lutris` inside the sidecar's `/var/lib/docker`, on the `wolf-docker` PVC, not under `/etc/wolf`.
- TrueNAS already serves NFS to the cluster (Longhorn backups at `/mnt/main/k8s/longhorn-backup`, several app PVs).

Not verified:

- A dataset and NFS export for this backup (proposed `/mnt/main/k8s/wolf-backup`) do not exist yet. The operator creates them on TrueNAS, restricted to the node subnet, with periodic snapshots (for example daily, kept 30 days).
- A second pod can mount `wolf-state` while Wolf runs. It should, because `local-path` is a host path and ReadWriteOnce allows several pods on the same node.

Sensitive data: `cfg/key.pem` is Wolf's private key, and `config.toml` holds paired client certificates. The share must not be readable by other clients, and the job must never print file contents. An alternative is to keep `cfg/` in Vault instead and back up only the rest; decide this in step 1.

Approvals: creating the TrueNAS dataset, merging the PR, and any restore (it overwrites files on the PVC).

## Steps and gates

1. **TrueNAS.** Create the dataset, export it to the node subnet only, and schedule snapshots. Decide where `cfg/` goes (the share, or Vault). Gate: an NFS test mount from `titania-gpu` works, and the share is not visible to other clients.
2. **CronJob** in `wolf`: runs daily at 05:00 (Europe/Zurich), when no one is playing; `nodeSelector` for the B60 node with the `workload=ai` toleration; mounts `wolf-state` read-only and the NFS share; runs `rsync -a --delete` from a pinned image with excludes for `steamapps/common/`, `steamapps/shadercache/`, `steamapps/downloading/`, `*.log` and crash dumps; then writes a timestamp file. Small requests and limits; no ServiceAccount token. Gate: the first run copies about 6 GB, finishes in minutes and leaves Wolf running.
3. **Lutris volume.** Either move Lutris onto a bind mount under `/etc/wolf` (needs [plan 0034](0034-wolf-config-in-git.md) or a manual config edit), or add a second job step that reads the named volume through the dind container. Decide when Lutris has real data; it is empty today.
4. **Alerting.** A failed job alerts through the existing kube-prometheus-stack and Alertmanager to Telegram path; check that the `wolf` namespace is covered. Add a rule for a backup older than 48 hours, based on the job's last success time. Gate: a deliberately failed run raises an alert.
5. **Restore drill.** Restore into a scratch PVC and compare a file list and hashes (not contents) with the live state. Then write down the restore procedure: stop Wolf in the portal, rsync back, start Wolf, confirm that clients connect without pairing again. Gate: the drill result is recorded under Outcome.

## Validation and rollback

- Local: kustomize build and client dry-run for `wolf`.
- Rollback: revert the PR. The backups on TrueNAS stay; delete the dataset only with approval.

## Outcome

Abandoned 2026-12-03 before merge; nothing was applied. The implementation (rsync to NFS) was PR 675, closed unmerged.

What a lost `titania-gpu` disk would cost without a backup, measured on 2026-12-03 (9.5 GB after the excludes above, 6.5 GB of it Proton prefixes):

- Game saves: kept in Steam Cloud for games that support it with the setting on.
- App list: in Git once [plan 0034](0034-wolf-config-in-git.md) is merged.
- Server key, certificate and pairings: each client pairs again (a PIN, about a minute each).
- Steam login: log in again.

That is cheap to redo, so no backup is kept. Revisit when any of these holds: Lutris or an emulator holds real data (no cloud saves); a game without Steam Cloud, or with it off, matters (check Valheim characters and worlds); re-pairing becomes a burden. If revisited, use the pattern of the other backups instead of NFS: restic to the MinIO on TrueNAS (bucket `wolf-backup`, Vault `services/object-storage/wolf-restic`, monitored by `restic-exporter`), also excluding Steam's client and runtime (about 2.7 GB, downloaded again by Steam). Estimated 5 to 8 GB stored with 7 daily, 4 weekly and 6 monthly snapshots.
