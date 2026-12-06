# cloudflared

Connector for the Cloudflare Tunnel `titania`, which publishes selected apps on
the internet without open ports or a public IP. Cloudflare terminates HTTPS and
sends each public hostname down the tunnel; the connector dials out only.

| Public hostname | In-cluster target |
|---|---|
| `binnie.cboxlab.com` | `http://binnie.binnie.svc.cluster.local:8080` |

- The tunnel is remotely managed: public hostnames and targets are set in the
  Zero Trust dashboard (Networks → Tunnels → `titania`), which also creates the
  proxied DNS records.
- The connector token is in Vault `services/cloudflare/tunnel-titania`
  (`token`), imported with `../homelab-iac/vault-config/import-cloudflared-tunnel-token.sh`
  (stdin only), and read through the namespaced `vault` store (role `cloudflared`).
- `network-policy.yaml` limits egress to DNS, Binnie's port and the public
  internet. To publish another app, add its hostname in the dashboard **and**
  an egress rule for its pods and port here.
- Binnie returns 404 for `/admin` on requests that came through Cloudflare;
  a WAF custom rule on `binnie.cboxlab.com` with path starting `/admin` blocks
  it at the edge as well. Home access at `binnie.cosmos.cboxlab.com` is unaffected.
- Rollback: delete the public hostname in the dashboard, or scale the
  Deployment to 0.

Check:

```sh
kubectl -n cloudflared get pods
curl -sI https://binnie.cboxlab.com/healthz   # 200
curl -sI https://binnie.cboxlab.com/admin/    # 404 or 403
```
