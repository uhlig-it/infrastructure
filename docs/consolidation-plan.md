# Ansible Consolidation Plan

## The problem

Every project carries its own Ansible: its own `inventory.yml`, its own `ansible.cfg`, its own `requirements.yml`, its own vault, and its own playbook (sometimes at the repo root, sometimes under `deployment/`). The same machines appear over and over — `shop` in six repos, `opus` in five, `neon` in four — each time with a slightly different inventory. There is no single place to answer "what runs on `opus`?" or "where is the playbook that deploys X?".

The individual projects are fine and should stay as they are. What needs consolidating is the *deployment layer*: one inventory, one config, one dependency list, one vault, and a predictable place for every playbook.

## What exists today

Everything below was evaluated from the workspace and from the shared role/collection repos under `~/git/github.com/{suhlig,uhlig-it}/`.

### 1. Reusable building blocks (roles & collections)

These are already separate repos and should stay that way — they are the library that deployments consume. The consolidation work here is naming hygiene, not restructuring.

| Name | Repo | Notes |
| --- | --- | --- |
| `suhlig.foundation` (collection) | `suhlig/foundation` | Roles: `main`, `minimal`, `raspberry_pi`, `mediamtx`, `speedtest`, `log2ram`, `tailscale_service`, `local_user`, `atuin`, `konsible`, `picoshare`. Depends on `thorian93.main`. |
| `uhlig-it.simple_systemd_service` | `uhlig-it/ansible-role-simple-systemd-service` | The single biggest duplication axis: used by 9 deployments. Hardened systemd unit + dedicated system user. |
| `suhlig.caddy_reverse_proxy` | `suhlig/ansible-role-caddy_reverse_proxy` | Used by kehrkraft, uhlig.social, mosquitto-exporter, shorts, youtube-likes-feed, meal-tracker. |
| `suhlig.caddy_file_server` | `suhlig/ansible-role-caddy_file_server` | Used by www, speisehof, nowak-reisen. |
| `suhlig.caddy` | `suhlig/ansible-role-caddy` | Base Caddy role. |
| `uhlig-it.duckdns` | `uhlig-it/ansible-role-duckdns` | Used by opus, shop. |
| `uhlig-it.sqlite_backup_b2` | `uhlig-it/ansible-role-sqlite-backup-b2` | Used by uhlig.social, meal-tracker. |
| `uhlig-it.home-assistant-backup-b2` | `uhlig-it/ansible-role-home-assistant-backup-b2` | Used by opus. |
| `uhlig-it.ansible-role-mosquitto` | `uhlig-it/ansible-role-mosquitto` | Mosquitto broker. |
| `uhlig-it.ansible-role-mosquitto-bridge` | `uhlig-it/ansible-role-mosquitto-bridge` | Used by shop. |
| `suhlig.concourse` | `suhlig/ansible-concourse` | Fork of `troykinsella.concourse` with the removed `include` action fixed. Installed from git, not Galaxy. |

External dependencies pulled in by deployments: `artis3n.tailscale`, `thorian93.main` (`upgrade`, `journald`, `common`, `ntp`), `ansistrano.deploy`, `nerab.ruby`, `geerlingguy.docker`, `gantsign.golang`, `ANXS.postgresql`, `suhlig.concourse` (fork of `troykinsella.concourse`), `ypsman.timedatectl`.

### 2. Machine deployments (host provisioning)

One repo per machine (or small machine group). These are the natural home for "what a host is".

| Repo | Host(s) | What it does |
| --- | --- | --- |
| `uhlig-it/opus` | `opus` | Home server: HA, UniFi, Mosquitto, Pi-hole, Watchtower, Uptime-Kuma (local container roles), plus Tailscale subnet router + services. |
| `uhlig-it/shop` | `shop` | Workshop Pi: mediamtx, mosquitto bridge, SwitchBot, watchdog (local roles), Tailscale subnet router. |
| `uhlig-it/pi5` | `pi5` | Raspberry Pi 5 bootstrap: foundation, Go, Docker. |
| `uhlig-it/pi0` | `pi0` | Raspberry Pi Zero camera (mediamtx). |
| `uhlig-it/pascal` | `pascal` | 3D printer server: baseline + inline TLS-cert and shop-health tasks. |
| `uhlig-it/fortress` | `hansahaus`, `fortcarsta` | Baseline hardening for two remote footholds. |
| `uhlig-it/kunakam` | `kunakam` (camera), `opus` (NVR) | Camera (mediamtx) fleet; the host is kept for revival. The Frigate NVR moved to `opus` (see Progress). |
| `suhlig/wordclock` | `wordclock` | Word clock app (local `fadecandy` + `wordclock` roles). |
| `uhlig-it/tailscale` | fleet | The de-facto fleet-wide Tailscale config. |

### 3. Software / service deployments

Thin playbooks that deploy one application onto an existing host. Almost all of them are a wrapper around `uhlig-it.simple_systemd_service` plus host-specific config.

| Repo | Target host(s) | Mechanism |
| --- | --- | --- |
| `uhlig-it/kehrkraft-deployment` | `neon` | systemd service + Caddy reverse proxy. |
| `uhlig-it/uhlig.social-deployment` | `neon` | GoToSocial (local role) + Caddy + sqlite backup. |
| `uhlig-it/concourse-deployment` | `soda` | Concourse web/worker + Postgres. |
| `uhlig-it/mosquitto-exporter-deployment` | `opus` | systemd service; retired, playbook now at `playbooks/services/mosquitto-exporter.yml`. |
| `uhlig-it/metrics` | `soda` + 8 node exporters | Retired (2026-11-01): the role and scrape config live in this repo (`roles/victoriametrics`); the shop-machine dashboard moved here, the workshop alarm dashboard moved to `uhlig-it/shop-alarm`. |
| `uhlig-it/mqtt-router` | `opus` | systemd service + routing config. |
| `uhlig-it/mqtt-blink1` | `shop` | systemd service + udev rule. |
| `uhlig-it/mqtt-gpio-binary-sensor` | `pi5`, `shop` | systemd service, per-host `gpio_pin`. |
| `uhlig-it/env-sensors` | `wordclock`, `shop` | systemd service, per-host sensor addresses. |
| `uhlig-it/tasmota-firmware-proxy` | `opus`, `shop` | systemd service. |
| `uhlig-it/speedtest-exporter` | `hansahaus`, `fortcarsta`, `opus` | systemd service. |
| `uhlig-it/shorts` | `neon` | systemd service + Caddy. |
| `uhlig-it/files` | `neon` | PicoShare (`suhlig.foundation.picoshare`) + Caddy reverse proxy; retired, playbook now at `playbooks/services/picoshare.yml`. |
| `uhlig-it/youtube-likes-feed` | **deployed nowhere** | systemd service + Caddy; old host `wg` retired. Needs resurrection. |
| `suhlig/meal-tracker` | **deployed nowhere** | Rails app via Ansistrano + Puma; the inventory repo marks it defunct. Needs resurrection. |

### 4. Static sites

| Repo | Target host | Mechanism |
| --- | --- | --- |
| `uhlig-it/www` | `neon` | Zola build + Concourse CI + rsync + `suhlig.caddy_file_server`. |
| `speisehof/www` (outside workspace) | `neon` | Jekyll build + Ansistrano rsync + Caddy. |
| `nowak-reisen/www` (outside workspace) | `neon` | Static HTML + Ansistrano rsync + Caddy. |

### 5. Stale / deprecated

| Repo | Status |
| --- | --- |
| `uhlig-it/home-automation` | 2022-era roles (python2, `jessie` repos, disabled services). Host `wordclock`. |
| `uhlig-it/inventory` | Terraform for Hetzner `soda`; README says out of sync. Contains the best written record of the fleet and DNS. |

### 6. Not deployments (test fixtures)

| Path | What it is |
| --- | --- |
| `uhlig-it/ansible-role-simple-systemd-service/tests` | Role test fixtures (Vagrant + playbooks). Belongs to the role repo, not to a deployment. |
| `suhlig/ansible-concourse/test` | Role test fixtures (RSpec). Belongs to the role repo. |

### 7. Router / network provisioning

| Repo | Target | What it does |
| --- | --- | --- |
| `uhlig-it/shop-router` | the shop Wi-Fi router (OpenWrt, TP-Link WDR4300) | Idempotent UCI provisioning over SSH (`configure.sh`), static DHCP reservations (`hosts.yml`, the source of truth for shop-LAN addresses), an end-to-end client test (`verify.sh`) and an RF site survey (`site-survey.sh`). Not an Ansible deployment, but it owns the shop LAN's addressing. |

## The machines (single source of truth)

This is the table the consolidated inventory should encode. It merges every inventory found in the workspace with the live Tailscale state.

| Host | Tailscale node | Kind | Runs |
| --- | --- | --- | --- |
| `opus` | `opus` (tagged, exit node) | Home server | HA, UniFi, Mosquitto, Pi-hole, Watchtower, Uptime-Kuma, Frigate NVR, mqtt-router, speedtest-exporter, tasmota-firmware-proxy; subnet router `192.168.10.0/24` |
| `shop` | `shop` | Workshop Pi | mediamtx, mosquitto-bridge, switchbot-mqtt, shop-watchdog, env-sensors, tasmota-firmware-proxy, mqtt-gpio-binary-sensor, mqtt-blink1; subnet router `192.168.1.0/24` |
| `neon` | `neon` (tagged) | Hetzner server | kehrkraft, GoToSocial, uhlig.it (www), speisehof.de, nowak-reisen.de |
| `soda` | `soda` (tagged) | Hetzner server | Concourse (web + worker + Postgres), VictoriaMetrics |
| `pi5` | `pi5` | Raspberry Pi 5 | Go, Docker, mqtt-gpio-binary-sensor |
| `pi0` | — (not in tailnet) | Raspberry Pi Zero | mediamtx camera |
| `kunakam` | `kunakam` (offline, kept for revival) | Camera | mediamtx camera |
| `wordclock` | `wordclock` | Raspberry Pi | wordclock app, env-sensors, home-automation (alexa) |
| `pascal` | `pascal` | 3D printer server | OctoPrint (Tailscale Service `svc:octoprint`), go2rtc printer camera, shop-health |
| `ha-kiosk` | `ha-kiosk` | Raspberry Pi 4 | Home Assistant touch kiosk (TouchKio), node exporter |
| `hansahaus` | `hansahaus` | Fortress | baseline hardening |
| `fortcarsta` | `fortcarsta` | Fortress | baseline hardening |

## Tailscale nodes

Full list from `tailscale status` on this machine, mapped to the plan.

| Node | Owner | OS | State | In plan as |
| --- | --- | --- | --- | --- |
| `opus` | tagged-devices | linux | idle; offers exit node | `opus` machine + exit node |
| `shop` | suhlig@ | linux | offline 17h | `shop` machine + subnet router |
| `neon` | tagged-devices | linux | — | `neon` machine (server) |
| `soda` | tagged-devices | linux | — | `soda` machine (server) |
| `pi5` | suhlig@ | linux | — | `pi5` machine |
| `wordclock` | suhlig@ | linux | — | `wordclock` machine |
| `pascal` | suhlig@ | linux | offline 17h | `pascal` machine |
| `ha-kiosk` | suhlig@ | linux | — | `ha-kiosk` machine (TouchKio kiosk) |
| `hansahaus` | suhlig@ | linux | — | `hansahaus` machine (fortress) |
| `fortcarsta` | suhlig@ | linux | — | `fortcarsta` machine (fortress) |
| `kunakam` | suhlig@ | linux | offline (kept for revival) | `kunakam` machine (camera) |
| `tape` | suhlig@ | linux | offline 3d | unassigned — decide: machine or retire |
| `lux` | suhlig@ | macOS | offline 147d | unassigned — decide: machine or retire |
| `lima` | suhlig@ | macOS | — | dev workstation (not managed) |
| `lima-1` | suhlig@ | macOS | — | dev workstation (not managed) |
| `ipad-mini-6` | suhlig@ | iOS | — | client (not managed) |
| `iphone-steffen` | suhlig@ | iOS | — | client (not managed) |
| `iphone181` | jfuhlig@ | iOS | offline 13d | client (not managed) |
| `homeserver.tail48b8d.ts.net` | fpuhlig@ | linux | offline 30d | not ours — ignore |

### Discrepancies to fix

- The `tailscale` repo inventory still lists `ci`, `wg`, and `pi4`. None of these exist in the tailnet any more; the `inventory` repo README says they were retired. Remove them.
- The `tailscale` repo inventory is missing `soda`, `hansahaus`, `fortcarsta`, `pascal`, `tape`, and `lux`, all of which are live tailnet nodes.
- `pi0` runs the Tailscale role but has no node in the tailnet — either it never joined or it was removed. Decide whether it should be a managed node.
- `opus` is the exit node now, but the old inventory still marks `wg` as the exit node. Update.
- `neon`, `soda`, and `opus` are `tagged-devices`, consistent with the `tag:server` model described in `suhlig.foundation.tailscale_service`. Keep tagging them deliberately.

### CI identity

The deploy workflow has to join the tailnet to reach the fleet, because the inventory addresses hosts by MagicDNS name and those names only resolve inside the tailnet. It authenticates with an **OAuth client**, not a static auth key: auth keys are capped at a 90-day lifetime, while the OAuth client's secret does not expire, and its nodes are tag-owned instead of being tied to a human identity.

One-time tailnet setup (admin console → **Access controls** and **Trust credentials**):

1. A `tag:ci` in `tagOwners`. **Add** it to the existing policy — don't replace the file, or the fleet's own tags would be lost:

   ```json
   "tagOwners": { "tag:ci": ["autogroup:admin"] }
   ```

   No `acls` entry is needed while this tailnet keeps its default catch-all (`src: ["*"]` → `dst: ["*:*"]`), because that rule already matches the CI nodes. If the catch-all is ever replaced with specific rules, add `{ "action": "accept", "src": ["tag:ci"], "dst": ["*:22"] }` so CI can still SSH to the fleet.

   **Tailscale SSH is a separate policy.** `soda` and `neon` run `tailscale up --ssh`, so the `ssh` section of the ACL must also admit `tag:ci`; the `acls` catch-all does not cover it. A deploy that touches `soda` (the shop-alarm dashboard play) otherwise fails with `tailnet policy does not permit you to SSH to this node`. Add `soda` to the existing `tag:ci` SSH rule's `dst` (or add `{ "action": "accept", "src": ["tag:ci"], "dst": ["tag:server"], "users": ["root"] }`). `opus` uses key-based SSH and needs no such rule.

   Security note: under a catch-all, `tag:ci` nodes can reach the whole tailnet, so the tag does not confine CI to SSH — it only keeps CI nodes from carrying a user identity and makes them revocable via the OAuth client. Confining them for real requires replacing the catch-all (and re-granting every other node explicitly).

2. An OAuth client with the writable `auth_keys` scope and `tag:ci`. In the console's grouped scope picker this is **Keys → Auth keys**, read + write; leave the other sections (General, Devices, Logging, Settings) off, and in particular do not grant `all`. A leaked secret can then only mint `tag:ci` nodes, not arbitrary ones.

The client ID and secret become the `ts_oauth_client_id` / `ts_oauth_secret` secrets (see the README's "Required CI secrets"). `tailscale/github-action` marks each CI node ephemeral and preapproved, so no manual approval is needed and no stale nodes accumulate.

## Proposed target structure

Consolidate all Ansible into a single **infrastructure** repo (this workspace is a good candidate; otherwise `uhlig-it/infrastructure`). Application repos keep their code and CI that publishes releases; the infrastructure repo owns every playbook, the inventory, and the vault.

```
infrastructure/
├── ansible.cfg                 # one config for everything
├── requirements.yml            # every collection + role, one list
├── inventory/
│   ├── hosts.yml               # THE inventory (machines + groups)
│   ├── group_vars/
│   │   ├── all/
│   │   │   ├── main.yml
│   │   │   └── secrets.yml     # one vault
│   │   ├── raspberry_pi.yml
│   │   ├── servers.yml
│   │   └── tailscale.yml
│   └── host_vars/
│       ├── opus.yml
│       ├── shop.yml
│       └── ...
├── playbooks/
│   ├── site.yml                # runs machines + fleet + services
│   ├── machines/               # host provisioning (one file per host/group)
│   │   ├── opus.yml
│   │   ├── shop.yml
│   │   ├── pi5.yml
│   │   ├── pi0.yml
│   │   ├── pascal.yml
│   │   ├── wordclock.yml
│   │   ├── fortress.yml
│   │   ├── kunakam.yml
│   │   └── neon.yml
│   ├── fleet/                  # cross-host concerns
│   │   ├── tailscale.yml       # ALL node config: tags, routes, exit node, services
│   │   └── metrics.yml         # VictoriaMetrics + node exporters
│   └── services/               # application deployments
│       ├── kehrkraft.yml
│       ├── gotosocial.yml
│       ├── concourse.yml
│       ├── mosquitto-exporter.yml
│       ├── mqtt-router.yml
│       ├── mqtt-blink1.yml
│       ├── mqtt-gpio-binary-sensor.yml
│       ├── env-sensors.yml
│       ├── tasmota-firmware-proxy.yml
│       ├── speedtest-exporter.yml
│       ├── shorts.yml
│       ├── youtube-likes-feed.yml
│       ├── www.yml
│       ├── speisehof.yml
│       ├── nowak-reisen.yml
│       └── meal-tracker.yml
└── roles/                      # host-specific roles that are not shared library
    ├── frigate/
    ├── gotosocial/
    ├── victoriametrics/
    ├── opus/                   # homeassistant, mosquitto, pi-hole, unifi, uptime-kuma, watchtower
    ├── shop-watchdog/
    ├── switchbot-mqtt/
    ├── fadecandy/
    └── rails-puma/
```

### Why this shape

- **One inventory** answers "what is `opus`?" and "which hosts exist?" in a single file. Host-specific values move to `host_vars/<host>.yml` (GPIO pins, sensor addresses, camera tuning, ports), so playbooks stop carrying per-host inline vars.
- **`playbooks/machines/` vs `playbooks/services/`** makes the machine/software split explicit — the exact distinction the current layout blurs.
- **`playbooks/fleet/tailscale.yml`** becomes the only place Tailscale is configured. Machine playbooks stop installing `artis3n.tailscale` themselves; they only declare `tag:server` membership. All `--advertise-routes`, `--advertise-exit-node`, and `tailscale_service` definitions live here.
- **`roles/`** holds only roles that are genuinely tied to this infrastructure. Reusable roles stay in their own repos and are pulled via `requirements.yml`.
- **One vault** (`inventory/group_vars/all/secrets.yml`) replaces the per-repo vaults.

### How application repos fit

Application repos stay code-only. Their CI keeps building and publishing releases (GitHub Actions or Concourse), then triggers the matching `playbooks/services/<app>.yml` in the infrastructure repo. Two options:

1. The app's deploy job checks out the infrastructure repo and runs the service playbook (simplest; keeps "build + deploy" in one pipeline).
2. The infrastructure repo runs Concourse pipelines that watch the app repos (more central, more setup).

Either way, the playbook lives in exactly one place.

## Migration path

Do it in phases so nothing breaks in between.

1. **Scaffold** the infrastructure repo with `ansible.cfg`, `requirements.yml`, and `inventory/hosts.yml` built from the machine table above. Add all hosts and groups, including the missing Tailscale nodes.
2. **Move the fleet concerns first** — `tailscale.yml` and `metrics.yml`. These are already fleet-wide and have the most duplication. Retire the standalone `tailscale` repo's inventory in favour of the shared one.
3. **Move machine playbooks** one host at a time (`pi5`, `pi0`, `pascal`, `fortress`, `wordclock`, `kunakam`, `shop`, `opus`, `neon`). Pull host-specific vars into `host_vars/`. Verify each with `--check` before deleting the old playbook.
4. **Move service playbooks** one app at a time. Keep the app repo's CI, but point its deploy step at the infrastructure playbook.
5. **Move the static sites** (www, speisehof, nowak-reisen) last — they are the most self-contained.
6. **Retire** `home-automation`; fold anything still wanted into `playbooks/machines/wordclock.yml`. (`shop-alarm` was reactivated, not retired — it now lives in `playbooks/services/shop-alarm.yml`; see Progress.)
7. **Clean up** the shared library: pick one namespace for the systemd role (`uhlig-it.simple_systemd_service` — fix `youtube-likes-feed`'s old `suhlig.simple_systemd_service` reference), add the missing `requirements.yml` entries (`uhlig-it.duckdns`, `uhlig-it.home-assistant-backup-b2`, `uhlig-it.sqlite_backup_b2`), and fix the broken `~/.ansible/roles/suhlig.foundation` symlink (it points at `ansible-role-foundation`, but the repo is now `foundation`).

## Conventions to adopt

- **Naming:** roles are `<namespace>.<role>`; playbooks are named after the host or the service they deploy.
- **Secrets:** one vaulted `group_vars/all/secrets.yml`; never inline secrets in role tasks (opus currently hardcodes a Pi-hole password and a Watchtower token — move these to the vault).
- **Dependencies:** every collection and role used anywhere is declared in the single `requirements.yml`; no more undeclared roles.
- **Idempotence:** every playbook must pass `--check` on a converged host.
- **CI:** every playbook gets `ansible-playbook --syntax-check` in CI, as kehrkraft and several others already do.

## Open questions

- Should the infrastructure repo be this workspace, or a fresh `uhlig-it/infrastructure`?
- Are `tape` and `lux` still wanted? If not, remove them from the tailnet.
- Should `pi0` be a managed Tailscale node, or is it intentionally off the tailnet?
- Do the app repos keep a thin `deployment/` shim, or does all Ansible move into the infrastructure repo?
- Keep `uhlig-it/inventory` (Terraform for `soda`) as the bootstrap for new Hetzner servers, or fold it into the infrastructure repo?

## Progress so far

The scaffold lives at `github.com/uhlig-it/infrastructure/` in this workspace.

- **Inventory, config, dependencies:** `inventory/hosts.yml` (all machines and groups, plus an `unassigned` parking group), `ansible.cfg`, `requirements.yml`, and a single `secrets.yml.example`.
- **Playbooks:** `playbooks/fleet/` (tailscale, metrics), `playbooks/machines/` (9 hosts), `playbooks/services/` (16 services), and `site.yml`.
- **Local roles migrated** into `roles/`: `frigate`, `GoToSocial`, `victoriametrics`, the opus container roles (`homeassistant`, `unifi`, `mosquitto`, `pi-hole`, `watchtower`, `uptime-kuma`, `shop-alarm`), `shop-watchdog`, `switchbot-mqtt`, `fadecandy`, `wordclock`, `rails-puma`.
- **Service playbooks migrated** with their real variables: `mqtt-router`, `speedtest-exporter`, `tasmota-firmware-proxy`, `mqtt-blink1`, `shorts`, `mqtt-gpio-binary-sensor`, `env-sensors`, `kehrkraft`, `gotosocial`, `concourse`, `www`, `speisehof`, `nowak-reisen`, `shop-alarm`, plus the parked `youtube-likes-feed` and `meal-tracker`.
- **shop-alarm folded in** (from `uhlig-it/opus`, branch `redesign-shop-alarm`): `roles/shop-alarm` plus `playbooks/services/shop-alarm.yml`. The mosquitto role also gained the retained-LWT availability guard (`roles/mosquitto/defaults/main.yml`, `roles/mosquitto/templates/availability-guard.sh.j2`) covering `frigate/available` and `werkstatt/alarm/available`.
- **CI wired up:**
  - `infrastructure/.github/workflows/ci.yml` syntax-checks every playbook.
  - `infrastructure/.github/workflows/deploy.yml` is a reusable workflow that checks out the calling app repo plus this repo, installs the toolchain, and runs `playbooks/services/<service>.yml`.
  - The release workflows of `mqtt-router`, `speedtest-exporter`, `tasmota-firmware-proxy`, `mqtt-blink1`, `shorts`, `mqtt-gpio-binary-sensor`, and `mosquitto-prometheus-exporter` now call it from a `deploy` job.
  - The Concourse pipelines of `env-sensors` and `www` now point their `playbook` resource at this repo.
  - `mosquitto-exporter-deployment` is retired; its playbook now builds from source and deploys to `opus`.
- **CI green:** the infrastructure repo's syntax-check passes on `main`. Getting there required installing collections as well as roles; moving `artis3n.tailscale` to `roles:`; installing `suhlig.foundation` from git (its new roles are not released to Galaxy); excluding `playbooks/services/files/` from the loop; and adding `community.docker`, `community.general`, `community.postgresql`, and `hifis.toolkit`.
- **Parked services:** `youtube-likes-feed` and `meal-tracker` target the `unassigned` group and are marked "CURRENTLY DEPLOYED NOWHERE" in their playbooks. They need a host before they can run.
- **Duplication removed:** the `deployment/` directories were deleted from the nine app repos (`mqtt-router`, `speedtest-exporter`, `mqtt-gpio-binary-sensor`, `env-sensors`, `shorts`, `youtube-likes-feed`, `meal-tracker`, `wordclock`, `www`), and their `syntax-check` CI jobs were removed (this repo's CI covers playbook syntax now). The vault-encrypted secrets from those directories were rescued into `secrets-import/`.
- **Concourse role:** switched from `troykinsella.concourse` to `suhlig.concourse`, a fork with the removed `include` action fixed, installed from git (not Galaxy). `site.yml` now syntax-checks cleanly.
- **Secrets consolidated:** all 27 `secrets-import/` files are merged. `inventory/group_vars/all/secrets.yml` holds the host-independent secrets (CI tokens, TLS email, metrics passwords, kehrkraft, uhlig.social, concourse, shorts, ytlf, meal-tracker, mosquitto-exporter, shop-alarm). Host-specific secrets live in `inventory/host_vars/<host>/secrets.yml` for opus, shop, pi5, pi0, kunakam, hansahaus, fortcarsta, and wordclock; those hosts now use a `host_vars/<host>/` directory (`main.yml` + `secrets.yml`). The MQTT URLs are service-specific (`mqtt_router_mqtt_url`, `mqtt_gpio_binary_sensor_mqtt_url`, `mqtt_blink1_mqtt_url`) because `mqtt-blink1` and `mqtt-gpio-binary-sensor` use different brokers on `shop`. All nine vault files are encrypted, and `secrets-import/` has been deleted.
- **Frigate brought under management (2026-10-09):** the 2026-10-08 audit found `opus`'s `/opt/frigate/config/config.yml` was hand-maintained and reproduced by no repo (not even the old `uhlig-it/opus`; its `# Ansible managed` header was stale). `roles/frigate` now renders it: the camera comes from `frigate.cameras` (name → go2rtc source, currently `werkstatt` → `ffmpeg:rtsp://192.168.1.2:8554/cam`), plus the go2rtc restream, `profiles`, `snapshots` and per-camera review. The config is bind-mounted as the `/opt/frigate/config` **directory** (was a single file), the `frigate`/`cameras` vars moved from `host_vars/kunakam` to `host_vars/opus`, and the play moved from `machines/kunakam.yml` to `machines/opus.yml`.
- **kunakam is offline and currently unused** (last seen 386d ago) but is **kept for revival**: the host stays in the inventory and its mediamtx camera play remains. The `mediamtx` role itself is shared with `shop` and `pi0` (from `suhlig.foundation`).
- **Shop LAN addressing lives outside this repo:** static DHCP reservations are in `uhlig-it/shop-router/hosts.yml` (OpenWrt `configure.sh`), pinning `shop` → `192.168.1.2`, `pascal` → `.3`, `gosund-*` → `.10/.11/.12`, `sonoff-*` → `.20/.21/.22`, `irlight` → `.30`. The router's dnsmasq also serves those names in LAN DNS (`shop.lan`, `gosund-0.lan`, …) but **not** `.local` (mDNS).
- **shop-watchdog wireless restart fixed (2026-10-09):** the watchdog restarted `wpa_supplicant dhcpcd`, but the shop Pi runs NetworkManager and has no `dhcpcd`, so that escalation step was a no-op. It now bounces the device with `nmcli device disconnect/connect` (raw link bounce as fallback); deployed to `shop`.
- **Dead coral-edgetpu apt repo removed (2026-10-09):** Google retired the `coral-edgetpu-stable` repo (`packages.cloud.google.com` now returns 403), which broke `apt update` on `opus` and any playbook that ran it (e.g. `playbooks/fleet/tailscale.yml`). The Frigate image bundles its own Edge TPU runtime and needs only the `/dev/bus/usb` passthrough, so `roles/frigate` no longer adds the repo/key or installs `libedgetpu1-std`. The dead repo line and `google-keyring.gpg` were removed from `opus` and the unused `libedgetpu1-std`/`python3-pycoral`/`python3-tflite-runtime` packages purged; `apt update` succeeds again and the Coral detector still reports (`~14 ms`).
- **Unattended upgrades fixed fleet-wide (2026-10-09):** three separate problems. (1) The `unattended_origins_patterns` override in `group_vars/all` *replaces* the role's per-distro defaults, and it listed Debian origins only, so the Ubuntu hosts (`neon` 22.04, `soda` 24.04) were not getting Ubuntu security updates; it now lists both Debian and Ubuntu security origins plus Tailscale. (2) `fortcarsta` had `unattended-upgrades` missing entirely, and neither fortress host had ever been converged (no managed config); both are now managed. (3) `soda` had a broken dpkg database — packages unpacked but unconfigured and `tailscale` half-configured, from an upgrade interrupted when the network dropped — which made `apt-get check` fail and the daily job bail out *silently*, so UU had not run since early September; repaired with `dpkg --configure -a`. `soda` also had no UU management at all (its playbook was only `swap`/`overcommit`), so the `hifis.toolkit.unattended_upgrades` role was added to `machines/soda.yml`. All reachable hosts now carry the managed config; dry-runs confirm Tailscale (`opus`/`shop`/`wordclock`/`pi5`/`hansahaus`) and security updates (`neon`, `soda`, `fortcarsta`) would apply.
- **Shop uplink monitoring added (2026-10-09):** `shop` now runs the Ookla CLI (`suhlig.foundation.speedtest`) and the `speedtest-exporter` on `:9104`, and `metrics` scrapes it (`speedtest_up{instance="shop:9104"}`, ~20 Mbps down / 4 Mbps up). `shop` is the right host: both it and `pascal` are Pi 3s on the same uplink, but `shop` is idle (load ~0.3) while `pascal` is busy transcoding the camera. Wiring this up surfaced two bugs: (1) the `speedtest` role never installed the Ookla GPG key its repo is pinned to (the key task was commented out), so it only worked on hosts that already had the key — fixed in the `suhlig/foundation` collection (`0be61e4`); (2) the metrics repo scraped `werkstatt` (opus:9101) but not `mosquitto` (opus:9105), while the deployed/infra config did the reverse — both exporters are live, so both jobs are now present in both files.
- **Deploy auth moved to a Tailscale OAuth client (2026-10-09):** the reusable deploy workflow no longer stores a rotating auth key. The runner joins as an ephemeral, preapproved `tag:ci` node using the action's OAuth inputs (`ts_oauth_client_id`/`ts_oauth_secret`), so nothing needs renewing; the old CI auth key was revoked. The tag is defined only in `tagOwners` — the tailnet's catch-all ACL admits it, and the `ssh` rules admit `tag:ci` to `tag:server` (this is what lets a deploy reach `soda`; `opus` uses key-based SSH) — (see Tailscale nodes → CI identity). `vault_password` is visible to the calling repos alongside the two OAuth secrets, so no per-repo secret is needed; the SSH deploy key is still read from the vault (`github.ssh_key`).

- **OctoPrint large gcode uploads unblocked (2026-10-09):** the haproxy→nginx switch (`8beb3eb`) left nginx on its built-in 1 MB `client_max_body_size`, so the web UI's `POST /api/files/local` got `413 Request Entity Too Large` for any gcode over 1 MB (nginx rejected it before `proxy_pass`, so OctoPrint logged nothing and it looked like a server-side upload failure). `roles/octoprint` now emits `client_max_body_size {{ octoprint_client_max_body_size }}` with the default `0` (no limit, matching the retired haproxy); deployed to `pascal` on 2026-10-09. That directive is the knob if uploads are ever capped again.
- **CI deploy key authorized fleet-wide (2026-10-09):** `playbooks/fleet/deploy_key.yml` (role `deploy_key`) installs the vault's `github.ssh_key` public half (`ci_deploy_public_key`, comment `CI`) into each host's `ansible_user` `authorized_keys` — `root` on the servers, `suhlig` elsewhere — and rewrites `shop`'s stale `concourse` comment. The key had been only on `shop`, so `opus`/`pi5`/`wordclock`/`soda`/`neon` CI deploys failed with `Permission denied (publickey)`; applied to those six, and a full `site.yml` run covers the rest.
- **mqtt-router app repo tidied (2026-10-10):** the app repo's own consolidation leftovers are gone — the stale `deployment/playbook.yml` instruction in `README.markdown` now points at `playbooks/services/mqtt-router.yml`, the now-done `Extract deployment and pipeline…` TODO is struck, and the temporary `.github/workflows/deploy-test.yml` (a manual trigger to exercise the deploy path before releases) is deleted now that a release drives the deploy.
- **Home Assistant touch kiosk adopted (2026-10-10):** `ha-kiosk` (Pi 4, Debian trixie) was a one-off and is now a managed Raspberry Pi running the `pi` user (`host_vars/ha-kiosk.yml` overrides the group's `suhlig`), with `suhlig.foundation.main` + `raspberry_pi`, Tailscale (installed by `fleet/tailscale.yml`; joined manually with `--accept-routes` since the fleet runs `tailscale_up_skip: true`), the CI deploy key, and a node exporter. New local role `roles/touchkio` installs and auto-updates the [leukipp/touchkio](https://github.com/leukipp/touchkio) `.deb` (tracks the newest stable GitHub release, mirroring `install.sh`, and only downloads/installs when the version changes) and manages its systemd **user** service; `~/.config/touchkio/Arguments.json` is deliberately left unmanaged, because its MQTT password is AES-256-CBC encrypted with a key derived from `/etc/machine-id` and so cannot be reproduced from the vault. Wired in via `playbooks/machines/ha-kiosk.yml`, the `raspberry_pi` and `nodeexporters` groups, `site.yml`, and the `ha-kiosk:9100` scrape target in `roles/victoriametrics`. The first `full-upgrade` pulled a new kernel (6.18.50), and the kiosk was rebooted into it.
- **uhlig-it/opus retired (2026-10-13):** the last host repo, fully superseded by playbooks/machines/opus.yml + playbooks/fleet/tailscale.yml + roles/. A parity audit found nothing unique stranded (the roles are a subset, the inventory is covered by inventory/hosts.yml, and all of its vault keys exist in inventory/host_vars/opus/secrets.yml), so the repo is archived read-only and no deployment reads it.
- **shop and pascal retired (2026-10-14):** the last two host repos. shop's deployment (mediamtx / mosquitto-bridge / switchbot-mqtt / shop-watchdog) and secrets were already migrated; its recovery docs moved to docs/on-site-recovery.md and docs/backup-uplink.md, and its shop-health sentinel became roles/shop-health (deployed to pascal). pascal's github3.py / is-tls-expiring tasks are obsolete (roles/octoprint replaced the manual cert). Both repos are archived read-only.
- **nowak/speisehof split out (2026-10-17):** the nowak-reisen and speisehof work moved to a new sibling repo, `nowak-reisen/infrastructure`. It takes `speisehof.yml` and `nowak-reisen.yml`, neon's baseline (`machines/neon.yml`), and the whole `speisehof/caterbill-deployment` playbook (caterbill + its `sqlite_vault_verify`), now a standard inventory/config/requirements/vault/playbooks repo. `neon` stays in this repo's inventory because uhlig.it, kehrkraft and uhlig.social still run there, and its tailscale is still configured by `fleet/tailscale.yml`; only its baseline provisioning moved.
- **Shop-alarm HA config codified (2026-11-01):** the workshop alarm's four notification automations, two NFC tag automations and the `input_boolean.werkstatt_alarm_muted` / `input_text.werkstatt_alarm_last_fault` helpers moved from the hand-managed `automations.yaml` + `configuration.yaml` into a package the app owns (`github.com/uhlig-it/shop-alarm/ha/shop_alarm.yaml.j2`). The `shop-alarm` role renders it into `opus:/opt/homeassistant/packages/shop_alarm.yaml` with the deployment values from `inventory/host_vars/opus` (notify targets, Frigate URL, NFC tag IDs), so the app keeps the contract and infra keeps the site values. The role also removes the old copies on first run and asserts they are gone.
- **`uhlig-it/metrics` retired (2026-11-01):** its `victoriametrics` role was already reproduced (and superseded) by `roles/victoriametrics` in this repo; the 2026-10-18 scrape change had to be committed twice. The two unique dashboards now have owners: the generic/shop-machine vmui dashboard moved to `roles/victoriametrics/files/dashboards/`, and the workshop alarm vmui dashboard moved to `uhlig-it/shop-alarm/monitoring/` and is installed by `playbooks/services/shop-alarm.yml`. The metrics repo is left as a pointer only.
- **Mic-node integration moved to `uhlig-it/esp32-mic-node` (2026-11-01):** the Python detector prototype, the acoustic profiles, `analyze-recording.py`, `mic-smoke-test` and the smoke/fire HA package moved from this repo into the node repo (`prototype/`, `tools/`, `ha/`). `playbooks/services/esp32-mic-node.yml` installs the package and the helper from the app checkout, and retires the server-side `opus` service and its `opus:9111` scrape job. The node's own `deploy.yml` runs the play on changes under `ha/` or `tools/`.
- **github-heartbeat extracted (2026-11-01):** the image source, tests, HA package and operations doc moved to `uhlig-it/github-heartbeat`, which builds/publishes the image and installs the package via `playbooks/services/github-heartbeat.yml`. Infrastructure keeps the container deployment, the tokens and the repository list; the app repo's CI publishes on `github-heartbeat-v*` tags.
- **node_exporter is a local role (2026-12-05):** `roles/node_exporter` replaces `prometheus.prometheus.node_exporter` in `playbooks/fleet/metrics.yml`, and the collection is gone from `requirements.yml`. The role keeps the same system account (`node-exp`), listen address, `--collector.systemd` / `--collector.textfile.directory` flags and basic-auth scrape user, so this is a mechanism swap rather than a version bump: the binary stays pinned at 1.11.1, the version currently deployed, and is meant to move through Mend pull requests. The collection declared `requires_ansible: >=2.14.0,<=2.21.99`, which pinned the whole repo to ansible-core 2.21 and made the 2026-11-15 CI run backtrack against Galaxy for 2h21m before failing; without it ansible-core tracks 2.22. The toolchain now lives in `requirements-ci.txt` (`ansible-core`, plus the `passlib`/`bcrypt` pair the exporter's bcrypt web config needs), and both workflows pin Python 3.14 and carry a job timeout so a stalled resolver fails fast instead of occupying a runner.
- **files.uhlig.it / PicoShare absorbed (2026-12-18):** the standalone `uhlig-it/files` repo deployed PicoShare to `neon` with `suhlig.foundation.picoshare` and `suhlig.caddy_reverse_proxy`. Its playbook now lives at `playbooks/services/picoshare.yml`, is imported by `site.yml`, and its `picoshare.hostname` / `picoshare.shared_secret` vault entries moved into `inventory/group_vars/all/secrets.yml`. The existing `/etc/caddy/files.uhlig.it.caddy` already matches the role template (`reverse_proxy localhost:4001`), so the first run is a no-op for Caddy. PicoShare moved upstream to [codefloe.com/mtlynch/picoshare](https://codefloe.com/mtlynch/picoshare); the role now downloads releases from there and is bumped to v1.5.5 (two security fixes). The direct public `neon:4001` listener remains open until the firewall or a bind-address setting is applied.
- **node_exporter rolled out to `shop` and `pi5` (2026-12-05):** both now run the local role (1.11.1 on arm and arm64) and report `node_scrape_collector_success` 1 for the `systemd` and `textfile` collectors, with `node_systemd_unit_state` and `node_textfile_mtime_seconds` present, so the unprivileged `node-exp` account can read systemd state. `pi5` turned out to have no exporter at all — no binary and no unit — even though `roles/victoriametrics` scrapes `pi5:9100`, so that target had been down; the first run installed it. The remaining eight node exporters (`soda`, `neon`, `opus`, `wordclock`, `hansahaus`, `fortcarsta`, `pascal`, `ha-kiosk`) still run the vendor unit.
- **node_exporter rolled out to the remaining eight hosts (2026-12-19):** `soda`, `neon`, `opus`, `wordclock`, `hansahaus`, `fortcarsta`, `pascal`, and `ha-kiosk` now run `roles/node_exporter` and `mountinfo_metric`. Each reports `node_scrape_collector_success` 1 for the `systemd` and `textfile` collectors, with `node_systemd_unit_state`, `node_textfile_mtime_seconds`, and `mountinfo_entries` present. The role stops a running exporter before changing a vendor-created `node-exp` account, because `usermod` refuses while that user has processes. A second run reports no changes.
- **Deployment-only repos and app-repo leftovers cleaned (2026-12-19):** `kehrkraft-deployment`, `uhlig.social-deployment`, `metrics`, `mosquitto-exporter-deployment`, `opus`, `pascal`, and `shop` are archived; `tailscale`, `pi5`, `pi0`, `fortress`, and `kunakam` no longer exist. `concourse-deployment` is archived after carrying its Concourse worker-storage ADR over as [ADR 0008](adr/0008-concourse-worker-storage-quota.md). The site repos `speisehof/www`, `nowak-reisen/www`, and `www` have no `deployment/` directory. `mqtt-blink1` lost its remaining `ansible.cfg`, `inventory.yml`, and `group_vars/` in PR #32, and `tasmota-firmware-proxy` is clean; both have no root `playbook.yml` or `files/`. The older archived `uhlig-it/speisehof.de` and `uhlig-it/nowak-reisen` snapshots still carry historical `deployment/` directories.
- **Pascal and TSL2561 cleanup verified (2026-12-19):** `playbooks/machines/pascal.yml` already includes `roles/shop-health` and has no `github3.py` / inline TLS tasks; the TLS cert moved to `svc:octoprint`. The stale TSL2561 wiring was removed from `env-sensors` and `inventory/host_vars/shop/main.yml` on 2026-12-18 (the lux sensor lives in `uhlig-it/lux-sensor`), and the dead `tsl2561` tag was dropped from the `env-sensors` playbook.
- **`werkstatt` camera quality investigated (2026-12-19):** Frigate now reports `werkstatt` as `excellent` at 5.1 fps with no skipped frames, reconnects, or stalls in the last hour; the Tailscale path to `shop` is direct at 14 ms, and the shop Pi has low load, 37 °C, no throttling, and a -56 dBm client link. The 2026-12-07 IDR-period fix (`65d7f5d`) resolved the earlier keyframe/reconnect issue. No configuration change is needed; see [`investigations/werkstatt-camera-quality-2026-12.md`](investigations/werkstatt-camera-quality-2026-12.md). The separate `printer` camera remains `fair` at about 3.1 fps via MJPEG→H264 on `pascal`.
- **Shop Tasmota MQTT host verified (2026-12-19):** the four active workshop devices (`gosund-0..2`, `irlight`) all report `MqttHost: shop.lan`; `sockets/werkstatt/.envrc.example` already uses `shop.lan`, and the shop router DNS resolves `shop`/`shop.lan` to `192.168.1.2`. No device change was needed; the stale `192.168.1.2` note is removed.
- **HA OctoPrint integration recovery documented (2026-12-19):** the integration remains a manual Home Assistant config entry in `.storage` (the integration is UI/config-flow only, and no OctoPrint API key is stored in the vault); the exact re-add procedure is now in [`docs/octoprint-migration.md`](octoprint-migration.md#home-assistant-octoprint-integration-recovery).

### Still to do
- Give the two parked services a host and re-enable their deploys.
- Converge the two hosts that could not be reached for the unattended-upgrades sweep: `pi0` (not in the tailnet) and `kunakam` (offline).
- **Microphone for Frigate smoke-alarm detection (planned):** see [`smoke-detection-plan.md`](smoke-detection-plan.md). The original Pi-wired approach was superseded: each site gets a self-contained **ESP32-DevKitC V4 + INMP441** node that streams its audio for Frigate's `smoke_detector`/`fire_alarm` labels. The `i2s-mic` Pi role is removed and `ha-kiosk` reverted; the node's firmware and diagram now live in `uhlig-it/esp32-mic-node`. Still open: the camera-var refactor out of the vault, an audio-only input for the camera-less living room, `min_volume` tuning, and gating shop audio on the alarm profile like motion already is.
