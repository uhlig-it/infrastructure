# Runbook: Tailscale identity migration

Purpose: move the service fleet from user-owned Tailscale nodes to purpose tags, apply the tailnet policy from this repo, and make CI→`shop` work over Tailscale SSH. Decision record: [`docs/adr/0002-tailscale-identity-and-access.md`](adr/0002-tailscale-identity-and-access.md).

Status: applied on 2026-12-05 (policy applied, `shop` tagged and verified, then the full fleet converged), with the Tailscale SSH follow-up rework completed on 2026-12-19 (admin account `suhlig`, `root`/`pi` policy cleanup, `sshTests`, and explicit `RunSSH` management) and the CI deployer identity separated on 2026-12-20 (`tag:ci` renamed to `tag:deployer`, dedicated `ci-deploy` OS account). The phases below remain the procedure for new hosts, re-runs, and rollback. Open follow-ups are listed under [Follow-ups](#follow-ups).

## Why `shop` has Tailscale SSH

`shop` enabled Tailscale SSH on 2026-09-18 (commit `ae7cd0d` in the archived `uhlig-it/shop` repo). The same day, the shop Pi came back after a 7.4-day outage (2026-09-11 to 2026-09-18), and the shell history shows `tailscale ssh shop` attempts immediately before the commit. The rationale was never written down; the evidence points to identity-based access during outage recovery: no SSH key distribution, and access from any tailnet device. This is a reconstruction, not a claim that the decision was made after a formal evaluation.

## What is automated

| Change | Automation |
| --- | --- |
| Tailnet policy (`tagOwners`, `autoApprovers`, `acls`, `ssh`, `sshTests`) | `playbooks/fleet/tailscale_policy.yml` |
| Policy validation (HuJSON and `sshTests`) | `tailscale_api.py validate` in `tailscale_policy.yml`; Tailscale validates `sshTests` when the policy is applied |
| Device tags (`tailscale_tags` host_vars) | `playbooks/fleet/tailscale_tags.yml` |
| Enabled subnet routes and exit node (`tailscale_routes`, `tailscale_exit_node` host_vars) | `playbooks/fleet/tailscale_tags.yml` |
| Tailscale SSH enablement (`RunSSH`, `tailscale_run_ssh` host_vars) | `playbooks/fleet/tailscale_ssh.yml` (`tailscale set --ssh`, leaving routes and accept-routes untouched) |
| `pascal`'s `svc:octoprint` re-publish | `playbooks/fleet/tailscale.yml --limit pascal --tags service` |
| Idempotency | `playbooks/fleet/files/tailscale_api.py` compares desired/current and prints `changed`/`unchanged` |

`tailscale_up_skip: true` in `inventory/group_vars/all/main.yml` means the `artis3n.tailscale` role does not apply `tailscale_args`; use the API playbooks and `tailscale_ssh.yml` instead of encoded flags in `tailscale_args`.

The helper uses the Tailscale API:

- `GET/POST /api/v2/tailnet/{tailnet}/acl`
- `POST /api/v2/device/{deviceID}/tags`
- `GET/POST /api/v2/device/{deviceID}/routes`

The policy file is the source of truth. Any manual edit in the admin console is overwritten by the next run.

## One-time rollout work (historical)

These were the one-time manual steps for the initial 2026-12-05 rollout. They are complete and kept here for re-runs and rollbacks, not as pending work.

1. Create the Tailscale API token and put it in the vault (one-time, below).
2. Have physical or console access to `shop` while you tag it, in case the subnet route or Tailscale SSH policy needs a correction.
3. Re-run the CI deploy to `shop` to prove the `tag:deployer` path end-to-end.
4. If `svc:octoprint` does not auto-approve after the tag move, clear and re-publish it (commands below).

Everything else is idempotent playbook work.

## Prerequisites

### API token

1. Open <https://login.tailscale.com/admin/settings/keys> and create an API access token with permission to manage the ACL, device tags, and device routes. Tailscale caps API access tokens at 90 days; rotate before expiry.
2. Add it to the vault as `vault_tailscale_api_token`:

   ```command
   $ ansible-vault edit inventory/group_vars/all/secrets.yml
   ```

   ```yaml
   vault_tailscale_api_token: tskey-api-...
   ```

3. Confirm the vault password is available:

   ```command
   $ echo "$ANSIBLE_VAULT_PASSWORD_FILE"
   $ ansible-vault view inventory/group_vars/all/secrets.yml | grep -c vault_tailscale_api_token
   ```

### Desired state review

- Policy: `playbooks/fleet/files/tailscale-policy.hujson`, including the `sshTests` assertions.
- Tags/routes/exit node: `inventory/host_vars/*` (`tailscale_tags`, `tailscale_routes`, `tailscale_exit_node`).
- SSH enablement: `inventory/host_vars/*` (`tailscale_run_ssh`, default `false` in `inventory/group_vars/all/main.yml`), enforced by `playbooks/fleet/tailscale_ssh.yml`.
- The token lives in the vault; it is never logged.

## Phase 0: dry run

The helper supports a dry run through `TAILSCALE_API_CHECK=1`; the playbooks expose it as `tailscale_api_check=true`.

```command
$ ansible-playbook playbooks/fleet/tailscale_policy.yml -e tailscale_api_check=true

$ ansible-playbook playbooks/fleet/tailscale_tags.yml \
    -e tailscale_api_check=true \
    -e '{"tailscale_tag_targets": ["pi5", "wordclock", "ha-kiosk", "hansahaus", "fortcarsta"]}'
```

Expected: `unchanged`/`would-change` from the helper, no changes on the hosts. If the policy reports `would-change`, review the diff before continuing; the first apply will overwrite the current policy.

## Phase 1: apply the policy

```command
$ ansible-playbook playbooks/fleet/tailscale_policy.yml
```

This adds `tag:appliance`, `tag:subnet-router`, `tag:exit-node`, and `tag:deployer`; adds the route/exit-node auto-approvers; adds `tag:appliance` to `svc:octoprint`; and adds the admin/deployer tag SSH rules. It does not move any device yet.

If the API rejects the policy, the helper prints the validation error and exits non-zero. Fix the file and rerun; no device state changed.

## Phase 2: low-risk tags

These hosts do not advertise routes or publish services: tagging them is identity/ownership only and key-based SSH continues. `RunSSH` is false on `wordclock`, `ha-kiosk`, `hansahaus`, and `fortcarsta`; offline `pi5` is declared `tailscale_run_ssh: true` and will be enforced by `tailscale_ssh.yml` when it returns.

```command
$ ansible-playbook playbooks/fleet/tailscale_tags.yml \
    -e '{"tailscale_tag_targets": ["pi5", "wordclock", "ha-kiosk", "hansahaus", "fortcarsta"]}'
```

Verify:

```command
$ tailscale status | grep -E 'pi5|wordclock|ha-kiosk|hansahaus|fortcarsta'
$ ssh pi5 true && ssh wordclock true && ssh hansahaus true && ssh fortcarsta true
$ ssh pi@ha-kiosk true   # if your key is authorized on the kiosk's pi account
```

Expected: the devices show `tagged-devices`; key-based SSH works. No Tailscale SSH rules apply to the four appliances because `RunSSH` is false there; `pi5`'s desired `RunSSH=true` state is verified when the node returns.

## Phase 3: `pascal` (service approval)

`pascal` moves from `tag:server` to `tag:appliance`. The policy already auto-approves `svc:octoprint` for both tags, so this is the safe order.

```command
$ ansible-playbook playbooks/fleet/tailscale_tags.yml \
    -e '{"tailscale_tag_targets": ["pascal"]}'
```

Verify the service:

```command
$ ssh pascal 'tailscale serve status'
$ curl -fsSI https://octoprint.tailnet-204f.ts.net/
```

If the service is unapproved (DNS resolves, connections time out), clear and re-publish:

```command
$ ssh pascal 'sudo tailscale serve clear svc:octoprint'
$ ansible-playbook playbooks/fleet/tailscale.yml --limit pascal --tags service
```

`--tags service` runs only the service publish task; it does not upgrade Tailscale on the host.

## Phase 4: `shop` (the high-impact step)

Do this with physical or console access available. The route approval and the Tailscale SSH policy are the two things that can go wrong.

```command
$ ansible-playbook playbooks/fleet/tailscale_tags.yml \
    -e '{"tailscale_tag_targets": ["shop"]}'
```

Immediately verify:

```command
$ tailscale status | grep shop
$ ssh shop 'hostname'
$ ping -c 1 192.168.1.2
$ curl -fsSI http://192.168.1.10/   # 401 is fine; it proves the route
```

Expected:

- `shop` shows `tagged-devices`.
- `ssh shop` works as admin through Tailscale SSH (the admin rule targets `tag:server`).
- `ping`/`curl` to `192.168.1.0/24` works: the route is advertised and enabled. The `tailscale_tags` playbook's `ensure-routes` task sets `192.168.1.0/24` as enabled; the policy auto-approver covers re-advertisements.

If `ssh shop` fails:

- Try the key-based LAN fallback: `ssh suhlig@192.168.1.2` (needs the route).
- Check the policy's `tag:deployer`/`autogroup:admin` → `tag:server` rules and `users`. Re-apply the policy.
- If the route is missing, approve it in the admin console (Machines → shop → route `192.168.1.0/24`) and re-check. If the route is no longer advertised, the local `--advertise-routes` setting was lost; restore it with `sudo tailscale set --advertise-routes=192.168.1.0/24` on `shop`.

### CI verification

Application repos deploy through `uhlig-it/infrastructure/.github/workflows/deploy.yml@main`; the Ansible connection must succeed as `ci-deploy` over Tailscale SSH from the `tag:deployer` runner. The original `shop` proof was `mqtt-blink1` run `47549669639`; re-run a deploy job (or push/merge to trigger one) after a policy change:

```command
$ gh run rerun 48995182265 --repo uhlig-it/kehrkraft --job 155780342845
```

If a job fails at a device-specific final check (for example an attached sensor), the SSH/policy path is proven by the earlier tasks.

## Phase 5: final verification

```command
$ ansible-playbook playbooks/fleet/tailscale_policy.yml
$ ansible-playbook playbooks/fleet/tailscale_tags.yml
$ ansible-playbook playbooks/fleet/tailscale_ssh.yml
```

All three should report no changes for every online host (policy/tags print `unchanged`; the SSH playbook leaves `RunSSH` untouched). A second run that still reports changes means drift or a comparison problem; inspect the helper output before continuing.

```command
$ tailscale status | grep -E 'shop|pi5|wordclock|ha-kiosk|hansahaus|fortcarsta|pascal'
$ ssh shop true
$ ssh suhlig@192.168.1.2 true
$ curl -fsSI https://octoprint.tailnet-204f.ts.net/
```

## Rollback

### A device back to user ownership

Tags cannot be removed by the admin console while they are the device's only identity. Re-authenticate as the user on the host:

```command
$ ssh <host> 'sudo tailscale login'
```

Complete the login URL as `suhlig`. The node key changes, the Tailscale IP stays, and the route/service approvals need re-checking. For `shop`, verify `192.168.1.0/24` and `ssh shop` afterwards.

If the host is unreachable, use the admin console to add a temporary tag or reassign tags; do not leave a tagged device without an owner if you intend to remove it.

### The policy

The policy file is the source of truth. To roll back:

```command
$ git revert <commit>
$ ansible-playbook playbooks/fleet/tailscale_policy.yml
```

The admin console's policy history is a secondary reference, but do not rely on editing there; the next playbook run overwrites it.

### Routes and services

- Re-enable the route in the admin console or let `ensure-routes` run again.
- Re-publish `svc:octoprint` with the clear/re-publish sequence above.

## Disruptions to expect

- `shop`: possible temporary loss of `192.168.1.0/24` until the route is re-approved/enabled; Tailscale SSH to `shop` can fail until the tag rules are correct; key-based LAN SSH depends on the route.
- `pascal`: `svc:octoprint` can be temporarily unapproved; the OctoPrint backend keeps running.
- Other tagged hosts: brief reconnect and owner-label change; key-based SSH and CI continue.
- Running `playbooks/site.yml` instead of the narrow playbooks can upgrade Tailscale and restart `tailscaled` across the fleet; use it only when you intend that.

## Token rotation

The API token expires after at most 90 days. The creation date is recorded in `inventory/group_vars/all/main.yml` as `tailscale_api_token_created`. The `Tailscale token reminder` workflow runs weekly, reads that date, and opens (or refreshes) a `Rotate the Tailscale API token` issue once the token is 75 days old; it closes the issue once the recorded date shows a fresh token. Check it by hand at any time:

```command
$ python3 playbooks/fleet/files/tailscale_token_age.py --group-vars inventory/group_vars/all/main.yml
$ python3 playbooks/fleet/files/tailscale_token_age.py --group-vars inventory/group_vars/all/main.yml --fail-when-due
```

To rotate:

1. Create a new token in the admin console.
2. Update `vault_tailscale_api_token` with `ansible-vault edit`, and set `tailscale_api_token_created` in `inventory/group_vars/all/main.yml` to the new date.
3. Run `ansible-playbook playbooks/fleet/tailscale_policy.yml -e tailscale_api_check=true` to confirm the new token works.
4. Revoke the old token in the admin console.
5. Commit the updated date so the reminder tracks the new token.

If the token is missing or expired, the playbooks fail at the assert/API call with a clear message; no host state is changed.

The pattern generalizes to other dated secrets: record the issued date, check the age in a scheduled workflow, and open an issue before expiry. The Tailscale console also shows each token's expiry on its Keys page, which is the secondary check if notifications are ever missed.

## Admin account bootstrap (`suhlig`)

On 2026-12-19 the admin account was standardized ahead of dropping `root` and `pi` from the SSH policy. `suhlig` already existed on `neon` (UID 14501, zsh, home present, no keys or sudo) and `soda` (UID 1000, zsh, admin keys, sudoers); it did not exist on `ha-kiosk` (created as UID 1001; the kiosk runtime uses `pi` at UID 1000, which stays).

The account method mirrors `suhlig.foundation.local_user`: `suhlig` with zsh, membership in the `sudo` group, passwordless sudo via `/etc/sudoers.d/suhlig` (`suhlig ALL=(ALL) NOPASSWD: ALL`, mode 0440, checked with `visudo -cf`), and SSH keys copied from the host's existing admin account (`root` on `neon`, `pi` on `ha-kiosk`), then the CI deploy account provisioned with `playbooks/fleet/deploy_key.yml` run as `suhlig`.

```command
# neon (as root): accounts already existed; add keys and sudo
$ ssh root@neon 'install -d -m 700 -o suhlig -g suhlig /home/suhlig/.ssh && install -m 600 -o suhlig -g suhlig /root/.ssh/authorized_keys /home/suhlig/.ssh/authorized_keys && usermod -aG sudo suhlig'
$ printf '%s\n' 'suhlig ALL=(ALL) NOPASSWD: ALL' | ssh root@neon 'tee /etc/sudoers.d/suhlig >/dev/null && chown root:root /etc/sudoers.d/suhlig && chmod 0440 /etc/sudoers.d/suhlig && visudo -cf /etc/sudoers.d/suhlig'

# ha-kiosk (as pi): create suhlig with pi's admin keys, leave the kiosk on pi
$ ssh pi@ha-kiosk 'sudo useradd --create-home --shell /usr/bin/zsh suhlig && sudo usermod -aG sudo suhlig && sudo install -d -m 700 -o suhlig -g suhlig /home/suhlig/.ssh && sudo install -m 600 -o suhlig -g suhlig /home/pi/.ssh/authorized_keys /home/suhlig/.ssh/authorized_keys'
$ printf '%s\n' 'suhlig ALL=(ALL) NOPASSWD: ALL' | ssh pi@ha-kiosk 'sudo tee /etc/sudoers.d/suhlig >/dev/null && sudo chown root:root /etc/sudoers.d/suhlig && sudo chmod 0440 /etc/sudoers.d/suhlig && sudo visudo -cf /etc/sudoers.d/suhlig'

# soda: suhlig already had keys and sudo; provision the CI deploy account
$ ansible-playbook playbooks/fleet/deploy_key.yml --limit 'neon,soda,ha-kiosk' -e ansible_user=suhlig
```

Verified on 2026-12-19: `sudo -n true` succeeds as `suhlig` on all three; `ssh suhlig@neon` and `ssh suhlig@soda` authenticate via Tailscale SSH (`Remote protocol version 2.0, remote software version Tailscale`), `ssh suhlig@ha-kiosk` authenticates with the public key (`RunSSH` is still false there); `root` on `neon` and `pi` on `ha-kiosk` remain usable, and the `lightdm`/`labwc`/`touchkio` kiosk processes still run as `pi`. Inventory `ansible_user` is now `suhlig` for `neon`, `soda`, `ha-kiosk`, and every `tag:server` host; `ha-kiosk` pins `touchkio_user`/`touchkio_home`/`touchkio_user_uid` to `pi`/`/home/pi`/`1000` so the kiosk session stays on `pi`. Afterward, the SSH policy removed `root`/`pi` (PR #26), real CI deploys to `neon`, `shop`, and `opus` succeeded as `suhlig` (including `kehrkraft` after the policy change), `sshTests` were added (PR #27), and `RunSSH` is managed by `tailscale_run_ssh` through `playbooks/fleet/tailscale_ssh.yml` (PR #28). `soda` passed the reboot re-test; personal and server-to-server `root` entries remain as separate break-glass decisions.

On 2026-12-20 the CI identity was separated from the human admin account: `tag:ci` became `tag:deployer`, and `playbooks/fleet/deploy_key.yml` provisions a dedicated `ci-deploy` OS user (shell `/bin/bash`, passwordless sudo via `/etc/sudoers.d/ci-deploy`, CI deploy key in its `authorized_keys`). The reusable deploy workflow joins with `tags: tag:deployer` and runs Ansible with `-e ansible_user=ci-deploy`; the Tailscale policy admits `tag:deployer` to `tag:server` and `tag:appliance` as `ci-deploy`, and `sshTests` deny `root`/`suhlig`/`pi` as appropriate. The OAuth client in the Tailscale admin console must carry `tag:deployer`; the previous `suhlig` copy of the deploy key remains for break-glass until retirement. Offline `pi5` and `thermoking` get `ci-deploy` when `playbooks/fleet/deploy_key.yml` next reaches them.

## `aishe` admin account on `neon` (2026-12-25)

`neon`'s interactive and Ansible login account is `aishe`; `suhlig` remains on the host as break-glass. Only `neon` changed — `opus`, `soda`, and the rest of the fleet stay on `suhlig`.

- The account is a plain zsh login: `aishe` with `/usr/bin/zsh`, membership in `sudo`, passwordless sudo via `/etc/sudoers.d/aishe` (mode 0440, checked with `visudo -cf`), and the local `~/.ssh/identities/aidrex/id_ed25519.pub` key in `/home/aishe/.ssh/authorized_keys`. It gets no `suhlig/dotfiles` bootstrap; `playbooks/machines/neon.yml` runs `suhlig.foundation.main` with `main_dotfiles: false`.
- `nowak-reisen/infrastructure` provisions the account in `playbooks/machines/neon.yml` through its `admin_user` role, and its inventory reaches `neon` as `aishe`. To create `aishe` (or recover access) while `suhlig` is still available, run from `nowak-reisen/infrastructure` as `suhlig`: `ansible-playbook playbooks/machines/neon.yml -e ansible_user=suhlig --tags admin`.
- The tailnet stays unchanged: `neon` remains in `uhlig-it`, and the workstation authenticates with the `suhlig@github` identity. The admin-to-`tag:server` policy rule lists `aishe` alongside `autogroup:nonroot` (which covers `suhlig`), and `sshTests` accept both `suhlig` and `aishe` while denying `aishe` to `tag:deployer`. `ansible_user` for `neon` in `uhlig-it/infrastructure` is `aishe`; `suhlig` stays usable with `-e ansible_user=suhlig`.
- Verify with `ssh -o User=aishe neon` (Tailscale SSH admits the `suhlig@github` identity as OS user `aishe`) and `ansible neon -m ping` from both infrastructure repos.
- Retiring `suhlig` on `neon` is deferred; ai-inbox entry id 21 (source key `nowak-reisen:infrastructure:suhlig-break-glass-review`) is due 2027-02-25.

## Follow-ups

These are not part of the accepted decision; they are open items from the decision record and belong to later changes.

Completed 2026-12-19:

- [x] Create `suhlig` on `neon`/`soda`/`ha-kiosk`, switch Ansible/CI to `suhlig`, and drop `root`/`pi` from the SSH rules; real CI deploys and manual SSH checks passed.
- [x] Add `sshTests` for admin/CI access as `suhlig` and `root`/`pi` denials; Tailscale accepted the policy.
- [x] Manage `RunSSH` explicitly with `tailscale_run_ssh` and `playbooks/fleet/tailscale_ssh.yml`; enabled on `tag:server` hosts (`neon`, `soda`, `opus`, `shop`, desired-on offline `pi5`) and disabled on `tag:appliance` hosts, with `soda` reboot re-tested.

Completed 2026-12-20:

- [x] Renamed `tag:ci` to `tag:deployer` in the policy, workflow, and docs, and updated the OAuth client tag.
- [x] Added the dedicated `ci-deploy` OS user, installed its sudoers file and CI deploy key on all reachable hosts, and switched the reusable deploy workflow to run Ansible as `ci-deploy`.

Completed 2026-12-25:

- [x] Provisioned `aishe` on `neon` as a plain zsh admin account, switched `neon`'s `ansible_user` to it in both infrastructure repos, and allowed `aishe` in the admin-to-`tag:server` SSH rule and `sshTests` while keeping `suhlig` as break-glass.

Remaining:

- [ ] Replace the catch-all `*:*` ACL with explicit grants once the tags are stable.
- [ ] Verify and enforce the declared state when offline `pi5` (`RunSSH=true`) and `thermoking` (`RunSSH=false`) return; note the appliances intentionally stay on key-based SSH for now.
- [ ] Decide when to retire key-based SSH break-glass and the remaining static deploy/authorized keys, including the personal `autogroup:self` `root` and server-to-server `root` rules.
