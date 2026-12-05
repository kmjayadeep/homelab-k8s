# Plan 0037: Play on Wolf over Tailscale, from outside and with friends

- Status: In progress
- Owner: operator
- Related ADR: [ADR 0010](../adrs/0010-wolf-game-streaming-b60.md) (amended by this plan: Wolf is no longer LAN-only)

## Goal and scope

Moonlight clients reach Wolf only on the LAN at `192.168.1.184`. Goal: the operator plays from outside the home, and friends who are not in the operator's tailnet can play too, without exposing anything to the internet.

Change: Wolf joins the tailnet as its own device, `wolf`, through a Tailscale sidecar in the Wolf pod. The operator's devices reach it directly; each friend gets the `wolf` device shared into their own tailnet. The LAN path through MetalLB stays as it is, so the TV and other LAN clients without Tailscale are unaffected.

Why a sidecar, compared with the alternatives:

| Option | Friends outside the tailnet | Client IPs at Wolf | Verdict |
|---|---|---|---|
| Tailscale sidecar in the Wolf pod, shared per friend | Yes, through device sharing | Each device's own tailnet address | Chosen |
| Existing subnet router on a Proxmox node | No: a shared device does not share its subnet routes (Tailscale docs, "Sharing and subnets") | One SNAT address for all remote devices | Fine for the operator alone, one remote client at a time; not for friends |
| Inviting friends into the tailnet | Yes | Kept | Rejected: they would see the whole tailnet and the subnet routes |
| Tailscale Kubernetes operator proxy | Yes | One proxy address | Rejected: Wolf keys sessions by client IP (the 2026-11-29 `EVP_DecryptFinal_ex` failure) |
| Port forward on the home router | Yes | Kept | Rejected: exposes the unauthenticated pairing page to the internet |

In scope: the sidecar and its credential, the `tag:wolf` tag and sharing, a friends profile with its own Steam, and an amendment to ADR 0010. Out of scope: Wake-on-LAN, starting Wolf from outside (the Telegram `/gpu` command of [plan 0035](0035-gpu-quick-switch.md) already works remotely), and Tailscale Funnel.

## Starting state and prerequisites

Verified on 2026-12-05:

- **Addresses Wolf hands out** (Wolf source, `stable` branch). `serverinfo` reports the address the request arrived on (`get_host_ip(request)`). The launch reply's `sessionUrl0` carries a fake per-session IP (`WOLF_USE_RTSP_FAKE_IP`, default on) that only tags the RTSP session; Moonlight connects to the address it already uses. Video and audio go to the source of the client's PING. So LAN clients on `192.168.1.184` and tailnet clients on `wolf` work side by side with no Wolf setting changed.
- **Identities do not depend on hostnames.** Moonlight knows Wolf by `uuid` and certificate in `config.toml` (display name `hostname = "Wolf"`). Steam keeps its login in the `WolfSteam` home on `wolf-state`; the Steam container's hostname is a random container ID on every launch (`de22a2320e04` on 2026-12-03) and Steam did not ask for Steam Guard again. The pod hostname changes on every restart and nothing uses it. Tailscale identifies the device by the node key in its state directory; `TS_HOSTNAME=wolf` fixes the name.
- **Shared devices in another tailnet** usually keep their 100.x address, but get a different one if it is taken there (Tailscale docs). Friends use the address or MagicDNS name their own client shows. Wolf sees each friend device at one stable address in the operator's tailnet, which is all it needs.
- The Wolf pod has no ServiceAccount token (`automountServiceAccountToken: false`) and an ingress-only NetworkPolicy. All Wolf apps run in the dind sidecar and share the pod's network namespace, so today any app (Firefox, Desktop xfce) can reach the LAN and cluster Services.
- All apps of the `user` profile run with the operator's Steam login and library.
- **Precedent: the Valheim servers** (`homelab-iac/cosmos/ansible-valheim`) run Tailscale on each VM and are shared with the operator's friends, who play over it without a relay. That shows device sharing (with Tailscale's quarantine, which lets a shared device only answer connections) works for a client-initiated UDP game from this home network, and that direct paths form. Moonlight's flows all start at the client too. The remaining difference is that Wolf's Tailscale runs inside a pod, behind Cilium's SNAT as well as the home router.
- Vault taxonomy (`homelab-iac/vault-config/PATHS.md`): credentials issued by another service live at `services/<service>/<identity>`, so the Tailscale OAuth client goes to `services/tailscale/wolf`. This repository is public.

Not verified:

- **Direct path from inside the pod.** Whether a direct connection forms through Cilium's SNAT and the home router, as it does for the Valheim VMs. A DERP relay is too slow for game streaming. Checked at the sidecar's gate; if it fails, run Tailscale on the node's network instead.
- **Upload bandwidth.** Each remote stream needs 10–20 Mbps of the home upload.

Approvals needed:

- creating the tag, OAuth client and shares in the Tailscale admin console (operator only)
- adding the Vault policy, role and value (homelab-iac)
- merging each PR
- every friend's pairing (the operator enters the PIN, as today)

Before touching Vault, ESO or the store, read the documents AGENTS.md lists. Never put the OAuth secret or a pairing URL in Git, a plan or a command line.

## Steps and gates

1. **Tailscale admin.**
   - Create `tag:wolf`, owned by the operator (`autogroup:admin`), and an OAuth client limited to issuing keys for `tag:wolf`. The tag is only there because OAuth-issued keys must carry one.
   - No port rules: the friends are trusted (operator's decision, 2026-12-05). Check only that the policy lets the operator's devices and `autogroup:shared` reach `tag:wolf` (the default allow-all policy does).
   - Gate: the policy preview shows the operator's devices and shared users reaching `tag:wolf`.
2. **Vault and ESO.**
   - Store the OAuth client secret at `services/tailscale/wolf` with stdin and no logging.
   - In homelab-iac, add a policy and Kubernetes auth role for a new `wolf` ServiceAccount `external-secrets-vault`, read-only on that path, and a `PATHS.md` row.
   - In this repo, add a namespaced `SecretStore` (`https://vault.vault.svc.cluster.local:8200`, `caProvider` ConfigMap `vault-ca-cert`) and an `ExternalSecret` for `TS_AUTHKEY`, with `?ephemeral=false&preauthorized=true` appended in the template so the device keeps its identity and needs no approval.
   - Gate: the ExternalSecret is Ready; check key names only.
3. **Sidecar.** A native sidecar (`restartPolicy: Always` init container) with the `tailscale/tailscale` image pinned by digest.
   - Environment: `TS_HOSTNAME=wolf`, `TS_EXTRA_ARGS=--advertise-tags=tag:wolf`, `TS_USERSPACE=false`, `TS_KUBE_SECRET=""` (no ServiceAccount token).
   - State: `TS_STATE_DIR` on `wolf-state` under `tailscale/`, so the device keeps its name and 100.x address across restarts and GPU switches. The directory holds the node key: treat it like `cfg/key.pem`. Losing it makes `wolf` a new device, and every friend must accept a new share.
   - Capabilities `NET_ADMIN` and `NET_RAW` and `/dev/net/tun` instead of privileged; small requests and limits; Reloader annotation for the Secret.
   - Gate: `wolf` is online while Wolf runs and offline after a switch away; its address is unchanged after a pod restart; LAN clients are unaffected; from a phone on mobile data, `tailscale ping wolf` shows `direct` and a 5-minute stream runs. If the path stays on DERP, stop and move Tailscale to the node's network before continuing.
4. **Friends profile.** In `apps.toml` ([plan 0034](0034-wolf-config-in-git.md)), add a `friends` profile with its own Steam runner (a different `runner.name`, for example `WolfSteamFriends`), so it gets its own home and a friend logs in to their own Steam account. This is practical, not a restriction: one Steam account cannot run two games at once. Other apps are the operator's choice. No PIN on `user`. Gate: a friend's Wolf UI shows `friends`; its Steam home is separate from `WolfSteam`.
5. **Invite a friend.** Share `wolf` from the admin console and have them add the address or name their Tailscale client shows. Pair with the PIN as usual. Revoking: unshare the device and remove their client in Wolf (`POST /api/v1/unpair/client`). Gate: a friend streams for 10 minutes, directly, while the TV streams on the LAN; Wolf logs each client with its own address; no `EVP_DecryptFinal_ex failed`.
6. **Docs.** Amend ADR 0010: Wolf is reachable from the tailnet and from shared friends; Tailscale sharing and pairing are its access control. Document inviting and revoking a friend in `clusters/titania/apps/wolf/README.md`. Record the remote Moonlight settings under Outcome.

Not done, by choice (trusted friends): port-level ACL rules, an egress NetworkPolicy keeping Wolf's apps off the LAN and the cluster, and a PIN on the `user` profile. A friend in Wolf UI can open any profile and app, and apps run in the pod's network, so they can reach the LAN and cluster Services. Revisit these if Wolf is ever shared beyond close friends.

## Validation and rollback

- Local: `kustomize build clusters/titania/apps/wolf | kubectl apply --dry-run=server -f -` after each manifest change; the merge script's tests after step 4.
- Stop quickly: disable the `wolf` device or the shares in the Tailscale admin console. The LAN path is untouched.
- Rollback: revert the PRs. The Vault values and the tailnet device remain; remove them only with approval.

## Outcome

In progress: steps 1 to 3 done; the friends profile (step 4), inviting a friend (step 5) and the docs (step 6) remain.

Log:

- 2026-12-05: step 1. `tag:wolf` added to `tagOwners` and to the existing `group:gaming` grant beside `tag:valheim` (friends get access the same way as for Valheim); OAuth client with only Keys → Auth Keys → Write for `tag:wolf`.
- 2026-12-05: step 2. homelab-iac PR 169 merged and applied (role and policy `wolf`); the client secret was imported from `pass` through `import-tailscale-wolf-oauth.sh` without printing it. The ExternalSecret `tailscale-auth` is Ready with only `TS_AUTHKEY`.
- 2026-12-05: step 3. PR 690 merged. The sidecar first ran without a key (the Secret was optional by design) and Wolf stayed up on the LAN. After the key synced and Wolf restarted (no active sessions), it joined as `wolf.jaguar-woodpecker.ts.net`, `100.64.33.53`, `tag:wolf`; state in `tailscale/` on `wolf-state`. `netcheck` from the pod: UDP yes, IPv4 mapping does not vary by destination, global IPv6 present. From a LAN PC the path went from DERP (Frankfurt) to direct within seconds, through the node's SNAT address. LAN `192.168.1.184:47989` kept answering. The operator streamed from a phone on mobile data over Tailscale with the existing pairing.
