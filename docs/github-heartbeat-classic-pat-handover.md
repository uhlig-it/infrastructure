# Handover: GitHub dependency heartbeat — classic PAT interim fix

Status: interim workaround, agreed 2026-12-12. The long-term fix is an
application change (see below), after which this restart can be reverted to
fine-grained PATs.

## Objective

Stop the "Dependency check could not..." notification for
`uhlig-it/mqtt-gpio-binary-sensor` and `uhlig-it/mqtt-router` by giving the
`github-heartbeat` container a token that can read check runs on private
repositories.

## Root cause (do not misdiagnose this)

- The notifier is `uhlig-it/github-heartbeat`, deployed on `opus` by
  `uhlig-it/infrastructure` (`playbooks/services/github-heartbeat.yml`).
- Every cycle it runs, per repository:

  ```
  gh pr list --repo "$repo" --state open --limit 100 \
    --json number,title,createdAt,url,author,mergeable,statusCheckRollup
  ```

  (`heartbeat.sh:213-214`).
- Fine-grained PATs cannot read check runs: GitHub does not offer a `Checks`
  permission for them. On private repositories the GraphQL field
  `statusCheckRollup.contexts` returns:

  ```
  GraphQL: Resource not accessible by personal access token
  (repository.pullRequests.nodes.0.statusCheckRollup...)
  ```

- Public repositories are unaffected because their check runs are public. The
  two private repos fail as soon as they have an open Renovate PR (they did,
  from 2026-12-11: `mqtt-gpio-binary-sensor#28/#29`, `mqtt-router#36`).
- The heartbeat treats a repository whose PR listing fails as unreadable, which
  surfaces as the aggregated "Dependency check could not..." iOS notification.
  It is a notifier limitation, not a repository bug.

## Why a classic PAT

A classic PAT with the `repo` scope can read check runs, including on private
repositories. This is an interim fix. The structural fix is to stop requesting
check-run contexts in the heartbeat and return to fine-grained PATs (see
"Long-term fix").

## Prerequisites

- Access to the `uhlig-it/infrastructure` checkout and the Ansible vault
  password (`$ANSIBLE_VAULT_PASSWORD_FILE`).
- SSH/Tailscale access to `opus` (MagicDNS name) and permission to run
  `ansible-playbook` against it.
- A GitHub account that can read the private repositories under `uhlig-it`
  (the heartbeat currently uses `suhlig`-owned tokens).
- If `uhlig-it` enforces SAML SSO, authorize the new classic PAT for the
  organization after creating it.

## Procedure

### 1. Create the classic PAT

1. Open https://github.com/settings/tokens
2. Generate new token (classic).
3. Name: `github-heartbeat` (or `github-heartbeat-classic`).
4. Expiration: 90 days. Put a calendar reminder on the same day.
5. Scopes: `repo`. It includes `security_events` (shown nested under `repo` in
   the UI), which covers the Dependabot alert reads. Ticking `security_events`
   separately is redundant; `security_events` alone would not grant the
   private-repository and check-run access the heartbeat needs.
6. If SSO is enforced for `uhlig-it`: on the token page, choose
   Configure SSO, then Authorize for `uhlig-it`.
7. Never paste the token into chat, tickets, commit messages, or shell
   history.

### 2. Store it in the vault

From the infrastructure checkout:

```shell
export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password
ansible-vault edit inventory/group_vars/all/secrets.yml
```

Set the default token to the classic PAT:

```yaml
vault_github_heartbeat_token: "ghp_..."
```

**Critical:** the per-owner token takes precedence. Check
`vault_github_heartbeat_token_uhlig_it`:

- either set it to the same classic PAT, or
- remove it entirely (the playbook then copies the default token into
  `/opt/github-heartbeat/token-uhlig-it`).

If it is left as the fine-grained PAT, the `uhlig-it` repositories still use
it and the error persists (`heartbeat.sh:171` is the precedence rule; the
playbook uses `vault_github_heartbeat_token_uhlig_it | default(vault_github_heartbeat_token)`).

### 3. Deploy

Optional dry run:

```shell
ansible-playbook playbooks/services/github-heartbeat.yml --check --diff
```

Then:

```shell
ansible-playbook playbooks/services/github-heartbeat.yml
```

The playbook targets `opus`, asserts that the token and the
`github-heartbeat` MQTT user exist, writes:

- `/opt/github-heartbeat/token`
- `/opt/github-heartbeat/token-uhlig-it`

(as `root:65534`, mode `0440`), mounts them read-only as
`/run/secrets/github-token` and `/run/secrets/github-token-uhlig-it`, and
restarts the container.

### 4. Verify

Run one cycle and inspect the JSON:

```shell
ssh opus 'docker exec github-heartbeat sh -c "/usr/local/bin/github-heartbeat --once | jq ."'
```

Expected:

- `errors: []`
- `checked == expected` (currently 20)
- `state` is `attention` if any Renovate PR still needs a human, otherwise `ok`
- `needs` contains entries such as
  `uhlig-it/mqtt-gpio-binary-sensor#28/#29` and `uhlig-it/mqtt-router#36`
  with `reason: "checks failing"`. This proves the rollup is readable. If
  those PRs were merged or fixed by then, their absence is fine; the critical
  signal is `errors: []`.

Check the loop log:

```shell
ssh opus 'docker logs --since 1h github-heartbeat'
```

There should be no `cannot list pull requests` warnings for the two private
repositories.

Home Assistant:

- Developer Tools -> States -> `sensor.github_dependency_heartbeat`
- `checked_at` should be fresh and
  `binary_sensor.github_dependency_heartbeat_stale` should be `off`.

The "Dependency check could not..." notification stops on the next fingerprint
change. Past notifications in Notification Center are historical.

### 5. Cleanup and rotation

- Revoke the old fine-grained PAT(s) only after the classic PAT is verified.
- Rotation: update the vault, rerun the playbook. The app re-reads the token
  every cycle; the playbook restarts the container anyway.
- Keep the classic PAT out of backups and out of the Home Assistant config; it
  lives only in the vault and the two `root:65534` files.

## Troubleshooting

- **Still `errors` for the two repos:** the `uhlig-it` token is still the
  fine-grained one. Check which token is mounted (prints the account, never
  the token):

  ```shell
  # Double-quote the ssh argument and escape $ so the substitution runs inside
  # the container, not on the opus host where /run/secrets does not exist.
  ssh opus "docker exec github-heartbeat sh -c 'GH_TOKEN=\$(cat /run/secrets/github-token-uhlig-it) gh api user --jq .login'"
  ```

  It should print `suhlig`. Then check repository access:

  ```shell
  ssh opus "docker exec github-heartbeat sh -c 'GH_TOKEN=\$(cat /run/secrets/github-token-uhlig-it) gh api repos/uhlig-it/mqtt-router --jq .full_name'"
  ```

  If this fails: token typo/expired, SSO not authorized, or the account lacks
  access to the private org repositories.
- **`Bad credentials`:** token expired or copied wrong; recreate it.
- **Dependabot alert read fails:** the token is missing `repo` (which includes
  `security_events`).
- **MQTT publish errors:** check the `github-heartbeat` broker user and
  password; if `mosquitto_users` changed, rerun `playbooks/machines/opus.yml`.
- **Container did not pick up the token:** `docker ps --filter
  name=github-heartbeat`; rerun the playbook (it restarts the container).

## Rollback

- Restore the previous token values in the vault (from the password manager)
  and rerun `playbooks/services/github-heartbeat.yml`.
- This brings back the original GraphQL error for the private repositories; no
  data is lost. The old fine-grained token must still exist to restore it.

## Security notes

- A classic `repo` PAT can read and write every repository the account can
  access. It is a deliberate interim trade-off; use a 90-day expiry and revoke
  it once the app-side fix lands.
- Never commit the token. Never print it. The vault is the only source.
- The token files are `root:65534`, `0440`, mounted read-only, and are not in
  the B2 backups.

## Long-term fix (out of scope here)

Fine-grained PATs structurally cannot read check runs. The heartbeat should
stop asking for `statusCheckRollup` contexts on private repositories:

- fetch PRs without `statusCheckRollup` (`heartbeat.sh:213-214`),
- classify using the overall `statusCheckRollup.state` (readable) and/or REST
  commit statuses (`Commit statuses: read`) and GitHub Actions jobs
  (`Actions: read`),
- update `docs/github-heartbeat.md` and the playbook permission notes,
- then return to fine-grained PATs.

## References

- Deployment: `uhlig-it/infrastructure` / `playbooks/services/github-heartbeat.yml`
- App and docs: `uhlig-it/github-heartbeat` / `heartbeat.sh`,
  `docs/github-heartbeat.md`
- Notification text: "Dependency check could not..." listing
  `uhlig-it/mqtt-gpio-binary-sensor` and `uhlig-it/mqtt-router`, with the
  GraphQL `statusCheckRollup` error.
