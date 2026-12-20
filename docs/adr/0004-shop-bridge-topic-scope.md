# ADR 0004: Scope the shop MQTT bridge and add broker ACLs

- **Status:** Superseded by [ADR 0009](0009-signed-alarm-commands.md) — the shop bridge remains broad and the arm/disarm command is protected with challenge-response signatures instead of per-topic ACLs; broker ACLs are deferred unless read isolation becomes a requirement.
- **Date:** 2026-12-06
- **Decision owners:** Steffen Uhlig
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [`roles/mosquitto`](../../roles/mosquitto), [`roles/mosquitto/templates/mosquitto.conf`](../../roles/mosquitto/templates/mosquitto.conf), [`inventory/host_vars/shop/secrets.yml`](../../inventory/host_vars/shop/secrets.yml) (`mqtt_bridges`), [`playbooks/machines/opus.yml`](../../playbooks/machines/opus.yml), [`playbooks/machines/shop.yml`](../../playbooks/machines/shop.yml), [shop-alarm](https://github.com/uhlig-it/shop-alarm)

## 1. Context

The shop Pi runs a local mosquitto that bridges to `opus` with a single connection named `shop` and this topic list (from the vaulted shop host variables):

```yaml
topics:
  - "# both 0"
  - "mic/# both 1"
```

The first entry forwards every topic in both directions. The bridge authenticates to `opus` as `mqtt-bridge-shop`. On `opus`, the broker uses password authentication only (`password_file`, `allow_anonymous false`) and has no `acl_file`, so any authenticated user can publish and subscribe to any topic.

That is broader than the shop needs, and it undermines the keypad PIN decision in [ADR 0003](0003-keypad-pin-entry.md): a compromised shop Pi can use the bridge credential to publish `DISARM` directly to `werkstatt/alarm/cmnd`, bypassing the PIN validation. The keypad reader is specified to connect directly to `opus` with its own credential, but the bridge remains a broad path from the same untrusted host. The same bridge also forwards the alarm's command and event topics to the shop, so the shop Pi can read alarm audit events and publish into the alarm namespace.

ADR 0003 accepts the direct keypad connection as a deliberate exception to the shop-broker rule for v1. This ADR should decide whether that stays the target state or the reader moves behind the shop broker once the allowlist and the ACLs exist.

The goal is to keep the shop's sensors, actors and camera working while limiting what a compromised shop Pi, a stolen keypad credential or a misbehaving service can do. This ADR starts the work; the exact allowlist and ACL file are deliberately left to the follow-up thread.

## 2. Decision in principle

Replace the blanket `# both 0` bridge with an explicit topic allowlist and add broker ACLs on `opus`. In the target state the shop bridge gets only the topics the shop actually needs, in the directions it needs; the keypad user gets only the keypad topics; and the shop Pi can no longer publish into the alarm command namespace.

The decision is split from ADR 0003 because it changes the live broker and bridge for every existing service. It needs its own topic inventory, test plan and rollback. ADR 0003's reader already bypasses the bridge by connecting directly to `opus`, so the keypad feature is not blocked on this work; the PIN is simply not yet a hard security boundary against a compromised shop Pi.

## 3. What the shop actually needs (draft)

This table is a starting point, not a decision. Every row must be verified against the running shop broker and the services' configuration before the bridge is narrowed. The verification should look at topic names and directions, not payloads, because some payloads carry credentials or personal data.

| Candidate topic group | Direction | Why it may be needed | Verify against |
|---|---|---|---|
| `werkstatt/door` | shop → opus | The shop Pi's `mqtt-gpio-binary-sensor` publishes the door state (the unit's `MQTT_URL` ends in `/werkstatt/door`). | `/etc/mqtt-gpio-binary-sensor.conf` on `shop`; `roles` / playbook for the shop sensor |
| `werkstatt/switchbot/#` | shop → opus | `switchbot-mqtt` on the shop Pi publishes with `--mqtt-topic-prefix werkstatt/`. | `switchbot-mqtt.service` on `shop`; the `switchbot` config in the shop vault |
| `mic/#` | shop → opus | The ESP32 microphone node reaches `opus` through the shop bridge; this is already a separate QoS 1 entry. | The mic node's firmware/config and the `mic/# both 1` entry |
| `werkstatt/blink1/cmnd` and any blink1 state topic | opus → shop | `shop-alarm` publishes the disarm/arm colour to the blink1 on the shop Pi. | `playbooks/services/mqtt-blink1.yml` and the `mqtt-blink1` topic contract |
| `werkstatt/strom/cmnd`, `werkstatt/licht/hinten/cmnd`, `werkstatt/radio/cmnd` | opus → shop or home | These are the alarm's physical actor commands. Whether the devices are on the shop LAN or the home LAN decides whether the bridge needs them. | `mqtt-router` routes, Tasmota and switchbot device locations |
| `tele/+/LWT`, `stat/...`, `cmnd/...` for shop Tasmota devices | both | Tasmota devices on the shop LAN publish telemetry and subscribe to commands through the local broker. | The shop's Tasmota device list and discovery topics |
| `homeassistant/#` | shop → opus, possibly opus → shop | Discovery for the shop's devices. If the shop devices publish discovery locally, the bridge must carry it; if HA discovers them through `opus` directly, it may not. | The shop devices' `SetOption19`/discovery configuration and the retained topics on the shop broker |
| `frigate/#`, `home/#`, `$SYS/#` | probably not | The current `#` forwards these, but the shop services should not need them. Confirm before removing. | Broker logs, retained-topic inventory |

The `$SYS` namespace needs special care: in Mosquitto, a `topic readwrite #` ACL rule does not match topics beginning with `$`. The shop-alarm bridge supervision and the availability guard both read `$SYS` topics on `opus`, so any ACL change must add an explicit `read $SYS/#` (or narrower) rule for the users that need it. Otherwise the bridge supervision silently stops working.

## 4. ACL mechanism

The current `roles/mosquitto/templates/mosquitto.conf` has no ACL. The simplest next step is an `acl_file` generated from `mosquitto_users`:

- Existing users keep `topic readwrite #` plus `topic read $SYS/#` so their behavior does not change in the first iteration.
- The `keypad` user gets only `topic write werkstatt/keypad/input`, `topic write werkstatt/keypad/available`, `topic read werkstatt/keypad/result` and `topic read werkstatt/alarm/state`.
- The `mqtt-bridge-shop` user is narrowed only after the bridge topic allowlist is known; until then, it stays broad and the PIN is still bypassable by a compromised shop Pi.

Mosquitto ACL rules are additive, and rules placed before a `user` line apply to every user. The generator must therefore emit a separate block per user and keep the keypad block narrow, rather than putting a global `topic readwrite #` at the top of the file.

The alternative is `per_listener_settings true` with separate listeners for the bridge and the keypad, which would let the bridge listener have a different ACL from the local services. That is more config and more failure modes; it is recorded as an alternative, not the first choice.

The keypad reader's direct connection (ADR 0003) means the keypad user's ACL can be narrowed independently of the shop bridge. It is still done in this ADR's change, not before it (decision 2026-12-06), so the bridge and the keypad user are reviewed together.

## 5. Alternatives considered

| Alternative | Why it is not the first choice |
|---|---|
| Leave `# both 0` | The shop Pi remains a full broker peer; a compromised Pi can disarm, tamper with any topic and read alarm events. It also makes the keypad PIN cosmetic against a compromised Pi. |
| ACL only, no bridge scope | The bridge user still has a broad credential on the untrusted host. Narrowing the keypad user helps, but the bridge remains the bypass. |
| Bridge scope only, no ACL | The keypad reader's credential on the shop Pi is still a full broker credential if the broker has no ACL; the reader could be repurposed. The bridge and ACL changes reinforce each other. |
| Per-listener settings with a separate bridge listener | Cleaner separation, but more Mosquitto configuration, more listeners and more ways to break the live broker. Reconsider if the `acl_file` approach becomes unwieldy. |
| A separate broker or listener just for the keypad | Strong isolation, but another service to run and monitor; not justified while a direct connection and a narrow ACL cover the requirement. |
| MQTT over TLS with client certificates | Stronger identity, but a larger change to the shop bridge, the Pi provisioning and the broker. A possible later hardening step, not the first one. |
| Remove the shop bridge and connect every shop service directly to `opus` over Tailscale | Removes the bridge credential entirely, but changes every shop service and loses the local-broker resilience. Too large for this ADR. |

## 6. Consequences

### Positive

- A compromised shop Pi can no longer publish into the alarm command namespace once the bridge is scoped.
- The keypad PIN becomes a meaningful boundary rather than only a convenience against casual keypad use.
- The shop Pi can no longer read alarm audit events or unrelated home topics through the bridge.
- The broker's users get explicit permissions instead of implicit full access.
- The keypad user can be narrowed independently of the bridge work, in the same change.

### Negative

- The shop bridge is on the critical path for the door sensor, the switchbot, the microphone node and possibly the blink1 and Tasmota actors; a missing topic breaks a live function.
- The topic inventory requires checking the shop devices and the retained topics, not just the playbooks.
- An `acl_file` changes behavior for every existing broker user; a missing `$SYS` or bridge rule can silently break supervision.
- The change needs a staged rollout and a rollback plan, because the shop is remote and a broken bridge may require a site visit.
- The bridge user's credential is still on the shop Pi; scoping reduces what it can do but does not make the Pi trusted.

### Risks

- A topic that is only used rarely (a firmware update URL, a retained discovery message, a Tasmota `stat` topic) is missed in the inventory and breaks later.
- `$SYS` handling: `#` does not cover `$SYS`, so the shop-alarm bridge supervision and the availability guard need explicit read rules.
- ACLs are enforced per connection; the bridge, the keypad reader and the local shop broker users have different identities. The inventory must map each identity to its topics.
- Retained messages can make a broken bridge look healthy for a while; the test must include a fresh subscribe and a real actuator command, not just a retained state read.
- A staged ACL rollout that starts with `readwrite #` for existing users gives a false sense of security until the bridge user is narrowed.

## 7. Open questions

Resolved on 2026-12-06: the keypad user's ACL waits for this ADR and ships with the bridge scope, rather than being narrowed first.

1. **Exact allowlist:** which topics and directions does the shop actually use? The draft table in §3 is a starting point; the follow-up must verify each row and add the missing ones.
2. **Bridge direction:** which topics are shop → opus, which are opus → shop, and which are genuinely both? Prefer one direction per topic group.
3. **Alarm command namespace:** should the shop bridge be allowed to write `werkstatt/alarm/cmnd` at all? The intended answer is no; confirm no shop-side service needs it.
4. **Alarm event namespace:** does any shop service need `werkstatt/alarm/state`, `fault`, `attributes` or `events`? The keypad reader connects directly to `opus`, so it does not.
5. **ACL mechanism:** `acl_file` with per-user blocks, or `per_listener_settings` with a separate bridge listener? The first is simpler; confirm it covers the bridge and the keypad user.
6. **`$SYS` access:** which users need `read $SYS/#` (shop-alarm, the availability guard, the bridge itself) and which can be denied?
7. **Topic inventory method:** broker logs, `mosquitto_sub -t '#'` with payload redaction, or the device configurations? The method must not copy secrets into the repository.
8. **Rollout and rollback:** stage the ACL with existing users broad, observe denials, then narrow the bridge; or do the bridge and ACL in one change? The shop is remote, so the rollback must be a known-good config.
9. **Retained messages:** how are retained discovery and LWT topics handled after the bridge is narrowed? A retained message on a now-denied topic may still be visible or may disappear on restart; test both.
10. **Multiple bridge connections:** split the bridge into one connection per direction or topic group (sensors, actors, mic) so a failure is easier to diagnose and the ACL is easier to reason about.
11. **TLS/client certificates:** is a later move to TLS with client certificates worth it for the shop bridge, or is Tailscale plus ACL enough?
12. **Ownership:** the `mosquitto` role owns the broker config and ACL; the shop bridge config lives in the shop host vars. Decide which repo owns the allowlist and how the two are kept in sync.
13. **Keypad path:** keep the direct connection from ADR 0003, or move the reader behind the shop broker once the allowlist exists? ADR 0003 accepts the direct connection as a v1 exception; this ADR owns the target state.

## 8. References

- [ADR 0003: Keypad PIN entry for the workshop alarm](0003-keypad-pin-entry.md)
- [`roles/mosquitto/templates/mosquitto.conf`](../../roles/mosquitto/templates/mosquitto.conf)
- [shop-alarm README](https://github.com/uhlig-it/shop-alarm/blob/main/README.md)
- [Shop-alarm runbook](https://github.com/uhlig-it/shop-alarm/blob/main/docs/runbook.md)
- [Mosquitto ACL documentation](https://mosquitto.org/man/mosquitto-conf-5.html)
