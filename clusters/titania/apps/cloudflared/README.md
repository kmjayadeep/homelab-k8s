# cloudflared

Connector for the Cloudflare Tunnel `titania`, which publishes selected apps on
the internet without open ports or a public IP. Cloudflare terminates HTTPS and
sends each public hostname down the tunnel; the connector dials out only.

| Public hostname | In-cluster target |
|---|---|
| `binnie.cboxlab.com` | `http://binnie.binnie.svc.cluster.local:8080` |
| `skarp.cboxlab.com` (see [Skarp](../skarp/README.md#login)) | `http://skarp.skarp.svc.cluster.local:80` |
| `llm.cboxlab.com` (see [LiteLLM](#litellm)) | `http://litellm.litellm.svc.cluster.local:4000` |

- The tunnel is remotely managed, and its routes, DNS records, WAF and
  rate-limit rules are Terraform in `../homelab-iac/cloudflare/` (since
  2026-12-09). Terraform owns the whole route list and every zone WAF and
  rate-limit rule, so a change made in the Zero Trust dashboard is undone by
  the next apply: change the Terraform instead.
- The connector token is in Vault `services/cloudflare/tunnel-titania`
  (`token`), imported with `../homelab-iac/vault-config/import-cloudflared-tunnel-token.sh`
  (stdin only), and read through the namespaced `vault` store (role `cloudflared`).
- `network-policy.yaml` limits egress to DNS, Binnie's port, LiteLLM's port,
  Skarp's port and the public internet. To publish another app, add its route in
  `homelab-iac/cloudflare/tunnel.tf` **and** an egress rule for its pods and
  port here.
- Binnie returns 404 for `/admin` on requests that came through Cloudflare;
  a WAF custom rule on `binnie.cboxlab.com` with path starting `/admin` blocks
  it at the edge as well (403). Home access at `binnie.cosmos.cboxlab.com` is
  unaffected.
- Rollback: remove the route in `tunnel.tf` and apply, or scale the
  Deployment to 0.

## LiteLLM

`llm.cboxlab.com` is live (2026-12-09) for apps that authenticate with a
LiteLLM virtual key. LiteLLM serves the model API, the Admin UI, key
management, `/config/update` and the kagent A2A gateway on one port. At the
edge, in `homelab-iac/cloudflare/waf.tf`:

- A WAF rule blocks every path on `llm.cboxlab.com` except
  `/v1/chat/completions`, `/v1/models` and `/v1/embeddings`, keeping `/ui`,
  `/key`, `/config`, `/model`, `/spend`, `/sso` and `/a2a` off the internet.
  **It is disabled for now** (`litellm_ui_public = true`), so the Admin UI is
  public behind LiteLLM's own login (master-key login is off,
  `disable_env_credential_login`). Set `litellm_ui_public = false` and apply to
  close it.
- A rate-limit rule allows 50 requests per 10 s per IP on those API paths (the
  Free plan allows only a 10 s window and path matching).

Still to do: a dedicated LiteLLM virtual key for public use, with only the
models it needs (not `sensitive`), a budget, rate limits, an expiry, and no
agent access (see "kagent agents" in [the LiteLLM README](../litellm/README.md)).
Never use the master key on this hostname. Store the key per
`../homelab-iac/vault-config/PATHS.md` if a workload needs it.

Consequences:

- Cloudflare terminates TLS and sees prompts and answers in clear text. The
  `sensitive` router's promise that nothing leaves the cluster does not hold
  for requests that arrive this way; leave it off the public key.
- Cloudflare ends a request that returns no bytes for about 100 seconds (HTTP
  524). Use streaming; a cold 100K-token prompt needs about 85 s of prefill.
- Home access at `litellm.cosmos.cboxlab.com` and in-cluster clients are
  unaffected.
- Rollback: remove the LiteLLM route and DNS record in
  `homelab-iac/cloudflare/tunnel.tf` and apply, or revert the egress rule.

Check:

```sh
kubectl -n cloudflared get pods
kubectl -n litellm get pods -l app.kubernetes.io/instance=litellm   # pods the egress rule selects
curl -sI https://binnie.cboxlab.com/healthz   # 200
curl -sI https://binnie.cboxlab.com/admin/    # 403
curl -s -o /dev/null -w '%{http_code}\n' https://llm.cboxlab.com/v1/models   # 401 without a key
curl -s -o /dev/null -w '%{http_code}\n' https://llm.cboxlab.com/ui/         # 200 now; 403 once litellm_ui_public = false
```
