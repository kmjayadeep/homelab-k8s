# cloudflared

Connector for the Cloudflare Tunnel `titania`, which publishes selected apps on
the internet without open ports or a public IP. Cloudflare terminates HTTPS and
sends each public hostname down the tunnel; the connector dials out only.

| Public hostname | In-cluster target |
|---|---|
| `binnie.cboxlab.com` | `http://binnie.binnie.svc.cluster.local:8080` |
| `llm.cboxlab.com` (not created yet, see [LiteLLM](#litellm)) | `http://litellm.litellm.svc.cluster.local:4000` |

- The tunnel is remotely managed: public hostnames and targets are set in the
  Zero Trust dashboard (Networks → Tunnels → `titania`), which also creates the
  proxied DNS records.
- The connector token is in Vault `services/cloudflare/tunnel-titania`
  (`token`), imported with `../homelab-iac/vault-config/import-cloudflared-tunnel-token.sh`
  (stdin only), and read through the namespaced `vault` store (role `cloudflared`).
- `network-policy.yaml` limits egress to DNS, Binnie's port, LiteLLM's port and
  the public internet. To publish another app, add its hostname in the dashboard **and**
  an egress rule for its pods and port here.
- Binnie returns 404 for `/admin` on requests that came through Cloudflare;
  a WAF custom rule on `binnie.cboxlab.com` with path starting `/admin` blocks
  it at the edge as well. Home access at `binnie.cosmos.cboxlab.com` is unaffected.
- Rollback: delete the public hostname in the dashboard, or scale the
  Deployment to 0.

## LiteLLM

The egress rule for LiteLLM is in `network-policy.yaml`; the hostname is not
created yet. LiteLLM serves the model API, the Admin UI, key management,
`/config/update` and the kagent A2A gateway on one port, so the edge rules go
in before the hostname. In this order, all in the Cloudflare dashboard unless
noted:

1. Confirm the pod label the egress rule selects:
   `kubectl -n litellm get pods -l app.kubernetes.io/instance=litellm`.
2. WAF custom rule, action Block: host is `llm.cboxlab.com` and the path is not
   one of the API paths the client needs, for example `/v1/chat/completions`,
   `/v1/models`, `/v1/embeddings`. This keeps `/ui`, `/key`, `/config`,
   `/model`, `/spend`, `/sso` and `/a2a` off the internet. A rule for a
   hostname with no route yet is harmless.
3. Rate-limiting rule on the hostname, to slow key guessing.
4. Optional: a Cloudflare Access application with a service token, if the
   client can send the `CF-Access-Client-Id` and `CF-Access-Client-Secret`
   headers. Requests without them then never reach LiteLLM.
5. In LiteLLM, a dedicated virtual key for public use: only the models it
   needs, a budget, rate limits, an expiry, and no agent access (see "kagent
   agents" in [the LiteLLM README](../litellm/README.md)). Never use the master
   key on this hostname. Store the key per `../homelab-iac/vault-config/PATHS.md`
   if a workload needs it.
6. Add the public hostname on the tunnel, then run the checks below.

Consequences:

- Cloudflare terminates TLS and sees prompts and answers in clear text. The
  `sensitive` router's promise that nothing leaves the cluster does not hold
  for requests that arrive this way; leave it off the public key.
- Cloudflare ends a request that returns no bytes for about 100 seconds (HTTP
  524). Use streaming; a cold 100K-token prompt needs about 85 s of prefill.
- Home access at `litellm.cosmos.cboxlab.com` and in-cluster clients are
  unaffected.
- Rollback: delete the public hostname, or revert the egress rule.

Check:

```sh
kubectl -n cloudflared get pods
curl -sI https://binnie.cboxlab.com/healthz   # 200
curl -sI https://binnie.cboxlab.com/admin/    # 404 or 403
# After the LiteLLM hostname exists:
curl -s -o /dev/null -w '%{http_code}\n' https://llm.cboxlab.com/v1/models   # 401 without a key
curl -s -o /dev/null -w '%{http_code}\n' https://llm.cboxlab.com/ui/         # 403 from the WAF
```
