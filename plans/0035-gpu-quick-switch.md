# Plan 0035: Switch the B60 in one tap, and back when idle

- Status: In progress
- Owner: operator
- Related ADR: [ADR 0009](../adrs/0009-gpu-portal-runtime-selection.md), [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md)

## Goal and scope

Playing on Wolf means opening `gpu.cosmos.cboxlab.com`, logging in and choosing Wolf, which stops the local LLM. Afterwards someone has to remember to switch back, or `qwen-intel`, `sensitive` and the local-first route stay on their fallbacks.

Change, in two phases:

1. **One-tap switching** from where the operator already is: a Telegram command in `kagent-telegram-bot`, plus a Home Assistant script that a dashboard button or an Alexa routine ("gaming mode") can call.
2. **Idle switch-back:** when Wolf has had no streaming session for a set time, switch back to the last LLM entry.

Out of scope: starting Wolf automatically when Moonlight connects, which needs something listening on `192.168.1.184` while Wolf is down. Also out of scope: changing the portal's switching logic. Flux stays the only thing that changes workloads (ADR 0009).

## Starting state and prerequisites

Verified in the repo on 2026-11-29:

- The portal switches with `POST /api/switch` and body `{"config": "<id>"}` (ids `ornith`, `swift`, `comfyui`, `wolf`). It refuses requests whose `Origin` does not match `Host`, and that are not `application/json`. It patches the `gpu-active` ConfigMaps and requests a Flux reconcile.
- The portal has no authentication of its own. The Ingress adds basic auth (`ui-basic-auth`). The NetworkPolicy admits only the ingress-nginx controller.
- `kagent-telegram-bot` already handles commands (`/sre`, `/prs`, `/music`, `/movie`, `/money`, `/home`) and only answers the operator's chat.
- Home Assistant runs outside the cluster (plan 0031) and reaches cluster services through ingress.
- The last LLM choice is recorded as the `gpu-portal.cboxlab.com/last-good` annotation on the state ConfigMap (`llm-serving/gpu-active`).

Not verified:

- How to read "no active session" from Wolf. Wolf's API is a Unix socket inside the pod (`/run/user/wolf/wolf.sock`); a sessions endpoint is expected but unconfirmed for the pinned build.
- Whether HA can send a custom `Origin` header with `rest_command` (it can set arbitrary headers; to be confirmed on the installed version).

Approvals: merging each PR. A switch stops whatever runs on the GPU; a game in progress is lost without saving.

## Steps and gates

Phase 1, one-tap:

1. **Telegram `/gpu`.** `/gpu` shows the active entry and buttons for each catalog entry. A button calls the portal's in-cluster Service with `Origin` set to the Service host. Add a NetworkPolicy rule admitting the bot's pod to the portal on 8080. Confirm before switching away from a running Wolf session, because the game is lost. Gate: `/gpu` → Wolf brings the Wolf pod to 2/2; `/gpu` → Ornith brings the LLM back; a request from any other pod is still refused.
2. **Home Assistant.** A `rest_command` to `https://gpu.cosmos.cboxlab.com/api/switch` with basic auth and the `Origin` header, and scripts `gaming_mode` and `llm_mode`. The basic auth credentials go into HA's own secrets from the existing Vault path, never into Git or a plan. Optional: an Alexa routine for each script. Gate: the dashboard button switches to Wolf and back.

Phase 2, idle switch-back:

3. **Session probe.** Find the Wolf API endpoint that lists active streaming sessions in the pinned build. Gate: it reports a session while a client streams and none after Moonlight quits.
4. **Idle watcher.** A small sidecar in the Wolf pod polls that endpoint. After 30 minutes (configurable) without a session, it switches the portal back to the `last-good` entry, through the in-cluster Service as in step 1. Gate: after a test with the timeout set to 2 minutes, the LLM is back; during an active session nothing happens; a session in a lobby with no client attached counts as idle.
5. **Document** the commands and the idle timeout in ADR 0010's consequences and in the portal docs.

## Validation and rollback

- Local: kustomize builds and client dry-run for `gpu-portal`, `kagent` and `wolf`; bot unit tests.
- Rollback: revert the PRs. The portal itself is unchanged, so the web UI keeps working throughout.

## Outcome

In progress.

Log:

- 2026-11-29: step 1 built. The bot (docker-images#33) gets `/gpu`: the active entry, a button per catalog entry and Refresh; a press calls `POST /api/switch` on `http://gpu-portal.gpu-portal.svc.cluster.local:8080` with that URL as `Origin`, and the message follows the switch every 15 s until ready or failed. Leaving a ready or starting Games entry asks for a second press that quotes the entry's `stops` text. Here: `GPU_PORTAL_URL` on the bot and a portal NetworkPolicy rule for the bot pod. Tested against a fake portal only; the step 1 gate is checked after rollout. Steps 2 to 5 remain.
