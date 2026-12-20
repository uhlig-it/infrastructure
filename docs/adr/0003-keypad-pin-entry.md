# ADR 0003: Keypad PIN entry for the workshop alarm

- **Status:** Accepted — implemented; the production reader is deployed to `shop` (2026-12-09) and a publish-only development reader runs on `pi5` with the `home` prefix (2026-12-10); the remaining open questions are future work. The trust-boundary statement is amended by [ADR 0009](0009-signed-alarm-commands.md): PIN verification and signing move to the keypad, and the alarm keeps only the public key.
- **Date:** 2026-12-06
- **Decision owners:** Steffen Uhlig
- **Related:** [shop-alarm](https://github.com/uhlig-it/shop-alarm), [`playbooks/services/shop-alarm.yml`](../../playbooks/services/shop-alarm.yml), [`roles/shop-alarm`](../../roles/shop-alarm), [`roles/mqtt-keypad`](../../roles/mqtt-keypad), [`playbooks/services/keypad.yml`](../../playbooks/services/keypad.yml), [`roles/frigate`](../../roles/frigate), [`inventory/host_vars/pi5/main.yml`](../../inventory/host_vars/pi5/main.yml), [`inventory/host_vars/shop/main.yml`](../../inventory/host_vars/shop/main.yml), [ADR 0004](0004-shop-bridge-topic-scope.md), [ADR 0005](0005-fleet-language-policy.md), [shop-alarm runbook](https://github.com/uhlig-it/shop-alarm/blob/main/docs/runbook.md), [Siri and NFC front ends](https://github.com/uhlig-it/shop-alarm/blob/main/docs/siri-and-nfc.md)

## 1. Context

The workshop alarm is an MQTT-only state machine (`shop-alarm`, running as a container on `opus`) with Home Assistant as the notification and front-end layer. It already implements the 30-second entry delay this feature needs: while `armed_away`, a door opening, PIR motion or a person review moves the alarm to `pending` with a 30-second `EntryDeadline`; if nothing disarms it, it moves to `triggered`. A `DISARM` during `pending` clears the deadline and returns to `disarmed`.

Today the local front ends are the HA panel, Siri on the iPhone/Watch, and the two door NFC tags. All of them require Home Assistant to be reachable. When HA is down, there is no local way to disarm the alarm; the state machine keeps running and will still trigger. That is the gap a PIN keypad closes.

A USB numeric keypad is available. On `pi5` it enumerates as `062a:4101 MosArt Semiconductor Corp. Wireless Keyboard/Mouse`, with the keyboard interface at `/dev/input/by-id/usb-MOSART_Semi._2.4G_Keyboard_Mouse-event-kbd`. The numeric keys arrive as `KEY_KP1`…`KEY_KP9` and `KEY_KPENTER`; NumLock does not change the codes. The receiver is dedicated to this keypad, so the reader can grab the keyboard interface exclusively. The production reader and keypad now live on the shop Pi; `pi5` runs a second keypad as a development instance and publishes its attempts under the `home` prefix. At the shop the keypad sits inside the door, within view of the workshop camera. The keypad is also intended to remain available for non-alarm actions while the alarm is disarmed; v1 does not implement them, but the input contract must not foreclose them.

`triggerhappy` (`thd`) is running on the Pi and holds every `/dev/input/event*` device. It has no triggers configured. A second reader receives no events while `thd` runs, so the keypad cannot be consumed by a normal service at the same time.

The trust boundary is already explicit: `opus` is trusted; the shop Pi and its broker are not. The PIN must therefore live on `opus` and must not be stored on the Pi. The shop Pi may hold only a credential that is allowed to submit attempts. The current broker and bridge do not yet enforce that restriction; [ADR 0004](0004-shop-bridge-topic-scope.md) tracks the bridge and ACL work.

The general rule is that shop traffic goes through the shop broker, which is the hub to the rest of the Tailscale network. The keypad reader is a deliberate exception: it connects directly to `opus`. The reason is that the shop bridge is currently `# both 0`, so routing the attempt through it would give the attempt the bridge's broad credential without making the PIN path safer. ADR 0004 owns the bridge scope and the ACLs; when that work is done, moving the reader behind the shop broker is worth revisiting. V1 accepts the exception.

Goals:

- A local disarm path that works when Home Assistant is down.
- A correct PIN entered within the 30-second entry delay cancels the pending alarm.
- A wrong PIN never disarms.
- The PIN is not stored on the Pi and is never written to logs, audit events or MQTT result messages.
- The keypad coexists with the existing HA, Siri and NFC paths without changing their behavior.
- No new hardware beyond the keypad that is already available.
- The keypad input remains a generic attempt, so the same keypad can later drive other actions while the alarm is disarmed without changing the protocol or the topics.

Non-goals for v1:

- Replacing NFC, Siri or the HA panel.
- Arming with the keypad, or any other non-disarm action. These are future extensions; the transport and the app policy seam are designed to allow them.
- Continuous recording while disarmed.
- A broker ACL and bridge scope (separate ADR 0004).

## 2. Decision

Use the keypad as an additional local front end, validated by `shop-alarm` on `opus`. In v1 the only policy action is **disarm**; the input is a generic keypad attempt so other actions can be added later without changing the protocol or the topics.

The data path is:

```mermaid
flowchart TD
    K["USB numeric keypad<br/>KEY_KP1..KEY_KP9, KEY_KPENTER"] --> R["keypad reader on the Pi<br/>evdev, in-memory buffer"]
    R -->|"werkstatt/keypad/input<br/>completed attempt, QoS 1, not retained"| B["opus mosquitto"]
    B --> S["shop-alarm on opus<br/>validate + rate-limit"]
    S -->|"correct PIN: DISARM"| A["alarm state machine<br/>pending -> disarmed"]
    S -->|"werkstatt/keypad/result"| B
    B -->|"alarm state + result"| R
    R -->|"NumLock LED feedback"| K
```

The reader-to-broker arrow is direct over Tailscale, not through the shop bridge. It is the one deliberate exception to the shop-broker rule in §1; ADR 0004 may retire it later.

The reader never holds the configured PIN. It accumulates keypad digits in memory, publishes one JSON message on `KEY_KPENTER`, and clears the buffer. It does not publish individual digits. The PIN lives in the vault and is rendered into the `shop-alarm` container as `KEYPAD_PIN` when the feature is enabled; it is compared in constant time and never logged.

The reader subscribes to `werkstatt/alarm/state` (retained) and `werkstatt/keypad/result` so it can drive the NumLock LED: blink while the alarm is `pending` or `arming`, solid briefly on success, quick blinks on denial, invalid or lockout. The LED is best-effort; the alarm behavior does not depend on it.

The 30-second entry delay is unchanged. In v1 the keypad is only an input to `DISARM`; it does not add a second timer or a parallel state machine.

### Policy seam and future actions

The reader is deliberately dumb: it knows how to turn keypad codes into a completed attempt, and nothing else. It does not decide whether the digits are a disarm code, an arm code or a command for something else. That decision belongs to `shop-alarm`, which already owns the alarm state and the audit stream.

The app should implement the keypad as a policy function, not as a hard-coded comparison followed by `DISARM`. The function takes the alarm state and the requested action and returns an outcome. In v1 the policy is small:

- Any armed state plus the configured PIN plus `action: "disarm"` → `DISARM`.
- `disarmed` plus `action: "disarm"` → `ignored`.
- Any state plus a missing or unknown action → `invalid`; no comparison.

A future policy can add, for example, `disarmed` plus a PIN plus `action: "arm"` → `ARM_AWAY`, or `disarmed` plus a PIN plus `action: "lights"` → the existing lights command topic. The protocol and the topics stay the same; only the app's configuration and policy grow. This is why the input topic is `werkstatt/keypad/input` and not `werkstatt/keypad/disarm`.

The v1 message is `{"pin":"…","device":"…","action":"disarm"}`. `action` is mandatory and v1 accepts only `disarm`; a missing or unknown action is rejected, audited and answered with `invalid`. The result message carries the action back so a future reader can give different feedback. The reader has a configured action (default `disarm`) and does not interpret it. A future multi-purpose configuration should be a PIN-to-action map (one secret per action, one audit label per action), not a single `KEYPAD_PIN` plus a growing `if` chain.

This only concerns keypad attempts. NFC and Siri do not send a PIN and are unchanged: the outside NFC tag still becomes an HA `alarm_control_panel.alarm_disarm` call and a plain `DISARM` command. If a future disarmed action is also wanted from NFC, that is a separate front-end authorization decision, not part of this keypad feature.

There is an important security consequence. While the alarm is disarmed, v1 does not compare the PIN, so the keypad cannot answer the question "was that guess right?" That matters because a keypad that answers is a PIN oracle: someone can keep guessing and learn the PIN. The shop bridge currently forwards every topic, so a compromised shop Pi could read those answers while the shop is open. Once a disarmed action exists, a correct PIN makes something happen (a light turns on, a lock opens), so correctness becomes observable. The app cannot keep that property then; it has to limit how often a guess can be made and make failures look the same whatever the reason. Plain `action: "disarm"` attempts while disarmed stay `ignored`, so they never become guesses the keypad can confirm.

### Topics and configuration

| Name | Default | Direction | Notes |
|---|---|---|---|
| `KEYPAD_ENABLED` | `false` | config | Explicit on/off switch. When off, the app ignores the keypad topics and does not require a PIN. |
| `KEYPAD_PIN` | – | config | Required when `KEYPAD_ENABLED=true`. Digits only, at least six. When enabled, an empty, non-numeric or shorter value is a startup error, not a way to disable the feature. Never logged. |
| `KEYPAD_TOPIC` | `werkstatt/keypad/input` | reader → opus | JSON `{"pin":"...","device":"...","action":"disarm"}`; `action` is mandatory and v1 accepts only `disarm`; QoS 1; not retained. |
| `KEYPAD_RESULT_TOPIC` | `werkstatt/keypad/result` | opus → reader | JSON `{"result":"ok\|denied\|locked\|ignored\|invalid","state":"...","action":"..."}`; not retained. |
| `KEYPAD_AVAILABLE_TOPIC` | `werkstatt/keypad/available` | reader → opus | Retained `online`/`offline` via MQTT LWT. |
| `KEYPAD_LOCKOUT_AFTER` | 3 | config | Failures before the first lockout. |
| `KEYPAD_LOCKOUT` | 60s | config | First lockout duration. |
| `KEYPAD_LOCKOUT_HARD_AFTER` | 6 | config | Failures before the long lockout. |
| `KEYPAD_LOCKOUT_HARD` | 5m | config | Long lockout duration. |

The keypad is disabled by default so the app can be deployed before the vault secret exists; enabling it is an explicit step. The config key names above are indicative; the app change may rename them. What this ADR fixes is the behaviour they configure: an explicit enable switch, a PIN of at least six digits, the two lockout thresholds, memory-only lockout state, and which attempts get compared.

`pi5` is a development instance: it sets `TOPIC_PREFIX=home`, so its topics are `home/keypad/input`, `home/keypad/result`, `home/keypad/available` and `home/alarm/state`. No home alarm exists, so only the attempt and retained availability topics carry data; the reader still subscribes to the other two.

### Behaviour

In v1 every accepted attempt carries `action: "disarm"`; the table omits it for brevity.

| Alarm state | Attempt | Result |
|---|---|---|
| `disarmed` | `action: "disarm"` | `ignored`; no comparison, no failure count, no actor sequence |
| `arming`, `armed_away` | correct PIN | `ok`, `DISARM`, state `disarmed` |
| `pending` | correct PIN | `ok`, `DISARM`, 30 s `EntryDeadline` cleared immediately |
| `triggered` | correct PIN | `ok`, `DISARM`, strobe/notification path stops as with the panel |
| any armed state | wrong PIN | `denied`; alarm stays armed; failure count increments |
| any armed state | attempt while locked out | `locked`; no comparison |
| `disarmed` | wrong PIN | `ignored`; the keypad does not reveal whether a guess was right while the alarm is off |
| any state | missing or unsupported `action` | `invalid`; no comparison |

The `disarmed` rows are the extension point for future non-alarm actions. V1 ignores them; a later policy can map a disarmed attempt to another action without changing the input protocol or the topics.

The keypad does not extend the alarm state machine. A correct PIN calls the existing disarm path (`Core.disarm` in `shop-alarm/internal/alarm/state.go`), the same path as the HA panel, Siri, the NFC tag and `DISARM`; a wrong PIN only increments the keypad's own failure counter. There is no new state, timer or parallel machine, and the keypad is not an arming precondition. The master diagram and transition notes are in the [shop-alarm README](https://github.com/uhlig-it/shop-alarm/blob/main/README.md#state-machine).

A wrong PIN does not trigger the alarm by itself. If the alarm is already `pending`, the normal 30-second expiry triggers it. If the alarm is merely `armed_away`, a wrong PIN is only an audit event and a candidate notification; the door, PIR and camera triggers still decide whether the alarm fires.

While `disarmed`, the keypad gives no correctness signal on purpose: the app does not compare the PIN and does not publish or audit whether a guess was correct. This rule is specific to v1; see [Policy seam and future actions](#policy-seam-and-future-actions) for what changes when a disarmed action exists and why NFC does not need a PIN.

### Audit and feedback

Each attempt produces one `werkstatt/alarm/events` record with `type: "keypad"` and details `action`, `result`, alarm `state`, and `failures`. The record never contains the PIN or its length. Successful disarms also produce the normal `transition` event with `source: "keypad"` so the audit shows why the alarm was disarmed.

### Supervision and notifications

The reader publishes `online` retained on connect and configures `offline` as its MQTT will, so a dead reader is visible. `shop-alarm` subscribes to `werkstatt/keypad/available` and exposes the state as a `keypad` attribute (`online`, `offline` or `unknown`) and a `keypad_offline` fault. A 60-second grace avoids a fault on a normal restart. The fault is raised whenever the reader is offline, not only while armed, because the point of the signal is to discover a broken local disarm path before it is needed. The keypad is never an arming precondition: an offline keypad does not refuse `ARM_AWAY`.

Notification routing is fixed: keypad `denied`, `locked` and `offline` pushes go to Steffen's iPhone. `denied` and `offline` are critical; `locked` is routine. The alarm-triggered push remains critical and unchanged. Because `denied` can fire on every wrong PIN, use one notification tag/group so repeats replace instead of stack, and let the lockout limit the volume. Trigger `denied` and `locked` from the `keypad` audit event (`type: "keypad"`), and `offline` from the availability change or the `fault` audit event; the retained `alarm/fault` topic only carries the oldest active fault, so it can hide a `keypad_offline` behind an older fault.

## 3. Why shop-alarm, not Home Assistant

Home Assistant is the notification and front-end layer; `shop-alarm` is the state machine and the trust boundary. Validating the PIN in `shop-alarm` means the local override keeps working during an HA outage, and it lets the app use the same state knowledge, audit stream, lockout and disarm path as every other front end. It also keeps the PIN off the Pi while avoiding a second long-lived service on `opus`.

The alternatives considered:

- **Home Assistant validates the PIN.** A package could trigger on `werkstatt/keypad/input`, compare `trigger.payload` to a secret, and call `alarm_control_panel.alarm_disarm`. This needs no app change. It was rejected because the only local override would then depend on HA, the app's audit would show a generic `DISARM` rather than a keypad event, and rate limiting and lockout in HA require helper entities and templates that are harder to test than the app's state machine.
- **A separate PIN-gate service on `opus`.** This would avoid an app change and keep the PIN on the trusted host. It was rejected because it duplicates the app's disarm authority, adds another service and credential to deploy and monitor, and still needs the same audit and lockout logic. The app is the natural owner.
- **Validate the PIN on the Pi.** This is the simplest reader, but it puts the PIN on the untrusted host and lets a compromised Pi learn it. Rejected.
- **ESPHome keypad node.** A future alternative could move the keypad to a small ESPHome device with its own PIN handling. It was rejected for now because the USB keypad already exists, the Pi is already at the door, and an ESPHome device would add firmware, a Wi-Fi dependency and a second input path to maintain.
- **Use the HA MQTT alarm panel's `code` feature.** The panel is registered by `shop-alarm` through MQTT discovery; a `code` would put the PIN in HA and still leave the raw `DISARM` command topic usable. It was rejected because it does not make the keypad a first-class, auditable input and does not work without HA.

## 4. Triggerhappy: integrate or replace?

`triggerhappy` is a hotkey daemon: it opens input devices, matches `event name + value + command` lines from `/etc/triggerhappy/triggers.d/`, and runs the command for each event. On `pi5` the Debian unit runs as `nobody` with `--deviceglob /dev/input/event*` and no trigger files. While it runs, a second reader receives no events, so it is holding the devices exclusively in practice. Stopping `triggerhappy.service` made the keypad events visible to a plain evdev reader; the captured sequence was `KEY_KP1`, `KEY_KP2`, `KEY_KP3`, `KEY_KPENTER` on the keyboard interface.

Three integration options were evaluated:

1. **Drive the reader from triggerhappy triggers.** Add one trigger per key (`KEY_KP1 1 /usr/local/bin/keypad-key 1`, …, `KEY_KPENTER 1 /usr/local/bin/keypad-submit`). Each trigger spawns a process. The helper would append digits to a state file and publish the buffer on Enter. This keeps `triggerhappy`'s device discovery and hotplug for free, but it has significant drawbacks: one process per key press, a lock-protected state file on disk between key presses (so partial PIN digits are written to the untrusted Pi), no clean way to implement Backspace/Escape/clear without more triggers and more state, no LED feedback, and the helper would need access to the MQTT credential while running as `triggerhappy`'s user, which is `nobody` by default. Rejected.
2. **Keep triggerhappy for other hotkeys, scope it away from the keypad.** `thd` can tag devices with `th-cmd` and udev and restrict triggers to a tag, but its current unit opens every `event*` device with no exclusion pattern. Coexistence would require reworking the unit to use the socket and udev path and tag every non-keypad device, which is more moving parts than the keypad feature itself. Rejected for this host, but recorded as the path if the host later needs triggerhappy for something else.
3. **Replace triggerhappy on keypad hosts with a dedicated long-lived reader.** Mask `triggerhappy.service` and `triggerhappy.socket`, run a single Go process that finds the keypad by name/vendor and capability, grabs it exclusively, keeps the buffer in memory, publishes on Enter, and drives the LED. This is the decision. It is simpler, keeps partial PINs out of persistent storage, gives one process and one log stream, and makes the feedback loop possible.

Because no trigger files are configured today, masking `triggerhappy` loses no current functionality. If another hotkey is needed on the same host later, the correct move is to reintroduce `triggerhappy` with a scoped device and trigger configuration that excludes the keypad, or to run the keypad reader on a separate host; the reader is intentionally small enough to keep separate.

## 5. Reader implementation and deployment

The reader is a small Go service, deployed by a new Ansible role and `playbooks/services/keypad.yml`. It is a non-trivial host service (evdev parsing, MQTT, JSON, LED control, hotplug, systemd integration), so it follows the fleet language policy in [ADR 0005](0005-fleet-language-policy.md) and is written in Go. Python was considered because `python3-paho-mqtt` is convenient, but there is no ecosystem advantage strong enough to override the Go standard, and a static Go binary removes the Python runtime dependency.

- It is a single static binary, built with `CGO_ENABLED=0` for `linux/arm64` on `pi5` and `linux/arm` (`GOARM=7`) on the shop Pi if that host is still 32-bit. The playbook derives `GOARCH`/`GOARM` from `ansible_facts.architecture`, following `playbooks/services/mqtt-gpio-binary-sensor.yml`, and installs the binary with the existing `uhlig-it.simple_systemd_service` role.
- It matches the device by vendor/product (`062a:4101`) and the presence of the keypad key codes, not by `/dev/input/eventN`, because the receiver re-enumerates and the event number changes.
- It opens the device read/write, grabs it with `EVIOCGRAB`, and retries discovery every few seconds if the device is unplugged or the read fails. The systemd unit uses `Restart=always` as a second layer.
- It maps `KEY_KP0`…`KEY_KP9` and `KEY_0`…`KEY_9` to digits, `KEY_KPENTER`/`KEY_ENTER` to submit, `KEY_BACKSPACE` to delete one digit, and `KEY_ESC`/`KEY_DELETE` to clear. Other keys are ignored. It caps the in-memory buffer at a small maximum (for example 32 digits) and ignores further digits until Enter or clear.
- It publishes only the completed attempt, as JSON with `pin`, `device` and a mandatory `action`, QoS 1, not retained. It reads a configured action (default `disarm`) and does not interpret it; v1 configures `disarm` everywhere, and a future action is a config change rather than a protocol change. It never logs the PIN or the buffer length. It logs connection state, device discovery and message results.
- It connects **directly to `opus`** over Tailscale, not through the shop's local broker. The shop bridge is currently `# both 0`, and sending the keypad through it would give the attempt the same broad credential as the bridge. A direct connection also removes the bridge from the PIN path. The shop Pi already needs Tailscale or LAN reachability to `opus` for the bridge, so this adds no new network dependency. This is the accepted exception to the shop-broker rule; the trade-off is one more credential on the shop Pi. ADR 0004 owns whether the reader stays direct or moves behind the shop broker once the bridge allowlist exists.
- It runs as a dedicated `keypad` system user in the `input` group. The MQTT URL (including the keypad user's password) lives in a root-only environment file read by systemd; the process environment is the only place the reader sees it. [ADR 0004](0004-shop-bridge-topic-scope.md) is expected to scope the reader's credential to publish its keypad input and availability topics and read its result and alarm-state topics; the pi5 development reader needs `home/keypad/*` and `home/alarm/state` or a separate identity. That ACL is deliberately not done first (decision 2026-12-06); it ships with ADR 0004, and until then the credential is a normal broker credential.
- It is deployed to the `keypads` inventory group: `shop` runs the production reader, and `pi5` runs a development reader with `TOPIC_PREFIX=home`. There is no home alarm, so the `pi5` reader publishes attempts and availability but consumes no result or alarm-state messages. The role masks `triggerhappy` on every member.
- It subscribes to `<prefix>/alarm/state` and `<prefix>/keypad/result` for the LED: `werkstatt` on shop, `home` on pi5 where no such messages exist. The LED writer is best-effort and ignores errors; if the keypad does not honor LED writes, the rest of the reader is unaffected.

The reader lives in a new `github.com/uhlig-it/mqtt-keypad` repository, with its own CI and release binary. That keeps the reader testable and versioned like the other Go services and keeps the infrastructure repo free of application code. It does not get an ADR of its own; this section is its design record.

## 6. Invalid PIN and camera recording

Decision: handle keypad failures separately in the app, but do not change the Frigate profile in v1.

The current Frigate configuration has two profiles and only one is active at a time: `armed` enables detect and recording, `disarmed` turns detect, motion and recording off (the privacy floor). The alarm switches profiles with its state, so:

- While `armed_away`, `arming`, `pending` or `triggered`, the camera is already recording. An invalid PIN, and the person entering it, is captured by the existing recording path. No extra profile switch is needed.
- While `disarmed`, an invalid PIN does **not** switch the camera on. The privacy floor is intentional: a keypad fumble should not turn the workshop camera into a recorder. The keypad is inside the door and the camera sees it, so an attempt while disarmed is made by someone who is already inside; there is no outside tamper surface to watch. If a future disarmed action is added, the ignore-while-disarmed policy and the privacy floor must be revisited together, because a disarmed action is observable and changes what the keypad can reveal.
- A wrong PIN while `armed_away` does not trigger the alarm by itself. It is an audit event and a candidate notification. The door, PIR and camera triggers still decide whether the alarm fires.

Keypad failures are handled separately from the alarm state: the app keeps a failure counter and a lockout deadline for the keypad, independent of `pending`/`triggered`, and publishes a `keypad` audit event for each attempt. That is the "handle invalid PIN entry separately" part of the decision. The alarm state only changes on a correct PIN.

The v1 policy is therefore: audit every attempt; while armed, classify a wrong PIN as invalid, count failures, lock out after the configured thresholds, and send the notifications described in §2. While disarmed, the attempt is audited as `ignored` without comparison. The Frigate profile does not change.

Both recording questions are decided:

- **Keypad tamper while disarmed:** no watch profile. The keypad is inside, the camera is off by design, and the attempt is audited as `ignored` without comparison. Revisit only if the keypad moves outside.
- **Post-alarm recording grace:** no. A valid PIN while `triggered` disarms and stops recording immediately, as today. The trigger and the entry path are already recorded; capturing the person leaving is not a goal.

## 7. Deployment and rollout

The feature spans two repositories and is deliberately split so the app can be released independently.

1. `shop-alarm`: add `KEYPAD_ENABLED`, `KEYPAD_PIN` and the topic and lockout configuration, subscribe to the keypad topic when the keypad is enabled, add the verifier and result publishing, add `keypad` audit events and `source=keypad` transitions, and cover the state matrix with unit and engine tests. Release a new image.
2. `infrastructure`: update `roles/shop-alarm` to pass `KEYPAD_ENABLED` and `KEYPAD_PIN` from the vault, add the reader role and `playbooks/services/keypad.yml`, add the `keypads` inventory group with `pi5`, and add the keypad service to `playbooks/site.yml`.
3. Vault: add `vault_shop_alarm_pin` and a dedicated `keypad` entry in `mosquitto_users` (the full broker-user inventory and migration steps are in [`docs/mosquitto-users.md`](../mosquitto-users.md)). The broker's password file is regenerated by the existing `opus` machine play; the keypad play only asserts that the user exists, matching the `shop-alarm` pattern. Set `KEYPAD_ENABLED=true` only after both are in place; with the keypad enabled, the app refuses to start if the PIN is missing or shorter than six digits.
4. Test on `pi5`: verify the reader finds the device, publishes only on Enter, survives an unplug and replug, and drives the LED. With the alarm disarmed, verify the app returns `ignored` and does not run the disarm actors. With the alarm armed, test the 30-second flow with the real PIN and with a wrong PIN; observe `werkstatt/alarm/state`, `werkstatt/alarm/events` and the HA notification path.
5. Move the receiver to `shop`, add `shop` to the `keypads` group, run the keypad play, and repeat the test from inside the shop.
6. ADR 0004 then narrows the bridge and the keypad user's ACL. The keypad ACL is deliberately not done first (decision 2026-12-06); it ships with ADR 0004 so the bridge and the keypad user are reviewed together. The keypad path already bypasses the bridge, so the feature is not blocked on that work.

The PIN change procedure is: update the vault value, redeploy `playbooks/services/shop-alarm.yml`, and verify one successful and one failed attempt. The keypad reader needs no change because it never sees the PIN. Because the lockout is memory-only, the redeploy also clears any active lockout. That is the answer to the rotation question: rotation clears the lockout as a side effect of the memory-only design. If lockout ever becomes persistent, rotation must clear it explicitly.

## 8. Consequences

### Positive

- A local disarm path that works when Home Assistant is down.
- A dead reader is visible as a `keypad` attribute and a `keypad_offline` fault, and an offline keypad never blocks arming.
- The PIN stays on the trusted host; the reader on the untrusted Pi only forwards completed attempts.
- Wrong PINs are auditable, rate-limited and lock out; the alarm is not disarmed by a fumble.
- The existing 30-second entry delay is reused unchanged; no second timer or parallel state machine.
- The keypad coexists with HA, Siri and NFC as another front end; none of their behavior changes.
- The reader is a small static Go binary with no runtime dependency, delivered as a release binary from its own repository.
- The input is a generic keypad attempt with a mandatory `action`, so other disarmed-state uses can be added without touching the reader protocol or the topics.
- Keypad failures are tracked and audited separately from the alarm state, so repeated attempts are visible without changing the alarm semantics.

### Negative

- A `shop-alarm` change and release are required; the PIN feature is not deployable from infrastructure alone.
- A new host service, systemd unit, environment file, secret and inventory group are added.
- `triggerhappy` is masked on keypad hosts; if another hotkey is needed there later, it must be reintroduced with a scoped configuration.
- The LED feedback is best-effort and depends on the keypad honoring evdev LED writes.
- The lockout state is in memory in v1; a container restart or a PIN rotation clears it.
- Until ADR 0004 lands, the reader's MQTT credential is a normal broker credential, and a compromised shop Pi can still publish `DISARM` directly through the existing `# both 0` bridge. The direct connection is an accepted exception to the shop-broker rule until then.
- The PIN is a shared secret with no per-user identity; rotating it requires a redeploy.
- Invalid PINs while disarmed are intentionally not compared; the attempt is audited only as `ignored`. There is no video and no correctness signal while the alarm is off; that is the privacy floor, not an oversight.
- The rule that the keypad reveals nothing while disarmed cannot survive a future disarmed action: the action itself reveals a correct PIN, so future actions need rate limits and uniform failure results.
- The keypad battery and the RF link cannot be monitored over USB; `keypad_offline` covers the reader process and the USB receiver, not a dead keypad or a lost wireless link.
- The keypad is inside the door. If the keypad and HA are both unavailable, there is still no local disarm path; the outside NFC tag also needs HA.
- A future multi-purpose setup needs a PIN-to-action map and a selection UX (state-only, separate PINs, or a keypad prefix), which is more configuration and more test surface.

### Risks

- The keypad is wireless and battery-powered, and the `062a:4101` receiver does not report the keypad's battery. A descriptor reported for this VID/PID presents a standard HID keyboard plus an undocumented vendor collection (`f1f2:f1f2`); it has no HID Battery Strength usage, the same VID/PID shows no percentage in Windows, and no open-source reader gets a level from these MosArt receivers. A dead battery or a lost RF link is therefore invisible while the receiver still enumerates; `keypad_offline` only proves the reader process and the USB receiver are alive. Keep the keypad's own low-battery indicator visible if it has one; a pre-arm keypress test is the only reliable check and is not part of v1. Before relying on the reader, confirm the descriptor has no Battery Strength usage (0x06:0x20) and that no `/sys/class/power_supply/hid-*` device appears (`sudo usbhid-dump -d 062a:4101 -e descriptor`); if either shows up, this conclusion can be revisited.
- The receiver re-enumerates and the event number changes; matching by name/vendor and capability is essential, and the reader must handle device disappearance gracefully.
- A wrong PIN while `pending` uses up the 30-second window; this is intended, but it means a panicking user can trigger the alarm with typos. The LED blink and the lockout policy are the mitigations.
- The shop Pi's bridge and broker remain broad until ADR 0004; the PIN is a functional local override, not yet a hard security boundary against a compromised Pi.
- A dedicated Go reader is another binary to build, version and deploy; the new repository needs the same tests and release discipline as the other fleet services.

## 9. Alternatives considered (summary)

| Alternative | Why rejected |
|---|---|
| HA validates the PIN | Local override would depend on HA; weaker audit and lockout; generic `DISARM` in the app's audit. |
| Separate PIN-gate service on opus | Duplicates the app's disarm authority and adds another service and credential to deploy and monitor. |
| PIN on the Pi | Puts the secret on the untrusted host; a compromised Pi learns it. |
| Reader through the shop broker | Keeps the single-egress rule, but the current `# both 0` bridge gives the attempt the bridge's broad credential, so it is no safer today. ADR 0004 can revisit once the bridge allowlist and the keypad ACL exist. |
| Triggerhappy triggers plus a state file | One process per key, partial PIN on disk, no clean clear/backspace or LED feedback, credential exposure to `nobody`. |
| ESPHome keypad node | Adds firmware, a Wi-Fi dependency and a second input path; the USB keypad already exists and the Pi is at the door. |
| HA MQTT panel `code` feature | Puts the PIN in HA, leaves the raw command topic usable, and still depends on HA. |
| Keypad arms as well as disarms | Not needed in v1; the inside NFC tag already arms, and arming from the keypad adds a second verb and more state handling. The generic input and policy seam reserve this for later. |
| Hard-code the reader to `DISARM` | Forecloses the reserved use of the keypad for other purposes while disarmed and couples the Pi-side reader to alarm semantics. The reader labels the action but does not decide it. |
| Shell script reader | The reader is well over 100 lines and needs binary evdev parsing, MQTT, JSON, LED control and hotplug; shell is the wrong tool under [ADR 0005](0005-fleet-language-policy.md). |
| Python reader | Convenient via `python3-paho-mqtt`, but there is no ecosystem advantage strong enough to override the Go standard for a non-trivial host service. |

## 10. Open questions

Resolved by [ADR 0006](0006-keypad-commands-while-disarmed.md): the disarmed-state actions use the `*`/channel command grammar without a PIN, and the device mapping lives in `mqtt-router`.

1. **Other purposes while disarmed:** which actions should the keypad drive when the alarm is off, and how does the user select one? The options are the same PIN with a state-dependent meaning, a separate PIN per action, or a prefix/mode key. The transport reserves a mandatory `action` field; the selection UX and the PIN-to-action map are undecided.
2. **Ownership of disarmed actions:** a future disarmed action will likely live in `shop-alarm` (same trust boundary and audit) rather than Home Assistant. Confirm when the first one is designed.

Everything else in the earlier draft is now decided. The following are future work, not v1 blockers:

- **Arming from the keypad:** wanted, but later. A `PIN + *` or a second action in the same envelope. The `action` field and the policy seam are ready; v1 accepts only `disarm`.
- **Metrics:** `werkstatt_keypad_attempts_total{result}`, `werkstatt_keypad_available` and `werkstatt_alarm_transitions_total{to,source}` are exported, and audit events are logged to stdout. Lockout counters and a dashboard panel remain a later addition; the audit events already carry `result`, `state` and `failures`.
- **PIN-to-action map:** one secret per action and one audit label per action, replacing the single `KEYPAD_PIN`.
- **Battery:** only if the hardware ever reports a level (see §8 Risks).

## 11. References

- [ADR 0004: Scope the shop MQTT bridge and broker ACLs](0004-shop-bridge-topic-scope.md)
- [ADR 0005: Fleet language policy for host services](0005-fleet-language-policy.md)
- [shop-alarm state machine diagram](https://github.com/uhlig-it/shop-alarm/blob/main/README.md#state-machine)
- [shop-alarm state machine implementation](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/state.go)
- [HaloBattery issue #623: 062a:4101 reports no battery level](https://github.com/HeyOkay/HaloBattery/issues/623)
- [Linux kernel HID battery strength](https://cateee.net/lkddb/web-lkddb/HID_BATTERY_STRENGTH.html)
- [Shop-alarm README](https://github.com/uhlig-it/shop-alarm/blob/main/README.md)
- [Shop-alarm runbook](https://github.com/uhlig-it/shop-alarm/blob/main/docs/runbook.md)
- [Siri and NFC front ends](https://github.com/uhlig-it/shop-alarm/blob/main/docs/siri-and-nfc.md)
- [Frigate profiles](../../roles/frigate/templates/config.yml.j2)
