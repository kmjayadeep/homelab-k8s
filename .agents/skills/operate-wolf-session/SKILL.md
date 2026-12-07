---
name: operate-wolf-session
description: Inspect and control a live Wolf (Games on Whales) streaming session on the B60 - find the per-session app container inside the dind sidecar, get a shell as the app user, list and raise hidden or untitled windows under Sway or Gamescope, tell a slow installer from a stuck one, explain stream resolution, and avoid the things that end a session (idle switch-back, config merges). Use when a Moonlight user says a window is missing, the screen is black or stuck, asks whether something is still running, needs files edited in the session, or asks why a resolution is capped.
---

# Operate a live Wolf session

## Scope and safety

Resolve paths from the repository root. Read `AGENTS.md` and `clusters/titania/apps/wolf/README.md` first; this skill covers the live session, the README covers configuration and the app list. Game library work inside Lutris (installs, prefixes, crashes, artwork, uninstalls) is in [manage-lutris-games](../manage-lutris-games/SKILL.md).

- Never print container environments (`docker inspect` without a filter, `/proc/*/environ`, `env`), pairing data under `/etc/wolf/cfg`, or unfiltered logs. Select the fields you need, for example `docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' <c> | grep '^GAMESCOPE_'`.
- Window and focus changes (`swaymsg focus`, `floating`, `fullscreen`, workspace moves) are harmless and revert when the session ends; make them when the user asks for a hidden window.
- Killing processes in the session, deleting files, and merging anything that restarts the Wolf pod need explicit approval. Say what will be lost: a game or installer killed mid-run loses its progress.
- Pin the titania kube context when the shared kubeconfig has others (`KUBECTL="kubectl --context <titania>"`).

## How a session is laid out

| Thing | Where |
| --- | --- |
| Wolf pod | `wolf/deploy/wolf`, containers `wolf`, `dind`, `idle-watcher`, `wolf-config` (init) |
| Docker API for app containers | `unix:///run/dind/docker.sock` inside `dind` (not the default socket) |
| App container | one per session, named `<name>_<uuid>` from `name = '...'` in `config/apps.toml` (for example `WolfLutris_…`, `Wolf-UI_…`); the name changes every session |
| App user | `retro`, uid 1000, home `/home/retro` on the `wolf-state` PVC (per paired client and app, persists) |
| Compositor sockets | Sway: `SWAYSOCK=/run/user/wolf/sway.socket`; X11 via Xwayland `DISPLAY=:0`; `XDG_RUNTIME_DIR=/run/user/wolf` |
| Shared paths | `/etc/wolf`, `/run/user/wolf`, `/mnt/downloads` exist at the same path in `wolf` and `dind`; app `mounts` can only bind those |

Steam and Lutris run under **Gamescope**; the other apps under **Sway** (see the README for why). Gamescope shows one window at a time and has no terminal; Sway is a tiling desktop where a full-screen window hides new ones.

## Helper: `scripts/wolf-exec`

`scripts/wolf-exec` (next to this file) does the three hops (kubectl → dind → docker exec) and passes arguments unchanged, so no nested quoting is needed. It runs as uid 1000 with `DISPLAY`, `SWAYSOCK` and `XDG_RUNTIME_DIR` set, and forwards stdin.

```bash
S=.agents/skills/operate-wolf-session/scripts/wolf-exec
$S --list                                   # running app containers
$S -- ps -eo etime,time,pcpu,args --sort=-pcpu        # default app prefix: WolfLutris
$S --app WolfSteam -- sh -c 'ls ~/.local/share'       # another app
$S --windows                                # windows, including untitled ones
$S --tty -- bash                            # interactive shell (needs a terminal)
$S --detach -- sh -c 'long-running cmd > /tmp/x.log 2>&1'   # start in background
$S -- sh -c 'cat > /home/retro/file' < local-file     # copy a file in
$S --root -- ...                            # as root, only when needed
```

Exit code 3 means the Wolf pod is not running; 4 means no container for that app (the user has not started it, or quit it).

Give the user the same command when they want to do it themselves, or the raw form:

```bash
kubectl -n wolf exec -it deploy/wolf -c dind -- sh -c \
  'export DOCKER_HOST=unix:///run/dind/docker.sock; docker exec -it -u retro $(docker ps -qf name=WolfLutris) bash'
```

## 1. Is Wolf up at all?

Wolf is a GPU portal entry: the Deployment is at 0 replicas whenever the B60 belongs to an LLM. `kubectl -n wolf get deploy wolf` shows it. The user wakes it from Moonlight ("Wake PC") on the LAN; it is up about a minute later. A session that existed earlier may be gone because the idle watcher switched back; check `kubectl -n wolf logs deploy/wolf -c idle-watcher --since=2h | tail`.

## 2. "Nothing is showing" / "the window disappeared"

First prove whether the program is alive, then find its window.

1. Processes: `$S -- ps -eo pid,etime,time,pcpu,stat,args --sort=-pcpu | head -25`. Wine programs appear as `C:\...\x.exe`; installers often run a child such as `setup.tmp` and helper unpackers. Rising `TIME` means it is working.
2. Windows: `$S --windows`.
   - **Untitled windows are common** (installer dialogs). Match by class or PID, never by title alone.
   - Under Sway, if X11 windows seem missing from the tree, cross-check `$S -- xprop -root _NET_CLIENT_LIST`. An empty client list with the process still running means the program hid or minimised its window (some installers do this during long unpacks).
3. Raise it (Sway):

   ```bash
   $S -- swaymsg '[app_id=<fullscreen-app>] fullscreen disable'
   $S -- swaymsg '[class=<class>] floating enable, move position center, focus'
   ```

   A full-screen launcher UI may re-enter full screen and steal focus within seconds. Move the window to its own workspace instead:

   ```bash
   $S -- swaymsg '[class=<class>] move container to workspace 2'
   $S -- swaymsg 'workspace 2'
   ```

   For the rest of the session, a runtime rule catches new Wine windows: `$S -- swaymsg 'for_window [class=".+"] floating enable, move position center'`. Runtime rules and `~/.config/sway/config` edits do not persist: the image copies `/cfg/sway/config` over the home copy at every start. A lasting fix belongs in `config/apps.toml` (compositor choice) and goes through a PR.
4. Keystrokes from the stream can trigger Sway bindings (for example `$mod+Return` opens a terminal that takes focus). If a window "vanished after pressing a key", look for a new terminal window first.
5. When done, send the user back: `swaymsg 'workspace main'` (the launcher UI lives there), or tell them to quit and restart the app in Moonlight.

Under Gamescope there is nothing to raise: it shows the newest focusable window. If the screen is black, the program is starting, hung, or has crashed; check processes and the app's logs.

## 3. "Is it stuck?" (long installs and unpacks)

Measure, do not guess:

```bash
$S -- du -sm <target-dir>; sleep 30; $S -- du -sm <target-dir>          # MB written per interval
$S -- sh -c 'find <target-dir> -type f -mmin -1 -printf "%TT %s %p\n" | sort | tail -3'   # what is being written now
$S -- sh -c 'ps -eo etime,time,pcpu,args | grep -i -E "setup|unpack|\.exe" | grep -v grep'
```

Growing size or CPU time means progress; report the rate and what has been written. Installers that unpack compressed archives can run for an hour or more with no visible window and slow down near the end (verification, temp-file cleanup). It is finished when the unpack helpers exit and the installer shows its final dialog (raise it as in section 2).

## 4. Things that end a session

- **Idle switch-back:** after 30 minutes below 32 KiB/s on the pod network the GPU goes back to the previous entry and the running app is killed without saving. The Moonlight stream itself is the activity; NFS reads go through the node, not the pod network, so a long install with the stream closed will be killed. Tell users to keep the stream open during long jobs.
- **Config merges:** any change to the `wolf-config` ConfigMap (`config/apps.toml`, `merge.py`) or the Deployment rolls the pod (`Recreate`). Do not merge while the user has an install or game running; tell them first.
- **Quitting the app in Moonlight** removes the container; the home directory on the PVC stays.

## 5. Resolution and refresh rate

The stream mode comes from the Moonlight client. Wolf passes it to the app as `GAMESCOPE_WIDTH`, `GAMESCOPE_HEIGHT` and `GAMESCOPE_REFRESH`, and Gamescope (or Sway's `output` line) runs at exactly that size, so games list nothing larger. Confirm with:

```bash
kubectl -n wolf exec deploy/wolf -c dind -- sh -c 'export DOCKER_HOST=unix:///run/dind/docker.sock;
  for c in $(docker ps -q); do docker inspect --format "{{.Name}} {{range .Config.Env}}{{println .}}{{end}}" $c | grep -E "^/|^GAMESCOPE_(WIDTH|HEIGHT|REFRESH)="; done'
```

To change it, the user sets resolution, bitrate (4K wants roughly 80-150 Mbps) and codec (HEVC/AV1) in Moonlight's settings on that device, then **quits** the app (not just disconnects) and starts it again. Settings are per client device.

## 6. Logs worth reading (filtered)

| Question | Command |
| --- | --- |
| What did the app start with | `kubectl -n wolf logs deploy/wolf -c wolf --since=30m \| grep -i -E 'starting\|error' \| tail` |
| Stream pipeline caps | `... -c wolf --since=30m \| grep -o -E 'width=\(int\)[0-9]+, height=\(int\)[0-9]+, framerate=[^,]+' \| sort -u` |
| Idle switching | `kubectl -n wolf logs deploy/wolf -c idle-watcher --since=2h \| tail` |
| Config merge result | `kubectl -n wolf logs deploy/wolf -c wolf-config` |
| App-side logs | inside the container, for example `~/.cache/lutris/lutris.log` (see manage-lutris-games) |

## Completion report

Say what was wrong (not running, hidden window, still working, ended by idle or restart), what you changed in the session (focus, workspace, runtime rules) and that those changes last only until the app quits, and any follow-up that needs a PR.
