# Public listener audit — December 2026

## Status (2026-12-05): findings only, no changes made

Audit of internet-facing TCP listeners on the two Hetzner servers. This document records what is exposed and what should be reviewed; remediation is deliberately deferred to a separate session.

## Method

`ss -lntp` as root on `soda` and `neon`, mapped against each host's public IPv4 address. A listener on `0.0.0.0`, `*`, or `[::]` is reachable from the internet because neither host runs a host firewall or a Hetzner Cloud Firewall. Localhost (`127.0.0.1`, `::1`) and Tailscale (`100.x`, `fd7a:115c:a1e0::/48`) listeners are not public.

Snapshot date: 2026-12-05. Process names are as `ss` reported them.

## Summary

- The localhost hygiene is generally good: Postgres, VictoriaMetrics, most Concourse internals, Caddy's admin API, and several app backends bind only to loopback.
- Several services are publicly reachable that are probably not meant to be: **node_exporter on both hosts**, **Concourse ports** on both, and **picoshare** and **kehrkraft** on `neon`.
- Because there is no firewall, the current safety property is "remember to bind every new service to localhost or the tailnet". One `0.0.0.0` default is enough to expose it to the internet.

## `soda` (public 188.245.75.109, tailnet 100.85.56.66)

| Port | Bind | Process | Exposure | Assessment |
| --- | --- | --- | --- | --- |
| 22 | `0.0.0.0`, `[::]` | `sshd` | public | Break-glass SSH; key-only. Keep, or restrict to trusted sources |
| 2222 | `*` | `concourse` | public | Review: Concourse TSA; bind tailnet/localhost if workers are local or on the tailnet |
| 8888 | `*` | `concourse` | public | Review: Concourse endpoint; should be behind Caddy/TLS or tailnet-only |
| 41583, 41197 | `*` | `concourse` | public | Review: worker/Garden forwarded ports; should be loopback/tailnet |
| 9100 | `*` | `node_exporter` | public | Likely unintended; bind tailnet or localhost |
| 5432 | `127.0.0.1`, `[::1]` | `postgres` | local | Good |
| 8428 | `127.0.0.1` | `victoria-metrics` | local | Good |
| 7776, 7777, 7787, 7788, 8079, 8080 | `127.0.0.1` | `concourse` | local | Good |
| 53 | `127.0.0.53`, `127.0.0.54` | `systemd-resolved` | local | Good |
| 43278 | `100.85.56.66%tailscale0` | `tailscaled` | tailnet | Good |

## `neon` (public 195.201.233.121, tailnet 100.95.115.103)

| Port | Bind | Process | Exposure | Assessment |
| --- | --- | --- | --- | --- |
| 80, 443 | `*` | `caddy` | public | Intended |
| 22 | — | — | — | No public SSH listener; Tailscale SSH only. Good |
| 9100 | `*` | `node_exporter` | public | Likely unintended; bind tailnet or localhost |
| 8888 | `*` | `concourse` | public | Review: Concourse endpoint; should be behind Caddy/TLS or tailnet-only |
| 4001 | `*` | `picoshare` | public | Review: app backend; bind localhost and front with Caddy, or tailnet-only |
| 8083 | `0.0.0.0` | `kehrkraft` | public | Review: app backend; bind localhost and front with Caddy |
| 21115–21119 | `*` | `hbbs`, `hbbr` | public | RustDesk relay; intended if the relay is in use |
| 2019 | `127.0.0.1` | `caddy` admin | local | Good |
| 5396 | `127.0.0.1` | `shorts` | local | Good |
| 8012 | `127.0.0.1` | `gotosocial` | local | Good |
| 8080, 8081 | `127.0.0.1` | `caterbill-demo`, `caterbill-prod` | local | Good |
| 7776, 7777, 7787, 7788 | `127.0.0.1` | `concourse` | local | Good |
| 53 | `127.0.0.53` | `systemd-resolved` | local | Good |
| 61009 | `100.95.115.103%tailscale0` | `tailscaled` | tailnet | Good |

## Assessment

**Probably intended:** Caddy on 80/443, the RustDesk relay ports 21115–21119, and public SSH on `soda` as a break-glass path. `neon` having no public SSH is good; Tailscale SSH plus the Hetzner console is sufficient.

**Needs review:**

- **node_exporter (9100) on both hosts.** Metrics are not credentials, but they expose kernel, filesystem, network and version details that are useful reconnaissance. VictoriaMetrics runs on `soda` and can scrape over loopback or the tailnet.
- **Concourse ports.** `2222` (TSA), `8888`, and the ephemeral `41583`/`41197` on `soda`, plus `8888` on `neon`, are public. Whether that is necessary depends on where the workers run and whether the web UI is meant to be behind Caddy. Every one of these should be a deliberate decision.
- **picoshare (`neon:4001`)** and **kehrkraft (`neon:8083`)** are app backends listening on all interfaces. If Caddy fronts them on 443, the direct listeners bypass TLS and should be loopback-only.
- **The missing firewall.** Minimizing bound ports is good, and it is working for most services here. It is not sufficient on its own: without a default-deny firewall, a future service that binds `0.0.0.0` is internet-facing immediately, and the current list shows that this has already happened several times.

## Recommendations

1. **Add a Hetzner Cloud Firewall with a default-deny inbound policy.** It is free, external to the hosts, and complementary to binding services to loopback. A reasonable starting rule set:
   - TCP 22 on `soda` only (if the public break-glass path is kept), or an allowlist of trusted source addresses.
   - TCP 80 and 443.
   - TCP 21115–21119 for the RustDesk relay, if it is in use.
   - **UDP 41641** for Tailscale direct connections; without it, Tailscale falls back to DERP relays and performance drops.
   - Deny everything else, for both IPv4 and IPv6.
2. **Bind node_exporter to the tailnet IP or `127.0.0.1`.** On `soda`, VictoriaMetrics can scrape `127.0.0.1:9100`; for other scrape targets, use the tailnet address.
3. **Bind app backends to `127.0.0.1` and front them with Caddy.** Start with `picoshare` and `kehrkraft`; check whether the direct listeners are needed at all.
4. **Review the Concourse topology.** Decide which ports must be public (if any), put the web UI behind Caddy/TLS, and bind TSA/worker ports to the tailnet or loopback when the workers are local or on the tailnet.
5. **Keep one break-glass path.** Public SSH on `soda` plus the Hetzner console is enough; `neon` can stay without public SSH.
6. **Add a recurring listener audit.** A periodic `ss -lntp` check (or a small alert) that flags new `0.0.0.0`/`*` listeners would catch regressions earlier than this audit did.

## Deferred work

- [ ] Create the Hetzner Cloud Firewall and apply it to `soda` and `neon`.
- [ ] Allow UDP 41641 and verify Tailscale still uses direct paths (`tailscale status` shows `direct`, not `relay`).
- [ ] Move `node_exporter` off public interfaces on both hosts.
- [ ] Decide and document the intended public Concourse ports; bind the rest to tailnet/loopback.
- [ ] Move `picoshare` and `kehrkraft` behind Caddy (or bind them to loopback).
- [ ] Confirm RustDesk ports 21115–21119 are still required publicly.
- [ ] Add a listener-audit check to the monitoring or a periodic playbook.

## Notes

- The Hetzner Cloud Firewall filters the public interface. Tailnet traffic is WireGuard over UDP 41641 to the public IP, which is why that port must be allowed for direct connections.
- Some of the reviewed ports may be intentional. Confirm intent before changing a binding; this document does not assert that every reviewed port is wrong.
- This is a point-in-time snapshot. Re-run `ss -lntp` before acting.
