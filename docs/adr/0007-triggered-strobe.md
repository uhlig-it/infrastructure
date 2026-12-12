# ADR 0007: Triggered strobe is blink1 only

- **Status:** Accepted — implemented in code; on-hardware verification pending
- **Date:** 2026-12-12
- **Decision owners:** Steffen Uhlig
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [ADR 0006](0006-keypad-commands-while-disarmed.md), [shop-alarm engine](https://github.com/uhlig-it/shop-alarm/blob/main/internal/alarm/engine.go), [shop-alarm runbook](https://github.com/uhlig-it/shop-alarm/blob/main/docs/runbook.md)

## 1. Context

While `triggered`, `shop-alarm` strobed two things every `FLASH_INTERVAL` (2 s): the blink(1) on `opus` and the room light through `werkstatt/licht/hinten/cmnd`.

The room light half has been silent since the light servo went offline on 2026-12-05. The workshop lights are switched by the gosund strip, not by that servo, which is also why ADR 0006 dropped the keypad's light channel. The obvious replacement is the Feinstaub's red LED (`cmnd/feinstaub/led/red`, already driven by the door route), but the Feinstaub hangs on the gosund strip, and arming switches that strip off. Reaching that LED means powering the workshop at trigger, which energizes the lights and any tool left switched on.

A first draft of this ADR did exactly that: it powered the strip when the strobe started and fanned the strobe out to blink1 and the Feinstaub LED through a new `werkstatt/strobe/cmnd`. The decision owner rejected it: the workshop must not be powered just to strobe.

## 2. Decision

- While `triggered`, `shop-alarm` publishes blink1 red/black every `FLASH_INTERVAL` and nothing else. `ACK` publishes black and stops the ticker.
- A trigger does not power the gosund strip.
- There is no `strobe/cmnd` topic and no router mapping for the strobe. blink1 is published directly, like the arm/disarm colours.
- The room light stays out of the strobe. `LightTopic` remains in `ArmSequence`/`DisarmSequence` but is a no-op until an actuator exists.

## 3. Why

- blink1 is USB-powered on `opus` and works whatever the shop power state is, including while the strip is off.
- Powering the strip to reach an indicator is a safety regression: any tool left switched on gets power, and the shop lights come on. The decision owner does not want that trade for a strobe.
- One indicator is enough. A trigger is still announced by the HA critical push, recorded by the camera, and written to the audit stream.

## 4. Consequences

### Positive

- A trigger has no power side effect; reacting to an intrusion never energizes the shop.
- The strobe is one publish to one device, with no router hop and no new topic.

### Negative and risks

- Nothing in the shop itself strobes while the alarm is armed: blink1 sits on `opus`, out of sight from the workshop. The in-shop deterrent is gone until an indicator that is not on the strip exists.
- A Feinstaub LED flash would still be a nice local signal if the device were permanently powered; it is not, and this ADR deliberately does not change that.
- The arm and disarm sequences still publish the dead light topic. It is harmless but is one more place that pretends the light exists.

## 5. Alternatives considered

| Alternative | Why rejected |
|---|---|
| Power the strip and strobe the Feinstaub LED | Energizes the workshop and any connected tool at trigger. Rejected by the decision owner; blink1 alone is enough. |
| Keep the room light in the strobe | The actuator is gone and not coming back; the strokes go nowhere. |
| Retained strobe state | Unnecessary now that the only strobe is always powered. |
| Put blink1 inside the shop (long USB run or a battery LED) | Would restore a local indicator without powering the strip. Worth revisiting if the local deterrent matters, but it is a hardware change, not this decision. |

## 6. Follow-up work

1. Verify in the shop that a trigger strobes blink1 and leaves the gosund strip off.
2. Consider a shop-side indicator that is not on the gosund strip, if the local deterrent turns out to matter.
3. Optional cleanup: drop `LightTopic` from `ArmSequence`/`DisarmSequence` now that nothing follows it.
