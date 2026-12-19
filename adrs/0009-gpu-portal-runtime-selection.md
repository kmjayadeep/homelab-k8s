# ADR 0009: Select the B60 owner at runtime through a portal

- Status: Accepted 2026-11-10
- Date: 2026-11-09
- Related plan: [0030 GPU portal](../plans/0030-gpu-portal.md)
- Amends: [ADR 0008](0008-comfyui-b60-timeshare.md) (switching through `replicas` PRs is replaced); [ADR 0004](0004-llamacpp-sycl-b60-behind-litellm.md) (validated LLM configs may stay stopped in Git)
- Amended by: [ADR 0010](0010-wolf-game-streaming-b60.md) (proposed: a Wolf game-streaming entry joins the catalog; `metrics` becomes optional)

## Context

ADR 0008 switches the single B60 between Ornith and ComfyUI with one PR per switch, so Git always shows the running state. The operator wants to switch on demand from a phone, with no workstation, and see what is running and how much VRAM it uses.

## Decision

- Git holds the catalog of validated configs: their workloads, and `portal/configs.json`.
- The active choice is a `gpu-active` ConfigMap in each workload namespace. Flux `substituteFrom` reads the ConfigMap in the Kustomization's own namespace, so there is one per namespace. Flux creates each only if absent (`ssa: IfNotPresent`) and never overwrites it.
- Each Flux Kustomization patches `spec.replicas` to a variable with a safe default. Plain `replicas` values stay in the manifests so CI schema validation still passes.
- The portal changes only those ConfigMaps and requests a reconcile. Flux remains the only actor that changes workloads.
- The Kustomizations for GPU workloads do not wait for health, because Flux finishes one reconcile before starting the next and a switch must not queue behind a slow or failing start. The portal reports rollout state from the pods.
- The portal's ServiceAccount is limited by `resourceNames` to those ConfigMaps, Kustomizations and Deployments, plus listing pods in the two namespaces.
- Validated LLM configs stay in Git at 0 replicas with their model caches. This is the catalog, so ADR 0004's rule against stopped Deployments still applies to trials that are not in it.
- All LLM configs sit behind the `intel-llama-ornith` Service and serve the same `--alias`, so a switch never changes LiteLLM. Those names are historical and do not identify the model running.
- `-shared-dev-num` stays 1, so the scheduler still prevents two GPU workloads running at once.
- Basic auth from Vault protects the portal, `imagine` and `comfyui`.

## Alternatives considered

- **A Git commit per click.** Keeps history and keeps Git as the record of what runs. Rejected because the portal would hold write access to a repository Flux applies, on an unprotected `main`, so compromising the portal would compromise the cluster.
- **The portal scaling Deployments directly.** Rejected because Flux would have to stop owning `replicas`, and a mistake could leave workloads outside reconciliation.
- **A PR per switch (ADR 0008).** Needs a workstation or GitHub for each switch.

## Consequences

- Git no longer shows which config is active. Check the portal or the `gpu-active` ConfigMaps.
- A cluster rebuild restores the defaults: Ornith at 1, ComfyUI at 0.
- A Kustomization showing Ready means its manifests applied, not that the model started. Use the portal or the Deployment status for that.
- `gpu-stats` runs with `hostPID` and `SYS_PTRACE` on the GPU node, because the xe driver's per-process fdinfo is the only in-cluster VRAM source found.
- The portal authenticates callers only at the Ingress, so a NetworkPolicy admits only the ingress controller and, since [plan 0035](../plans/0035-gpu-quick-switch.md), the Telegram bot pod, whose `/gpu` command answers only the operator's chat. Cilium still admits traffic from the portal's own node, including host-network pods there, and those callers could switch between catalog entries. Also since plan 0035: Wolf's idle-watcher sidecar may call the portal, and the host-network `wolf-waker` pod runs the portal's `switch_to()` itself with a ServiceAccount bound to the portal's Roles, so it holds the same access as the portal.
- Since 2026-12-19 the portal also approves Moonlight pairing: while Wolf is active it lists waiting pair requests from Wolf's `pairing` sidecar and forwards a PIN. Anyone past the portal's basic auth who can also reach Wolf's ports (LAN or tailnet) can therefore pair a device of their own. Previously that took access to Wolf's logs. The sidecar exposes no other Wolf API call.
- The portal refuses to switch while a Kustomization is suspended, which covers autoresearch sessions (ADR 0006). Start an autoresearch session only while Ornith is active.

## Implementation status

Deployed through plan 0030. Check `kubectl -n gpu-portal get deploy,ds` and `flux get ks -n gpu-portal` for live state.
