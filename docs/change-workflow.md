# Change workflow

Use this checklist for human or agent changes. [AGENTS.md](../AGENTS.md) takes precedence for safety; this page explains the documentation lifecycle and where to look.

## Before editing

1. Read the root README and AGENTS.md, then [the repository map](repository-map.md). Check `git status` and scope your task to the affected directory.
2. Follow the relevant bootstrap Flux Kustomization and Kustomize entry point. Read the nearby manifests and any linked docs, [ADRs](../adrs/README.md), or [plans](../plans/README.md). For Vault/ESO work, follow the additional required reading in AGENTS.md.
3. Identify whether the change can affect live resources, secrets, data, or reconciliation/pruning. Do not mutate the cluster or perform destructive changes without explicit approval. Reading repository files or running client dry-runs is not approval to deploy.

## Choose the right document

| Question | Destination |
| --- | --- |
| How does the current system work or how is it maintained? | `docs/<topic>.md` (or an app-local README for a tightly scoped component) |
| Why was a significant, durable trade-off chosen? | `adrs/NNNN-<topic>.md` using [the ADR template](../adrs/TEMPLATE.md) |
| What are we about to do, test, or roll back? | `plans/NNNN-<topic>.md` using [the plan template](../plans/TEMPLATE.md), only when multiple steps or significant risk justify it |
| Small routine manifest fix? | Change the manifest and any impacted docs; no ADR or plan required |

Numbers are unique **within each directory**, assigned from the next available number. ADR and plan numbers need not match. Do not rename existing files just to align them. Link related decisions and plans explicitly, using relative Markdown links within this repo. Links to the sibling IaC repo may be written as paths with an explicit note that it is a separate repository.

## Close the loop

- A plan is a working artifact, **not** a source of permanent policy. When a choice becomes durable, record its rationale and consequences in an ADR; put current operational instructions in `docs/` (or component-local docs). Link the resulting ADR from the plan and mark the plan Completed, Superseded, or Abandoned with the outcome. Do **not** move, delete, or overwrite cited historical plans; retain useful evidence and avoid duplicating lengthy logs in ADRs. Clean up an unreferenced draft only after explicit approval for deletion.
- ADRs are historical decision records. If a decision changes, add a new ADR and link it from the old one; do not rewrite old rationale to pretend the new decision was always in effect. Correct factual errors and mark superseded status with the replacement link. ADR status or plans alone do not prove a deployment happened.
- Update the relevant index (`docs/README.md`, `adrs/README.md`, or `plans/README.md`) for new pages, and update existing pointers when status changes. Avoid stale links and unverified claims about runtime state.

## Validate and report

For changed manifests, run `kustomize build <affected-entry-point> | kubectl apply --dry-run=client -f -` as required by AGENTS.md. A client dry-run can still depend on local tooling and cluster discovery; report failures, not a guessed pass. Review the build output **without exposing secret values**. For docs-only changes, check relative links and any touched examples; do not claim cluster validation. Report what changed, tests run, and open risks or approvals needed. Never apply/reconcile just to validate a documentation change.

## Dependency updates (Renovate)

Renovate proposes container image tags (`kubernetes` manager) and HelmRelease chart versions (`flux` manager) under `clusters/`. Chart updates are split into one PR per minor step and wait 7 days after an upstream release. Major chart bumps, and minor bumps to `cilium`, `longhorn`, `vault`, `external-secrets`, `cert-manager`, and `ingress-nginx`, open only after approval on the Dependency Dashboard issue and carry the `critical-infra` label.

To keep PR volume low, Renovate runs on Monday mornings (UTC) and waits 3 days after a release (7 for charts). Minor and patch image bumps arrive as one weekly `container images (non-major)` PR, patch-level chart bumps (excluding the critical-infra charts) as one weekly `helm charts (patch)` PR, and fast-moving utility images (`amazon/aws-cli`, `curlimages/curl`, `alpine/git`, `docker`, `python`, `restic/restic`) as one `utility images` PR on the 1st of the month. Digest-only image updates automerge once CI passes, except Wolf. Every major update, image or chart, keeps its own PR but opens only after approval on the Dependency Dashboard. Security fixes that GitHub or OSV report bypass the schedule and release-age wait and carry the `security` label; these cover package ecosystems, not CVEs inside container images.

Merge critical-infra PRs one at a time: read the upstream upgrade notes, merge, and confirm cluster health (`flux get all -A`, all pods Ready, ingress serving) before approving the next step. Never skip minor versions for Cilium or Longhorn. After a Cilium agent upgrade, check that existing pods still have Cilium endpoints; pods without one have no network and must be restarted.
