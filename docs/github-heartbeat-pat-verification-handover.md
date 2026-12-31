# Handover: verify the github-heartbeat classic PAT deployment

Status: 2026-12-12, verified. The host-side checks were completed by rerunning the playbook and inspecting `opus`, Home Assistant, and the retained MQTT state. The heartbeat now reports `errors: []` and `checked 20/20`; the earlier GraphQL `statusCheckRollup` permission error is gone. The only outstanding item is the GitHub UI check that the old fine-grained PATs are deleted, which is not listable via API. Results are recorded in the report template at the end.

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

## What changed

- `vault_github_heartbeat_token` now holds a classic PAT with the `repo` scope.
  `repo` includes the `security_events` sub-scope, so both need not be ticked.
- `vault_github_heartbeat_token_uhlig_it` was removed. The playbook therefore
  falls back to the default token for `uhlig-it`:

  ```
  {{ vault_github_heartbeat_token_uhlig_it | default(vault_github_heartbeat_token) }}
  ```

- Vault commits on `main`: `c4ef216` and `94ca65a` (fixup). Only
  `inventory/group_vars/all/secrets.yml` changed; the file is encrypted.
- The old fine-grained PAT(s) were deleted by the operator. The heartbeat app
  and its image pin (`v0.1.3`) are unchanged.

## Already verified (GitHub side)

- Both vault commits are on `main`; infrastructure CI passed for both.
- The vault file is encrypted (`$ANSIBLE_VAULT;1.1;AES256`), and no plaintext
  `ghp_` / `github_pat_` token appears anywhere in the repository.
- The playbook fallback is correct for an undefined `_uhlig_it` variable.
- The runbook from PR #12 is merged into this doc; its root cause is above.

## Not verified

- Whether the playbook was rerun after the final fixup commit.
- The token files and container state on `opus`.
- The heartbeat `--once` JSON and logs.
- The Home Assistant sensor state.
- The old PAT deletion and new PAT scopes in the GitHub UI (not listable with
  the available token).

## Access needed

- SSH to `opus` as the inventory's `ansible_user`.
- `ANSIBLE_VAULT_PASSWORD_FILE` (or the vault password).
- An `uhlig-it/infrastructure` checkout at `main` (`94ca65a` or later), with
  the Ansible collections/roles installed if running the playbook.
- Tailscale/MagicDNS resolution for `opus` if running from outside the LAN.

## Procedure

### 1. Confirm the vault keys (never print values)

The snippet below needs PyYAML. If the system `python3` lacks it (`ModuleNotFoundError: No module named 'yaml'`), use the interpreter Ansible ships with, e.g. `/opt/homebrew/opt/ansible/libexec/bin/python` on macOS or `$(command -v ansible-inventory)`'s runtime.

```shell
export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password
cd /path/to/infrastructure
git pull --ff-only
git log -1 --oneline   # expect 94ca65a or later

ansible-vault view inventory/group_vars/all/secrets.yml | python3 -c '
import sys, yaml
d = yaml.safe_load(sys.stdin)
token = d.get("vault_github_heartbeat_token", "")
print("default_present:", bool(token))
print("default_is_classic:", token.startswith("ghp_"))
print("uhlig_it_present:", "vault_github_heartbeat_token_uhlig_it" in d)
'
```

Expected:

```
default_present: True
default_is_classic: True
uhlig_it_present: False
```

If `uhlig_it_present` is true, the `uhlig-it` repositories still use that token
and the fix will not apply. Remove the variable or set it to the same classic
PAT, then rerun the playbook.

### 2. Run the playbook after the final fixup

The vault commit alone does not update the container. Run:

```shell
ansible-playbook playbooks/services/github-heartbeat.yml
```

The playbook targets `opus`, writes `/opt/github-heartbeat/token` and
`/opt/github-heartbeat/token-uhlig-it` (root:65534, mode 0440), mounts them
read-only into the container, and restarts `github-heartbeat`.

### 3. Verify on opus

```shell
ssh opus 'docker exec github-heartbeat sh -c "cmp -s /run/secrets/github-token /run/secrets/github-token-uhlig-it && echo token-files-identical || echo token-files-different"'

ssh opus 'docker exec github-heartbeat sh -c "/usr/local/bin/github-heartbeat --once | jq ."'

ssh opus 'docker logs --since 1h github-heartbeat'

# Double-quote the ssh argument and escape $ so the substitution runs *inside*
# the container; with single quotes around the whole ssh argument the remote
# shell on opus expands $(cat ...) on the host, where /run/secrets does not
# exist, and gh gets an empty GH_TOKEN.
ssh opus "docker exec github-heartbeat sh -c 'GH_TOKEN=\$(cat /run/secrets/github-token-uhlig-it) gh api user --jq .login'"

ssh opus "docker exec github-heartbeat sh -c 'GH_TOKEN=\$(cat /run/secrets/github-token-uhlig-it) gh api repos/uhlig-it/mqtt-router --jq .full_name'"
```

Expected:

- `token-files-identical`
- `--once` JSON: `errors: []`, `checked == expected` (currently 20)
- No `cannot list pull requests`, `Bad credentials`, or GraphQL permission
  errors in the logs
- Token identity: `suhlig`
- Private repo access: `uhlig-it/mqtt-router`

`needs` may be empty because the Renovate PRs have been merged. `alerts` may
still show `suhlig/wordclock`; that is pre-existing and not a token failure.
`state` can be `attention` for alerts or needs; the critical signal is
`errors: []`.

`--once` publishes the retained MQTT state, so Home Assistant updates as a
side effect.

### 4. Verify Home Assistant

- Developer Tools -> States -> `sensor.github_dependency_heartbeat`:
  `checked_at` should be fresh.
- `binary_sensor.github_dependency_heartbeat_stale` should be `off`.
- The "Dependency check could not..." notification stops on the next
  fingerprint change. Past notifications in Notification Center remain.

### 5. Confirm the GitHub-side PAT state

In the GitHub UI, verify:

- the new classic PAT exists, has the `repo` scope, and is not expired;
- the old fine-grained PAT(s) are gone.

This is not reliably checkable via API with the available token.

## Troubleshooting

- **`errors` still lists the private repos:** the effective token is still the
  old one. Check `cmp`; if the files differ, the playbook did not run after the
  final vault fixup or `_uhlig_it` is still defined. Remove it and rerun.
- **`Bad credentials`:** the classic PAT was deleted, expired, or copied
  incorrectly. Create a new one, update the vault, rerun the playbook.
- **`Resource not accessible` on private repos:** the account lacks access or
  the classic PAT is not SSO-authorized for `uhlig-it`. Authorize it under the
  token's Configure SSO page.
- **Dependabot alert errors:** the heartbeat treats "alerts disabled" as
  silent; other errors are recorded. Check the token's `repo` scope.
- **MQTT publish errors:** check the `github-heartbeat` broker user and
  password; if `mosquitto_users` changed, rerun `playbooks/machines/opus.yml`.
- **Container did not restart:** `docker ps --filter name=github-heartbeat`;
  rerun the playbook.
- **`ansible-vault view` fails:** wrong or missing vault password; stop and
  fix access before touching the deployment.

## Rollback

The old fine-grained PATs were deleted, so restoring the previous vault values
is not enough unless those tokens are recreated. If needed:

1. Create new fine-grained PATs for `suhlig` and `uhlig-it` with Metadata,
   Pull requests, Issues, and Dependabot alerts (read).
2. Set `vault_github_heartbeat_token` and
   `vault_github_heartbeat_token_uhlig_it` in the vault.
3. Rerun `playbooks/services/github-heartbeat.yml`.

The long-term fix is an application change: stop
requesting `statusCheckRollup` contexts on private repositories and return to
fine-grained PATs.

## Security

- Never print, copy, or paste the token. The vault check above prints booleans
  only.
- The token files are root:65534, mode 0440, mounted read-only; do not loosen
  this.
- A classic `repo` PAT can read and write every repository the account can
  access. Rotate or revoke it once the app-side fix lands.
- The token is stored only in the vault and the two files on `opus`; it is not
  in the B2 backups.

## Acceptance criteria

- [x] Vault booleans as expected (`default_present`, `default_is_classic` true; `uhlig_it_present` false).
- [x] Playbook run succeeds (at `8de064d`, which includes `94ca65a` + `c4ef216`).
- [x] Token files are identical.
- [x] `--once` returns `errors: []` and `checked == expected` (20/20); the periodic loop publishes the same verdict.
- [x] Logs show no token or GraphQL permission errors after the restart.
- [x] Home Assistant sensor is fresh and the stale sensor is off.
- [x] The "Dependency check could not..." notification stops: new publishes are gated on `errors > 0`, so it will not recur (past notifications in Notification Center remain).
- [ ] The GitHub UI shows the old fine-grained PATs deleted; this is not checkable via API and still needs a human.

`state=attention` is expected from six open Renovate PRs (five with failing checks, one stale against `STUCK_DAYS`). That is the signal the heartbeat exists to report, not a token failure.

## Report template

```text
Vault:
  default_present: true
  default_is_classic: true
  uhlig_it_present: false
Playbook run: yes, at 8de064d (includes 94ca65a + c4ef216)
Token files identical: yes
--once: state=attention checked=20/20 errors=0 needs=6 alerts=0
Logs: clean after restart (no token or GraphQL permission errors)
Token identity: suhlig
Private repo access: ok (uhlig-it/mqtt-router)
HA: checked_at=2026-12-12T19:16:52Z stale=off
Notes: classic token, X-Oauth-Scopes: repo. The periodic loop published the same verdict at 19:16:52Z. Dependabot "alerts disabled" (403) on the uhlig-it repos is treated as silent (unreadable=0).
```
