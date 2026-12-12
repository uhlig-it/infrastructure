# ADR 0007: Triggered strobe is blink1 only

- **Status:** Accepted — implemented in code; on-hardware verification pending
- **Date:** 2026-12-12
- **Decision owners:** Steffen Uhlig
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [ADR 0006](0006-keypad-commands-while-disarmed.md), [shop-alarm engine](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/engine.go), [shop-alarm runbook](https://github.com/uhlig-it/shop-alarm/blob/main/docs/runbook.md)

## 1. Context

While `triggered`, `shop-alarm` strobed two things every `FLASH_INTERVAL` (2 s): the blink(1) on the shop Pi and the room light through `werkstatt/licht/hinten/cmnd`.

The room light half has been silent since the light servo went offline on 2026-12-05. The workshop lights are switched by the gosund strip, not by that servo, which is also why ADR 0006 dropped the keypad's light channel. The obvious replacement is the Feinstaub's red LED (`cmnd/feinstaub/led/red`, already driven by the door route), but the Feinstaub hangs on the gosund strip, and arming switches that strip off. Reaching that LED means powering the workshop at trigger, which energizes the lights and any tool left switched on.

blink1 is already the shop-side indicator: the stick is USB-attached to the shop Pi and powered by it, so it keeps working while the gosund strip is off. Its commands come from `shop-alarm` on `opus` and reach it over the shop↔opus MQTT bridge.

A first draft of this ADR did exactly that: it powered the strip when the strobe started and fanned the strobe out to blink1 and the Feinstaub LED through a new `werkstatt/strobe/cmnd`. The decision owner rejected it: the workshop must not be powered just to strobe.

## 2. Decision

- While `triggered`, `shop-alarm` publishes blink1 red/black every `FLASH_INTERVAL` and nothing else. `ACK` publishes black and stops the ticker.
- A trigger does not power the gosund strip.
- There is no `strobe/cmnd` topic and no router mapping for the strobe. blink1 is published directly, like the arm/disarm colours.
- The room light stays out of the strobe. `LightTopic` remains in `ArmSequence`/`DisarmSequence` but is a no-op until an actuator exists.

## 3. Why

- blink1 is USB-powered from the shop Pi and works whatever the shop power state is, including while the gosund strip is off. It already sits in the shop, so the trigger still has a local, visible indicator without energizing anything.
- Powering the strip to reach a second indicator is a safety regression: any tool left switched on gets power, and the shop lights come on. The decision owner does not want that trade for a strobe.
- One indicator is enough. A trigger is still announced by the HA critical push, recorded by the camera, and written to the audit stream.

## 4. Consequences

### Positive

- A trigger has no power side effect; reacting to an intrusion never energizes the shop.
- The strobe is one publish to one device, with no router hop and no new topic. The device is in the shop, so the alarm stays visible locally.

### Negative and risks

- The strobe crosses the shop↔opus bridge: if the bridge is down, the blink1 never sees it. That is the same outage that trips `bridge_loss`, so the alarm knows, but the local strobe is dark exactly then.
- One small LED is the whole local signal. Whether it is visible enough from the door and through the shop is worth checking; the Feinstaub LED would not help, since it shares the strip's power.
- The arm and disarm sequences still publish the dead light topic. It is harmless but is one more place that pretends the light exists.

## 5. Alternatives considered

| Alternative | Why rejected |
|---|---|
| Power the strip and strobe the Feinstaub LED | Energizes the workshop and any connected tool at trigger. Rejected by the decision owner; blink1 alone is enough. |
| Keep the room light in the strobe | The actuator is gone and not coming back; the strokes go nowhere. |
| Retained strobe state | Unnecessary now that the only strobe is always powered. |
| Move the Feinstaub (or another indicator) onto permanent power | Would give a second shop-side indicator without touching the strip, but it is a hardware change and does not make the current strobe better. |

## 6. Follow-up work

1. Verify in the shop that a trigger strobes blink1 and leaves the gosund strip off, and that the stick is visible from the door.
2. Optional cleanup: drop `LightTopic` from `ArmSequence`/`DisarmSequence` now that nothing follows it.
