# nightshift

Nightshift, the overnight software factory from the private `kmjayadeep/nightshift` repository. One Go process (`core`) runs the REST API, the River pipeline worker and serves the PWA; build steps run the Pi agent as a child process (`/runner`). URL: `https://nightshift.cosmos.cboxlab.com` (LAN/VPN only, no Cloudflare tunnel). Everything under `/api/` needs a password sign-in.

- `deploy.yaml`: `nightshift`, one replica with `Recreate` rollouts because migrations run at start-up. Non-root, read-only root filesystem, no service account token. `/readyz` checks the database; `/healthz` is liveness. Model work only runs inside `SHIFT` (22:00-07:00, Europe/Zurich). Reloader restarts it when `nightshift-env` changes.
- `pvc.yaml`: `nightshift-work` (30 GiB, `local-path`) at `/var/lib/nightshift`: git mirrors, task worktrees, Pi config and sessions, and the shared Go and pnpm caches. All of it can be rebuilt from GitHub. The core writes Pi's `models.json` there at start-up; it reads the LiteLLM key from the environment, so the key is never on disk.
- `external-secret.yaml`: namespaced `SecretStore` (Vault role `nightshift`, defined in `homelab-iac`) and two ExternalSecrets:
  - `ghcr-secret-vault`: pull secret from `services/ghcr/nightshift-pull`, used by the Deployment and the ImageRepository.
  - `nightshift-env`: `DATABASE_URL` (Helios PostgreSQL database `nightshift`, password from `services/postgresql/nightshift`), `AUTH_PASSWORD_HASH` and `SESSION_KEY` from `apps/nightshift/core`, `LLM_API_KEY` from `apps/litellm/nightshift`, `GITHUB_TOKEN` from `services/github/nightshift`. Only the core process uses the GitHub token; the Pi runner gets an explicit environment without it, and merges are a deterministic core action.
- `image-update.yaml` and `image-update-automation.yaml`: the nightshift repo's `Image` workflow pushes `ghcr.io/kmjayadeep/nightshift:<UTC YYYYmmddHHMMSS>` on every push to its `main`; Flux commits the newest tag here, like binnie.
- `skarp-credentials.yaml`: this LiteLLM key and pull credential, lent to [Skarp](../skarp/README.md#borrowed-credentials) until it has its own Vault role.

LiteLLM is reached in-cluster at `litellm.litellm.svc.cluster.local:4000`; the planner and Pi both use `qwen-intel`, which has one llama.cpp slot, so Nightshift runs model calls one at a time.
