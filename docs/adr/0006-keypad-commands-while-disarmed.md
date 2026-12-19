# ADR 0006: Keypad commands without a PIN while disarmed

- **Status:** Accepted — implemented and verified in the shop on 2026-12-13; see the [verification checklist](../shop-keypad-verification.typ) and commit `c6a29bb`.
- **Date:** 2026-12-11
- **Decision owners:** Steffen Uhlig
- **Resolves:** ADR 0003 open questions 1 and 2 and the "Arming from the keypad" future-work item; the keypad selection UX, the disarmed-action policy, and the split of the device mapping to `mqtt-router`.
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [ADR 0004](0004-shop-bridge-topic-scope.md), [ADR 0005](0005-fleet-language-policy.md), [shop-alarm keypad policy](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/keypad.go), [shop-alarm state machine](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/state.go), [shop-alarm engine](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/engine.go), [mqtt-router](https://github.com/uhlig-it/mqtt-router), [`playbooks/services/mqtt-router.yml`](../../playbooks/services/mqtt-router.yml), [`playbooks/services/files/mqtt-router.yml`](../../playbooks/services/files/mqtt-router.yml), [`roles/mqtt-keypad`](../../roles/mqtt-keypad), [`roles/shop-alarm`](../../roles/shop-alarm), [`playbooks/services/keypad.yml`](../../playbooks/services/keypad.yml), [mqtt-keypad](https://github.com/uhlig-it/mqtt-keypad), [HA package](https://github.com/uhlig-it/shop-alarm/blob/main/ha/shop_alarm.yaml.j2)

## 1. Context

ADR 0003 introduced the keypad as a local disarm front end. Its v1 policy is deliberately narrow: the only accepted action is `disarm`, a PIN is required, and any attempt while the alarm is disarmed is `ignored` without a comparison so the keypad cannot become a PIN oracle while the shop is open. ADR 0003 reserved arming and other disarmed-state actions as future work.

The reasons those actions were deferred are now clear:

- The inside NFC tag already arms, but it needs Home Assistant. The keypad reader connects directly to `opus`, so keypad arming is the local arm path that keeps working when HA is down, matching why the keypad exists for disarm.
- The input envelope already carries a mandatory `action` and is explicitly designed for more verbs. The reader labels the action and does not interpret it; `shop-alarm` owns the policy. The missing pieces are the reader's action selection and the app's policy.
- `mqtt-router` already owns the mapping from logical command topics (`werkstatt/licht/hinten/cmnd`, `werkstatt/radio/cmnd`, `werkstatt/strom/cmnd`) to physical devices. The shop device channel table belongs there, not in the alarm. `shop-alarm` should stay focused on the alarm state machine, the trust boundary, the audit stream and the keypad result.
- A keypad on an untrusted Pi has one secret worth protecting: the disarm PIN. Arming and shop conveniences are low-privilege actions. Requiring a PIN for them would not protect access; it would create a second secret compared while disarmed, which is exactly the oracle ADR 0003 warns about.

The keypad is inside the door, within view of the workshop camera. The decision owner is alone in the workshop most of the time; visitors rarely touch anything; the keypad is not easily reachable for children, who are supervised because of the general dangers of a woodworking shop. The risk of an unauthenticated arm command is accepted on that basis. There is no PIR in the workshop; the shop alarm's arming preconditions are a known door state and Frigate online, not occupancy detection.

## 2. Decision

Use three layers with one responsibility each:

- **`mqtt-keypad`** encodes the keypad input grammar and publishes one completed attempt. It never decides whether the digits are a disarm PIN, an arm command or a channel command.
- **`shop-alarm`** owns the alarm policy: the disarm PIN, the `*0` arm path, the state gate, the audit event and the keypad result. It forwards accepted channel commands to `mqtt-router`.
- **`mqtt-router`** owns the channel-to-device table. It maps the channel command payload to the existing logical actor topics and has no alarm state, no audit and no keypad result.

### Input modes

| Input | Meaning | PIN | Accepted while |
|---|---|---|---|
| `digits` + `Enter` | disarm attempt | yes | `arming`, `armed_away`, `pending`, `triggered` |
| `*0` + `Enter` | arm | no | `disarmed` |
| `<channel><sign>` + `Enter` (for example `3-`, `2+`) | channel command | no | `disarmed` |
| anything else | `invalid` or `ignored` | – | – |

The channel scheme is `2` radio and `3` power, with `+` for on and `-` for off; channel `1` was removed on 2026-12-12 (see the update below) and stays reserved. The radio is the exception: the SwitchBot has only a toggle, so `2+` and `2-` both toggle it, and a second press reaches the desired state. The keypad entry is `*`, then `0`, then `Enter` for arm; or the channel digits, then `+`/`-`, then `Enter` for a channel command. The plain digit sequence + `Enter` remains the disarm attempt.

The reader publishes a generic command label with an empty PIN:

```json
{"pin":"","device":"shop","action":"cmd:0"}
{"pin":"","device":"shop","action":"cmd:3-"}
```

The reader knows only the input grammar. It does not know that `cmd:0` means arm or that `cmd:3-` means power off. `shop-alarm` maps `cmd:0` to the arm path and forwards `cmd:<channel><sign>` to `mqtt-router`; the router maps the channel to the device.

### Channel table

| Input | Channel | Effect | Mapping owner |
|---|---|---|---|
| `*0` | arm | `werkstatt/alarm/cmnd` `ARM_AWAY` through the existing `Core.arm` path | `shop-alarm` |
| `2+` | radio on | `werkstatt/radio/cmnd` `on`; the SwitchBot only toggles | `mqtt-router` |
| `2-` | radio off | `werkstatt/radio/cmnd` `off`; the SwitchBot only toggles | `mqtt-router` |
| `3+` | power on | `werkstatt/strom/cmnd` `on` | `mqtt-router` |
| `3-` | power off | `werkstatt/strom/cmnd` `off` | `mqtt-router` |
| other | invalid | audited, no effect | – |

`mqtt-router` gets a new route on `werkstatt/keypad/channel`:

```yaml
werkstatt/keypad/channel:
  "2+":
    - werkstatt/radio/cmnd: { message: "on" }
  "2-":
    - werkstatt/radio/cmnd: { message: "off" }
  "3+":
    - werkstatt/strom/cmnd: { message: "on" }
  "3-":
    - werkstatt/strom/cmnd: { message: "off" }
```

The existing routes then translate the logical topics to the SwitchBot and gosund strip. `werkstatt/strom/cmnd` already covers `on`/`off`; `werkstatt/radio/cmnd` currently has only `on`. The SwitchBot has no separate off, so add `off` as a second alias for the same toggle, or map both keypad payloads to the existing `on` route. Both `2+` and `2-` therefore toggle the radio; the label's an/aus is an intent, and a second press reaches the desired state. The user accepts this. Quote the `2+`/`2-` keys and the `on`/`off` messages, as the router README warns about YAML booleans.

### Update 2026-12-12: channel `1` removed

The workshop lights are powered by the gosund strip, not by the light servo: `werkstatt/strom/cmnd` is the switch that actually turns them on. The servo behind `werkstatt/licht/hinten/cmnd` has been offline since 2026-12-05 and is not expected back, so channel `1` had no actuator of its own. In practice `1+` was accepted and routed into nothing, while `1-` reached the dead servo and cut power only later and indirectly, through the existing `werkstatt/licht/hinten/state off` → `werkstatt/strom/cmnd off` route and Home Assistant's state handling.

Channel `1` is therefore removed from the router table and from the `shop-alarm` allowlist. `2` stays radio and `3` stays power; the numbering is kept so the printed label and the tests only lose two lines. `1<sign>` now returns `invalid`. `1` stays reserved: if a light actuator comes back, `1+`/`1-` return without disturbing radio or power.

Arm and disarm are unaffected: `shop-alarm` publishes the light and power topics itself on those transitions, so `*0` still cuts power. The cost is that the alarm's triggered flash (`werkstatt/licht/hinten/cmnd` on/off) is invisible while no light actuator exists; ADR 0007 keeps the strobe on blink1 and leaves the strip off.

### Keypad label

A printed reminder is glued to the back of the keypad: 5 × 9 cm, portrait, produced with Typst. It lists the valid entries in German. The word `PIN` is a placeholder for the user's secret; the actual PIN is never printed or stored on the label. The label is a convenience, not a second source of truth; keep it in step with the channel table and the router routes.

The label text:

- `PIN` `Enter` → Alarm entschärfen
- `*0` `Enter` → Alarm scharfstellen
- `2+` `Enter` → Radio an
- `2-` `Enter` → Radio aus
- `3+` `Enter` → Strom an
- `3-` `Enter` → Strom aus

Footer: `2–3 und *0 nur bei entschärftem Alarm.` and `Radio: 2+/2- = Umschalten.` The second line makes the toggle explicit; the an/aus rows remain the intent.

The Typst source is `label.typ` in the `mqtt-keypad` repository; `label-a4.typ` places the same artwork on an A4 sheet with a dashed cutline and a 50 mm scale check. Render it to PDF and print at 100% scale, without "fit to page", then cut along the line. Fix it to the back of the keypad without covering the battery compartment or any pairing button, and check the orientation before gluing.

### State matrix

| Alarm state | Attempt | Result |
|---|---|---|
| `disarmed` | `*0` | `ok` (arming) or `blocked` (precondition failed) |
| `disarmed` | `<channel><sign>` | `ok` (accepted and forwarded) or `invalid` (unknown channel) |
| `arming`, `armed_away`, `pending`, `triggered` | `*0` or `<channel><sign>` | `ignored`; no forward, no PIN comparison |
| `disarmed` | `disarm` | `ignored`; no comparison (unchanged from v1) |
| any armed state | `disarm`, correct PIN | `ok`, `DISARM` |
| any armed state | `disarm`, wrong PIN | `denied`; failure count increments |
| any armed state | `disarm`, locked out | `locked`; no comparison |
| any state | unknown action | `invalid`; no comparison |

The disarm PIN is the only secret, and it is compared only while the alarm is armed. While disarmed, no PIN is compared at all.

### Result, audit and feedback

Add one result value, `blocked`, for `*0` when the arm preconditions fail (Frigate offline or door state unknown; `arm()` also checks any configured PIR topics, but the shop has none). `denied` and `locked` remain disarm-only, so the LED and the audit can distinguish "wrong code" from "accepted action, not now."

For a channel command, `ok` means "accepted and forwarded to `mqtt-router`", not "the physical device acted." The router may be down, or its route table may not have the channel; the router's own log and its dead-letter topic show the physical outcome. The keypad result is deliberately only the alarm's acceptance signal.

Every attempt still produces one `werkstatt/alarm/events` record with `type: "keypad"`. For a channel command the record carries the raw `cmd:<channel><sign>`, the `result`, the alarm `state` and the `device`; `failures` is meaningful only for disarm. The alarm audit therefore names the command, not the device; the router log names the device route. If a human-readable alarm audit label is required later, add a small label map to `shop-alarm` or have the router publish feedback, but the chosen split keeps the device table out of the alarm.

A successful keypad arm also produces the normal `transition` event with `source: "keypad"`, and a blocked arm produces the existing `arm_failed` event and `preconditions` fault. A channel command produces no transition event.

The reader subscribes to `keypad/result` for the LED. Add a `blocked` pattern (for example four slow pulses). Add a short blink for `ignored` (recommended): a PIN typo with `+`/`-` while armed is treated as an ignored channel command, not a failed PIN attempt, and would otherwise be silent. The alarm state LED behaviour is unchanged: blink while `arming` or `pending`, solid on `ok`, quick pulses on `denied`/`locked`.

### Reader behaviour

- `*` is accepted only when the digit buffer is empty. If a PIN is already being typed, `*` is ignored so a typo cannot wipe the PIN.
- `*` + `0` + `Enter` publishes `cmd:0`. Other `*` combinations are not defined in v1; the reader ignores them.
- A `+` or `-` after one or more digits marks a channel command. The digits are the channel; the first sign wins, and further keys before Enter are ignored. `Enter` publishes `cmd:<digits><sign>`, for example `cmd:1-`, then resets.
- A plain digit sequence + `Enter` publishes the normal disarm attempt.
- `+` or `-` with no channel digits is ignored.
- `Esc`/`Delete` clears both the PIN buffer and the command selection.
- `Backspace` in a command clears the command and returns to PIN mode; in PIN mode it deletes the last digit.
- The reader never logs the PIN or the buffer. The channel command and the `*0` command are not secret and may be logged with the message result.

### `shop-alarm` changes

- `internal/config`: keep `KEYPAD_PIN` as the disarm PIN; no new secret is required. Add a non-secret channel allowlist (`2,3`) so an unknown channel returns `invalid` instead of being forwarded to the router's dead-letter topic.
- `internal/alarm/keypad.go`: dispatch the command actions before the `disarm` path:
  - `cmd:0` calls the arm path and returns `ok`, `blocked` or `ignored`.
  - `cmd:<channel><sign>` validates the sign and the channel allowlist, gates on `state == disarmed`, publishes the raw `<channel><sign>` to `werkstatt/keypad/channel`, and returns `ok`; an unknown channel or malformed command returns `invalid`.
  - Everything else returns `invalid`.
  - No PIN comparison and no failure count for commands. Pass the raw action to `KeypadResult`.
- `internal/alarm/state.go`: give `arm()` a source argument and an outcome so the keypad can distinguish started, refused-state and refused-preconditions. `Command` passes `"command"`; `Keypad` passes `"keypad"`. Emit `source: "keypad"` on the `arming` transition and in the `arm_failed` details. `ack()` and `rearm()` are unchanged and stay out of the keypad command table.
- `internal/alarm`: reset the keypad failure counter and lockout when the alarm enters `disarmed` via any front end, not only on a successful keypad match. A failed disarm before a no-PIN arm must not leave a stale lockout that blocks the emergency disarm after arming.
- `internal/alarm/engine.go`: publish `werkstatt/keypad/channel` at QoS 0, not retained, only from the accepted-command path. The topic is new; the reader never publishes it, and `mqtt-router` must not subscribe to `keypad/input` directly.
- Tests: extend the state-matrix tests for `cmd:0`, each channel and state, the `blocked` arm path, the allowlist, the no-PIN invariant, the forward-only-while-disarmed rule and the lockout reset on disarm.
- README and runbook: document the input grammar, the `cmd:<...>` contract, the `blocked` result, the channel allowlist and the split with `mqtt-router`.

### `mqtt-keypad` changes

- Add `KEY_KPASTERISK` (55), `KEY_KPPLUS` (78) and `KEY_KPMINUS` (74) to the keymap, alongside the existing digits, Enter, Backspace and Esc/Delete.
- Add the command grammar: `*` + `0` for arm; digits + `+`/`-` for a channel; Enter submits; first sign wins; `*` only when the buffer is empty.
- Publish the completed command as `{"pin":"","device":"…","action":"cmd:0"}` or `{"pin":"","device":"…","action":"cmd:3-"}`; keep QoS 1, not retained, one publish per attempt.
- Add the `blocked` LED pattern and the optional `ignored` blink.
- Keep `KEYPAD_ACTION` as the default for plain PIN attempts (`disarm`); the command mode does not need an action table.
- Tests: key mapping, `*0`, channel sign handling, first-sign-wins, empty Enter, Backspace/Esc behavior, and the unchanged plain-PIN disarm path.

### Infrastructure and Home Assistant

- `playbooks/services/files/mqtt-router.yml`: add the `werkstatt/keypad/channel` route shown above. Add `off` to the existing `werkstatt/radio/cmnd` route as an alias for the SwitchBot's toggle; the device has no separate off, so both `2+` and `2-` toggle. The existing power route covers `3+`/`3-`.
- The router is on `opus`, as is `shop-alarm`; the new `keypad/channel` hop is local and does not cross the shop bridge. The existing actor routes already cross the bridge or reach the shop devices; the new hop does not add a bridge topic.
- No new vault secret. `roles/shop-alarm` continues to pass `KEYPAD_PIN`; add the non-secret channel allowlist only if it is made configurable. `roles/mqtt-keypad` needs no new secret.
- The HA package's keypad notifications are disarm-oriented; a channel command does not produce `denied` or `locked`. If the denied/locked messages include `details.action`, they will normally show `disarm`; the keypad-arm routine push (`transition` to `arming` with `source=keypad`) is still recommended so an unexpected arm is visible. The `arming_door_open` and `Arming refused` pushes cover the arm failure cases.
- ADR 0004 owns the bridge scope and the ACLs. Under the target ACLs, `shop-alarm` needs write `werkstatt/keypad/channel`, `mqtt-router` needs read it, and the `keypad` user does not. Today, and until ADR 0004 narrows the bridge, anyone who can publish `werkstatt/alarm/cmnd` can already arm; the keypad input is another low-privilege route to the same verb. The PIN-gated disarm path is unchanged.
- The router's dead-letter topic is the diagnostic path for a payload that reaches the router without a route; confirm the deployed topic (the binary default is `dead-letters`, while the README's development example uses `werkstatt/dead_letters`). The channel allowlist in `shop-alarm` should prevent normal invalid input from reaching it; a dead letter indicates the allowlist and the router table have diverged.

## 3. Why this is the right security model

The security boundary should follow privilege, not the keypad:

- **Disarm grants access.** It is the only action that turns the shop's protection off, so it is the only action with a secret. The PIN is compared only while the alarm is armed, where the existing lockout also lives.
- **Arm and shop conveniences grant no access.** Arming protects the shop; it does not open anything. Lights, radio and power are conveniences. Requiring a PIN for them would not protect access; it would create a disarmed-state comparison that an attacker can observe. The no-PIN design removes that oracle entirely: while the shop is open, there is no PIN to guess.
- **`shop-alarm` is the single gate.** It receives every keypad attempt, applies the state gate, writes the audit event and sends the result. `mqtt-router` is a mapping layer, not a second policy owner; it must not subscribe to `keypad/input` directly. The only publisher of `keypad/channel` is `shop-alarm`, and only while `disarmed`. Until ADR 0004 narrows the bridge, this is a design invariant, not an enforced one: a compromised shop Pi can publish `keypad/channel` or the actor topics directly, just as it can publish `ARM_AWAY` today. The PIN-gated disarm path remains the security boundary.
- **The no-PIN surface is state-gated.** Commands are accepted only while `disarmed`; while armed they are `ignored`. They cannot be used to turn off lights, cut power or otherwise assist a burglary when the alarm is on.
- **The residual risk is nuisance and safety, not access.** An unauthenticated `*0` can arm the shop, which cuts the light and power and switches the camera on. The decision owner accepts this risk: the workshop is usually empty of others, visitors do not touch the keypad, and children are not able to reach it and are supervised. There is no PIR in the workshop, so arming is not blocked by recent motion. The only preconditions are a known door state and Frigate online; neither detects a person who is already inside. The accepted-risk basis above is therefore the main guard, and a keypad-arm notification makes an unexpected arm visible.
- **The split audit is deliberate.** `shop-alarm` records the keypad attempt and its acceptance; `mqtt-router` records the physical route. The alarm does not learn the device table, which is the point of using the router. If semantic labels are needed in the alarm audit later, that is a small add-on, not a reason to duplicate the table now.
- **The no-PIN path is not a new network capability.** The raw `ARM_AWAY` and actor command topics already exist. The keypad input is another low-privilege route to the same verbs. The bridge and ACL work in ADR 0004 remains the place to narrow who can publish them.

The reader still sees the entered disarm PIN; that is inherent to a keypad on the untrusted shop Pi and is unchanged from ADR 0003. The configured PIN is not stored there, and the reader never logs the buffer.

## 4. Consequences

### Positive

- The keypad gains a local arm path that works when Home Assistant is down, closing the same gap ADR 0003 closed for disarm.
- The disarm PIN is never compared while the alarm is disarmed, so the keypad cannot be used to brute-force it while the shop is open.
- `shop-alarm` stays free of the shop device table. `mqtt-router` already owns the physical mapping, so adding or renumbering a channel is a route-file change plus the short allowlist.
- The state gate, audit and result stay in one place; the router remains a generic mapper.
- There is still exactly one secret. No arm code and no per-action codes are added to the vault or the app.
- The reader stays dumb: it knows the input grammar, not the action table.
- The `*0` + Enter and `<channel><sign>` + Enter sequences are deliberate, and the result/audit stream makes every attempt visible.
- The printed label gives a local reminder of the commands without putting the PIN on the device.

### Negative

- A new `keypad/channel` topic and an extra local hop are added. The router is now on the path for channel commands; if it is down, the command is lost even though the keypad result says `ok`.
- `ok` means "accepted and forwarded", not "the light is on" or "the radio is off". The router log and the dead-letter topic are the physical confirmation.
- The alarm audit names `cmd:3-`, not `power_off`. A human reading the alarm audit must know the channel table; the router log has the physical label.
- The channel allowlist in `shop-alarm` and the route table in `mqtt-router` must stay in sync. A divergence shows up as an `invalid` result or a dead letter, not as a broken state machine.
- A new `blocked` result, the command grammar and the reader's `*`/`+`/`-` handling add code and test surface to both repos.
- `shop-alarm` must distinguish an arm outcome for the keypad; `arm()` currently has no source or return value, so the state machine needs a small refactor.
- The keypad remains a shared secret for disarm, with no per-user identity. The command mode has no identity at all; that is the point, but it also means the audit can only say which device and command, not who.
- A PIN typo with `+`/`-` while armed is treated as an ignored channel command, not a failed PIN attempt: it produces no `denied` result and no failure count. That is safe, because the command cannot act while armed, but it is a UX ambiguity. The recommended `ignored` LED blink and `Esc` clear it; the `*3-` form in §5 removes the ambiguity at the cost of one keypress.
- The printed label is another copy of the command table. It must be updated when the channel table, the router routes or the shop-alarm allowlist change.

### Risks

- There is no PIR in the workshop, so arming cannot detect a person who is already inside. `*0` can cut the light and power while someone is working. The accepted-risk basis (usually alone, visitors do not touch the keypad, children are supervised) and the keypad-arm notification are the guards; a deliberate `*0` `Enter` sequence and a visual check before arming are the operational guard.
- An unauthenticated arm turns the camera on while the shop is disarmed. That is the intended armed profile, not a privacy regression, but it is an effect of the no-PIN command.
- The `blocked` result depends on `arm()` reporting why it refused; if the outcome mapping is wrong, the LED and audit diverge from the actual state.
- A stale keypad lockout from an earlier armed episode could block the emergency disarm after a no-PIN arm; the lockout reset on `disarmed` is required, not optional.
- `3-` cuts power to whatever is on the gosund strip, including the workshop lights. The arm sequence already does this, so the shop Pi is presumably not on that strip, but verify the load before using `3-` as a manual command.
- The SwitchBot has no separate off; it toggles. Both `2+` and `2-` send the toggle, so a command can leave the radio in the opposite state. The user accepts this: pressing again reaches the desired state. Do not document `2-` as a guaranteed off.
- The router is on the critical path for channel commands. Its availability should be watched like the other opus services; a dead router means the keypad's channel commands are accepted but not acted on.
- The channel allowlist and the router route table can diverge. The dead-letter topic is the diagnostic; keep both in the same documentation.
- ADR 0004 remains open; until the bridge and keypad ACL are narrowed, a compromised shop Pi can publish the disarm command, the channel command or the actor topics directly. This ADR does not change that; the PIN-gated disarm path remains the security boundary.
- The label can drift from the router table. Treat a command-table change as a label change too, and check the printed label after any reprint.

## 5. Alternatives considered

| Alternative | Why rejected |
|---|---|
| Keep the device table in `shop-alarm` (the previous draft of this ADR) | Duplicates the mapping role `mqtt-router` already owns and keeps shop-specific device knowledge in the alarm. The chosen split gives the device table to the router and keeps only the alarm policy in `shop-alarm`. |
| `mqtt-router` subscribes directly to `keypad/input` | The router would act on commands while the alarm is armed, bypassing the state gate, the audit event and the keypad result. The router is not alarm-aware by design. |
| `mqtt-router` subscribes to `alarm/state` and gates the channel commands itself | Makes the generic router alarm-aware, adds a second policy owner and still cannot produce the alarm audit or the keypad result. The gate belongs in `shop-alarm`. |
| Route `*0` through the router to `alarm/cmnd` | Bypasses the keypad policy and loses the `blocked` result, the `source=keypad` transition and the keypad audit event. The arm verb stays in `shop-alarm`. |
| `*2+`, `*3-`, … for every command | A uniform `*` prefix removes the PIN-typo ambiguity and makes the grammar consistent. It costs one keypress per channel command. The chosen table uses the `+`/`-` marker without `*` for the shorter entry; the `*` form remains the unambiguous alternative if the UX matters more than the keypress. |
| Semantic action names in the router (`power_off`) instead of channel codes (`3-`) | The channel codes are compact and map directly to the keypad labels; the router table translates them. Semantic names would add a second vocabulary without removing the router table. |
| Let the reader map digits to actions | Puts policy on the untrusted Pi and forecloses changing the channel table without a reader redeploy. The reader should encode the input, not decide the action. |
| Put `ACK`/`REARM` in the no-PIN table | They affect an active alarm. Keep them PIN-protected via HA/Siri, or design a separate PIN-protected command mode later. |
| A general macro pad with arbitrary topic/payload per digit | Turns the keypad into a second router with no state gate or audit. Use the named channel routes. |

## 6. Follow-up work

1. Add the `werkstatt/keypad/channel` routes to `playbooks/services/files/mqtt-router.yml`; add `off` to `werkstatt/radio/cmnd` as an alias for the SwitchBot's toggle (the device has no separate off); verify the light/power coupling and the `3-` load before enabling the power channels.
2. Implement `shop-alarm`: `cmd:0`, the channel allowlist and gate, the `keypad/channel` publish, `blocked`, `arm()` outcome/source, lockout reset on disarm, tests, README/runbook.
3. Implement `mqtt-keypad`: `*`, `+` and `-` keys, the command grammar, empty-PIN publish, `blocked` LED, tests.
4. Add the HA notification action label and, if wanted, the keypad-arm routine push.
5. Create and render `label.typ` in the `mqtt-keypad` repository; print at 100% on 5 × 9 cm and fix it to the back of the keypad without covering the battery compartment or pairing button.
6. Deploy to `pi5` first with `TOPIC_PREFIX=home` (publish-only), then to `shop`; verify a plain PIN still disarms, `*0` arms, a blocked arm reports `blocked`, each channel works only while disarmed, an unknown channel reports `invalid`, and the router dead-letters a route-table gap.
7. Update ADR 0003's open questions to point at this ADR, record the channel table in the router route file and the shop-alarm README, and record the input grammar in the mqtt-keypad README.

## 7. References

- [ADR 0003: Keypad PIN entry for the workshop alarm](0003-keypad-pin-entry.md)
- [ADR 0004: Scope the shop MQTT bridge and add broker ACLs](0004-shop-bridge-topic-scope.md)
- [ADR 0005: Fleet language policy for host services](0005-fleet-language-policy.md)
- [`shop-alarm` keypad policy](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/keypad.go)
- [`shop-alarm` state machine](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/state.go)
- [`shop-alarm` engine and arm sequence](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/engine.go)
- [`mqtt-router`](https://github.com/uhlig-it/mqtt-router)
- [`playbooks/services/mqtt-router.yml`](../../playbooks/services/mqtt-router.yml) and [`playbooks/services/files/mqtt-router.yml`](../../playbooks/services/files/mqtt-router.yml)
- [`mqtt-keypad` reader](https://github.com/uhlig-it/mqtt-keypad)
- [`roles/mqtt-keypad`](../../roles/mqtt-keypad), [`roles/shop-alarm`](../../roles/shop-alarm), [`playbooks/services/keypad.yml`](../../playbooks/services/keypad.yml)
- [Home Assistant package](https://github.com/uhlig-it/shop-alarm/blob/main/ha/shop_alarm.yaml.j2)
- Linux input event codes (`KEY_KPASTERISK`, `KEY_KPPLUS`, `KEY_KPMINUS`): <https://github.com/torvalds/linux/blob/master/include/uapi/linux/input-event-codes.h>
- [Typst](https://typst.app) and [`label.typ`](https://github.com/uhlig-it/mqtt-keypad/blob/main/label.typ)
