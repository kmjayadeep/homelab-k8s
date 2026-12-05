# ADR 0010: Stream games from the B60 with Wolf as a GPU portal entry

- Status: Accepted 2026-11-29 (trial completed under plan 0032)
- Date: 2026-11-15
- Related plan: [0032 Wolf game streaming](../plans/0032-wolf-game-streaming.md)
- Amends: [ADR 0009](0009-gpu-portal-runtime-selection.md) (the catalog gains a workload that is neither an LLM nor ComfyUI, with privileged containers and a LoadBalancer Service)

## Context

The operator streams games from a desktop to a TV with Sunshine and Moonlight, and wants the same from `titania-gpu` so the desktop does not have to be on. The node is a headless VM with one Intel Arc Pro B60, 8 vCPUs and about 20 GiB allocatable memory. The B60 is time-shared through the GPU portal ([ADR 0009](0009-gpu-portal-runtime-selection.md)), and `gpu.intel.com/xe` is 1.

Observed on 2026-11-15: MetalLB serves `192.168.1.180-199` and only `.183` (ingress-nginx) is assigned; the node runs Ubuntu 26.04 with kernel 7.0 and k3s on containerd, with no Docker daemon.

Also observed that day from sysfs: `renderD128` is the B60 under `xe`, and `uinput` is registered. The `uhid` module was not loaded.

Assumed, not yet checked: `/dev/uhid` becomes available when Wolf opens it, and the B60 encodes and runs games acceptably under the `xe` driver. Plan 0032 checks these.

Sunshine captures an existing desktop, and this node has no display and no desktop session.

## Decision

- Run [Wolf](https://games-on-whales.github.io/wolf/stable/) (Games on Whales) in `clusters/titania/apps/wolf/`. Wolf speaks the Moonlight protocol and renders each session on a virtual display of its own, so no monitor or dummy plug is needed.
- Wolf starts every app (Steam, Wolf UI and others) as a container through a Docker socket. The pod carries a Docker-in-Docker sidecar for this. The sidecar listens on a Unix socket only and lives in the pod network namespace.
- Both containers are privileged. Wolf needs `/dev/uinput`, `/dev/uhid`, the host `/dev` and `/run/udev` for virtual input devices; Docker-in-Docker needs it to run at all.
- The pod requests `gpu.intel.com/xe: 1` so the scheduler keeps it apart from the LLMs and ComfyUI. `-shared-dev-num` stays 1.
- Wolf is a GPU portal catalog entry with `WOLF_REPLICAS` in a `gpu-active` ConfigMap in its namespace, like ComfyUI. The portal treats a `metrics` endpoint as optional, because Wolf has none.
- A MetalLB LoadBalancer Service at `192.168.1.184` exposes the six GameStream ports. A NetworkPolicy admits only those ports to the pod.
- State lives on two `local-path` PVCs: `/etc/wolf` (config, pairing, app homes and game library) and the sidecar's `/var/lib/docker` (app images).
- This is a trial. Plan 0032 decides whether the entry stays.

## Alternatives considered

- **Sunshine in a pod.** Needs a desktop session and a display to capture, so it would need a headless X server or compositor built into a custom image, or a dummy plug on the passed-through card. Rejected in favour of the tool built for headless hosts.
- **`hostNetwork` for the pod.** Upstream's own example, and it avoids the LoadBalancer. Rejected because the Docker daemon would then create its bridge and iptables rules in the node's network namespace, next to Cilium.
- **Mounting a node Docker socket.** There is none on k3s, and installing Docker on the node would put a second runtime outside GitOps. Rejected.
- **Device access without `privileged`.** Upstream documents only privileged operation for nested setups, and the Intel plugin injects DRM nodes only. Not attempted for the trial; revisit if the entry stays.
- **Keep streaming from the desktop only.** Its GPU is much faster and it already works. This remains the better choice for demanding games; Wolf covers the case where the desktop is off or busy.

## Consequences

- While Wolf owns the GPU, no local LLM and no ComfyUI run: `qwen-intel` and `sensitive` are down, and `local-first` falls back to DeepSeek, as in [ADR 0008](0008-comfyui-b60-timeshare.md). Do not start an autoresearch session in this state.
- Switching away from Wolf kills a running game without saving.
- Two privileged containers run on `titania-gpu`. A compromise of Wolf, of an app container or of a game is a compromise of that node. The NetworkPolicy, the absent ServiceAccount token and LAN-only reachability limit exposure; they do not contain a compromised pod.
- Wolf's HTTP port serves the pairing page without authentication. Anyone on the LAN who has the pairing URL secret from the pod log and a PIN prompt can pair. Paired clients control whatever app they start.
- App images (`ghcr.io/games-on-whales/*`) are pulled by the sidecar at runtime from rolling tags. They are not pinned in Git and Renovate does not see them ([plan 0034](../plans/0034-wolf-config-in-git.md) would change that). Update 2026-11-29, effective once plan 0034 is rolled out: the app list (profiles, apps, images pinned as `tag@sha256:digest`) is in Git at `clusters/titania/apps/wolf/config/apps.toml` and an init container merges it into `config.toml` at every start, keeping pairings and every other key. Apps added through Wolf UI or its API last only until the next restart; add them in Git ([README](../clusters/titania/apps/wolf/README.md)). Renovate updates the app digests in one weekly PR, without automerge. The Wolf image itself has rolling tags only and is pinned as `stable@sha256:...`; Renovate follows that digest (correction 2026-11-29: the earlier text implied it did not), on Monday mornings and without automerge.
- Since [plan 0035](../plans/0035-gpu-quick-switch.md) steps 4 and 4b (2026-12-05), Wolf starts and stops itself. Moonlight's "Wake PC" on the offline host switches the B60 from an LLM to Wolf (never from ComfyUI); anyone on the LAN can send that packet, so anyone on the LAN can stop the local LLM for up to 30 minutes. After 30 minutes with under 32 KiB/s on the pod's network, the `idle-watcher` sidecar switches back to the previous entry. That ends a session that is paused, left in a menu with the client asleep, or abandoned, and its game is killed without saving, as with any switch. A client that stays connected, even in Wolf UI, or a running download keeps Wolf up.
- Games have no memory limit. The dind daemon sees the host cgroup tree, so Steam and the games run in the host's `/docker` cgroup, outside the sidecar's 14Gi limit and outside Kubernetes' accounting (found 2026-12-05 in [plan 0038](../plans/0038-wolf-observability.md): 11.9 GB in that cgroup while the pod accounted for under 1 GB). This is accepted: titania-gpu runs either Wolf or an LLM, never both, and some games need most of the node's memory. The risk is a game exhausting host memory, which has taken this node down before through VRAM spill ([ADR 0004](0004-llamacpp-sycl-b60-behind-litellm.md)); the `TitaniaGpuOOMKill` alert and the dashboard's node-vs-pods memory panel show it.
- Each app session is a new container with, by default, a new hostname and MAC. Launchers that bind a login to the machine ask to sign in every session. Steam therefore has a fixed hostname and MAC and runs under Gamescope, so the EA app's login window is visible and its sign-in is kept (2026-12-05; see the [README](../clusters/titania/apps/wolf/README.md#steam)). As a result, only one Steam session can run at a time.
- The `wolf` namespace is not annotated `prune: disabled`, following ComfyUI. Removing the app from Git deletes both PVCs, including the game library.
- Game performance, encode latency and controller input through the nested setup are unmeasured.

## Implementation status

Live since 2026-11-15 and accepted on 2026-11-29 after the trial in [plan 0032](../plans/0032-wolf-game-streaming.md). Wolf runs when the GPU portal selects it (`WOLF_REPLICAS` in the `gpu-active` ConfigMap in `wolf`).

On 2026-11-29 the Service was found reachable only through the master: no MetalLB speaker tolerated `workload=ai` on `titania-gpu`, and the master answered ARP for `192.168.1.184` through kube-proxy IPVS and SNATed the traffic. Wolf saw every client as `10.42.0.97` and mixed up session keys. Fixed by the speaker toleration (`clusters/titania/infra/metallb/kustomization.yaml`) and `ipvs-strict-arp=true` on the master (separate repository: `homelab-iac/cosmos/ansible-k3s`, PR 165). Clients are now seen with their LAN addresses.
