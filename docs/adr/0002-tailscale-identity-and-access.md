# ADR 0002: Tailscale identity, tags, and CI access

Status: Accepted, 2026-12-05. The rollout procedure lives in [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md). Amendment (2026-12-20): the ephemeral deploy tag was renamed `tag:ci` → `tag:deployer`, and CI now logs in as the dedicated `ci-deploy` OS user instead of `suhlig`; see §7. Amendment (2026-12-25): `aishe` is the SSH admin user for all nowak- and speisehof-related work; `neon`'s interactive and Ansible admin account is now `aishe`, with `suhlig` remaining on `neon` as break-glass. The admin-to-`tag:server` `ssh` rule keeps `autogroup:nonroot` for `suhlig` and lists `aishe` explicitly, and `sshTests` assert both logins. `neon` stays in the `uhlig-it` tailnet for now, so the workstation identity is still `suhlig@github`; the long-term target is a tailnet owned by `aishe`; see §7.

## 1. Context

Tailscale is a peer-to-peer WireGuard network wrapped in an identity and policy system. Every device is a node with a stable tailnet IP (`100.x` and an IPv6 address) and an identity. A node is either **user-owned** (created by a person's login, e.g. `suhlig@`) or **tag-owned** (a service identity such as `tag:server` or `tag:ci`). Applying a tag removes the user identity from the node; the Tailscale IP does not change.

The default ACL is allow-all, so the mesh currently lets every node reach every node at the network layer. That is a policy choice, not a property of the architecture. The fleet keeps the catch-all for now; tightening it is a separate change.

Tailscale SSH is a second gate. Even when the network ACL permits packets to port 22, the `ssh` section of the policy must also permit the source identity to log in as the destination OS user. Tailscale SSH has fixed rules about who may reach whom:

- user → own devices (`autogroup:self`);
- user → tagged devices (with a rule);
- tagged → tagged (with a rule);
- user → shared tagged devices.

**Tagged → user-owned is not allowed.** That is the reason CI cannot use Tailscale SSH to `shop` today: the CI runner is an ephemeral, OAuth-minted `tag:ci` node, while `shop` is owned by `suhlig@`.

### State at the time of the decision

The snapshot the decision started from; the history of `shop`'s Tailscale SSH choice is in the [migration runbook](../tailscale-identity-migration.md#why-shop-has-tailscale-ssh).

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

A2 is defensible as an interim but inferior to tagging: tagging removes the second daemon, the port, and the static key path.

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

## 3. Consequences

- **Identity:** the tagged hosts switch from `suhlig@` to `tagged-devices` in the Tailscale status/admin console. The OS user, SSH keys, installed services, Tailscale IP, and subnet advertisement do not change.
- **Rules:** `autogroup:self` stops matching the tagged hosts. Admin and CI access use the tag rules. Key-based SSH on hosts without `--ssh` continues unchanged.
- **Routes:** `shop` can lose `192.168.1.0/24` approval during the identity change. The policy auto-approver and the route-ensure task reduce this to a transient state; the runbook still tags `shop` last and verifies the route immediately.
- **Services:** `pascal`'s `svc:octoprint` auto-approval is preserved by adding `tag:appliance` before the tag move. A service re-publish may be needed to trigger approval.
- **Automation:** the tailnet policy is now a repo artifact; the API token is a new secret and must be rotated before its 90-day expiry. The helper is the only code path that writes the policy, tags, and routes.
- **Full-site runs:** `playbooks/site.yml` now includes the two API playbooks, so a full run requires `vault_tailscale_api_token` and fails at the assert without it. Service deploys (`playbooks/services/*.yml`) and `--limit` runs do not reach the `hosts: localhost` API plays and are unaffected.
- **`tailscale_up_skip`:** the Ansible role still does not apply tags; the API playbooks do. If the skip is ever removed, the role will use the same `tailscale_tags` values.
- **Transition:** completed 2026-12-19; the ephemeral deploy tag was later renamed `tag:ci` → `tag:deployer` on 2026-12-20 and CI now deploys as the dedicated `ci-deploy` OS account instead of `suhlig` (see §7).

## 6. Security properties and risks

- **No second listener:** the tag-based path uses Tailscale SSH; there is no extra `sshd`, no 2222, and no CI-only key file on the host.
- **Tailscale best practice:** tags for non-human service devices; tagged→tagged SSH for CI; explicit `users`; no `autogroup:nonroot` on tag destinations. The policy follows that model.
- **Catch-all ACL:** the `*:*` network ACL remains. It is broader than least privilege and is the main remaining policy risk. Tightening it is a separate change; the public-listener audit ([`investigations/public-listeners-2026-12.md`](../../investigations/public-listeners-2026-12.md)) tracks the current exposed listeners.
- **Token:** `vault_tailscale_api_token` can write the policy, tags, and routes. It must be treated as a high-value secret, scoped if the plan allows, and rotated. The helper never logs it.
- **Static keys:** the CI deploy key is now authorized for the dedicated `ci-deploy` account; its older copy in `suhlig`'s `authorized_keys` remains for key-based hosts and break-glass access until retirement. The tag migration removes the need for it on `shop`'s Tailscale SSH path, but does not remove the key itself.
- **Source of truth:** because the API helper overwrites the policy, any emergency admin-console edit must be folded back into `tailscale-policy.hujson` before the next run.

## 7. Follow-ups

These are open issues recorded after the initial rollout; they are not part of the accepted decision. The runbook's [Follow-ups](../tailscale-identity-migration.md#follow-ups) section remains the working checklist.

Completed 2026-12-19:

- [x] **SSH OS accounts and policy cleanup:** `suhlig` exists with passwordless sudo and admin keys on `neon`, `soda`, and `ha-kiosk`; Ansible connections use `suhlig` for the servers and `ha-kiosk`; `root` was removed from the `tag:server` admin and CI SSH rules and `pi` from the `tag:appliance` admin rule. Real CI deploys succeeded as `suhlig`, including after the policy cleanup. Personal `autogroup:self` `root` and server-to-server `root` rules remain for now as separate break-glass decisions.
- [x] **SSH enablement drift:** `tailscale_run_ssh` (default false) now declares the desired `RunSSH` state, and `playbooks/fleet/tailscale_ssh.yml` enforces it with `tailscale set --ssh` without touching routes, exit-node, or accept-routes. It is true for all `tag:server` hosts (`neon`, `soda`, `opus`, `shop`, and desired-on offline `pi5`) and false for `tag:appliance` hosts (`pascal`, `hansahaus`, `fortcarsta`, `wordclock`, `ha-kiosk`, and desired-off offline `thermoking`). `soda` passed the reboot re-test.
- [x] **`sshTests`:** policy assertions were added for admin and CI access to `tag:server` and `tag:appliance` as `suhlig`, with `root`/`pi` denials, and Tailscale accepted them.

Completed 2026-12-20:

- [x] **Deployer identity:** renamed `tag:ci` to `tag:deployer` in the policy, workflow, and docs; `playbooks/fleet/deploy_key.yml` provisions the dedicated `ci-deploy` OS account (passwordless sudo and the CI deploy key), and the reusable deploy workflow runs Ansible as `ci-deploy`. `sshTests` now assert `tag:deployer` accepts `ci-deploy` and denies `root`/`suhlig` on servers and `pi`/`suhlig` on appliances.

Completed 2026-12-25:

- [x] **`aishe` on `neon`:** provisioned a plain zsh admin account `aishe` (passwordless sudo, Aishe's key) and switched `neon`'s `ansible_user` to it in both infrastructure repos. The admin `ssh` rule lists `aishe` alongside `autogroup:nonroot`, and `sshTests` accept `suhlig` and `aishe` from `suhlig@github` and deny `aishe` to `tag:deployer`. `suhlig` remains as break-glass; retiring it is tracked for 2027-02-25. `aishe` is the SSH admin user for all nowak- and speisehof-related work, starting with `neon` and the services and sites it hosts; the rest of the `uhlig-it` fleet stays on `suhlig`.

Remaining:

- [ ] **Catch-all ACL:** replace the `*:*` network ACL with explicit grants once the tags are stable.
- [ ] **Hosts left on key-based SSH:** the `tag:appliance` hosts deliberately keep `RunSSH=false` and key-based SSH for now; verify and enforce the declared state when offline `pi5` and `thermoking` return. The personal `autogroup:self` `root` and server-to-server `root` entries also remain.
- [ ] **Break-glass access:** decide when to retire key-based SSH break-glass and the remaining static deploy/authorized keys; keep them until that retirement is deliberately approved. The previous CI deploy key copy in `suhlig`'s `authorized_keys` remains until then.
- [ ] **Tailnet owned by `aishe`:** plan migrating the tailnet to be owned by `aishe` (the `aishe` Tailscale identity currently lives in the separate `nowak` tailnet). `neon` stays in `uhlig-it` and the workstation continues to authenticate as `suhlig@github` until that migration—including the `uhlig-it` services and fleet management on `neon`—is planned as its own change.

## 8. Implementation

The rollout, verification and rollback procedure is in [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md). Follow-ups that are not part of this decision are recorded there as well.

## 9. References

- Tailscale SSH, tags, and policy syntax: <https://tailscale.com/kb/1193/tailscale-ssh>, <https://tailscale.com/kb/1068/tags>, <https://tailscale.com/kb/1337/policy-syntax>.
- Tailscale API: `GET/POST /api/v2/tailnet/{tailnet}/acl`, `POST /api/v2/device/{deviceID}/tags`, `GET/POST /api/v2/device/{deviceID}/routes`.
- Policy file: [`playbooks/fleet/files/tailscale-policy.hujson`](../../playbooks/fleet/files/tailscale-policy.hujson).
- Rollout: [`docs/tailscale-identity-migration.md`](../tailscale-identity-migration.md).
- Public-listener follow-up: [`investigations/public-listeners-2026-12.md`](../../investigations/public-listeners-2026-12.md).
