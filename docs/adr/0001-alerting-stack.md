# ADR 0001: Fleet alerting with vmalert, Alertmanager, and an external dead-man's switch

- **Status:** Proposed (open questions in [Open questions](#9-open-questions))
- **Date:** 2026-12-04
- **Decision owners:** Steffen Uhlig
- **Related:** [`playbooks/fleet/metrics.yml`](../../playbooks/fleet/metrics.yml), [`roles/victoriametrics`](../../roles/victoriametrics), [`roles/node_exporter`](../../roles/node_exporter), [`roles/shop-watchdog`](../../roles/shop-watchdog), [`docs/on-site-recovery.md`](../on-site-recovery.md)

## 1. Context

VictoriaMetrics runs as a single node on `soda` and scrapes the fleet's node exporters and service exporters, but it only serves dashboards. There is no rule evaluation and no alert routing in this repository. The only alerting today is a handful of Home Assistant automations and Uptime Kuma monitors, both of which terminate at the same person and the same phone.

The 2026-10-12 `pi5` incident made the gap concrete. The host stayed powered on for 55 days, but its WiFi link disappeared and NetworkManager never re-associated. The PIR entity went `unavailable` in Home Assistant, the kiosk backlight stayed on for 53 days, and nobody noticed. The workshop door sensor on the same broker and software stayed healthy, so the sensor, broker and Home Assistant were not the problem; there was simply no alert on the host or the entity.

The `mqtt-gpio-binary-sensor` app now ships [`ha/sensor_availability.yaml.j2`](https://github.com/uhlig-it/mqtt-gpio-binary-sensor/blob/main/ha/sensor_availability.yaml.j2), an app-owned Home Assistant package that alerts when the PIR has been unavailable for 15 minutes and turns off the kiosk display as a fallback. That closes the specific 2026-10-12 gap; this ADR is about the fleet-wide metric alerting layer, not a replacement for the app-level safety net.

A second gap is the notification path. Home Assistant exposes mobile-app notify entities for Steffen, Petra, Julian, Felix and the iPad mini, and Uptime Kuma has a single "Ntfy Steffen" notification. In practice every critical alert ends up on `notify.iphone_15_steffen` or `notify.mobile_app_iphone_15_pro_steffen`, which makes one person and one phone a single point of failure for the whole alerting story.

`neon` and `soda` are both Hetzner servers; `opus` is the home server that hosts Home Assistant, mosquitto and Uptime Kuma. The metric stack is already reachable over Tailscale through `svc:metrics` (`https://metrics.tailnet-204f.ts.net`), and Home Assistant is reachable through `svc:ha`.

## 2. Decision

Adopt **Option D**: run `vmalert` and `Alertmanager` on `neon`, keep `VictoriaMetrics` on `soda`, and add an external dead-man's switch at **Healthchecks.io** driven by an always-firing `Watchdog` alert. Start with a small critical alert set, route critical notifications to at least two independent channels, and grow the rule set only after the pipeline has proven quiet and reliable.

## 3. Placement

Run `vmalert` and `Alertmanager` on **`neon`**, as systemd services next to the existing VM-style roles.

- **Why not `soda`:** `soda` hosts VictoriaMetrics. If vmalert and Alertmanager run there, a `soda` failure silences the alerting system at exactly the moment it is needed.
- **Why not `opus`:** `opus` is the home server and the Home Assistant host. It is a reasonable fallback, but a home outage or an `opus` failure takes down both Home Assistant and the alerting pipeline. It also couples alerting to the home network.
- **Why `neon`:** it is a separate Hetzner host from `soda`, it is not the home/HA host, and it can reach VictoriaMetrics over Tailscale. A Hetzner-wide outage can still take both servers; the external watchdog covers that case. A second-provider VPS would be the only fully independent placement if that risk matters.

The components stay loopback-only and are exposed, if at all, through a Tailscale Service (`svc:alerts`), matching the existing `svc:metrics` model.

### vmalert

- `-datasource.url=https://metrics.tailnet-204f.ts.net` with basic auth from the vault (`prometheus_password_suhlig`).
- `-notifier.url=http://127.0.0.1:9093`.
- `-rule=/etc/vmalert/rules/*.yml`.
- `-evaluationInterval=30s`.
- `-httpListenAddr=127.0.0.1:8880`.

### Alertmanager

- `--config.file=/etc/alertmanager/alertmanager.yml`.
- `--storage.path=/var/lib/alertmanager`.
- `--web.listen-address=127.0.0.1:9093`.

Both units use `Restart=always`, `MemoryMax=256M` (adjust after measuring), and the repository's pinned-binary/checksum discipline. vmalert ships with VictoriaMetrics and should stay on the same release train; Alertmanager is a separate Prometheus component and needs its own version pin.

Add `neon:8880` and `neon:9093` to the VM scrape configuration so the alerting stack's own metrics are visible. Do not treat those metrics as the primary self-check: if vmalert or Alertmanager is down, there may be nothing left to evaluate them. The external watchdog is the self-check.

## 4. External dead-man's switch

Use **Healthchecks.io** as the external check.

- Create a check with a **5-minute period** and a **10-minute grace period**.
- Add a vmalert rule that always fires:

```yaml
- alert: Watchdog
  expr: vector(1)
  labels:
    severity: none
  annotations:
    summary: "Alerting pipeline is alive"
```

- Route only that alert to an Alertmanager webhook receiver:

```yaml
route:
  routes:
    - matchers:
        - alertname="Watchdog"
      receiver: healthchecks
      repeat_interval: 5m
receivers:
  - name: healthchecks
    webhook_configs:
      - url: https://hc-ping.com/<uuid>
        send_resolved: false
```

Healthchecks.io treats any HTTP request to the ping URL as a ping and ignores the JSON body, so Alertmanager can POST directly to it without a translator. If vmalert, Alertmanager, VictoriaMetrics, `neon`, or the path to Healthchecks.io disappears, the pings stop and Healthchecks.io alerts.

The check itself must not have a single recipient. Configure at least two notification channels on the Healthchecks side, for example email to Steffen plus a shared or Petra address, or email plus an ntfy/Telegram channel. A watchdog that only reaches Steffen's phone inherits the same failure mode as the alerts it is watching.

Uptime Kuma on `opus` is not a substitute for the external check. It is internal and dies with the home server and the home network. It can still be used as a secondary, "second opinion" monitor.

## 5. Starter alert set

The service-level alerts depend on node_exporter exposing `--collector.systemd` and `--collector.textfile.directory`. The local `roles/node_exporter/` configures both and has replaced `prometheus.prometheus.node_exporter` in `playbooks/fleet/metrics.yml`; the collection is no longer in `requirements.yml`, which also lifts its `requires_ansible` cap on ansible-core. On `shop` (arm) and `pi5` (arm64) `node_scrape_collector_success` is 1 for both collectors and `node_systemd_unit_state` / `node_textfile_mtime_seconds` are scraped, so the unprivileged `node-exp` account can read systemd state. `pi5` had no exporter at all before that run, even though VictoriaMetrics already scraped `pi5:9100`.

| Severity | Alert | Expression | For | Why |
| --- | --- | --- | --- | --- |
| critical | NodeDown | `up{job="node"} == 0` | 5m | A host or its node exporter is unreachable; covers `pi5`, `shop`, `opus`, `soda`, and the rest. |
| critical | RootFilesystemReadOnly | `node_filesystem_readonly{fstype!~"tmpfs\|overlay\|squashfs\|ramfs"} == 1` | 5m | The classic SD-card/Pi failure mode; the on-site recovery runbook calls this out. |
| critical | RootDiskAlmostFull | `(node_filesystem_avail_bytes{fstype!~"tmpfs\|overlay\|squashfs\|ramfs",mountpoint="/"} / node_filesystem_size_bytes{fstype!~"tmpfs\|overlay\|squashfs\|ramfs",mountpoint="/"}) < 0.10` | 15m | Disk pressure before it breaks services. |
| critical | SensorServiceDown | `node_systemd_unit_state{name="mqtt-gpio-binary-sensor.service",state="active"} == 0` | 5m | The host is reachable but the sensor service is not; this is the 2026-10-12 failure class. |
| critical | WorkshopAlarmExporterDown | `up{job="werkstatt"} == 0` | 5m | The shop-alarm exporter on `opus` is down; the workshop alarm is degraded. |
| critical | ShopUnreachable | `shop_health{mode="tailscale"} == 0` | 10m | The external shop sentinel says the workshop Pi is unreachable. |
| warning | ExporterDown | `up{job=~"mosquitto\|gotosocial\|OpenDTU\|Watchtower\|gosund\|nousA8T"} == 0` | 10m | A service or exporter is down but may not be user-visible yet. |
| warning | ProbeStale | `time() - node_textfile_mtime_seconds{file=~".*shop_health.*"} > 600` | 5m | The sentinel itself stopped writing; the last `shop_health` value is stale. |
| warning | UnexpectedReboot | `changes(node_boot_time_seconds[15m]) > 0` | 0m | Reboots are notable on the Pis; downgrade to info if noisy. |
| warning | ClockUnsynced | `node_timex_sync_status == 0` | 15m | Time drift breaks TLS, logs and token validation. |
| warning | DockerDown | `node_systemd_unit_state{name="docker.service",state="active"} == 0` | 5m | Docker hosts lose all containers at once. |
| warning | MemoryPressure | `node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes < 0.10` | 15m | Especially relevant on `soda`, which has an OOM history. |

Additional notes:

- The `Watchdog` rule above is not a page; it only feeds Healthchecks.io.
- Home Assistant itself is not scraped by VictoriaMetrics. Add an Uptime Kuma HTTP monitor for `http://opus:8123` (or `svc:ha`) now; a blackbox exporter can replace it later.
- Keep the first deployment critical-only for two weeks. Add the warnings after the critical set has proven quiet; alert fatigue is a bigger risk than missing a warning.
- Test rules with `vmalert-tool unittest` and keep them in Git. Render them from the role, not from the running host.

## 6. Notification topology and the iPhone-Steffen SPOF

The current routing makes one phone the end of every path. The fix is not a new app; it is a second independent channel and, for the dead-man's switch, a second recipient.

### Critical alerts

Route critical alerts to at least two independent receivers:

1. **Home Assistant critical push** to `notify.mobile_app_iphone_15_pro_steffen` with `data.push.sound.critical` (the service, not the generic notify entity, so the alert bypasses silent mode and Do Not Disturb). This matches the existing smoke-alarm pattern.
2. **Alertmanager email** (or a Telegram group, or an ntfy topic with multiple subscribers) to a shared mailbox or a second person. This path does not depend on Home Assistant or on the iPhone.

Optional third receiver: `notify.ipad_mini_6` as a household device, or `notify.iphone_petra` if she agrees to receive critical alerts. Do not add the children's devices to critical routing unless they opt in.

### Warnings

Warnings can go to the routine HA notify entity (`notify.iphone_15_steffen`) or email only. Keep them visually and audibly distinct from critical alerts.

### Dead-man's switch

Configure Healthchecks.io to notify at least two channels, for example email to Steffen plus a shared/Petra address. The watchdog must not depend on the phone it is supposed to protect against.

### Escalation and acknowledgement

Alertmanager has no native acknowledgement. The starter plan uses a short `repeat_interval` for critical alerts (15–60 minutes) and a second receiver. If a real "acknowledge within X or escalate" policy is required, use PagerDuty/Opsgenie/Grafana OnCall (paid) or a small Home Assistant webhook with an Ack button that creates an Alertmanager silence through its API. That is a later phase, not part of this ADR's starter set.

### The human SPOF

Technical redundancy guarantees delivery, not response. If Steffen is the only person who will act on an alert, the system is best-effort no matter how many channels exist. Decide explicitly whether Petra or another person should be a backup recipient for critical alerts. If not, document that expectation and do not describe the system as 24/7 on-call. If true 24/7 response is required, a paid escalation service is the honest answer.

### Testing

Send a monthly test notification to both critical channels and confirm the critical push bypasses silent mode. A test that requires no action is easy to ignore, but it catches a disabled companion app, a rotated token or a broken webhook before a real incident does.

## 7. Alternatives considered

### Home Assistant and Uptime Kuma only

No new infrastructure and the existing mobile notifications are reused, but there is no metric rule language beyond bespoke template sensors, no grouping/deduplication/silencing, and Home Assistant becomes the alerting single point of failure. This does not scale to fleet-wide rules and is rejected for anything beyond a handful of signals.

### vmalert only, without Alertmanager

One lightweight binary, but vmalert's notifier expects Alertmanager's API. Without Alertmanager there is no grouping, deduplication, inhibition, silencing or routing, and alert state is lost on restart. Rejected because the operational cost of Alertmanager is small compared with losing those features.

### Grafana Alerting

A single UI for dashboards and alerts, but Grafana is a much heavier stack than vmalert and the repository already uses vmui. Rejected unless Grafana is introduced for other reasons.

### Place the stack on `soda`

The lowest-latency placement for querying VictoriaMetrics, but a `soda` or VM failure is the exact event the alerting system must survive. Rejected unless the external watchdog is the only alert path, which defeats the purpose.

### Place the stack on `opus`

Simpler and close to Home Assistant, but it shares the home power, network and HA failure domain. Acceptable as a fallback if `neon` is off the table, provided the external watchdog exists.

### Use Uptime Kuma as the external check

Uptime Kuma runs on `opus`, inside the same home and Tailscale environment. It is a useful secondary monitor but not an external check. Rejected as the dead-man's switch.

## 8. Consequences

### Positive

- Fleet-wide metric alerting with grouping, deduplication, inhibition, silences and routing.
- A dead-man's switch that detects a broken alerting pipeline, including `soda`, `neon`, VictoriaMetrics and Alertmanager failures.
- Critical alerts reach more than one person/channel, so a single phone or a dead Home Assistant does not silence everything.
- Rules live in Git and can be unit-tested with `vmalert-tool`.

### Negative

- Two more services, two more config files, two more sets of secrets and two more version pins.
- An external SaaS dependency (Healthchecks.io) and a recurring dependency on the Hetzner network path between `neon`, `soda` and the outside world.
- Alertmanager has no native acknowledgement, so true escalation remains a later, paid or custom addition.
- More alerts mean more tuning; the first rule set will need `for` durations and grouping adjustments after real incidents.

### Risks

- The systemd/textfile alerts silently do nothing if the unprivileged `node-exp` user cannot read systemd state. Confirmed working on `shop` and `pi5`; the eight hosts still on the vendor role (`soda`, `neon`, `opus`, `wordclock`, `hansahaus`, `fortcarsta`, `pascal`, `ha-kiosk`) stay unconfirmed until they run the local role.
- A Hetzner-wide outage takes both `soda` and `neon`; only the external check notices.
- If Healthchecks.io is down, the dead-man's switch is down. A second external check at a different provider is possible but adds cost and complexity.
- The phone/person SPOF is only partially solved by a second channel; response remains a social commitment.

## 9. Open questions

1. **Placement:** accept `neon`, or keep it on `opus` for simplicity? The recommendation is `neon`.
2. **Second channel:** email, Telegram or ntfy? Email is the lowest-friction independent channel; Telegram is better for a family group; ntfy is already used by Uptime Kuma.
3. **Second recipient:** shared mailbox, Petra, or the iPad mini? This needs consent and a decision about who is expected to act.
4. **Escalation:** is best-effort delivery acceptable, or is a paid escalation service (PagerDuty, Opsgenie, Grafana OnCall) required for 24/7?
5. **Alertmanager redundancy:** single instance on `neon` plus the external watchdog, or a two-node Alertmanager cluster (`neon` + `opus`) with gossip over Tailscale? Start single; revisit if the pipeline proves important enough.

## 10. Implementation order

1. Done (2026-12-05) on `shop` and `pi5`: `node_systemd_unit_state` and `node_textfile_mtime_seconds` are scraped and both collectors report success. The other node exporters still run the vendor role and need the same run.
2. Add `roles/vmalert` and `roles/alertmanager` (or one `roles/alerting`) with systemd units, pinned versions/checksums, config templates and `no_log` secrets.
3. Deploy to `neon`; bind both services to loopback; point vmalert at `svc:metrics`; expose the UIs only over Tailscale.
4. Configure Alertmanager receivers: HA webhook for the critical push, email/Telegram for the second channel, and the Watchdog webhook to Healthchecks.io.
5. Create the Healthchecks.io check with two notification channels; verify the watchdog by stopping vmalert for longer than the grace period.
6. Add the starter rules; run critical-only for two weeks; tune `for` values and grouping; then add the warnings.
7. Add an Uptime Kuma HTTP monitor for Home Assistant and a secondary monitor for the alerting endpoints.
8. Write the runbook: what each alert means, how to silence it, how to test it, and where the secrets live.
9. Optional later: two-node Alertmanager, blackbox exporter for certificate/HTTP checks, under-voltage/throttled textfile metrics, backup-success metrics.
