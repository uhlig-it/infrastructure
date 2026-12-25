# infrastructure

Single entry point for deploying every machine and service in the fleet. This repo owns the inventory, the Ansible config, the dependency list, the vault, and every playbook. Application repos stay code-only and their CI triggers the matching playbook here.

See `plan.md` in the workspace root for the full evaluation and rationale.

## Required CI secrets

Every app repo that calls the reusable deploy workflow must define three secrets. Set them once at the org level, visible to the calling repos:

| Secret | What it is | How to get it |
| --- | --- | --- |
| `vault_password` | The ansible-vault password | The password for `$ANSIBLE_VAULT_PASSWORD_FILE` |
| `ts_oauth_client_id` | Tailscale OAuth client ID | An OAuth client with the `auth_keys` scope and `tag:deployer` (admin console → Trust credentials); see the `CI identity` note in `docs/consolidation-plan.md` |
| `ts_oauth_secret` | Tailscale OAuth client secret | Shown once, when that OAuth client is created |

```command
$ gh secret set vault_password --org uhlig-it --visibility selected --repos <repos> < ~/.ansible-vault-password
$ gh secret set ts_oauth_client_id --org uhlig-it --visibility selected --repos <repos>
$ gh secret set ts_oauth_secret    --org uhlig-it --visibility selected --repos <repos>
```

The two Tailscale secrets let the runner join the tailnet as an ephemeral `tag:deployer` node, so it can resolve the MagicDNS names (`opus`, `shop`, …) used in the inventory; those names only resolve inside the tailnet. An OAuth client is used instead of an auth key because auth keys expire (at most every 90 days) while the OAuth client secret does not.

This repo is public, so the workflow can check it out from the calling repo with the default `GITHUB_TOKEN` — no extra token is needed. (A reusable workflow in a *private* repo cannot be called from another repo at all, which is why this one is public.)

## Layout

- `inventory/hosts.yml` — the single source of truth for machines and groups.
- `inventory/group_vars/`, `inventory/host_vars/` — variables, including the one vault.
- `playbooks/machines/` — host provisioning, one file per host or machine group.
- `playbooks/fleet/` — cross-host concerns (`tailscale`, `tailscale_policy`, `tailscale_tags`, `metrics`).
- `playbooks/services/` — application deployments, one file per service.
- `playbooks/site.yml` — runs everything.
- `roles/` — host-specific roles that are not shared library.
- `scripts/` — local operator helpers; nothing here is deployed by a playbook.
- `tools/` — host-side test harnesses, for example [`tools/zj58-print-test.sh`](tools/zj58-print-test.sh).
- `docs/` — runbooks for individual deployments, for example [`docs/paseo.md`](docs/paseo.md).

## Usage

```command
$ ansible-galaxy install -r requirements.yml
$ ansible-playbook playbooks/site.yml --check
$ ansible-playbook playbooks/machines/opus.yml
$ ansible-playbook playbooks/services/kehrkraft.yml
```

## Tailscale identity

Device tags, the tailnet policy, and enabled subnet routes are declared in this repo and applied through the Tailscale API. The policy file is `playbooks/fleet/files/tailscale-policy.hujson`; host tags, routes, and `tailscale_run_ssh` live in `inventory/host_vars/*`. Tailscale SSH server state is converged by `playbooks/fleet/tailscale_ssh.yml` with `tailscale set --ssh`, which leaves routes and accept-routes untouched.

```command
$ ansible-playbook playbooks/fleet/tailscale_policy.yml -e tailscale_api_check=true
$ ansible-playbook playbooks/fleet/tailscale_policy.yml
$ ansible-playbook playbooks/fleet/tailscale_tags.yml -e tailscale_api_check=true
$ ansible-playbook playbooks/fleet/tailscale_tags.yml
```

The API token is the `vault_tailscale_api_token` secret. See [`docs/adr/0002-tailscale-identity-and-access.md`](docs/adr/0002-tailscale-identity-and-access.md) and [`docs/tailscale-identity-migration.md`](docs/tailscale-identity-migration.md).

## Secrets

One vaulted file, `inventory/group_vars/all/secrets.yml`, holds every secret. Copy `secrets.yml.example` and encrypt it:

```command
$ cp inventory/group_vars/all/secrets.yml.example inventory/group_vars/all/secrets.yml
$ ansible-vault encrypt inventory/group_vars/all/secrets.yml
```

The vault password is read from the file named by `$ANSIBLE_VAULT_PASSWORD_FILE`. Locally:

```command
$ echo 'the-password' > ~/.ansible-vault-password
$ chmod 600 ~/.ansible-vault-password
$ export ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password
```

In CI, the reusable deploy workflow writes the `vault_password` secret to a file and points `$ANSIBLE_VAULT_PASSWORD_FILE` at it.

The `vault_tailscale_api_token` secret is separate: the Tailscale API playbooks use it to apply the tailnet policy, device tags, and routes. Create it in the admin console's Keys page and rotate it before its 90-day expiry; see the [identity runbook](docs/tailscale-identity-migration.md).

## SSH access

How Ansible reaches the hosts depends on where it runs:

- **From your workstation:** nothing to configure. Ansible uses your SSH agent and `~/.ssh/config`, exactly as `ssh <host>` would. No key is stored in this repo. On `neon` the inventory connects as the `aishe` admin account (`inventory/host_vars/neon.yml`), authenticated through Tailscale SSH as the workstation's `suhlig@github` identity; `suhlig` stays on `neon` as break-glass and can be selected for a run with `-e ansible_user=suhlig`.
- **From GitHub Actions:** the runner joins the tailnet (an ephemeral `tag:deployer` node; see [Required CI secrets](#required-ci-secrets)), then decrypts the vault and writes `github.ssh_key` to `~/.ssh/id_rsa`. The deploy workflow runs Ansible with `-e ansible_user=ci-deploy`; on `tag:server` hosts Tailscale SSH admits the `tag:deployer` identity as `ci-deploy`, and appliances use key-based SSH with the same key. The app repos pass the secrets through with `secrets: inherit`.
- **From Concourse:** the pipelines pass `((github.ssh_key))` from the vault to `lib/tasks/ssh/identity.yml`, which writes it to `ssh-config/id`.

`playbooks/fleet/deploy_key.yml` provisions the dedicated `ci-deploy` OS account on every managed host (passwordless sudo, `/bin/bash`) and installs the public half of the vault's `github.ssh_key` (`ci_deploy_public_key`) into its `authorized_keys`. The private half is stored in the vault as `github.ssh_key` and is also used to clone the repos — a dedicated deploy key would be cleaner, but the material is identical, which is why a workstation deploy needs no extra setup. The previous copy of that key in `suhlig`'s `authorized_keys` remains until static-key break-glass retirement.
