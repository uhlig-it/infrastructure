# Pi-hole on opus

**Status: active for the home LAN and the tailnet (2026-12-30).**

Pi-hole runs as the `pi-hole` container on `opus`, deployed by `roles/pi-hole` in `playbooks/machines/opus.yml`. It resolves DNS on `0.0.0.0:53` and serves the web UI on port `8280`; its DHCP server is disabled. It filters ads for home clients through the Speedport and for Tailscale clients through the tailnet DNS configuration.

## Current setup

| Item | Value |
| --- | --- |
| Host | `opus` |
| LAN address | `192.168.10.164` (pinned; must not change) |
| Tailscale address | `100.102.100.41` |
| Container | `pi-hole`, image `pihole/pihole:latest` |
| Web UI (LAN) | <http://192.168.10.164:8280/admin> |
| Web UI (tailnet) | <http://opus:8280/admin> or <http://100.102.100.41:8280/admin> |
| Password variable | `pi_hole_webpassword` in `inventory/host_vars/opus/secrets.yml` |
| Data | `/opt/pi-hole` mounted at `/etc/pihole`; `/opt/dnsmasq.d` at `/etc/dnsmasq.d` |
| Upstream DNS | Quad9 (`9.9.9.9`, `149.112.112.112`, `2620:fe::fe`, `2620:fe::9`) |
| Blocklist | StevenBlack hosts, OISD Big, and HaGeZi Multi PRO; 448,796 unique blocked domains (2026-12-31) |
| DHCP | Disabled; the Speedport remains the LAN DHCP server |

Read the web password with:

```command
$ ansible-vault view inventory/host_vars/opus/secrets.yml | grep '^pi_hole_webpassword'
```

## What is code-managed

| Setting | Source of truth |
| --- | --- |
| Pi-hole upstreams, listening mode, DHCP off | `roles/pi-hole/defaults/main.yml`, passed as `FTLCONF_*` env vars by `roles/pi-hole/tasks/main.yml` |
| Pi-hole web password | `inventory/host_vars/opus/secrets.yml` (`pi_hole_webpassword`) |
| Pi-hole adlist | Not in code; persisted in `/opt/pi-hole/gravity.db` and managed in the web UI/API; the container refreshes it weekly |
| Tailnet DNS nameservers and preferences | `inventory/group_vars/all/main.yml` (`tailscale_dns_nameservers`, `tailscale_dns_magicdns`, `tailscale_dns_override_local_dns`) → `playbooks/fleet/tailscale_dns.yml` |
| `opus` static LAN address | Manual router/host configuration; the address must stay `192.168.10.164` |
| Speedport preferred DNS and IPv6 behavior | Manual router configuration; see below |
| Runtime opt-outs (`pihole disable`, per-client DNS) | Deliberately manual; see Opt-out |

Pi-hole treats settings supplied through `FTLCONF_*` as read-only, so change `roles/pi-hole/defaults/main.yml` and redeploy rather than the web UI for those. `dns.blocking.active` is intentionally not set through the environment, so `pihole disable` and the web UI continue to pause blocking during an opt-out.

Run the role with `ansible-playbook playbooks/machines/opus.yml --tags pi-hole`. Apply the tailnet DNS state with:

```command
$ ansible-playbook playbooks/fleet/tailscale_dns.yml -e tailscale_api_check=true
$ ansible-playbook playbooks/fleet/tailscale_dns.yml
```

## DNS path

### Home LAN

The Speedport Smart 4 (`192.168.10.1`) is the only DHCP server and advertises itself as DNS: `192.168.10.1` with DHCPv4 and `fe80::1` with IPv6 router advertisements. Its **preferred DNS** is set to `192.168.10.164`. Clients therefore resolve through the Speedport, which forwards to Pi-hole, which forwards to Quad9:

```text
LAN client (IPv4 or IPv6 DNS transport)
  → Speedport 192.168.10.1 / fe80::1
  → 192.168.10.164
  → Pi-hole
  → Quad9
```

IPv6 DNS does not bypass Pi-hole: the Speedport advertises its own link-local address `fe80::1`, not a Telekom or public IPv6 resolver, and AAAA queries through it are blocked as well as A queries. The Speedport's IPv6 DNS setting is left automatic; do not set it to a public resolver.

Pi-hole itself is IPv4-only on the LAN today. `opus` has no global IPv6 address on `eno1` (`accept_ra=1` with `net.ipv6.conf.all.forwarding=1` makes Linux ignore router advertisements), and Docker publishes port 53 on `0.0.0.0` only. That is sufficient for filtering because every LAN DNS query terminates at the Speedport. Making Pi-hole directly reachable over IPv6 would require `accept_ra=2` on `eno1`, IPv6 port publication in `roles/pi-hole`, and updating the Speedport; the Telekom IPv6 prefix can also change.

### Tailnet

In the Tailscale admin console → **DNS**:

- MagicDNS is enabled.
- The **only global nameserver** is `100.102.100.41`.
- Do not add public resolvers alongside it. Tailscale queries multiple global nameservers in parallel and uses the quickest reply, so a public resolver would bypass Pi-hole blocking.
- If any device disables Tailscale DNS, **Override DNS servers** can force it; otherwise `tailscale set --accept-dns=true` is enough.
- If a device uses a non-`opus` exit node, enable **Use with exit node** on the Pi-hole nameserver so DNS still reaches Pi-hole. Clients using `opus` as exit node already resolve through it.

These values are declared in `inventory/group_vars/all/main.yml` (`tailscale_dns_nameservers`, `tailscale_dns_magicdns`, `tailscale_dns_override_local_dns`) and applied by `playbooks/fleet/tailscale_dns.yml` through the Tailscale API. Manual admin-console edits are overwritten by the next run.

### Speedport (manual)

The Speedport Smart 4 has no supported Ansible module or stable public API in this repo, so its configuration stays a manual step. In the Speedport's DNS settings at <http://192.168.10.1> (or <http://speedport.ip>):

1. Set the preferred DNS server to `192.168.10.164`.
2. Leave the alternate DNS server unset/default unless you have a deliberate fallback policy. Do not add public resolvers there.
3. Leave DNSv6 automatic. The Speedport advertises its own link-local `fe80::1` via IPv6 router advertisements and `192.168.10.1` via DHCP, then forwards to the preferred DNS. Do not set a public or Telekom IPv6 resolver; Pi-hole has no IPv6 address on `opus`, so the LAN path depends on the Speedport forwarding.
4. Keep DHCP enabled on the Speedport and keep Pi-hole's DHCP disabled (`pi_hole_dhcp_active: false`). Never run two DHCP servers.
5. Keep `opus` fixed at `192.168.10.164` (static address or DHCP reservation outside this repo).

After a router reset, firmware update, or replacement, re-check these settings and verify from a LAN client without manual DNS: `scutil --dns` shows only `fe80::1%en0` and `192.168.10.1` for `en0`, `dig A doubleclick.net` returns `0.0.0.0`, and `dig AAAA doubleclick.net` returns `::`.

Optional future automation: `speedport-api` (`github.com/Andre0512/speedport-api`) could drive this from a localhost playbook with router credentials in the vault, but the API is undocumented and firmware-dependent; it is intentionally not used here.

## Verifying it works

From a LAN host:

```command
$ dig +short @192.168.10.164 A doubleclick.net      # 0.0.0.0
$ dig +short @192.168.10.164 AAAA doubleclick.net   # ::
$ dig +short @192.168.10.164 example.com             # resolves normally
```

From a Tailscale host:

```command
$ tailscale dns status | sed -n '/Resolvers/,/Split DNS/p'   # only 100.102.100.41
$ dig +short A doubleclick.net                              # 0.0.0.0
$ dig +short AAAA doubleclick.net                           # ::
$ dscacheutil -q host -a name opus                          # 100.102.100.41, via MagicDNS
```

On macOS, to see what the LAN advertises without Tailscale or manual DNS interfering:

```command
$ sudo tailscale set --accept-dns=false
$ scutil --dns | sed -n '/DNS configuration (for scoped queries)/,$p'
$ dig +short A doubleclick.net
$ dig +short AAAA doubleclick.net
$ sudo tailscale set --accept-dns=true
```

The scoped resolver for `en0` should list only `fe80::1%en0` and `192.168.10.1` (the Speedport), and both queries should return `0.0.0.0` and `::`. Also clear manual DNS before testing: `networksetup -getdnsservers Wi-Fi` should report that no DNS servers are set, otherwise `sudo networksetup -setdnsservers Wi-Fi Empty`.

Devices that use DoH, Android Private DNS, iCloud Private Relay, or a hard-coded manual resolver will bypass Pi-hole regardless of this setup.

## Updates

Watchtower on `opus` scans daily around 21:12 and updates `pi-hole` when a new image is published. On 2026-12-20 it recreated the container with image `2026.12.0`; Pi-hole reported Core v6.7, Web v6.6.2 and FTL v6.9.1, all at their latest versions, and `gravity.db` was last regenerated 2026-12-27. Check versions with:

```command
$ sudo docker exec pi-hole pihole -v
```

Watchtower stop/start took about four seconds during an update. Because Pi-hole is now the single resolver for tailnet clients and the Speedport's upstream, that update gap is a brief DNS interruption.

## Metrics

[eko/pihole-exporter](https://github.com/eko/pihole-exporter) runs on `opus` as the `pi-hole-exporter` systemd service, deployed by `roles/pi-hole-exporter`. It listens on `0.0.0.0:9617` and queries the Pi-hole v6 API at `http://127.0.0.1:8280`; the exporter caches its session, so it does not re-authenticate on every scrape. The Pi-hole web password is kept in `/etc/pihole-exporter/password` (owned by the `pi-hole-exporter` service user, mode `0600`). VictoriaMetrics scrapes the exporter as the `pihole` job on `opus:9617`. Deploy it with `ansible-playbook playbooks/machines/opus.yml --tags pi-hole-exporter`. The upstream project also publishes a Grafana dashboard (10176) for these metrics.

## Opt-out

Use the least disruptive path first.

### Pause blocking while keeping DNS

Web UI → **Disable Blocking**, or:

```command
$ ssh opus 'sudo docker exec pi-hole pihole disable 5m'
$ ssh opus 'sudo docker exec pi-hole pihole enable'
```

### Allow one domain

```command
$ ssh opus 'sudo docker exec pi-hole pihole allow example.com'
$ ssh opus 'sudo docker exec pi-hole pihole allow -l'
$ ssh opus 'sudo docker exec pi-hole pihole allow -d example.com'
```

Or use the web UI's **Domains → Allow** page.

### Bypass one client

- LAN client: set its DNS explicitly to `1.1.1.1` (or `192.168.10.1` only if the Speedport's preferred DNS is reverted first), then renew or flush DNS.
- Tailscale client: `sudo tailscale set --accept-dns=false`; set an explicit local DNS if needed. Re-enable with `sudo tailscale set --accept-dns=true`.
- Pi-hole client groups can exclude a client from adlists for a permanent bypass.

### Whole tailnet

In the Tailscale admin console, remove `100.102.100.41` and add `1.1.1.1` or Quad9; tailnet clients pick up the change without reinstalling. This takes effect immediately, but `playbooks/fleet/tailscale_dns.yml` re-applies the repo's desired state on the next run. To make the bypass durable, change `tailscale_dns_nameservers` in `inventory/group_vars/all/main.yml` (or remove the playbook import from `playbooks/site.yml`) and run the playbook.

### Whole LAN

Revert the Speedport's preferred DNS and/or DHCP DNS to its automatic setting, then renew client leases. If DHCP was migrated to Pi-hole, re-enable the Speedport's DHCP and disable Pi-hole DHCP, keeping exactly one DHCP server.

Do not use `docker stop pi-hole` as the first opt-out: it stops DNS for everyone pointing at Pi-hole. `pihole disable` stops blocking only. If the container must be stopped entirely, start it again with `sudo docker start pi-hole` once clients have an alternate resolver.
