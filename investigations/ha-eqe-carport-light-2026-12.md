# HA Carport Light — EQE Arrival Delay (December 2026)

## Status (2026-12-19): trial #1 live — EQE approach zone

The Carport light (`switch.shellypro2pm_2cbcbba029bc_switch_1`) is controlled by two Home Assistant automations: `automation.auto_kommt_heim` ("EQE kommt heim") and `automation.id_3_kommt_heim` ("ID.3 kommt heim"). Both turn the light on for 15 minutes. The light consistently feels more reliable for the ID3 than for the EQE.

Trial #1 is now live: `automation.auto_kommt_heim` also triggers on the EQE tracker entering a 500 m approach zone (`zone.eqe_anfahrt`). The original `zone.home` trigger is kept as a fallback. Fallback option #2 (local BLE/Wi-Fi presence beacon in the EQE, like the ID3) remains available if trial #1 is not reliable enough.

## Why the EQE light was late (baseline investigation)

- The two automations are not equivalent. `automation.auto_kommt_heim` required `illuminance.is_value` below 100 lx for a full 10 minutes, while `automation.id_3_kommt_heim` checked `numeric_state` below 50 lx instantly. Around dusk the EQE condition can still be blocked while ID3 already passes (e.g. 2026-12-16: lux below 100 at 16:29, below 50 at 16:36, EQE condition eligible ~16:39).
- The EQE tracker (`device_tracker.bb_uh_999e_device_tracker`) comes from the Mercedes Me 2020 integration (`mbapi2020`, cloud GPS). It receives position fixes only about every 2 minutes while driving. On 2026-12-19 the trip back had fixes at 18:13:17 (not_home, ~212 m from home), 18:15:18 (~750 m), 18:17:18 (~417 m, heading toward home), and 18:19:18 (at home). The tracker changed to `home` at 18:19:22.044, the light switched on at 18:19:22.105, and the ignition-off report arrived at 18:19:40–18:19:43. The 2-minute gap between the last outside-zone fix (417 m, outside the 120 m home zone) and the next fix at home is why the light came on only as the car was already parked.
- Longer delays have also been observed with the same tracker: on 2026-12-14 the odometer stopped at 18:04:01 but the tracker did not enter `home` until 18:14:19 (~10 min); on 2026-12-19 15:31:24 -> 15:36:54 (~5.5 min).
- The ID3 trackers are local: `device_tracker.id3_97f6` (bluetooth_le iBeacon) and `device_tracker.id3` (router/Wi-Fi) report within seconds. The BLE beacon is only powered for ~5–9 minutes per drive (home during use, then `not_home` while parked), so it triggers on every car power-up at home too, including departures. That gives ID3 many more trigger opportunities and explains the perceived reliability difference. The ID3 automation currently listens only to the BLE tracker; on 2026-12-18 21:13 an arrival transitioned `unavailable -> home` on BLE (no trigger) while router `device_tracker.id3` went `not_home -> home` at 21:14:05.
- During the last 10 recorded days, every EQE arrival after dark did turn the light on (7/7); the failed traces on 2026-12-19 at 14:32 and 15:36 were daylight arrivals (hundreds of lx), so those were intended.

## Trial #1 change applied (2026-12-19)

- Created `zone.eqe_anfahrt` ("EQE Anfahrt"): centre `48.520092, 8.827239` (same as home), radius `500` m, passive `true` so it does not alter other device-tracker states.
- Added a `zone.entered` trigger to `automation.auto_kommt_heim` targeting `device_tracker.bb_uh_999e_device_tracker` with zone `zone.eqe_anfahrt`. `zone.entered` is used because `zone.eqe_anfahrt` is passive: passive zones appear in the tracker's `in_zones` attribute (verified: EQE tracker currently lists `["zone.home", "zone.eqe_anfahrt"]`) but do not change the tracker's state, so the classic "device enters zone" device trigger would not fire. The existing `zone.home` device trigger remains as fallback for a position jump that skips the 500 m annulus.
- Condition and actions were left unchanged for the trial: lux `< 100` for 10 minutes, light on for 15 minutes, `mode: single`.

Expected effect: the approach-zone sample fires one position report earlier (~2 minutes), e.g. the 18:17:18 fix at ~417 m would trigger at ~18:17:22 instead of waiting for the 18:19:18 fix at home.

## What to evaluate

- On the next dark EQE arrival, check whether the `zone.eqe_anfahrt` trigger fires (not just the `zone.home` fallback) and whether the light is on while approaching/parking rather than after.
- Record trigger time, light-on time, tracker `home` time, and ignition-off time for each arrival.
- Watch for false positives: the light turning on at night while driving past within 500 m without parking at home. If that happens, reduce the radius or add a condition.
- If arrivals are still late or missed, proceed to option #2: a local presence source in the EQE (ESP32 BLE/Wi-Fi beacon on switched power, matching the ID3 setup) to remove the Mercedes cloud position cadence from the path.

## Result log

- 2026-12-19: trial #1 applied after the 18:19 arrival. No post-change EQE arrival recorded yet.
