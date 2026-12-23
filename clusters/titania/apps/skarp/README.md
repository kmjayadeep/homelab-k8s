# skarp

Skarp, a remote coding agent from the private `kmjayadeep/harness` repository. A small control plane serves the web client and API and runs each task in a pod of its own. URLs: `https://skarp.cosmos.cboxlab.com` on LAN/VPN, and `https://skarp.cboxlab.com` through the [Cloudflare tunnel](../cloudflared/README.md) once its route is applied. It has its own sign-in, with the kagent UI's name and password. How it works and every setting: `docs/control-plane.md` in that repository.

- `deploy.yaml`: `skarp-control`, one replica with `Recreate` rollouts because it owns a SQLite file. Restarting it interrupts no task.
- `runner-config.yaml`: what is added to every task pod: model settings, resources and the pull secret. Task pods and their volumes (10 GiB each, default StorageClass) are created by the control plane, not by Flux.
- `pvc.yaml`: `skarp-control` (Longhorn), the task list. If it is lost, task volumes stay but nothing points at them.
- `network-policy.yaml`: only ingress-nginx and cloudflared reach the control plane; task pods reach DNS, LiteLLM and the public internet, not the LAN, the tailnet or other services.
- `ing.yaml`: home access. No basic auth: see [Login](#login).

The default model is `qwen-intel` through LiteLLM, and a new task can pick any other chat model LiteLLM lists for the key below. Some of those are paid, or fall back to a paid provider (`local-first`). `SKARP_MODELS` in `runner-config.yaml` limits the list, for example `private,deepseek-v4-*`. `qwen-intel` has one llama.cpp slot, shared with Nightshift and kagent, so parallel tasks take turns; `SKARP_MAX_RUNNERS` is 3 for that reason.

## Login

Skarp checks sign-ins against the htpasswd file in `skarp-ui-basic-auth` (`SKARP_LOGIN_FILE`). It guards everything but the app's own files and `/healthz`, and it is the only thing between the internet and an agent that runs code and pushes to GitHub, so keep the password long and random. Wrong passwords are limited to 10 per address and 100 in all per 15 minutes.

- A device stays signed in until it has not been used for 90 days. A new password does not sign devices out: also use "Sign out on all devices" at the end of the task list.
- Do not restart on this Secret with Reloader: External Secrets renders a new hash of the same password every hour. Skarp reads the file at every sign-in.
- To take it off the internet, remove the route in `homelab-iac/cloudflare/tunnel.tf` and apply, or revert the cloudflared egress rule.

## Update

Set the new commit SHA in both places in `deploy.yaml` (`image` and `SKARP_RUNNER_IMAGE`). The harness repository's `ci` workflow pushes `ghcr.io/kmjayadeep/skarp:<commit SHA>` on every push to its `main`. SHA tags have no order, so Flux image automation is not used here.

## Borrowed credentials

Skarp has no Vault role yet, so it uses credentials other apps already have. ExternalSecrets in their namespaces render narrow Secrets, and Reflector copies each one to `skarp` only:

| Secret | Declared in | Vault path | Used by |
|---|---|---|---|
| `skarp-model` | `apps/nightshift/skarp-credentials.yaml` | `apps/litellm/nightshift` | task pods, as `SKARP_API_KEY` |
| `skarp-ghcr` | `apps/nightshift/skarp-credentials.yaml` | `services/ghcr/nightshift-pull` | image pulls |
| `skarp-github-app` | `apps/kagent/skarp-credentials.yaml` | `services/github/kagent-gitops` | control plane only |
| `skarp-ui-basic-auth` | `apps/kagent/skarp-credentials.yaml` | `apps/kagent/ui-basic-auth` | control plane, for sign-ins |

This is a temporary exception to "authorized to each consumer separately" in [ADR 0001](../../../../adrs/0001-vault-external-secrets.md). What it means meanwhile:

- An agent can read the LiteLLM key in its pod. It is in the server's environment and, for the benchmark, in a file. Skarp's calls are counted as Nightshift's, and revoking that key stops both.
- Skarp offers every `kmjayadeep` repository the GitHub App is installed on, except those left out with `!` in `SKARP_REPOS`. Installing the App on another repository adds it within a minute or so. Task pods never see its private key, only an hourly token for their own repository. That token can write contents and pull requests and read issues and CI results, whatever else the App may do; the agent uses it through `git` and `gh`. It can push to `main` where no ruleset forbids it. Installing it on a repository also lets the kagent agents read it and open pull requests there.
- **Keep these left out of `SKARP_REPOS` while the App is borrowed:**
  - `homelab-k8s`, `homelab-docker-stacks` and `docker-images`, the merge bot's `GITHUB_REPOS`. The bot trusts review comments written by this App ([ADR 0007](../../../../adrs/0007-policy-gated-merges.md)), so an agent holding its token could approve a merge, and in the first that deploys here. A repository added to `GITHUB_REPOS` must be left out here too.
  - `homelab-iac`, which has a self-hosted Actions runner on the home network (`apps/actions-runner-deployments`), as `homelab-docker-stacks` does. A branch an agent pushes could run there.
- An open issue labelled `skarp` in any offered repository starts a task. Labelling needs triage rights, but in a public repository anyone can comment, and the agent reads the comments.
- Nightshift's GitHub token is deliberately not used: it is a fixed token for several repositories, and task pods would see it.

To end the exception:

1. In `homelab-iac/vault-config`, add an `external_secrets_roles` entry `skarp` and its own paths, for example `apps/litellm/skarp`, `services/ghcr/skarp-pull`, `services/github/skarp` and `apps/skarp/ui-basic-auth`, and import the values.
2. Add a `SecretStore` and ExternalSecrets here that create Secrets with the same names and keys. Reflector's copies must be gone first, so remove the two `skarp-credentials.yaml` files in an earlier commit and delete the copies.
