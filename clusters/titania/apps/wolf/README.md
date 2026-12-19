# Wolf

Wolf (Games on Whales) streams games from the B60 to Moonlight clients at `192.168.1.184`. It is a GPU portal entry: it runs only while the portal has the B60 on Wolf. See [ADR 0010](../../../../adrs/0010-wolf-game-streaming-b60.md).

## The app list is in Git

`config/apps.toml` holds Wolf's profiles and apps ([plan 0034](../../../../plans/0034-wolf-config-in-git.md)). On every pod start the `wolf-config` init container runs `config/merge.py`, which replaces the `profiles` key of `/etc/wolf/cfg/config.toml` on the `wolf-state` PVC with the seed's. Every other key is written back byte for byte: `paired_clients`, `uuid`, `hostname`, `config_version`, `gstreamer`, and any key a newer Wolf adds. If `config.toml` does not exist yet, the script leaves it for Wolf to create with its defaults, and the seed is merged on the next start.

Apps added or changed through Wolf UI or Wolf's API last only until the next restart, which can be the next GPU portal switch. Make the change in Git instead.

The seed may contain only `[[profiles]]`; the script refuses anything else, so pairing data cannot end up in Git. Never put `[[paired_clients]]`, `key.pem` or `cert.pem` in this directory, and never print them while debugging.

### Add or change an app

1. Copy an existing `[[profiles.apps]]` block in `config/apps.toml` under the right profile (`user` for Moonlight clients, `moonlight-profile-id` for Wolf UI's own list). Upstream app definitions are in the [Games on Whales app docs](https://games-on-whales.github.io/wildlife/).
2. Pin the image as `repo:tag@sha256:digest`, for example with `docker buildx imagetools inspect ghcr.io/games-on-whales/<app>:fedora`. Keep single quotes: the Renovate custom manager matches `image = '<repo>:<tag>@sha256:<digest>'`. Wolf passes the string to Docker unchanged; Docker accepts tag plus digest.
3. Keep multi-line `base_create_json = '''...'''` values as literal strings.
4. Run the tests and the build:

   ```bash
   cd clusters/titania/apps/wolf/config && python3 -m unittest merge_test
   kustomize build clusters/titania/apps/wolf | kubectl apply --dry-run=client -f -
   ```

5. Merge. The ConfigMap hash changes, so Flux rolls the Wolf pod, which ends any running session. The init container log lists the profiles and app titles it wrote (`kubectl -n wolf logs deploy/wolf -c wolf-config`).

Mounts in an app's `mounts` are paths inside the dind sidecar. Only paths mounted at the same location in both the `wolf` and `dind` containers (`/etc/wolf`, `/run/user/wolf`, `/mnt/downloads`) work as bind mounts; a plain name such as `lutris:` is a Docker named volume in the sidecar's `/var/lib/docker`.

Lutris sees the TrueNAS folder `truenas.cosmos.cboxlab.com:/mnt/main/downloads` read-write at `/downloads`. It is an NFS volume on the pod, so the export must exist and allow titania-gpu before the pod starts; if it is missing or TrueNAS is down, the pod stays in `ContainerCreating`. Files are written as the app user (`retro`, uid 1000), so the dataset must let that uid write.

## Operating sessions and Lutris

Two agent skills hold the procedures: [`operate-wolf-session`](../../../../.agents/skills/operate-wolf-session/SKILL.md) (reaching a live session's container, hidden windows, progress checks, what ends a session) with its `scripts/wolf-exec` helper, and [`manage-lutris-games`](../../../../.agents/skills/manage-lutris-games/SKILL.md) (installs, prefixes, crash triage, artwork, uninstalls). Facts worth knowing without them:

- The stream resolution is whatever the Moonlight client asks for. Wolf passes it to the app as `GAMESCOPE_WIDTH`/`HEIGHT`/`REFRESH`, so a game cannot offer more. Change it in Moonlight on that device and restart the app.
- Lutris's D3D Extras (on by default) replaces Wine's DirectX helper DLLs with symlinks that fail to load under Proton; games then exit within seconds with "did it crash?". Set `wine: d3d_extras: false` for the game.
- Lutris's "Add Game" form can drop the Wine prefix, and umu then installs into the shared `~/Games/umu/umu-default`. Check that the entry's yml has a `prefix:` line.
- The app containers cannot loop-mount disc images. Extract them into the downloads share first.

## Pairing a new device

Add the host in Moonlight (`192.168.1.184` on the LAN, `wolf` over the tailnet) and start pairing. Moonlight shows a 4-digit PIN. Open the GPU portal (`gpu.cosmos.cboxlab.com`): while Wolf is active, a "Moonlight pairing" card at the top lists each waiting device by IP, LAN or Tailscale. Type the PIN next to it and choose Pair; Moonlight then shows whether pairing worked. A wrong PIN makes Moonlight fail the pairing; start again.

The `pairing` sidecar (`pairing/pair_bridge.py`) forwards only Wolf's `pair/pending` and `pair/client` API calls. It hands the portal a hash of each pair secret, never the secret, and listens on the pod IP only, behind the `wolf-pairing` ClusterIP Service and a network policy that admits only the portal. Pairings live in `config.toml` on `wolf-state`, so each device pairs once. The PIN link in Wolf's log still works as a fallback. Logs: `kubectl -n wolf logs deploy/wolf -c pairing`.

## Waking and idle switch-back

[Plan 0035](../../../../plans/0035-gpu-quick-switch.md). In Moonlight, pick the offline Wolf host and choose "Wake PC". The `wolf-waker` pod in `gpu-portal` hears the magic packet for `WOLF_INTERNAL_MAC` on udp/9 (Moonlight TV on webOS and Tizen sends only there) and udp/47009 and switches the B60 to Wolf, but only away from an LLM entry. Wolf is up about a minute later. If you change `WOLF_INTERNAL_MAC`, change `WAKE_MAC` in `../gpu-portal/waker.yaml` too, and have clients fetch the host once while it is online.

The `idle-watcher` sidecar switches back to the previous entry after 30 minutes with less than 32 KiB/s on the pod network. Quit the app in Moonlight or leave it: either way the GPU goes back. A game left running is killed without saving. Streams over the tailnet (plan 0037) leave `eth0` as WireGuard traffic and count as activity; Tailscale's own keepalives stay far below the threshold. Wake-on-LAN works only on the LAN, so a remote player cannot wake Wolf. Wolf removes an app container only when the app exits while Wolf is running, so a switch-back with a game open leaves a stopped container on the `wolf-docker` volume; a `postStart` hook on `dind` prunes stopped containers older than 24 hours at the next start (images and named volumes stay). Logs: `kubectl -n wolf logs deploy/wolf -c idle-watcher` and `kubectl -n gpu-portal logs deploy/wolf-waker`.

## Steam

Steam and Lutris run under Gamescope, the other apps under Sway. Under Sway, Big Picture covered the screen and the EA app's login window opened behind it, so Mass Effect stayed at "authenticating" (PR 704). Lutris had the same problem: its full-screen gamepad UI took the screen back and hid installers and launchers. The Lutris image picks Gamescope by itself when the gamepad UI is on and `RUN_SWAY` is not set. Gamescope shows one window at a time, so the desktop Lutris window and installer dialogs open full screen, and there is no terminal in the stream; use `kubectl exec` through the `dind` container instead.

Every session is a new container, so by default the hostname (which Wine reports as the Windows computer name) and the MAC address change each time, and the EA app asked to sign in every session. The Steam entry therefore sets `Hostname` to `wolf-steam` (PR 701) and the MAC `02:57:6f:6c:66:01` on the `bridge` endpoint (PR 709). With both, the sign-in is kept between sessions (verified 2026-12-05). The hostname alone was not enough. Check a session with `docker inspect` in the `dind` container.

Consequences: never run two Steam sessions at once, because they would share one home, hostname and MAC; share one through a Wolf UI lobby. Copying the Steam entry for another profile needs its own MAC. The MAC is set per network because Docker 29 ignores the container-wide field from API 1.52; if a Wolf update changes the network or API version, recheck it. `/etc/machine-id` comes from the Steam image, so an image update could still ask for one more EA sign-in.

The Steam device in the Steam account is still listed under the first container's name, `2f855a5db50e`; it is this Wolf host.

## Images and Renovate

Renovate's custom manager (`renovate.json`, `customManagers`) reads the image pins in `config/*.toml` and opens one grouped "wolf apps" PR on Monday mornings when a rolling tag (`fedora`, `main`) moves. It is never automerged. The dind sidecar pulls the new digest the next time the app starts.

`config/vendor/tomlkit/` is tomlkit 0.15.3 (MIT), copied from the PyPI wheel (sha256 `a83ce6de3b648e68dd9b50aabadad749ba823eb58b1d026f3c0a283c4767a9c1`) so the init container needs no network. Renovate does not track it; update it by replacing the directory with a newer wheel's `tomlkit/` package and rerunning the tests.

## Rollback

Revert the change in Git; Wolf keeps the last merged `config.toml`, which is valid. If the init container fails, Wolf does not start and `config.toml` is unchanged; read the `wolf-config` log, which never prints file contents.

## Monitoring

Plan 0038. Grafana dashboard **Wolf and B60** (`uid: wolf-b60`, `clusters/titania/infra/monitoring/dashboards/wolf.json`):

- **GPU mode:** which entry held the B60 and when.
- **Streaming:** bitrate out of the pod by interface (`tailscale0` is remote play), Tailscale path (`direct_*` or `derp`), sessions and app launches per hour from the logs, and frames sent without FEC. Many FEC skips mean the Moonlight bitrate is high for the link; lower it if a remote stream shows artifacts.
- **B60:** power, temperature, fan, engine busy (`vcs` is video encode) and VRAM by process, from `gpu-stats` `/metrics`; titania-gpu root disk.
- **Containers:** CPU and memory against the dind limit, restarts and OOM kills, and the Wolf event log without pairing PIN lines.

Alerts (`clusters/titania/infra/monitoring/wolf-prometheusrule.yaml`) stay quiet while Wolf is scaled to 0:

| Alert | Severity | Meaning and first step |
|---|---|---|
| `WolfContainerRestarted` | warning | A container restarted; a dind restart ends every game. Read its `--previous` log. |
| `TitaniaGpuOOMKill` | warning | The kernel killed a process for memory on the node. While Wolf runs this is usually the game: games run outside the pod and have no memory limit (ADR 0010). |
| `WolfNotReady` | warning | Wolf was switched on but no replica is available after 10 min. Check pod events and the portal. |
| `WolfStreamRelayed` | info | A remote stream goes through DERP: works, with more latency. Telegram only, no kagent session. |
| `B60Hot` | warning | Package above 90 °C for 10 min (provisional threshold). Check the fan and host airflow. |
| `TitaniaGpuDiskFilling` | warning | Root disk above 85 %. Uninstall a finished game from Steam inside Wolf. |

Logs: Loki `{namespace="wolf", container="wolf"}` (7 days). Wolf logs pairing PIN URLs; never paste those lines anywhere.

