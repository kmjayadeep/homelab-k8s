# Plan 0037: Play on Wolf over Tailscale, from outside and with friends

- Status: Draft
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

In scope: the sidecar and its credential, the tailnet ACL and sharing, a friends profile in Wolf, an egress NetworkPolicy that keeps Wolf's apps off the LAN and the cluster, and an amendment to ADR 0010. Out of scope: Wake-on-LAN, starting Wolf from outside (the Telegram `/gpu` command of [plan 0035](0035-gpu-quick-switch.md) already works remotely), and Tailscale Funnel.

## Starting state and prerequisites

Verified on 2026-12-05:

- **Addresses Wolf hands out** (Wolf source, `stable` branch). `serverinfo` reports the address the request arrived on (`get_host_ip(request)`). The launch reply's `sessionUrl0` carries a fake per-session IP (`WOLF_USE_RTSP_FAKE_IP`, default on) that only tags the RTSP session; Moonlight connects to the address it already uses. Video and audio go to the source of the client's PING. So LAN clients on `192.168.1.184` and tailnet clients on `wolf` work side by side with no Wolf setting changed.
- **Identities do not depend on hostnames.** Moonlight knows Wolf by `uuid` and certificate in `config.toml` (display name `hostname = "Wolf"`). Steam keeps its login in the `WolfSteam` home on `wolf-state`; the Steam container's hostname is a random container ID on every launch (`de22a2320e04` on 2026-12-03) and Steam did not ask for Steam Guard again. The pod hostname changes on every restart and nothing uses it. Tailscale identifies the device by the node key in its state directory; `TS_HOSTNAME=wolf` fixes the name.
- **Shared devices in another tailnet** usually keep their 100.x address, but get a different one if it is taken there (Tailscale docs). Friends use the address or MagicDNS name their own client shows. Wolf sees each friend device at one stable address in the operator's tailnet, which is all it needs.
- The Wolf pod has no ServiceAccount token (`automountServiceAccountToken: false`) and an ingress-only NetworkPolicy. All Wolf apps run in the dind sidecar and share the pod's network namespace, so today any app (Firefox, Desktop xfce) can reach the LAN and cluster Services.
- All apps of the `user` profile run with the operator's Steam login and library.
- Vault taxonomy (`homelab-iac/vault-config/PATHS.md`): credentials issued by another service live at `services/<service>/<identity>`, so the Tailscale OAuth client goes to `services/tailscale/wolf`. This repository is public.

Not verified:

- **Quarantine.** Tailscale lets a shared device answer connections but not start them. Every Moonlight flow starts at the client (HTTPS, RTSP, control, and the video and audio PINGs), so this should work. Step 1 tests it with a real share.
- **Direct path.** Whether friends reach the sidecar directly or through a DERP relay. The pod sits behind Cilium's SNAT and the home router; DERP is too slow for game streaming.
- **Upload bandwidth.** Each remote stream needs 10–20 Mbps of the home upload.

Approvals needed:

- creating the tag, OAuth client, ACL and shares in the Tailscale admin console (operator only)
- adding the Vault policy, role and value (homelab-iac)
- merging each PR
- every friend's pairing (the operator enters the PIN, as today)

Before touching Vault, ESO or the store, read the documents AGENTS.md lists. Never put the OAuth secret, a profile PIN or a pairing URL in Git, a plan or a command line.

## Steps and gates

1. **Feasibility, by hand.** With Wolf running, start a throwaway tailscaled in the pod's network namespace (`kubectl debug` with the `tailscale/tailscale` image, userspace off, a one-off ephemeral auth key typed in and never logged). Share that device with a friend (or a second account of the operator). From a phone on mobile data, add the device in Moonlight, pair, and stream Test ball, then a game. Gate: pairing and a 5-minute stream work for the shared device; `tailscale ping` shows `direct`; the TV streams on the LAN at the same time. If the shared device fails after the handshake, check the quarantine first.
2. **Tailscale admin.**
   - Create `tag:wolf`, owned by the operator, and an OAuth client limited to issuing keys for `tag:wolf`.
   - ACL: the operator's devices and each shared friend may reach `tag:wolf` only on TCP 47984, 47989 and 48010 and UDP 47999, 48100 and 48200; `tag:wolf` has no access to anything.
   - Gate: the ACL preview denies every other device and port, and denies `tag:wolf` to anything.
3. **Vault and ESO.**
   - Store the OAuth client secret at `services/tailscale/wolf` with stdin and no logging.
   - In homelab-iac, add a policy and Kubernetes auth role for a new `wolf` ServiceAccount `external-secrets-vault`, read-only on that path, and a `PATHS.md` row.
   - In this repo, add a namespaced `SecretStore` (`https://vault.vault.svc.cluster.local:8200`, `caProvider` ConfigMap `vault-ca-cert`) and an `ExternalSecret` for `TS_AUTHKEY`, with `?ephemeral=false&preauthorized=true` appended in the template so the device keeps its identity and needs no approval.
   - Gate: the ExternalSecret is Ready; check key names only.
4. **Sidecar.** A native sidecar (`restartPolicy: Always` init container) with the `tailscale/tailscale` image pinned by digest.
   - Environment: `TS_HOSTNAME=wolf`, `TS_EXTRA_ARGS=--advertise-tags=tag:wolf`, `TS_USERSPACE=false`, `TS_KUBE_SECRET=""` (no ServiceAccount token).
   - State: `TS_STATE_DIR` on `wolf-state` under `tailscale/`, so the device keeps its name and 100.x address across restarts and GPU switches. The directory holds the node key: treat it like `cfg/key.pem`. Losing it makes `wolf` a new device, and every friend must accept a new share.
   - Capabilities `NET_ADMIN` and `NET_RAW` and `/dev/net/tun` instead of privileged; small requests and limits; Reloader annotation for the Secret.
   - Gate: `wolf` is online while Wolf runs and offline after a switch away; its address is unchanged after a pod restart; LAN clients are unaffected.
5. **Keep Wolf's apps off the LAN and the cluster.** An egress NetworkPolicy for the Wolf pod: allow DNS to kube-dns and the internet (`0.0.0.0/0` except `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` and `100.64.0.0/10`). Replies to inbound flows, including streams to LAN clients, are unaffected because policies are stateful. Tailscale's encapsulated traffic leaves the pod to public addresses and stays allowed. Gate: from Desktop xfce inside Wolf, the home router, `jellyfin.cosmos.cboxlab.com`'s LAN address and a cluster Service do not answer; Steam downloads still work; the TV and a tailnet client still stream.
6. **Friends profile.** In `apps.toml` ([plan 0034](0034-wolf-config-in-git.md)), add a `friends` profile with only the apps the operator chooses: its own Steam runner with a different `runner.name` (for example `WolfSteamFriends`), so it gets its own home and the friend logs in to their own Steam account; no Firefox, Desktop or Kodi. Give the `user` profile a PIN. The PIN is a secret and this repository is public: keep it in Vault (for example `services/wolf/profile-pins`), mount it through an ExternalSecret, and let the `wolf-config` merge script add it to the profile at start. Gate: a friend's Wolf UI shows `friends` without a PIN prompt and `User` only after the PIN; the friend's Steam home is separate from `WolfSteam`.
7. **Invite a friend.** Share `wolf` from the admin console, add the friend to the ACL, and have them add the address or name their Tailscale client shows. Pair with the PIN as usual. Revoking: unshare the device and remove their client in Wolf (`POST /api/v1/unpair/client`). Gate: a friend streams for 10 minutes, directly, while the TV streams on the LAN; Wolf logs each client with its own address; no `EVP_DecryptFinal_ex failed`.
8. **Docs.** Amend ADR 0010: Wolf is reachable from the tailnet and from shared friends; the tailnet ACL, the profile PIN and the egress policy are part of its access control besides pairing. Document inviting and revoking a friend in `clusters/titania/apps/wolf/README.md`. Record the remote Moonlight settings under Outcome.

Lobbies: a friend in Wolf UI can see open lobbies. Create lobbies the friend should not join with a PIN.

## Validation and rollback

- Local: `kustomize build clusters/titania/apps/wolf | kubectl apply --dry-run=server -f -` after each manifest change; the merge script's tests after step 6.
- Stop quickly: disable the `wolf` device or the shares in the Tailscale admin console. The LAN path is untouched.
- Rollback: revert the PRs. The Vault values and the tailnet device remain; remove them only with approval.

## Outcome

Not started.
