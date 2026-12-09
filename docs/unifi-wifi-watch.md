# UniFi WiFi downlink watchdog

**Status: deployed in dry-run (2026-12-09).** The timer runs every minute, the metrics are in VictoriaMetrics, and the Home Assistant push is wired up. Automatic AP reboots are **disabled**; enable them with the arming step below.

The watchdog exists because the Mac's `uhlig.wlan` link repeatedly lost downlink while the RF link stayed excellent (2026-12-07). DHCP, DNS, the SSID/VLAN design and the Mac profile were ruled out; the failure was a one-way, per-client stall on the serving AP, cleared by an AP reboot. The watchdog turns that manual sequence into a metric and an optional automatic reboot.

## What it does

Every minute, `unifi-wifi-watch.timer` on opus runs `/usr/local/sbin/unifi-wifi-watch.py`. One run reads the watched client and its current AP from the controller Mongo (`user.last_uplink_mac`, `user.last_ip`), reads the client's latest 5-minute bucket from `ace_stat.stat_5minutes`, pings the AP and the client, writes `unifi_wifi_watch_*` metrics to the node_exporter textfile collector, and — when the stall rule matches on three consecutive runs — sends one Home Assistant push and, if armed, reboots the AP over SSH.

The AP is taken from the client's current uplink, so the watchdog follows the client across Wohnzimmer, Arbeitszimmer and Kinderzimmer. `unifi_wifi_watch_allowed_aps: []` means any AP.

It does **not** restart the controller, the Speedport, or the Mac, and it does not change DHCP or DNS. It only ever reboots the single AP that is serving the watched client.

**Watched client.** The target is `unifi_wifi_watch_client_mac` (default `5c:e9:1e:be:19:08`, the Mac's `uhlig.wlan` identity), labelled by `unifi_wifi_watch_client_name` (`Mac/lima`). Change those two, plus `unifi_wifi_watch_client_ssid`, in `roles/unifi-wifi-watch/defaults/main.yml` to watch a different device.

## Detection rule

All of these must hold in the same run:

- the latest bucket is at most 900 s old;
- the client sent at least 100 KB (`rx_bytes`) in that bucket, so an idle client never matches;
- AP-to-client bytes are at most 5% of client-to-AP bytes;
- AP tx retries are at least 30% of tx attempts, with at least 20 attempts;
- ICMP from opus to the client fails.

Three consecutive matching runs (`unifi_wifi_watch_failed_checks >= 3`) raise the stall. A healthy run resets the counter. One notification is sent when the counter reaches 3 — a stall notice in dry-run, a reboot notice when armed — and one more when the link recovers.

Thresholds live in `roles/unifi-wifi-watch/defaults/main.yml`. The empirical numbers behind them: during the 2026-12-07 failure the bucket had 585 KB up and 1.6 KB down with 61 retries on 82 attempts; the healthy bucket after the reboot had 3.6 MB up, 1.6 MB down and 178 retries on 4,598 attempts.

## Where it runs

| Item | Path / unit |
|---|---|
| Timer | `unifi-wifi-watch.timer` (systemd, every minute) |
| Service | `unifi-wifi-watch.service` |
| Script | `/usr/local/sbin/unifi-wifi-watch.py` |
| Config | `/etc/unifi-wifi-watch/config.json` (root, 0600) |
| SSH key | `/etc/unifi-wifi-watch/id_ed25519` (root, 0600) |
| State | `/var/lib/unifi-wifi-watch/` |
| Metrics file | `/var/lib/node_exporter/unifi_wifi_watch.prom` |
| HA package | `/opt/homeassistant/packages/unifi_wifi_watch.yaml` |
| Role / playbook | `roles/unifi-wifi-watch/`, `playbooks/services/unifi-wifi-watch.yml` |

State files: `failed_checks` (consecutive stalled runs), `last_reboot` (Unix time), `reboot_total` (counter), `reboots_today` (JSON `{date, count}`), `lock`.

## Current status

On opus:

```command
$ systemctl status unifi-wifi-watch.timer
$ systemctl list-timers unifi-wifi-watch.timer
$ sudo journalctl -u unifi-wifi-watch.service -n 50 --no-pager
$ sudo cat /var/lib/unifi-wifi-watch/failed_checks
$ sudo cat /var/lib/node_exporter/unifi_wifi_watch.prom
$ sudo /usr/local/sbin/unifi-wifi-watch.py --dry-run
```

The last command runs the whole path once and never reboots. A healthy run is silent and leaves `unifi_wifi_watch_up 1`, `unifi_wifi_watch_stalled 0` and `unifi_wifi_watch_failed_checks 0`.

In VictoriaMetrics (Tailscale only), at <https://metrics.tailnet-204f.ts.net/vmui/> (basic auth user `suhlig`, password in the vault), open **Query** and run:

| Query | Meaning |
|---|---|
| `unifi_wifi_watch_up` | 1 = the Mongo queries work |
| `unifi_wifi_watch_stalled` | 1 = the client is currently stalled |
| `unifi_wifi_watch_failed_checks` | consecutive stalled runs (0–3+) |
| `unifi_wifi_watch_client_downlink_ratio` | AP→client ÷ client→AP bytes |
| `unifi_wifi_watch_client_tx_retry_ratio` | retries ÷ tx attempts |
| `unifi_wifi_watch_client_rx_bytes` / `_tx_bytes` | 5-minute bucket volumes |
| `unifi_wifi_watch_ap_up` | 1 = the serving AP answers ICMP |
| `unifi_wifi_watch_reboot_total` | automatic reboots, all time |
| `unifi_wifi_watch_reboots_today` | automatic reboots today |
| `unifi_wifi_watch_last_reboot_timestamp_seconds` | 0 = never |

Also useful: the UniFi console at <https://unifi.tailnet-204f.ts.net> (Devices → AP → Statistics/Insights, and the client list), the “WiFi watchdog” passive push on the phone, and the Home Assistant automation log for `unifi_wifi_watch_notify`.

## Historic status

- **VictoriaMetrics/VMUI → Graph** keeps every `unifi_wifi_watch_*` series for 12 months (`victoriametrics_retention_period: 12`). Plot `unifi_wifi_watch_stalled` or `failed_checks` over days to see episodes, and compare `client_downlink_ratio` and `client_tx_retry_ratio` around them.
- **Journal** keeps every run: `sudo journalctl -u unifi-wifi-watch.service --since '7 days ago'`. Recovery, cooldown, daily-limit and HA-failure lines are here.
- **State files** carry the counters across runs; `reboot_total` only ever grows.
- **UniFi** has the AP uptime and restart history; an uptime reset without a watchdog reboot means someone rebooted the AP in the console.

## Error states and what to do

| Signal | Meaning | Action |
|---|---|---|
| `unifi_wifi_watch_up 0`, no push | the Mongo query failed; nothing is being detected | Check the controller: `docker ps`, `docker exec unifi mongo --port 27117 ace --quiet --eval 'db.user.count()'`, journal. It retries next minute. |
| Push “Downlink stall … Reboot disabled (dry-run)” | 3 consecutive stalled runs, reboots are off | Confirm in VMUI/UniFi, reboot the AP in the console, and decide whether to arm. |
| Push “Downlink stall … AP is not reachable, not rebooting” | stall detected but the AP fails ICMP | Check power and switch port; a dead AP cannot be revived over SSH. Power-cycle manually. |
| Push “Rebooted AP … rc=0” | armed; the reboot was issued | Expect `ap_up 1` and `stalled 0` within ~2–3 minutes, then a “recovered” push. If not, see the next row. |
| Push “Reboot of AP … failed: …” | the SSH reboot did not run | Match the message: key missing → redeploy; no AP SSH user → controller settings; `Permission denied` → re-authorize the key; timeout → AP unreachable. |
| Push “Downlink recovered …” | the stall cleared | No action; informational. |
| `stalled 1` but `failed_checks < 3` | candidate, not yet confirmed | Watch; it may be transient. |
| Log “reboot cooldown active (Ns left)” | suppressed by the 30-minute cooldown | None unless the stall persists; then investigate the AP. |
| Log “daily reboot limit reached (3/3)” | the 3/day cap is hit | Treat it as a recurring fault: check firmware and RF, and consider leaving it down for a firmware update. |
| Log “another instance is running; skipping” | two runs overlapped | Harmless; the lock prevented a double reboot. |
| Log “HA notification failed: …” | the push was not delivered | Check the HA container and the `notify.…` service name; re-test the webhook. |
| `client_stats_age_seconds` > 900, reason “stats age …” | the client is idle/off or its stats stopped | Confirm the client is actually on; no action if it is off. |
| Reason “client has no ip” | the controller has no IP for the client | Usually a client that just roamed; no action. |
| No `unifi_wifi_watch_*` series in VM | watchdog or scrape is broken | Check the timer, the `.prom` file, and `up{job="node"}` in VMUI. |

**Controller query failed.** A failed run sets `up 0` and skips detection; the next minute retries. If it persists, the controller container or Mongo is the problem, not the WiFi. `docker exec unifi mongo --port 27117 ace --quiet --eval 'db.user.count()'` is the quickest probe. The watchdog never reboots anything in this state.

**Stall confirmed while disarmed.** Use the UniFi console: Devices → the AP named in the message → Restart. The Mac should recover in seconds to a minute. Record the episode; if it repeats, arm the watchdog and open a firmware/support case for the U7LT.

**Armed reboot did not help.** If `ap_up` returns but `stalled` stays 1 for another three runs, the problem is not the AP's downlink state. Check the client (Mac WiFi diagnostics, `ipconfig getpacket en0`) and the controller before concluding the watchdog is wrong. The 30-minute cooldown prevents a reboot loop; do not shorten it.

**Reboot failed.** Run the same command by hand from opus as root:

```command
$ sudo ssh -i /etc/unifi-wifi-watch/id_ed25519 \
    -o IdentitiesOnly=yes -o StrictHostKeyChecking=no \
    -o UserKnownHostsFile=/dev/null \
    <x_ssh_username>@192.168.10.169 'echo ok'
```

Get `<x_ssh_username>` from the controller (Settings → System → Advanced) or from Mongo (`db.setting.findOne({key:"mgmt"}).x_ssh_username`). `Permission denied (publickey)` means the key is not in **Device SSH Authentication**; re-add the public key from `/etc/unifi-wifi-watch/id_ed25519.pub`.

**Reset the reboot budget manually.** Only after understanding why:

```command
$ sudo rm /var/lib/unifi-wifi-watch/last_reboot      # clear the cooldown
$ sudo rm /var/lib/unifi-wifi-watch/reboots_today    # clear today's count
```

`failed_checks` resets itself on the next healthy run; do not edit it.

## Arming and disarming

Arm:

```command
$ ansible-playbook playbooks/services/unifi-wifi-watch.yml \
    -e unifi_wifi_watch_reboot_enabled=true
```

or set `unifi_wifi_watch_reboot_enabled: true` in `inventory/host_vars/opus/main.yml`. Disarm with `false`. Confirm with `unifi_wifi_watch_reboot_enabled` (1 = armed).

Arming requires the key in the controller's **Device SSH Authentication** and a working `ssh` from opus (test above). The AP is rebooted with `ssh … reboot`; it drops its clients briefly and the Mac must rejoin.

## Testing without waiting for a stall

```command
$ sudo /usr/local/sbin/unifi-wifi-watch.py --self-test   # six decision cases
$ sudo /usr/local/sbin/unifi-wifi-watch.py --dry-run     # one real run, never reboots
$ curl -sS -o /dev/null -w '%{http_code}\n' -X POST \
    -H 'Content-Type: application/json' \
    -d '{"message":"Watchdog test","event":"test"}' \
    http://127.0.0.1:8123/api/webhook/unifi-wifi-watch-6f1c9d2e4b7a8c30
```

The webhook is `local_only`, so run the `curl` on opus. A `200` with no error in the HA log is a pass; the phone shows a passive push.

## Troubleshooting the watchdog itself

- **Timer not firing:** `systemctl status unifi-wifi-watch.timer`, then `systemctl start unifi-wifi-watch.timer`. Re-run the playbook to restore the units.
- **Script fails fast:** `sudo /usr/local/sbin/unifi-wifi-watch.py --dry-run` prints the reason; a config error names the missing field.
- **Metrics file missing or stale:** it is written atomically; check ownership (root, 0644) and that `/var/lib/node_exporter` is the collector's directory (see `node_exporter.service`).
- **No series in VM but the file is fine:** node_exporter is behind basic auth; check `up{job="node"}` and the VM target list.
- **Push not arriving:** the automation is `unifi_wifi_watch_notify`; the service is `notify.mobile_app_iphone_15_pro_steffen`. If the phone was reinstalled, the service name changes; update `unifi_wifi_watch_ha_notify_service` in the role defaults.

## See also

- `roles/unifi-wifi-watch/` — script, templates, thresholds.
- `playbooks/services/unifi-wifi-watch.yml` — deployment.
- `docs/shop-machine-dashboard.md` — the VMUI dashboard convention.
- `investigations/wifi-downlink-stall-2026-12.md` — the 2026-12-07 incident: evidence, ruled-out hypotheses, and the reboot verification behind the thresholds.
