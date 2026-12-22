#set page(
  paper: "a4",
  margin: (x: 16mm, top: 14mm, bottom: 18mm),
  footer: context [
    #set text(size: 8pt, fill: luma(110))
    #grid(
      columns: (1fr, auto),
      [Shop keypad verification · ADR 0006],
      [#counter(page).display("1 / 1")],
    )
  ],
)

#set text(
  font: ("Helvetica Neue", "Helvetica", "Arial"),
  size: 9pt,
  lang: "en",
)
#set par(leading: 0.55em, spacing: 0.65em)
#set heading(numbering: "1.")
#show heading.where(level: 1): set text(size: 13pt, weight: "bold")
#show raw: it => text(font: ("Menlo", "Courier New"), size: 8pt, fill: black, it)
#show raw.where(block: true): it => block(
  it,
  width: 100%,
  fill: luma(245),
  inset: 4pt,
  radius: 1.5mm,
  stroke: 0.4pt + luma(190),
)

// The verification is complete, so every box prints checked. Call
// cb(done: false) for an empty box when reusing this checklist.
#let cb(done: true) = box(
  width: 3.4mm,
  height: 3.4mm,
  stroke: 0.6pt,
  radius: 0.4mm,
  if done {
    place(center + horizon, text(size: 7pt, weight: "bold")[#sym.checkmark])
  },
)

#align(center)[
  #text(size: 18pt, weight: "bold")[Shop Keypad Verification Checklist] \
  #text(size: 10pt, fill: luma(90))[Workshop alarm · ADR 0006 · arm and channel commands]
]

#v(2mm)

#block(
  width: 100%,
  fill: luma(244),
  stroke: 0.5pt + luma(180),
  inset: 3.5mm,
  radius: 1.5mm,
)[
  *Safety first.* Do this with the shop empty and nobody using power tools. `*0` cuts the light and power strip after 2 s, turns the camera on and starts the exit delay. `3-` cuts the gosund strip. Have the disarm PIN and HA/Siri/NFC ready. The `keypad/input` subscription prints the PIN: use a private terminal and clear the scrollback afterwards.
]

#v(2mm)

#table(
  columns: (32mm, 1fr, 32mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  [*Date*], [], [*Operator*], [],
  [*shop-alarm*], [v0.4.0], [*mqtt-keypad*], [v0.2.0],
  [*Infrastructure*], [11abf6e], [*Routes checked*], [#cb()],
)

= Before you start

- Shop empty; no power tools running.
- Know the disarm PIN; HA, Siri and NFC are the backup paths.
- Push `shop-alarm` so CI builds `ghcr.io/uhlig-it/shop-alarm:latest`; the container must report `v0.4.0`.
- Deploy, replacing `~/...` with your checkouts:

```sh
ansible-playbook playbooks/services/mqtt-router.yml -e app_source=~/.../mqtt-router
ansible-playbook playbooks/services/shop-alarm.yml -e app_source=~/.../shop-alarm
ansible-playbook playbooks/services/keypad.yml -e app_source=~/.../mqtt-keypad
```

- Confirm the deployed pieces:

```sh
ssh opus 'docker exec shop-alarm /shop-alarm -version'
ssh opus 'docker exec shop-alarm env | grep -E "KEYPAD_(ENABLED|CHANNEL_TOPIC|CHANNELS)"'
ssh opus 'systemctl is-active mqtt-router'
ssh opus 'grep -A2 "keypad/channel" /etc/mqtt-router.yml'
ssh shop 'systemctl is-active mqtt-keypad; /usr/local/bin/mqtt-keypad -version'
ssh shop 'journalctl -u mqtt-keypad -n 20 --no-pager'
```

#table(
  columns: (8mm, 52mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left, left),
  table.header([*Done*], [*Check*], [*Expected*]),
  [#cb()], [shop-alarm version], [`v0.4.1`],
  [#cb()], [keypad enabled], [`KEYPAD_ENABLED=true`],
  [#cb()], [channel topic], [`KEYPAD_CHANNEL_TOPIC=werkstatt/keypad/channel`],
  [#cb()], [channel allowlist], [`KEYPAD_CHANNELS=2,3`],
  [#cb()], [router], [active; `keypad/channel` block present],
  [#cb()], [reader], [`v0.2.0`; `TOPIC_PREFIX=werkstatt`; keypad grabbed],
)

- Bridge and availability:

```sh
scripts/read-home-keypad.sh '$SYS/broker/connection/shop.shop/state'
scripts/read-home-keypad.sh werkstatt/keypad/available
```

Expect `1` and `online`.

- Watch the shop topics. The helper is named for the home reader but reads any topic for the `keypad` user; until ADR 0004 narrows the keypad ACL, that includes the alarm event and actor topics:

```sh
scripts/read-home-keypad.sh \
  'werkstatt/keypad/#' \
  werkstatt/alarm/state \
  werkstatt/alarm/events \
  werkstatt/licht/hinten/cmnd \
  werkstatt/licht/state \
  werkstatt/radio/cmnd \
  werkstatt/strom/cmnd
```

- Router log in a second terminal:

```sh
ssh opus 'journalctl -u mqtt-router -f'
```

= Disarmed channel tests

With the alarm `disarmed`:

#table(
  columns: (9mm, 34mm, 1fr, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left, left, left),
  table.header([*Done*], [*Keys*], [*Expected result*], [*Expected actor / notes*]),
  [#cb()], [`2+` `Enter`], [`ok|disarmed|cmd:2+`], [Radio toggles.],
  [#cb()], [`2-` `Enter`], [`ok|disarmed|cmd:2-`], [Radio toggles. Press again to reach the desired state.],
  [#cb()], [`3+` `Enter`], [`ok|disarmed|cmd:3+`], [Power on, and with it the lights. Verify the strip's load first.],
  [#cb()], [`3-` `Enter`], [`ok|disarmed|cmd:3-`], [Power off. Verify nothing critical is on the strip.],
  [#cb()], [`1+` `Enter`], [`invalid|disarmed|cmd:1+`], [Reserved channel; no `keypad/channel`, no router action.],
  [#cb()], [`9+` `Enter`], [`invalid|disarmed|cmd:9+`], [No `keypad/channel`, no router action.],
)

The radio is a toggle; the label says `Radio: 2+/2- = Umschalten.` Channel `1` is reserved because the workshop lights hang on the gosund strip, so power (`3`) is their switch; `1±` must be rejected.

= Arm command tests

Ensure the shop is empty. Press `*0` `Enter`.

#table(
  columns: (9mm, 52mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left, left),
  table.header([*Done*], [*Test*], [*Expected*]),
  [#cb()], [`*0` `Enter`], [`ok|arming|arm`; state `arming`; transition `to=arming`, `source=keypad`; ArmSequence runs],
  [#cb()], [Close the door / leave], [state `armed_away`],
  [#cb()], [`*0` with Frigate offline or door unknown], [`blocked|disarmed|arm`; `arm_failed`; `preconditions` fault; HA "Arming refused"; state stays `disarmed`],
)

There is no PIR in the workshop; the arm preconditions are Frigate online and a known door state, not occupancy.

= Armed-state tests

While `armed_away`:

#table(
  columns: (9mm, 52mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left, left),
  table.header([*Done*], [*Test*], [*Expected*]),
  [#cb()], [`3-` `Enter`], [`ignored|armed_away|cmd:3-`; no `keypad/channel`; no actor],
  [#cb()], [`*0` `Enter`], [`ignored|armed_away|arm`; no change],
  [#cb()], [Wrong PIN], [`denied`; `werkstatt/keypad/feedback` `denied`; blink(1) 3 red blinks; HA critical push; failures increments],
  [#cb()], [Three wrong PINs], [`locked`; `werkstatt/keypad/feedback` `locked`; blink(1) 6 red blinks; HA routine locked push],
  [#cb()], [Correct PIN], [`ok|disarmed|disarm`; transition `source=keypad`; DisarmSequence runs],
  [#cb()], [Lockout reset: fail 3×, disarm via HA/panel, arm again, correct PIN], [disarms; not `locked`],
  [#cb()], [Plain PIN while `disarmed`], [`ignored`; no comparison, no failures],
)

= Grammar and label

#table(
  columns: (9mm, 52mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left, left),
  table.header([*Done*], [*Test*], [*Expected*]),
  [#cb()], [`*1` `Enter`], [nothing],
  [#cb()], [`2+3` `Enter`], [`cmd:2+`; first sign wins, extra digit ignored],
  [#cb()], [`3+` `Backspace` `2` `Enter`], [`pin:"2"`, action `disarm`; Backspace reset the command],
  [#cb()], [`2` `*` `3` `Enter`], [`pin:"23"`, action `disarm`; `*` ignored while a PIN is typed],
  [#cb()], [`2+` `Esc`], [nothing],
  [#cb()], [Every label row], [matches the observed behavior],
  [#cb()], [Radio label], [`2+`/`2-` toggle; a second press corrects the state],
)

= Audit and secrets

#table(
  columns: (9mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left),
  table.header([*Done*], [*Check*]),
  [#cb()], [Every attempt has a `keypad` event with `action`, `result`, `state`, `failures` (disarm only) and `device`.],
  [#cb()], [No keypad event, reader journal or shop-alarm log contains the PIN.],
  [#cb()], [The `keypad/input` subscription prints the PIN; terminal scrollback cleared afterwards.],
)

= Restore and rollback

#table(
  columns: (9mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left),
  table.header([*Done*], [*Check*]),
  [#cb()], [Alarm left in the desired state; `werkstatt/alarm/state` confirmed.],
  [#cb()], [If a channel route is wrong, edit the route file and rerun the router play. `keypad/channel` is only published while disarmed.],
  [#cb()], [Reader rollback: previous binary; a plain PIN still sends `disarm`.],
  [#cb()], [shop-alarm rollback: previous image/tag. `KEYPAD_ENABLED=false` disables the whole keypad path, including disarm; use only as a last resort.],
)

= Optional HA follow-ups

#table(
  columns: (9mm, 1fr),
  inset: (x: 2.5pt, y: 2pt),
  stroke: 0.4pt + luma(180),
  align: (center, left),
  table.header([*Done*], [*Decision*]),
  [#cb()], [Add or decline the routine keypad-arm push. Shop-alarm already publishes `type=transition`, `to=arming`, `source=keypad`.],
  [#cb()], [Add or decline `details.action` in the denied/locked messages. It is always `disarm` today; it is future-proofing only.],
)

= Notes

#block(
  width: 100%,
  height: 160mm,
  stroke: 0.5pt + luma(180),
  inset: 4mm,
)[
  #for _ in range(16) {
    line(length: 100%, stroke: 0.4pt + luma(200))
    v(8mm)
  }
]
