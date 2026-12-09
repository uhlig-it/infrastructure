# WiFi downlink stall on `uhlig.wlan` — December 2026

Investigated 2026-12-07; the issue was live again at handover: switching the Mac to `uhlig.iot` kept it connected while the main SSID did not. **Status: root cause identified and mitigated** by an AP reboot. The recurring-stall watchdog and its operational runbook are in [`docs/unifi-wifi-watch.md`](../docs/unifi-wifi-watch.md).

## Symptom

The Mac (WiFi MAC `5c:e9:1e:be:19:08`) associates with the Unifi-managed home WiFi but gets no internet. Wired hosts (opus) and the iPhone on 5G are unaffected. A Speedport restart fixed it once; the issue returned later the same evening. On `uhlig.iot` the Mac stays connected.

## Topology and state

- Home LAN `192.168.10.0/24`, gateway `192.168.10.1` — a Speedport-style router (Apache login at `/html/login/index.html`, MAC `44:05:3f:a6:78:fc`). Opus is `192.168.10.164`, wired.
- Shop LAN is separate: `192.168.1.0/24`, gateway `192.168.1.1` (OpenWrt), shop Pi `192.168.1.2`.
- Unifi controller: `jacobalberty/unifi` container on opus, running since 2026-08-18. MongoDB on port 27117, DB `ace`.
- APs (site `default`, model U7LT, adopted, all pingable): `AP Wohnzimmer` `192.168.10.169`, `AP Arbeitszimmer` `192.168.10.197`, `AP Kinderzimmer` `192.168.10.194`.
- The controller has two sites (`super`, `default`) but only one `networkconf`: `Default`, `ip_subnet 192.168.1.1/24`, `dhcpd_enabled: false`, `vlan_enabled: false`. That is the shop subnet, not the home `192.168.10.x` LAN, so the controller's network model does not describe the home APs.
- All user SSIDs (`uhlig.wlan`, `uhlig.gast`, `uhlig.iot`) map to that same `networkconf` and have identical settings: WPA2/CCMP, PMF disabled, 2.4/5 GHz, no client isolation, no multicast enhancement, no proxy ARP, no fast roaming. So `uhlig.iot` working is **not** explained by a different VLAN or SSID configuration.
- Pi-hole on opus serves DNS on `0.0.0.0:53` and resolves correctly. **Its DHCP is disabled** (`dhcp.active: false`; `/etc/pihole/dhcp.leases` has been empty since 2026-11-12).
- The Speedport is therefore the only DHCP server for the home LAN.

## What the outage looked like

- Opus: gateway reachable, WAN reachable (`curl http://1.1.1.1` → 301), default route via `192.168.10.1`.
- DNS resolves from the gateway (`192.168.10.1`), Pi-hole (`192.168.10.164`) and `1.1.1.1`.
- All three APs respond to ping from opus.
- The controller sees clients associating (the Mac as `lima`, Watches, iPhones). While the issue was active, the Mac's client record had a recent `last_seen` but **no `ip`**.
- `ha-kiosk` (MAC `dc:a6:32:ac:6f:d9`) dropped off the LAN: no ICMP, SSH closed, Tailscale offline. It was power-cycled after the incident and came back only briefly (Tailscale last seen ~17 minutes before the handover), then dropped again. That rules out a hung process and points at the same connectivity failure.
- After the Speedport restart the Mac received `192.168.10.250` and had internet.
- The issue returned later; `uhlig.iot` works for the Mac.

## Leading hypotheses

1. **A stuck DHCP lease or MAC conflict on the Speedport.** The SSIDs are identical, so the difference between them is most likely the client's MAC: macOS uses a different private Wi-Fi address per SSID, so `uhlig.iot` presents a fresh MAC and gets a lease, while the `uhlig.wlan` MAC and the kiosk's fixed MAC may hold a stuck or conflicting lease. Check the Speedport's lease table for `5c:e9:1e:be:19:08`, `62:ee:93:a4:c4:8e` and `dc:a6:32:ac:6f:d9`: duplicate IPs, expired-but-held entries, and scope exhaustion.
2. **Speedport DHCP scope or lease exhaustion** (related to the above): check scope size, lease time and stale entries.
3. **A stale macOS profile for `uhlig.wlan`** (static IP/DNS or a saved network profile). Forget the network and rejoin, or set Private Wi-Fi Address to Off/Fixed, to test.
4. **AP/controller state**: firmware/version, AP uptime, and whether the APs lose their uplink configuration.

## Next steps

1. Inspect the Speedport's DHCP lease table, scope size, lease time and stale entries for the three MACs above. Clear stuck leases or reserve addresses. `github.com/Andre0512/speedport-api` is already in the wtg repo list and may script this.
2. On the Mac, test `uhlig.wlan` with Private Wi-Fi Address set to Off/Fixed, and "Forget This Network" + rejoin. If the hardware MAC gets a lease, the per-SSID randomized MAC was the trigger.
3. Capture DHCP on both SSIDs from the Mac while toggling WiFi:
   `sudo tcpdump -i en0 -n port 67 or port 68`
   and `ipconfig getpacket en0` to see whether an OFFER arrives, from which server, and with which lease/router/DNS.
4. When `ha-kiosk` next boots, read its DHCP client logs (`journalctl -u NetworkManager`, `journalctl -u dhcpcd`) and check whether it ever gets an IP. Its fixed MAC is not affected by the Mac's per-SSID randomization, so a shared failure points at the server.
5. Check the Unifi AP firmware/controller version and the AP uplink port table as a secondary path.
6. On the Mac while the issue is active: `ipconfig getpacket en0`, `scutil --dns`, `networksetup -getinfo Wi-Fi`, and `log show --last 5m --predicate 'subsystem == "com.apple.wifi"'`.
7. Consider one authoritative DHCP server: either enable DHCP on the Unifi gateway with a network that matches `192.168.10.0/24`, or enable Pi-hole DHCP and disable the Speedport's.

## Useful commands from the investigation

- Unifi DB: `ansible opus -m shell -a 'docker exec unifi mongo --port 27117 ace --quiet --eval "..."'`
- Pi-hole DHCP: `ansible opus -m shell -a 'docker exec pi-hole pihole-FTL --config dhcp.active'`
- DNS: `dig +short @192.168.10.1 example.com`, `@192.168.10.164`, `@1.1.1.1`
- APs: `ping 192.168.10.169`, `.197`, `.194`
- Peers: `tailscale status`


## Findings (investigation 2026-12-07, ~22:00 CET)

The failure is not DHCP, the address pool, the Speedport Wi-Fi, or the SSID/VLAN configuration. The Mac's `uhlig.wlan` link to AP Wohnzimmer (5 GHz, channel 36, BSSID `b4:fb:e4:c8:e9:98`) develops a one-way downlink stall: the radio link stays excellent and the Mac's uplink reaches the AP, but the AP cannot deliver downlink to that client. `uhlig.iot` on AP Arbeitszimmer is healthy.

**Ruled out:**
- DHCP/pool: the Speedport pool is `192.168.10.2–.253` (252 addresses) with 54 known devices. Its system log shows successful leases for all three MACs: `5c:e9:1e:be:19:08` → `.250` at 21:07:43, `dc:a6:32:ac:6f:d9` → `.241` at 21:20:06, `62:ee:93:a4:c4:8e` → `.245` at 21:20:33. No NAKs and no duplicate IPs.
- Static/stale Mac profile: the active profile uses DHCP with the correct router and DNS.
- Speedport Wi-Fi: its own WLAN is off (`use_wlan: 0`, SSID `uhlig.tmp`, disabled at 21:16). It is not a competing AP.
- SSID/VLAN: all user SSIDs share the same networkconf with VLAN disabled; iPhones on AP Wohnzimmer + `uhlig.wlan` + 5 GHz work, so the AP/SSID/radio combination is not globally broken.

**Failure signature (21:20 CET, Mac on `uhlig.wlan` / AP Wohnzimmer):**

| Metric | Value |
|---|---|
| Client → AP (5 min) | 584,896 B / 7,253 packets |
| AP → client (5 min) | 1,659 B / 16 packets |
| AP tx attempts / retries | 82 / 61 |
| Client RSSI / SNR | −41 to −52 dBm / 21 dB |
| Client tx rate | 240–400 Mbps |
| Client tx frames | 200–600 per 5 s |
| Client rx frames | 4–50 per 5 s |
| Client `txFail` / `rxToss` / `rxUndec` | 0 / 0 / 0 |

The Mac's WiFi diagnostics at 20:33 named it `SlowWiFiDnsFailure` and `DatapathStall` on `uhlig.wlan`, BSSID `b4:fb:e4:c8:e9:98`, channel 36, RSSI −48 to −51, with tx ≈ 20.9 KB/s but rx ≈ 209 B/s. The DNS failure is a downstream symptom: requests go out, downlink replies do not arrive.

**Timeline (local CET):**
- 20:33: Mac on `uhlig.wlan` / AP Wohnzimmer → datapath stall, downlink nearly zero.
- 20:55: Mac on `uhlig.wlan` / AP Arbeitszimmer (ch44) → healthy (26.5 MB received, 7.5 MB sent in a 5-minute bucket).
- 21:00–21:20: Mac roams back to AP Wohnzimmer (ch36), RSSI still excellent, downlink collapses again; AP logs 61 retries on 82 tx attempts.
- 21:20: Mac moved to `uhlig.iot` → new MAC `62:ee`, lease `.245`, AP Arbeitszimmer, healthy.

**Controller data caveat:** the UniFi `user.last_seen` and `disconnect_timestamp` fields are stale (the Mac's record said 20:42 while it was live); the `ace_stat` per-client stats are the reliable source. The UI's "no ip" observation should not be trusted.

**Leading cause:** a stuck per-client downlink state on AP Wohnzimmer (Block Ack / rate / VAP mapping) or an AP/client firmware bug. The Mac receives beacons and some data at a high rate but does not acknowledge the AP's downlink; the AP retries and gives up. Changing the client's MAC or rebooting the AP should clear it; a firmware update is the durable fix.

**Next steps:**
1. On the Mac, set Private Wi-Fi Address for `uhlig.wlan` to **Fixed** (it is currently **Off/Physical**) and forget/rejoin. The `uhlig.iot` profile already uses a private MAC and works. This directly tests the stale-client-state theory.
2. Reboot AP Wohnzimmer (not the Speedport) when the issue recurs, and check whether the downlink returns immediately.
3. Check/upgrade the U7LT firmware; all three APs are on `6.8.2.15592` and the controller is `10.0.162`. If there is no newer build, the AP tx-retry/downlink evidence is a good Ubiquiti support case.
4. Leave DHCP alone. The pool, lease time and assignments are fine.
5. Optional: if no per-SSID VLANs are used, try disabling `vwire_enabled` on the radios.

**Artifacts:** the one-off probes and parsers used here (`probe_speedport*.py`, `parse_syslog.py`, `parse_wifidiag*.py`) were not kept; the durable commands are in the runbook. The router password file was deleted after the investigation.

**Action taken (2026-12-07 ~22:30 CET):** AP Wohnzimmer was rebooted through the controller-managed SSH credentials. It reconnected to the controller at 22:31:28 and its uptime reset to ~75 s; the Mac's `uhlig.iot` link stayed up during the reboot. The Mac was moved back to `uhlig.wlan` at 22:33:13 with MAC `5c:e9:1e:be:19:08` and lease `.250`.

**Post-reboot verification (22:34–22:44 CET):**
- 120/120 pings in both directions (Mac → opus and opus → Mac) with 0% loss.
- DNS and HTTP sampled every 6 s: all successful, ~20 ms.
- AP Wohnzimmer 5-minute bucket at 22:30: 3.58 MB up / 1.60 MB down, 178 retries on 4,598 tx attempts (~3.9%), versus 585 KB up / 1.6 KB down and 74% retries before the reboot.
- 50 MB downlink transfer from opus to the Mac completed in 3.8 s (~105 Mbps).
- LQM on ch36: RSSI −49 to −51 dBm, SNR 21, 400 Mbps, rx frames 61–491 per 5 s (previously 4–50), `txFail=0`.
- No new `SlowWiFiDnsFailure` or `DatapathStall` after 22:33.

The reboot cleared the stuck downlink state, which supports the per-client AP state theory. The remaining risk is recurrence; if it does, set Private Wi-Fi Address to Fixed for `uhlig.wlan` and/or update the AP firmware.
