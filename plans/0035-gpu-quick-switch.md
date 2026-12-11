# Plan 0035: Switch the B60 in one tap, and back when idle

- Status: In progress
- Owner: operator
- Related ADR: [ADR 0009](../adrs/0009-gpu-portal-runtime-selection.md), [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md)

## Goal and scope

Playing on Wolf means opening `gpu.cosmos.cboxlab.com`, logging in and choosing Wolf, which stops the local LLM. Afterwards someone has to remember to switch back, or `qwen-intel`, `sensitive` and the local-first route stay on their fallbacks.

Change, in two phases:

1. **One-tap switching** from where the operator already is: a Telegram command in `kagent-telegram-bot`, plus a Home Assistant script that a dashboard button or an Alexa routine ("gaming mode") can call.
2. **Idle switch-back:** when Wolf has had no streaming session for a set time, switch back to the last LLM entry.

3. **Wake from Moonlight** (added 2026-12-05): Moonlight's "Wake PC" on an offline Wolf host switches the B60 to Wolf.

Out of scope: starting Wolf when Moonlight merely connects or lists hosts, without an explicit wake. Also out of scope: changing the portal's switching logic. Flux stays the only thing that changes workloads (ADR 0009).

## Starting state and prerequisites

Verified in the repo on 2026-11-29:

- The portal switches with `POST /api/switch` and body `{"config": "<id>"}` (ids `ornith`, `swift`, `comfyui`, `wolf`). It refuses requests whose `Origin` does not match `Host`, and that are not `application/json`. It patches the `gpu-active` ConfigMaps and requests a Flux reconcile.
- The portal has no authentication of its own. The Ingress adds basic auth (`ui-basic-auth`). The NetworkPolicy admits only the ingress-nginx controller.
- `kagent-telegram-bot` already handles commands (`/sre`, `/prs`, `/music`, `/movie`, `/money`, `/home`) and only answers the operator's chat.
- Home Assistant runs outside the cluster (plan 0031) and reaches cluster services through ingress.
- The last LLM choice is recorded as the `gpu-portal.cboxlab.com/last-good` annotation on the state ConfigMap (`llm-serving/gpu-active`).

Verified on 2026-12-05:

- Wolf's API (`/run/user/wolf/wolf.sock`) has `GET /api/v1/sessions` and `/api/v1/lobbies`, but it cannot tell whether anyone is streaming. With Wolf up two days, it listed two sessions (2560x1440 and 3840x2160, one Steam container up 39 hours) while the pod's `eth0` moved 0 kB/s in both directions. Sessions remain until their app stops. Session objects also carry the stream AES keys, so the watcher does not read them.
- Moonlight-qt (`app/backend/nvcomputer.cpp`, `NvComputer::wake`) sends the magic packet to UDP 9 and 47009 and to the GFE ports, on each known host address, `255.255.255.255` and each NIC's broadcast address. It needs the MAC that Wolf reports from `WOLF_INTERNAL_MAC`.

Not verified:

- That a broadcast from a Wi-Fi client (phone, or the TV if it is on Wi-Fi) reaches the cluster nodes on udp/47009 (access point, node firewall). The wired path is verified (Outcome, 2026-12-05).
- Whether HA can send a custom `Origin` header with `rest_command` (it can set arbitrary headers; to be confirmed on the installed version).

Approvals: merging each PR. A switch stops whatever runs on the GPU; a game in progress is lost without saving.

## Steps and gates

Phase 1, one-tap:

1. **Telegram `/gpu`.** `/gpu` shows the active entry and buttons for each catalog entry. A button calls the portal's in-cluster Service with `Origin` set to the Service host. Add a NetworkPolicy rule admitting the bot's pod to the portal on 8080. Confirm before switching away from a running Wolf session, because the game is lost. Gate: `/gpu` → Wolf brings the Wolf pod to 2/2; `/gpu` → Ornith brings the LLM back; a request from any other pod is still refused.
2. **Home Assistant.** A `rest_command` to `https://gpu.cosmos.cboxlab.com/api/switch` with basic auth and the `Origin` header, and scripts `gaming_mode` and `llm_mode`. The basic auth credentials go into HA's own secrets from the existing Vault path, never into Git or a plan. Optional: an Alexa routine for each script. Gate: the dashboard button switches to Wolf and back.

Phase 2, idle switch-back:

3. **Session probe.** Done 2026-12-05 (see above): the API's session list cannot show streaming, so the signal is the pod's own traffic. A streaming client receives megabytes per second; an idle pod moves nothing.
4. **Idle watcher.** `idle-watcher` sidecar in the Wolf pod (`clusters/titania/apps/wolf/idle/`). It samples rx + tx on the pod's `eth0` from `/proc/net/dev` every 60 s. When the rate has stayed below 32 KiB/s for 30 minutes (`IDLE_SECONDS`), it reads the portal state and, only if Wolf is the ready entry and nothing is locked, switches to `last_good` (or `ornith`), through the in-cluster Service as in step 1, with a NetworkPolicy rule for the Wolf pod. A fresh pod gets the full 30 minutes. Downloads and image pulls count as activity. Gate: after a test with `IDLE_SECONDS` at 120, the LLM is back; during a stream nothing happens; a paused or abandoned session, including a lobby with no client, counts as idle.
4b. **Wolf waker.** `wolf-waker` Deployment in `gpu-portal` (`portal/waker.py`, `waker.yaml`) on the host network, listening on udp/9 and udp/47009 (Moonlight TV on webOS and Tizen sends only to udp/9). On a magic packet for Wolf's MAC it imports the portal's `app.py` and calls `switch_to("wolf")`, with a ServiceAccount bound to the portal's Roles, so it follows the portal's rules (locked, switching, `last-good`). It acts only when an LLM entry is the ready entry, never over ComfyUI, and once per 5 minutes. Gate: with Ornith active, "Wake PC" in Moonlight brings Wolf to 2/2 and the host comes online in Moonlight; with ComfyUI active the log says it ignored the wake; another MAC does nothing.
5. **Document** the commands, the wake and the idle timeout in ADR 0010's consequences and in the portal docs.

## Validation and rollback

- Local: kustomize builds and client dry-run for `gpu-portal`, `kagent` and `wolf`; bot unit tests; `python3 -m unittest waker_test` in `gpu-portal/portal/` and `python3 -m unittest idle_watcher_test` in `wolf/idle/`.
- Rollout: merging the Wolf change rolls the Wolf pod, which ends running sessions. Merge while nobody plays.
- Rollback: revert the PRs. To keep the waker but stop idle switching, set `IDLE_SECONDS` very high; to stop wakes, scale `wolf-waker` to 0 in Git. The portal itself is unchanged, so the web UI keeps working throughout.

## Outcome

In progress.

Log:

- 2026-11-29: step 1 built. The bot (docker-images#33) gets `/gpu`: the active entry, a button per catalog entry and Refresh; a press calls `POST /api/switch` on `http://gpu-portal.gpu-portal.svc.cluster.local:8080` with that URL as `Origin`, and the message follows the switch every 15 s until ready or failed. Leaving a ready or starting Games entry asks for a second press that quotes the entry's `stops` text. Here: `GPU_PORTAL_URL` on the bot and a portal NetworkPolicy rule for the bot pod. Tested against a fake portal only; the step 1 gate is checked after rollout. Steps 2 to 5 remain.
- 2026-12-05: steps 3, 4, 4b and 5 built on branch `feat/wolf-wake-and-idle` (session probe findings above). Unit tests and kustomize client dry-runs pass; nothing deployed. Step 2 (Home Assistant) remains. Gates 4 and 4b are checked after rollout.
- 2026-12-05: the waker ([PR 695](https://github.com/kmjayadeep/homelab-k8s/pull/695)) is live on `titania-worker1`. With Wolf active, a magic packet broadcast from the operator's wired desktop (`192.168.1.83`) was logged as `ignored: wolf is already the active entry`. After switching to Ornith, "Wake PC" in Moonlight on that desktop was logged as `switching from ornith; portal answered 202`, and the Wolf pod was 3/3 about 20 s later; Ornith then answered a chat request after the switch back. Gate 4b passed for wired clients; the ComfyUI case and a Wi-Fi client are not yet tested. The operator's clients are the desktop, a TV and a phone.
- 2026-12-11: "Wake PC" from the phone and desktop worked, but not from the LG TV (wired). Moonlight TV (webOS, Tizen) sends its magic packet only to `255.255.255.255` on udp/9 (`wol_broadcast` in mariotaku/commons-c `net/wol/wol.c`), and the waker listened on 47009 only. The waker now listens on udp/9 as well, which needs uid 0 with only `NET_BIND_SERVICE`. Check after rollout: with an LLM active, wake from the TV logs `switching from ...`.
