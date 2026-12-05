# assistant

Personal assistant PWA from the `kmjayadeep/assistant` repository. For now this is only the web UI, a clickable mockup on sample data with no backend or database. URL: `https://assistant.cosmos.cboxlab.com` (LAN/VPN, like the other `cosmos` hosts).

- `deploy.yaml`: `assistant-web` is unprivileged nginx serving the static build on 8080, with a read-only root filesystem and `/tmp` as an emptyDir. Probes use `/healthz`.
- `external-secret.yaml`: namespaced `SecretStore` (Vault role `assistant`) and `ghcr-secret-vault`, a `dockerconfigjson` pull secret from Vault `services/ghcr/assistant-pull` (property `dockerconfigjson`). The image is private, like the repository, and both the Deployment and the ImageRepository use this secret. The Vault role and policy live in `homelab-iac` (a separate repository).
- `image-update.yaml` and `image-update-automation.yaml`: the assistant repo's `Image` workflow pushes `ghcr.io/kmjayadeep/assistant-web:<UTC YYYYmmddHHMMSS>` on every push to its `main`. The ImagePolicy picks the newest timestamp, and the automation commits the tag here, the same way as taskplanner. The first commit uses `:latest` until the automation writes the first timestamp tag.

Later phases add the core API, MCP tool servers, an ExternalSecret and a Postgres database in this namespace. See the design pages linked from the assistant repo's README.
