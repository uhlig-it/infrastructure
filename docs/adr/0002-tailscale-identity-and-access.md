# ADR 0002: Tailscale identity, tags, and CI access

Status: Accepted, 2026-12-05. The rollout procedure lives in [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md).

## 1. Context

Tailscale is a peer-to-peer WireGuard network wrapped in an identity and policy system. Every device is a node with a stable tailnet IP (`100.x` and an IPv6 address) and an identity. A node is either **user-owned** (created by a person's login, e.g. `suhlig@`) or **tag-owned** (a service identity such as `tag:server` or `tag:ci`). Applying a tag removes the user identity from the node; the Tailscale IP does not change.

The default ACL is allow-all, so the mesh currently lets every node reach every node at the network layer. That is a policy choice, not a property of the architecture. The fleet keeps the catch-all for now; tightening it is a separate change.

Tailscale SSH is a second gate. Even when the network ACL permits packets to port 22, the `ssh` section of the policy must also permit the source identity to log in as the destination OS user. Tailscale SSH has fixed rules about who may reach whom:

- user → own devices (`autogroup:self`);
- user → tagged devices (with a rule);
- tagged → tagged (with a rule);
- user → shared tagged devices.

**Tagged → user-owned is not allowed.** That is the reason CI cannot use Tailscale SSH to `shop` today: the CI runner is an ephemeral, OAuth-minted `tag:ci` node, while `shop` is owned by `suhlig@`.

### Historical note: why `--ssh` is on shop

`shop` enabled Tailscale SSH on 2026-09-18 (commit `ae7cd0d` in the archived `uhlig-it/shop` repo). The same day, the shop Pi came back after a 7.4-day outage (2026-09-11 to 2026-09-18), and the shell history shows `tailscale ssh shop` attempts immediately before the commit. The rationale was never written down. The evidence points to identity-based access during outage recovery: no SSH key distribution, and access from any tailnet device. This ADR records that reason so it is not lost; it is not a claim that the decision was made after a formal evaluation.

### Current state

- `neon`, `soda`, `opus`, and `pascal` are `tag:server`. `neon` and `soda` run Tailscale SSH; `opus` and `pascal` use key-based SSH.
- `shop` is user-owned and runs Tailscale SSH. CI reaches the other hosts with keys, but cannot reach `shop`.
- `pi5`, `wordclock`, `ha-kiosk`, `hansahaus`, and `fortcarsta` are user-owned service devices with key-based SSH.
- `pascal` publishes the Tailscale Service `svc:octoprint`; the policy auto-approves services only for `tag:server`.
- `shop` advertises `192.168.1.0/24`; `opus` advertises `192.168.10.0/24` and is the exit node. Both routes are manually approved today.
- The fleet runs `tailscale_up_skip: true`, so the `artis3n.tailscale` role installs Tailscale but does not run `tailscale up`; `tailscale_args` and tags are documentation, not enforcement.

## 2. Decision

Tag service devices by **nature**, add **role** tags where a rule needs them, and manage the tailnet policy, tags, and routes from this repo through the Tailscale API.

### Tags

| Tag | Meaning | Devices |
| --- | --- | --- |
| `tag:server` | General-purpose service host; services are added and replaced over time | `neon`, `soda`, `opus`, `shop`, `pi5` |
| `tag:appliance` | Fixed-purpose device managed as a unit | `pascal`, `hansahaus`, `fortcarsta`, `wordclock`, `ha-kiosk` |
| `tag:subnet-router` | Role: advertises a subnet route | `opus`, `shop` |
| `tag:exit-node` | Role: advertises itself as an exit node | `opus` |
| `tag:ci` | Ephemeral CI deploy runner; source-only, never a destination | CI runners |

Personal devices remain user-owned and untagged: `lima`, `tape`, `iPhone-Steffen`, `iPad-mini-6`. `iPhone181` belongs to another user and `Home-Server` carries `tag:dhbw`; neither is ours to tag.

### Source of truth and automation

- `playbooks/fleet/files/tailscale-policy.hujson` is the source of truth for the tailnet policy file. `playbooks/fleet/tailscale_policy.yml` applies it with `playbooks/fleet/files/tailscale_api.py`; the helper compares the desired and current policy semantically and posts only on drift. Manual admin-console edits are overwritten on the next run.
- `inventory/host_vars/*` carry the desired `tailscale_tags` and `tailscale_routes`. `playbooks/fleet/tailscale_tags.yml` applies them through the API with the same helper: tags are set exactly, and routes are merged into the enabled set. Both are idempotent.
- `playbooks/site.yml` includes both playbooks after `fleet/tailscale.yml`, so a full run converges the identity state.
- The API token lives in the vault as `vault_tailscale_api_token`. It is the only new manual prerequisite; see the runbook.

### SSH users

- Admin rules keep `autogroup:nonroot` and `root`. `suhlig` is covered as a nonroot user; `root` remains for the Hetzner hosts until they are standardized.
- CI to `tag:server` allows `root` and `suhlig` temporarily: `root` for `neon`/`soda`, `suhlig` for `shop`. The target is `suhlig` everywhere; drop `root` after the migration.
- Appliance rules are future-facing: no appliance runs Tailscale SSH today. The admin rule allows `suhlig` and `pi`; the CI rule allows `suhlig`. This covers `ha-kiosk`'s `pi` account until it is migrated and keeps CI off `pi`.

### Routes and services

- `autoApprovers.routes` covers `192.168.1.0/24` and `192.168.10.0/24` for `tag:subnet-router`.
- `autoApprovers.exitNode` covers `tag:exit-node`.
- `autoApprovers.services` keeps the existing `tag:server` entries and adds `tag:appliance` to `svc:octoprint`, so `pascal` can move from `tag:server` to `tag:appliance` without losing its service approval.

## 3. Vocabulary

- **Node:** a device in the tailnet.
- **User-owned node:** owned by a person's login; `autogroup:self` matches it.
- **Tagged node:** owned by one or more tags; `tagged-devices` is only the status/admin label for such nodes.
- **Tag:** a service identity label, not a permission. A rule grants access; a tag only selects the device.
- **`src` / `dst`:** who initiates and where it goes. In `ssh`, `dst` can be a tag, `autogroup:self`, or a single same-user destination; it cannot be a hostname or IP.
- **`users`:** OS accounts on the destination, not Tailscale identities.
- **`autogroup:self`:** the source user's own devices. It never matches a tagged device.
- **`tagged-devices`:** the display label for tag-owned nodes; not an account and not a separate network.

## 4. Alternatives considered

### A2: dedicated CI SSH listener on port 2222

Keep `shop` user-owned and run a second `sshd` bound to the tailnet IP only, with a CI-only `AuthorizedKeysFile`, `from="100.64.0.0/10"`, no password, no root, and no forwarding. This passes common SSH hardening and adds no public listener.

Rejected because it is a workaround for the identity model, not the model itself:

- It adds a listener and a long-lived static key path that Tailscale SSH is designed to replace.
- The static key path can bypass the Tailscale SSH policy for anyone holding the key; the CI-only file mitigates but does not remove that.
- It does not converge with the Hetzner hosts, which already use tags.
- `soda` already has Concourse on `2222`, so the design is not fleet-portable.

The security review found A2 defensible as an interim but inferior to tagging. Tagging removes the second daemon, the port, and the static key path.

### Tag by access user (`root`/`suhlig`/`pi`)

Rejected. The login accounts are historic, not a stable architectural axis. Tags describe the device's nature; the `users` field describes the transition to `suhlig`.

### Disable Tailscale SSH on `shop`

Rejected. It loses the keyless, identity-based access that motivated the 2026-09-18 change, and it exposes the normal `sshd` with every authorized key to the tailnet. That is a larger human-key surface, not a smaller one.

### Tag only `shop`

Rejected. It fixes the immediate CI blocker but leaves the rest of the service fleet user-owned, with the same CI/identity problem on the next host, and produces a one-off taxonomy.

### Manage the policy and tags manually in the admin console

Rejected. Drift is invisible and untested. The repo is the source of truth, and the API helper makes the change reviewable, idempotent, and repeatable.

### Apply tags with `tailscale up --advertise-tags` per host

Rejected. It re-authenticates the node, requires local access and auth keys, and can drop sessions. The control-plane tag API does not re-authenticate and is idempotent.

## 5. Consequences

- **Identity:** the tagged hosts switch from `suhlig@` to `tagged-devices` in the Tailscale status/admin console. The OS user, SSH keys, installed services, Tailscale IP, and subnet advertisement do not change.
- **Rules:** `autogroup:self` stops matching the tagged hosts. Admin and CI access use the tag rules. Key-based SSH on hosts without `--ssh` continues unchanged.
- **Routes:** `shop` can lose `192.168.1.0/24` approval during the identity change. The policy auto-approver and the route-ensure task reduce this to a transient state; the runbook still tags `shop` last and verifies the route immediately.
- **Services:** `pascal`'s `svc:octoprint` auto-approval is preserved by adding `tag:appliance` before the tag move. A service re-publish may be needed to trigger approval.
- **Automation:** the tailnet policy is now a repo artifact; the API token is a new secret and must be rotated before its 90-day expiry. The helper is the only code path that writes the policy, tags, and routes.
- **Full-site runs:** `playbooks/site.yml` now includes the two API playbooks, so a full run requires `vault_tailscale_api_token` and fails at the assert without it. Service deploys (`playbooks/services/*.yml`) and `--limit` runs do not reach the `hosts: localhost` API plays and are unaffected.
- **`tailscale_up_skip`:** the Ansible role still does not apply tags; the API playbooks do. If the skip is ever removed, the role will use the same `tailscale_tags` values.
- **Transition:** `tag:ci` → `tag:server` allows both `root` and `suhlig` until the Hetzner hosts are standardized on `suhlig`. The target is a single `suhlig` user.

## 6. Security review

- **No second listener:** the tag-based path uses Tailscale SSH; there is no extra `sshd`, no 2222, and no CI-only key file on the host.
- **Tailscale best practice:** tags for non-human service devices; tagged→tagged SSH for CI; explicit `users`; no `autogroup:nonroot` on tag destinations. The policy follows that model.
- **Catch-all ACL:** the `*:*` network ACL remains. It is broader than least privilege and is the main remaining policy risk. Tightening it is a separate change; the public-listener audit ([`investigations/public-listeners-2026-12.md`](../../investigations/public-listeners-2026-12.md)) tracks the current exposed listeners.
- **Token:** `vault_tailscale_api_token` can write the policy, tags, and routes. It must be treated as a high-value secret, scoped if the plan allows, and rotated. The helper never logs it.
- **Static keys:** the CI deploy key remains for key-based hosts and break-glass access. The tag migration removes the need for it on `shop`'s Tailscale SSH path, but does not remove the key itself.
- **Source of truth:** because the API helper overwrites the policy, any emergency admin-console edit must be folded back into `tailscale-policy.hujson` before the next run.

## 7. Migration

The rollout is in [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md):

1. Create the API token and store it in the vault.
2. Dry-run the policy and tags.
3. Apply the policy.
4. Tag the low-risk hosts and verify.
5. Move `pascal` and verify `svc:octoprint`.
6. Tag `shop` last, verify the subnet route and admin SSH, then test CI.

The runbook also covers rollback: re-authenticate as `suhlig` to remove tags, then re-check the route and service approvals.

## 8. Open questions

- When do we create `suhlig` on `neon`/`soda` and on `ha-kiosk`, and drop `root`/`pi` from the SSH rules?
- Do we replace the catch-all ACL with explicit grants once the tags are stable?
- Should `tag:ci` be renamed to `tag:deployer`? The name is a convention; `tag:ci` is source-only and the policy comments document that.
- Should the CI runners use a dedicated `ci-deploy` OS user instead of `suhlig`?
- Add `sshTests` once the tags are applied and every destination has an instance; the policy currently relies on the runbook verification.

## 9. References

- Tailscale SSH, tags, and policy syntax: <https://tailscale.com/kb/1193/tailscale-ssh>, <https://tailscale.com/kb/1068/tags>, <https://tailscale.com/kb/1337/policy-syntax>.
- Tailscale API: `GET/POST /api/v2/tailnet/{tailnet}/acl`, `POST /api/v2/device/{deviceID}/tags`, `GET/POST /api/v2/device/{deviceID}/routes`.
- Policy file: [`playbooks/fleet/files/tailscale-policy.hujson`](../../playbooks/fleet/files/tailscale-policy.hujson).
- Rollout: [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md).
- Public-listener follow-up: [`investigations/public-listeners-2026-12.md`](../../investigations/public-listeners-2026-12.md).
