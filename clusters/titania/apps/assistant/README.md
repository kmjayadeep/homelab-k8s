# assistant

Personal assistant from the private `kmjayadeep/assistant` repository. One Go process (`assistant-core`) runs the REST API and the River job worker, and serves the PWA. URL: `https://assistant.cosmos.cboxlab.com` (LAN/VPN, like the other `cosmos` hosts). Everything under `/api/` needs a password sign-in.

- `deploy.yaml`: `assistant-core`, one replica with `Recreate` rollouts because migrations run at start-up. Distroless, non-root, read-only root filesystem, no service account token. `/readyz` checks the database; `/healthz` is liveness. Idle memory is about 15 MiB.
- `external-secret.yaml`: namespaced `SecretStore` (Vault role `assistant`, defined in `homelab-iac`) and two ExternalSecrets:
  - `ghcr-secret-vault`: pull secret from `services/ghcr/assistant-pull`, used by the Deployment and the ImageRepository.
  - `assistant-core-env`: `DATABASE_URL` (Helios PostgreSQL database `assistant`, password from `services/postgresql/assistant`), `AUTH_PASSWORD_HASH` and `SESSION_KEY` from `apps/assistant/core`, `LLM_API_KEY` from `apps/litellm/assistant` (LiteLLM virtual key alias `assistant`).
- `ing.yaml`: proxy buffering is off and the read timeout is 600 s, because chat replies stream as server-sent events.
- `image-update.yaml` and `image-update-automation.yaml`: the assistant repo's `Image` workflow pushes `ghcr.io/kmjayadeep/assistant-core:<UTC YYYYmmddHHMMSS>` on every push to its `main`; Flux commits the newest tag here, the same way as taskplanner.

LiteLLM is reached in-cluster at `litellm.litellm.svc.cluster.local:4000`; the core picks the `local-first`, `sensitive` or `frontier` router per chat.
