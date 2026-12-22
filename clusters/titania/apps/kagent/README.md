# kagent

[kagent](https://kagent.dev/) runs Kubernetes-aware AI agents. Deployed per [plan 0019](../../../../plans/0019-kagent-deployment.md). UI: `https://kagent.cosmos.cboxlab.com` (LAN/VPN only, HTTP basic auth since 2026-10-28).

## Layout

- `../kagent-crds/`: CRD chart (`kagent-crds`), prune disabled together with the shared `HelmRepository`. The Namespace in `bootstrap/apps/kagent.yaml` is prune disabled too; removing kagent is a deliberate manual action.
- `helm-release.yaml`: chart values. All chart-default agents are disabled (`homelab-sre` replaces `k8s-agent`); the tool server has read-only cluster RBAC without Secrets; the controller is scoped to this namespace.
- `model-config.yaml`: one `ModelConfig` per LiteLLM router ([LiteLLM README](../litellm/README.md#routers)): `default-model-config` → `local-first` (local llama.cpp, DeepSeek when the single local slot is busy, the first streamed token takes over 120 s or the backend is down, OpenRouter's free router if DeepSeek fails too), `sensitive` → local only, `frontier` → DeepSeek only. Both agents use the default.
- `external-secret.yaml`: LiteLLM virtual key (alias `kagent`) from Vault `apps/litellm/kagent`.
- `postgres.yaml`: kagent's database is `kagent` on Helios PostgreSQL (`postgres.cosmos.cboxlab.com`, pgvector enabled). The ExternalSecret builds `DATABASE_URL` from the Vault password (`services/postgresql/kagent`) and the controller reads it from a mounted file; the bundled PostgreSQL is disabled. `ModelConfig` `embeddings` points at LiteLLM's `gemini-embedding-2` for agent memory.
- `grafana-mcp.yaml`: Grafana MCP server (`grafana/mcp-grafana`, read-only flags) with a Viewer service-account token from Vault `services/grafana/kagent`, plus its `RemoteMCPServer`. Gives agents Prometheus, Loki, alert-rule and dashboard tools ([plan 0020](../../../../plans/0020-kagent-sre-agent.md)).
- `agent-homelab-sre.yaml`: the read-only `homelab-sre` agent: cluster-specific prompt, Kubernetes read tools and the Grafana tools, A2A skills `investigate` and `health-report`.
- Context compaction: `homelab-sre` and `homelab-gitops` set `spec.declarative.context.compaction` (summarised after an invocation once the prompt passes 60K tokens). It applies between invocations only, so it trims long Telegram chats (one A2A session per chat); scheduled tasks and alert investigations get a fresh session per run and must stay small through their prompts.
- `scheduled-tasks.yaml`: ConfigMap of prompts and three CronJobs (`timeZone: Europe/Zurich`) that POST to the bot's `/task` endpoint: daily summary 07:30 (`homelab-sre`, 600 characters), daily repository review 07:00 (`homelab-gitops`, at most one open `kagent/review-*` PR), Renovate pre-review at 06:15 and 18:15 (`homelab-gitops`, one marked comment per PR, at most 3 PRs per run with upstream fetches capped at 20000 characters so a run stays inside the local 131K context). The review CronJobs ran every six hours until 2026-11-25; twice a day is enough, and a "nothing new" answer is logged by the bot instead of posted. See [plan 0022](../../../../plans/0022-kagent-scheduled-tasks.md). A fourth CronJob, `kagent-docker-stacks-review` (05:45 and 17:45), has `homelab-gitops` review every open pull request in `kmjayadeep/homelab-docker-stacks`, whoever the author is, with the same marked comment; `kagent-docker-images-review` (09:15 and 21:15) does the same for `kmjayadeep/docker-images` ([plan 0033](../../../../plans/0033-kagent-docker-stacks-triage.md)).
- `music-mcp.yaml` and `agent-music-curator.yaml`: the `music-curator` agent and its MCP server ([plan 0026](../../../../plans/0026-music-discovery-agent.md)). `music-mcp` (image from `docker-images/music-mcp`) reads the Jellyfin library with GET calls only (key from Vault `services/jellyfin/music-mcp`), finds candidates on YouTube Music (unauthenticated) and Last.fm (`services/lastfm/music-mcp`), and keeps digests and feedback in SQLite on the `music-mcp-data` Longhorn volume. Its plain HTTP routes `/digest`, `/feedback` and `/wants` are for the Telegram bot; a NetworkPolicy limits callers to this namespace. The CronJob `kagent-music-digest` asks for a digest every Friday at 18:00. After a `music-curator` answer the Telegram bot reads that run's digest (`GET /digest`) and posts one 👍/👎/⬇ row per item, whose title button opens a Qobuz `ch-fr` store search (bot env `QOBUZ_STORE`); a press goes to `POST /feedback` without a model. `/music <question>` in the operator chat talks to `music-curator` in its own session.
- `movie-mcp.yaml` and `agent-movie-curator.yaml`: the `movie-curator` agent and its MCP server ([plan 0027](../../../../plans/0027-movie-discovery-agent.md)). `movie-mcp` (image from `docker-images/movie-mcp`) reads Jellyfin movies and watch state (key from Vault `services/jellyfin/movie-mcp`) and the movies already in Radarr (`services/radarr/movie-mcp`) with GET calls only, finds candidates on TMDB (`services/tmdb/movie-mcp`), and keeps digests and feedback in SQLite on the `movie-mcp-data` Longhorn volume. The CronJob `kagent-movie-digest` asks for a digest every Tuesday at 19:00; the bot posts 👍/👎/⬇ rows whose title button opens the TMDB page. `/movie <question>` talks to `movie-curator` in its own session.
- `agent-finance-curator.yaml`: the `finance-curator` agent ([plan 0028](../../../../plans/0028-finance-curator.md)), always on the local-only `sensitive` model because its tools return personal financial data. Its tools run as the `finance-mcp` container in the `beancount` namespace (`../beancount/finance-mcp.yaml`).
- `home-assistant.yaml`: the `home` agent and the Home Assistant connection ([plan 0031](../../../../plans/0031-home-assistant-kagent.md)). The `RemoteMCPServer` points at Home Assistant's built-in MCP server (Assist API only), authenticated with the token of the non-admin, local-only HA user `kagent` from Vault `services/home-assistant/kagent`, so the agent sees and controls only entities exposed to Assist. The homelab socket switches are not exposed and the prompt forbids switching them. `/home <question>` in the operator chat talks to `home` (bot env `HOME_AGENT`), on the local-only `sensitive` model. The CronJob `home-briefing-note` (07:45 Mon–Fri) asks `homelab-sre` for `OK` or one spoken sentence and writes it to `input_text.briefing_homelab_note`; HA's 08:00 Echo Dot briefing reads it when it changed that day and is not `OK`.
- `github-mcp.yaml` and `agent-homelab-gitops.yaml`: the GitHub MCP server (kmcp `MCPServer`, stdio, authenticated as a GitHub App whose id, installation id and private key come from Vault `services/github/kagent-gitops`; merge/delete/fork/review tools excluded at the server; NetworkPolicy limits callers to this namespace) and the `homelab-gitops` agent that opens pull requests. Every PR it opens runs the repository's validation workflow; a human merges. A GitHub ruleset on `main` (pull requests only; bypass for repository admins and deploy keys) means the App cannot push to `main` even if asked. kmcp renders the Deployment without readiness or liveness probes (the CRD has no probe fields); a hung server shows up as agent tool timeouts, not restarts.
- `agent-vartha-editor.yaml` and `vartha-editor.yaml`: the `vartha-editor` agent (no tools, `claude-opus` model: Claude Opus 5.5 through LiteLLM) writes each edition, including a separate Malayalam edition, of Valheim Vartha, the comic newspaper on the nomap Valheim dashboard (`homelab-iac` `cosmos/ansible-valheim`). The CronJob runs at 04:00 and 16:00 Europe/Zurich: it reads the dashboard's `/api/digest`, sends it to the agent over A2A, keeps only allowed Malayalam words in the English sections, and posts the JSON edition to `/api/edition` with the bearer token from Vault `apps/valheim-vartha/editor`. A day with no news publishes nothing. Game events and player names go to Anthropic. Run one by hand with `kubectl -n kagent create job --from=cronjob/vartha-editor manual-edition`. See `cosmos/ansible-valheim/VARTHA.md` in homelab-iac for the digest, the edition format, why the editor is Opus, and working notes.

## Agents

| Agent | Purpose | Tools |
| --- | --- | --- |
| `homelab-sre` | Investigate and explain titania; concrete recommendations in either repository become pull requests via `homelab-gitops`; saves durable facts to memory | read-only `k8s_*`, Thanos PromQL, Grafana Loki/alerting/dashboards, `homelab-gitops` as a delegate |
| `music-curator` | Weekly music digest and music questions: new tracks and albums the operator does not own, with reasons and YouTube Music links; never downloads | `music-mcp`: library profile, recent additions, favourites, ownership check, related tracks and artists, new releases, search, suggestion history, feedback summary, `record_digest` |
| `movie-curator` | Weekly movie digest (Tuesday) and movie questions: about 8 movies the operator does not have, Malayalam first, with reasons and TMDB links; never adds to Radarr | `movie-mcp`: taste profile, digest candidates, similar, discover by language, search, movie details, suggestion history, feedback summary, `record_digest` |
| `finance-curator` | Answers money questions from the private ledger through `/money`; read-only and local-only | `finance-mcp`: net worth, spending, tag totals, cash outlook, ledger freshness |
| `home` | Home questions and light, Echo Dot, wake-time and to-do actions through `/home`; local-only; never switches the homelab sockets | Home Assistant MCP (Assist API, exposed entities only): live context, turn on/off, light set, media pause/resume/volume, to-do, `set_wake_time` script |
| `homelab-gitops` | Turn a requested change into a pull request on `kmjayadeep/homelab-k8s`, `kmjayadeep/homelab-iac` or `kmjayadeep/homelab-postgres` (GitHub App installed on all three; the `homelab-k8s` and `homelab-iac` `main` branches have a pull-requests-only ruleset); review-only on `kmjayadeep/homelab-docker-stacks` and `kmjayadeep/docker-images` (App installed 2026-11-16, verdict comments, no branches or PRs) | GitHub MCP (`github-mcp.yaml`): read repo, create `kagent/*` branch, push files, open PR; no merge, no delete; read-only `k8s_*` for live names ([plan 0021](../../../../plans/0021-kagent-gitops-agent.md)) |

Ask `homelab-sre` through the UI or A2A. The canonical A2A endpoint is the controller Service, `http://kagent-controller.kagent.svc.cluster.local:8083/api/a2a/kagent/homelab-sre/`; the UI Ingress proxies the same path (`https://kagent.cosmos.cboxlab.com/api/a2a/kagent/homelab-sre/`, a JSON-RPC `message/send` through it was verified on 2026-10-26 in plan 0019).

## Telegram bot and alert triage

`telegram-bot.yaml` runs `ghcr.io/kmjayadeep/kagent-telegram-bot` (source in the `docker-images` repository). It long-polls Telegram and forwards messages from the operator chat to `homelab-sre` over A2A (one session per chat, `/new` resets), and serves `POST /alertmanager` for Alertmanager: every firing or resolved alert is posted to the chat, and a firing group triggers one agent investigation per hour whose result is posted too (repeat notifications whose alerts all started more than an hour ago are never investigated again, so a bot restart cannot re-trigger one). Token and chat id come from Vault `services/telegram/kagent-bot`; a NetworkPolicy admits only Alertmanager pods to the webhook. Alertmanager's receiver `kagent-sre` (`webhook_configs` → `http://kagent-telegram-bot.kagent.svc.cluster.local:8080/alertmanager`, `send_resolved: true`) and its `severity =~ "warning|critical"` route with `continue: true` live in the Vault-held Alertmanager config (`platform/monitoring/alertmanager`), not in Git; edit that document file-to-file and validate with `amtool check-config` before writing it back.

## Flux change verification and scheduled tasks

Flux notification-controller sends events to the existing Alertmanager through the `alertmanager` Provider in `clusters/titania/infra/flux-notifications/` (Alert `flux-changes`, `eventSeverity: error`: every namespace with Kustomizations or HelmReleases listed explicitly, dependency waits excluded). Only failures are sent; a healthy change is not an event for the agent, and a workload broken by a change surfaces through the Prometheus alerts instead. The Vault-held Alertmanager config routes `alertname =~ "^Flux.*"` first and only to receiver `kagent-flux` (`POST /flux` on the bot, `send_resolved: false`, grouped by namespace, 2m group wait), so Flux events never reach the e-mail or operator Telegram receivers. The bot waits `FLUX_VERIFY_DELAY_SECONDS` (120) so transient errors can heal, then asks `homelab-sre` to investigate the failing namespace (at most 600 characters, may hand a fix to `homelab-gitops`), once per `FLUX_DEDUP_SECONDS` (600). An answer starting with `OK` (healed) is logged, not posted. When a new app namespace is bootstrapped, add it to the Alert's `eventSources`.

Scheduled tasks are CronJobs in `scheduled-tasks.yaml` that POST a JSON body `{agent, prompt, title}` to the bot's `/task` endpoint; the bot calls that agent over A2A and posts the answer to the alert chat with the title. Run one by hand with `kubectl -n kagent create job --from=cronjob/kagent-daily-report manual-report`. The NetworkPolicy admits only Alertmanager pods and the CronJob pods (label `app.kubernetes.io/component: scheduled-task`) to the bot's port.

## Merge policy (ADR 0007)

`/gpu` (plan 0035) switches the B60 without a model: the bot reads and calls the GPU portal over `http://gpu-portal.gpu-portal.svc.cluster.local:8080` (env `GPU_PORTAL_URL`), admitted by a rule in the portal's NetworkPolicy. Leaving Wolf takes a second press, because a running game is killed.

The bot, not an agent, decides merges, authenticated as the same GitHub App. Renovate PRs whose body table lists only `patch`, `digest`, `pin` or `pinDigest` updates, with no `critical-infra` label, green check runs, a clean mergeable state and a `Verdict: merge` review comment from the App are merged automatically and announced in Telegram. Every other reviewed Renovate PR and every `kagent/*` PR with green checks is posted once per head SHA with Merge and Skip buttons; the bot re-reads the PR before merging on the button press. Decisions leave marker comments on the PR. `/prs` in the chat runs a pass immediately; otherwise a pass runs every 30 minutes and after each gitops scheduled task. Widening the policy means editing the `AUTOMERGE_*` or `GITHUB_REPOS` environment in `telegram-bot.yaml` and amending the ADR.

`kmjayadeep/homelab-docker-stacks` is in `GITHUB_REPOS` with stricter handling ([plan 0033](../../../../plans/0033-kagent-docker-stacks-triage.md)), because a merge to its `main` runs `docker compose up -d --wait` for the changed stacks at once and its pull requests have no CI. `DEPLOY_ON_MERGE_REPOS` means: never merged automatically; every reviewed PR gets Merge and Skip buttons; a Merge press is refused while a workflow run on `main` is still going; after the merge the bot follows the deploy run of the merge commit and posts whether it succeeded. `SQUASH_MERGE_REPOS` makes the bot squash there, since the ruleset requires linear history. A pull request from a fork is posted with its verdict but without a Merge button. The deploy check needs the App's Actions read permission; without it the bot merges on the button press and says the run cannot be read.

`kmjayadeep/docker-images` is in `GITHUB_REPOS` as an ordinary repository. Its pull requests have no checks, and the automatic path requires a green check, so every reviewed PR there is a Merge/Skip question too. A merge rebuilds and pushes all images; nothing is deployed until an image tag is bumped here.

## UI credentials

The Ingress requires HTTP basic auth (`ui-basic-auth.yaml`). Username and password live in Vault at `apps/kagent/ui-basic-auth`; External Secrets renders the bcrypt htpasswd line into Secret `kagent-ui-basic-auth`. Read them (never paste the password into chat or commits):

```bash
cd ~/workspace/homelab/homelab-iac/vault-config
direnv exec . vault kv get -field=username -mount=homelab/kv apps/kagent/ui-basic-auth
direnv exec . vault kv get -field=password -mount=homelab/kv apps/kagent/ui-basic-auth
```

Rotate: `printf '%s\n' "<new password>" | direnv exec . ./import-kagent-ui-basic-auth.sh <username>` (or pipe from `pass`), then wait for the ExternalSecret refresh or force-sync it; ingress-nginx picks the Secret up without a restart. Browsers may need the credentials re-entered. A2A calls through the Ingress need `-u` as well; the Telegram bot and the agents use the controller Service in-cluster and are not affected.

- Risk removed: the UI is no longer open to anyone on the LAN/VPN.

## Rotate the GitHub App key

Generate a new private key on the App, run `../homelab-iac/vault-config/import-github-kagent-gitops-app.sh <app_id> <installation_id> < new.pem`, wait for the `ExternalSecret` refresh (or force-sync), then restart the kmcp-managed Deployment by hand, because Reloader cannot annotate it from Git: `kubectl -n kagent rollout restart deploy/github-mcp`. Delete the old key on the App afterwards.

## Rotate the Grafana token

Create a new token for the Grafana service account `kagent-mcp` (Viewer), import it with `../homelab-iac/vault-config/import-grafana-kagent-token.sh`, wait for the `ExternalSecret` refresh (or force-sync), and Reloader restarts `grafana-mcp`. Delete the old token in Grafana.

## Credentials lent to Skarp

`skarp-credentials.yaml` renders the GitHub App key and the UI login a second time for [Skarp](../skarp/README.md#borrowed-credentials), until it has its own Vault role. Rotating either one also changes Skarp's.

## Change the model

To change one agent's policy, set its `spec.modelConfig` (in `agent-*.yaml`) to `sensitive` or `frontier`; the default is `local-first`. To change what a router means for everyone, edit the LiteLLM HelmRelease (`local-first`/`sensitive` entries, `router_settings.fallbacks`, `frontier` alias), see [the LiteLLM README](../litellm/README.md#routers). Pinning a raw LiteLLM name such as `qwen-intel` or `deepseek-v4-pro` in a `ModelConfig` also works. Confirm with a chat in the UI and the LiteLLM spend log for the `kagent` key, which also shows whether a call was answered locally or by the fallback.

## Rotate the LiteLLM key

1. Create a new virtual key in the LiteLLM Admin UI and import it with `../homelab-iac/vault-config/import-litellm-kagent-key.sh` (stdin only).
2. Wait for the `ExternalSecret` to refresh (1h) or annotate it with `force-sync`.
3. Agent pods are created by the controller and are not watched by Reloader. They all carry the label `app=kagent`, so restart every agent at once with operator approval:

   ```bash
   kubectl -n kagent rollout restart deployment -l app=kagent
   ```

   That is `homelab-sre`, `homelab-gitops`, `music-curator`, `movie-curator`, `finance-curator`, `home` and `vartha-editor`; check with `kubectl -n kagent get deploy -l app=kagent`. The chart-default agents, including `k8s-agent`, are disabled in `helm-release.yaml` and have no Deployment. A single agent can be restarted by name (`deployment/<agent>`).
4. Revoke the old key in LiteLLM.

## Risks

- Tool output is sent to the configured model provider. With `local-first` that is the local backend most of the time, but any call can fall back to DeepSeek or, if that fails too, OpenRouter's free router (busy slot, late first token, backend down), so treat every tool result as leaving the cluster. Use the `sensitive` ModelConfig to keep an agent local.
- Sessions and memory live in the `kagent` database on Helios, which is in the hourly Restic backup set.

## Calling an agent from inside the cluster

The A2A endpoint in-cluster is `http://kagent-controller.kagent.svc.cluster.local:8083/api/a2a/kagent/<agent>/` (JSON-RPC 2.0, `message/send`, with the query as a text part in `params.message.parts`); it needs no basic auth, whereas the same path through the Ingress requires the UI credentials. Only the agent's final message is returned as the task artifact, and the earlier messages are available in the session history.
