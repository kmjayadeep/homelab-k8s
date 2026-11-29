# Plan 0036: Back up Wolf's state to TrueNAS

- Status: In progress (steps 2 and 4 in a PR, not merged; steps 1, 3 and 5 open)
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

### 2026-11-29: steps 2 and 4 as manifests (PR `feat/wolf-state-backup`, not merged, nothing applied)

Built in `clusters/titania/apps/wolf/`:

- `backup-cronjob.yaml`: CronJob `wolf-state-backup`, `0 5 * * *` in `Europe/Zurich`, `concurrencyPolicy: Forbid`, `startingDeadlineSeconds: 3600`, 3 successful and 3 failed Jobs kept, `backoffLimit: 1`, `activeDeadlineSeconds: 7200`. Same `nodeSelector` and `workload=ai` toleration as the Deployment; the local-path PV's node affinity would pin it to `titania-gpu` anyway. No ServiceAccount token, no service links, `RuntimeDefault` seccomp, read-only root filesystem, 50m/64Mi requests and 1 CPU/512Mi limits.
- Image `eeacms/rsync:3.1` (Alpine 3.24, rsync 3.5.0), pinned by digest; the command replaces its entrypoint, so nothing is installed at runtime.
- `wolf-state` is mounted read-only at `/etc/wolf`; the share is an inline `nfs:` volume, `truenas.cosmos.cboxlab.com:/mnt/main/k8s/wolf-backup`, at `/backup`. The kubelet mounts NFS on the node, so pod network policies do not apply (and the `wolf` NetworkPolicy is ingress-only and selects only the Wolf pod).
- Layout on the share: `state/` is the rsync mirror of `/etc/wolf` (`--delete --delete-excluded`); `ownership.txt` lists `uid:gid mode path` for every path outside the excluded Steam directories; `.last-success` holds the UTC time of the last good run. The two files are written to a temporary name and renamed.
- Excludes (they match at any depth, so they cover each client's Steam library): `steamapps/common/`, `steamapps/shadercache/`, `steamapps/downloading/`, `*.log`, `*.dump`, `*.dmp`. Devices, sockets and FIFOs are skipped; `--one-file-system`.
- Ownership: the job runs as root with all capabilities dropped except `DAC_READ_SEARCH`, so it reads every file whatever its owner. It does not preserve owner or group (`--no-owner --no-group`), because the export probably squashes root and `chown` would fail; modes and times are kept, and `ownership.txt` lets a restore put owners back. On the share every file belongs to the squashed (or mapped) identity.
- Exit code 24 from rsync (files vanished during the copy, possible while Wolf runs) counts as success; any other non-zero code fails the Job. The log is rsync's `--stats` summary only, no file list.
- Tested locally with Docker against a fake tree (same image, root, `--cap-drop ALL --cap-add DAC_READ_SEARCH`, read-only root): excludes applied at depth, a 0700 directory owned by another user was read, a deleted source file was removed on the second run, and the metadata files were written. A destination not writable by the job's identity fails at `mkdir`, as it would on a root-squashed export the job cannot write.
- `backup-prometheusrule.yaml` (step 4): `WolfStateBackupFailed` (warning, 5m) fires for a failed Job owned by the CronJob, including manual `kubectl create job --from=cronjob/...` runs, that started after the last successful run, so it clears once a later run succeeds; `WolfStateBackupStale` (warning, 15m) fires when the last success is older than 48 hours, or when the CronJob is older than 48 hours with no success yet (the `vault-backup` pattern). Both metrics exist in the running kube-state-metrics (checked on 2026-11-29). The chart's generic `KubeJobFailed` also fires for a failed Job and stays until the Job is deleted.
- Alertmanager routes on `severity` (plans 0020 and 0022: `severity =~ "warning|critical"` to `kagent-sre`, then the default receivers including `homelab-telegram`), not on namespace, so `wolf` needs no route change. The config is in Vault and was not read here.
- Validation: `kustomize build clusters/titania/apps/wolf | kubectl apply --dry-run=server -f -` passed.

Before merging (step 1): create the dataset and export `/mnt/main/k8s/wolf-backup` restricted to the node subnet, with snapshots. The job's identity on the export (root squashed to `nobody`, or a Maproot/Mapall user) must be able to write the dataset root; keep the dataset root at mode 0700 because `state/` keeps the source modes and `cfg/key.pem` must not be readable by others. Until the export exists the pod stays in `ContainerCreating` with a mount error and the Job hits its deadline.

After merging: run once by hand (`kubectl create job -n wolf --from=cronjob/wolf-state-backup wolf-state-backup-first`) for the step 2 gate (about 6 GB, minutes, Wolf keeps running), and break one run on purpose (for example a read-only export) for the step 4 gate.
