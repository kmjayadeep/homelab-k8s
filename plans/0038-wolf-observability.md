# Plan 0038: See how Wolf and the B60 are doing

- Status: In progress
- Owner: operator
- Related ADR: [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md); related plans [0035](0035-gpu-quick-switch.md) (idle switch-back), [0037](0037-wolf-remote-play.md) (Tailscale)

## Goal and scope

Today the only way to tell how Wolf is doing is `kubectl logs` and asking whoever is playing. Questions that have no answer yet:

- Is someone streaming right now, at what bitrate, and over the LAN or Tailscale?
- Is a remote stream going direct or through a DERP relay?
- How hot and how busy is the B60, and how much VRAM does the game take?
- Did a game run out of memory, did a container restart, is the node disk filling?
- When was the GPU in gaming mode, and for how long?

Change: one Grafana dashboard, GPU metrics in Prometheus, Tailscale client metrics, and a few alerts. Each step is its own PR and useful on its own.

Out of scope:

- **An exporter for Wolf's API.** `GET /api/v1/sessions` does not show streaming (sessions stay until their app stops), and session objects contain the stream AES keys (finding in [plan 0035](0035-gpu-quick-switch.md), PR #696). Nothing should read them for metrics.
- **Client-side stream quality** (frame drops, decode latency, packet loss). Only Moonlight knows these; use its statistics overlay.
- **Which game is running.** Wolf logs only the app container (`WolfSteam_…`), not the Steam title.
- **Alerts from Loki.** The Loki ruler has its API enabled but no Alertmanager URL and no rules; wiring it up is a separate change.

## Starting state and prerequisites

Verified on 2026-12-05:

- **Prometheus already has the Wolf pod's network traffic** from cAdvisor: `container_network_transmit_bytes_total{namespace="wolf"}` with `interface` `eth0` and `tailscale0`. All containers share the pod network namespace, so this is the stream. `tailscale0` carries the inner (decrypted) tailnet traffic; the same stream also appears on `eth0` as WireGuard.
- **kube-state-metrics** covers the Wolf Deployment, container restarts and last-terminated reasons. The GPU portal switches by scaling Deployments, so `kube_deployment_status_replicas_available` shows which entry held the B60.
- **No GPU metrics in Prometheus.** `gpu-stats` (DaemonSet in `gpu-portal`, port 9400) serves VRAM per process, power, package temperature and fan as JSON for the portal only. Its NetworkPolicy admits only the portal pod.
- **Wolf logs are in Loki** (7-day retention). Useful lines, counted over 6 days: `[LOBBY] Session … joining lobby` (26) and `leaving lobby` (25), `Moonlight stream … over` (19), `[DOCKER] Starting container: /WolfSteam_…` and `Stopped container`, `Creating Xbox joypad`, `Using h265 encoder: va`. Also 565 `Size of frame too large … skipping FEC` warnings: at the current bitrate some frames go out without forward error correction, so a lossy link shows artifacts instead of recovering.
- **Wolf logs contain pairing PIN lines** (`Insert pin at …`). Any log panel must filter them out.
- **Tailscale sidecar** is `tailscale/tailscale:v1.106.4`. Since 1.78 the container serves client metrics when `TS_ENABLE_METRICS=true`, on `TS_LOCAL_ADDR_PORT` (default `[::]:9002`, every interface). Throughput counters (`tailscaled_outbound_bytes_total` and others) carry a `path` label: `direct_ipv4`, `direct_ipv6`, `derp`, `peer_relay_*`.
- **Prometheus selectors:** `serviceMonitorSelector: {}` and `ruleSelector: {}` pick up every ServiceMonitor and PrometheusRule. PodMonitors are not selected the same way, so this plan uses ServiceMonitors. Dashboards are ConfigMaps labelled `grafana_dashboard: "1"`, as `llama-cpp-grafana-dashboard.yaml` does.
- The Wolf Service is the MetalLB LoadBalancer on `192.168.1.184`. A metrics port must not be added to it.

Not verified:

- Whether the xe driver's fdinfo on this kernel exposes `drm-cycles-<engine>` and `drm-total-cycles-<engine>`. If it does, engine busy time (render, video encode) can be computed per process; check on the node before step 2.
- The B60's normal package temperature under a game, needed to set the alert threshold in step 4.

Approvals: merging each PR. Only step 3 changes the Wolf pod (sidecar env), so merging it ends any running session; the others add ConfigMaps, rules or a gpu-stats change.

Expected cost (measured against Prometheus on 2026-12-05: 86k head series, 2.7k samples/s, 3 h local retention with Thanos for the long term): under 150 new series and about 5 samples/s, roughly 0.2 % more, or some 20 MB a month in object storage. No new pods; `gpu-stats` keeps its 100m/64Mi limit. The Tailscale series exist only while Wolf runs. Each alert that fires starts a kagent session, so WolfStreamRelayed (info) should be routed so it does not.

## Steps and gates

1. **Dashboard from data we already have.** A `Wolf and B60` ConfigMap dashboard next to the llama-cpp one in `clusters/titania/infra/monitoring/`:
   - **GPU mode timeline:** which of Wolf, Ornith, Swift and ComfyUI had replicas available.
   - **Stream bitrate:** `rate(container_network_transmit_bytes_total{namespace="wolf"}[1m]) * 8` by interface (`tailscale0` = remote; `eth0` = LAN plus remote).
   - **dind and wolf CPU and memory against limits** (dind 14 GiB), restarts and OOM kills.
   - **titania-gpu root filesystem.**
   - **Loki panels:** sessions joined per hour, app launches by container prefix, FEC-skip warnings per minute. Every query excludes `Insert pin at`.

   Gate: the dashboard shows a real session, LAN and phone over Tailscale, with bitrate on the right interface.

2. **GPU metrics in Prometheus.** Add `/metrics` to `gpu_stats.py` next to the JSON (same cache, no new privileges):
   - `b60_vram_used_bytes`, `b60_vram_total_bytes`, `b60_process_vram_bytes{process}` (process `comm`, a short bounded list)
   - `b60_energy_joules_total` (counter, so Prometheus computes power), `b60_temperature_celsius`, `b60_fan_rpm`
   - if the node check under *Not verified* finds the cycle counters, `b60_engine_busy_seconds_total{engine}`

   A ServiceMonitor for the `gpu-stats` Service and a NetworkPolicy rule admitting Prometheus on 9400. The dashboard gets GPU panels; the LLM entries benefit too.

   Gate: series in Prometheus; values match the portal page; unit tests for the text output.

3. **Tailscale client metrics.** On the sidecar: `TS_ENABLE_METRICS=true` and `TS_LOCAL_ADDR_PORT=$(POD_IP):9002` from the downward API, so the endpoint is not on `tailscale0`, where friends with a shared device could reach it. A separate ClusterIP Service `wolf-metrics` on 9002, a ServiceMonitor, and a Wolf NetworkPolicy rule admitting Prometheus on 9002. Dashboard panel: tailnet bytes by `path`.

   Gate: during a remote stream `path="direct_*"` grows; from a tailnet device `wolf:9002` is refused.

4. **Alerts.** A PrometheusRule `wolf` in `clusters/titania/apps/wolf/`. Wolf is off most of the time, so every rule must be quiet when it is scaled to 0:
   - **WolfContainerRestarted** (warning): any Wolf-pod container restarted in 15 min.
   - **WolfOOMKilled** (warning): last-terminated reason `OOMKilled` (a game exceeded the dind limit).
   - **WolfNotReady** (warning): Wolf desired 1, available 0 for 10 min (a switch that did not finish).
   - **WolfStreamRelayed** (info): over 1 MB/s on `path="derp"` for 5 min. Remote play works but with higher latency; usually a NAT problem on the remote side.
   - **B60Hot** (warning): package temperature above the threshold from step 2's observation for 10 min.
   - **TitaniaGpuDiskFilling** (warning): root filesystem above 85 %. Games are 20–110 GB each.

   Route through the existing Alertmanager config. Watch kagent's session count for a week after, in case a rule is noisy.

   Gate: each rule's expression returns nothing while healthy and while Wolf is off; WolfNotReady fires in a test by scaling Wolf to 1 with the GPU held by an LLM (then switch back).

5. **Docs.** A "Monitoring" section in the Wolf README (dashboard, what each alert means, where the logs are), the plan log, and the plans index.

Optional, after PR #696 merges: the idle watcher could expose its idle timer as a metric, so the dashboard shows when Wolf will switch back.

## Validation and rollback

- Every PR: `kustomize build` and client dry-run for the touched apps; `python3 -m unittest` for `gpu_stats` changes.
- After each merge: the gate above, by looking at the dashboard and Prometheus targets.
- Rollback: revert the PR. Nothing here stores data outside Prometheus and Loki, and no step changes how Wolf streams.

## Outcome

In progress. Log:

- 2026-12-05: plan merged (#700).
- 2026-12-05: steps 1–5 opened as PRs, not merged: #705 dashboard (includes the GPU and Tailscale panels, so three PRs don't edit the same JSON), #702 `gpu-stats` `/metrics` with ServiceMonitor, #703 Tailscale metrics on the pod IP with `wolf-metrics` Service, and the alerts and docs PR. Every dashboard query and alert expression was run against live Prometheus and Loki; the alerts return nothing while healthy.
- Findings: titania-gpu runs kernel 7.0, so xe should report `drm-cycles-*`; no GPU client was open, so engine series are unconfirmed until a session. `dind` and `tailscale` are native sidecars and appear in kube-state-metrics as init containers. A game killed for memory inside dind usually does not restart the container, so `WolfOOMKill` uses cAdvisor's `container_oom_events_total`. Alertmanager routes `info` to Telegram only, so `WolfStreamRelayed` does not start a kagent session.
- 2026-12-05: #702, #705, #706 merged and reconciled; #703 held during a live LAN stream (about 20 Mbit/s), merged once Wolf was idle. Verified: Grafana loaded `wolf.json`; the six rules are healthy and inactive; `gpu-stats` target up with temperature, fan and power (14–30 W, matching the portal); `wolf-metrics` target up with all five `path` series; port 9002 refused from a tailnet device while 47989 answers.
- 2026-12-05: during that stream `b60_drm_clients` was 0. containerd's default AppArmor profile let `gpu-stats` read fds only of same-profile processes, so gamescope, Xwayland, Steam and the game (unconfined, under dind) were invisible, and always had been on the portal too. Fixed by running `gpu-stats` unconfined (#707), a deliberate trade-off recorded in `gpu-stats.yaml`. After the fix only `pause` and host daemons stay unreadable.
- 2026-12-05, live session: engine series work (`vcs` 14 %, `vecs` 10 %, `rcs` 3 %), 6 GPU clients, Wolf encoder 618 MB and Wolf UI 283 MB VRAM, 52 °C, about 47 W, 36 Mbit/s on `eth0`. Dashboard bitrate and CPU panels were empty with `[1m]` at the 30 s kubelet interval; now `$__rate_interval` (#710).
- 2026-12-05: Steam and the games run in the host's `/docker` cgroup (dind sees the host cgroup tree), outside the dind limit and the pod's accounting: 11.9 GB there, under 1 GB in the pod. The operator accepted this (the node runs Wolf or an LLM, never both, and games may need the memory); recorded in ADR 0010. `WolfOOMKill` replaced by node-wide `TitaniaGpuOOMKill` (`node_vmstat_oom_kill`); #710 adds a node-vs-pods memory panel.
- Open: the Tailscale `path` split during a remote session; whether the game's own processes show VRAM (during the first session only Wolf's encoder and Wolf UI did; the Proton game runs under the `unpriv_bwrap` profile); the `B60Hot` threshold from a heavier game (provisional 90 °C, first session peaked at 52 °C).
