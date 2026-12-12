# ZJ-58 paper status detection — December 2026

Investigated 2026-12-11 on `thermoking`. **Status: closed — the printer exposes no paper status to the host.** The printer is a Zijiang ZJ-58 (USB `0416:aabb`, 58 mm direct thermal) behind the `zj58` CUPS backend.

## Question

Can out-of-paper or lid-open be detected from the Raspberry Pi over USB or through the driver, so a job can be held or flagged instead of hanging?

## Answer

No. The firmware implements neither the USB printer-class status request nor ESC/POS status reporting, in the normal state or in the paper-out/lid-open state. The paper sensor is internal to the printer and is not readable by the host.

## Evidence

### USB printer-class status

- `LPGETSTATUS` on `/dev/usb/lp0` issues the class `GET_PORT_STATUS` request (one byte, bit 5 is paper empty). It fails with `EIO`; `dmesg` logs `usblp0: failed reading printer status (-32)` (`-EPIPE`, the device stalls the request).
- `GET_DEVICE_ID` also fails: `/sys/class/usbmisc/lp0/device/ieee1284_id` is empty.
- The descriptors match Nuvoton's USB micro-printer reference design: VID:PID `0416:aabb`, one interface with alt 0 (unidirectional), alt 1 (bidirectional, selected by `usblp`) and a vendor-specific alt 2 with bulk OUT/IN plus a four-byte interrupt IN endpoint (`0x83`). In that reference firmware `GET_PORT_STATUS` returns an empty data stage and unknown class requests are stalled, which matches the observations. The interrupt endpoint is configured there but never used.
- Consequence: `usblp_check_status()` always fails, so `usblp`'s `no_paper`/`-ENOSPC` path (and the `LP_ABORT` route) cannot fire on this device.

### ESC/POS status

- With paper present and the lid closed, none of `DLE EOT 1/2/3/4`, `GS r 1/2`, `ESC v`, `GS I 1/2`, or `GS a 0x0f` (ASB) produced any bytes on the bidirectional IN endpoint.
- With the roll removed and the lid open, the same set was repeated. A 69-second listener sent `DLE EOT 4`, `DLE EOT 1` and `GS r 2` 22 times each, and a one-shot probe then sent `DLE EOT 1/2/3/4`, `GS r 1/2`, `ESC v`, `GS I 1` and ASB. Every query returned no bytes; the listener also drained the IN endpoint between queries and saw no delayed or unsolicited ASB data. The writes were accepted (two or three bytes each) and the printer stayed enumerated throughout.
- ESC/POS real-time status should answer in both states. It answers in neither, so the commands are not implemented rather than gated on the fault state.

### What remains untested

- The vendor-specific alt 2 interface and its interrupt endpoint `0x83`. The reference firmware configures but never uses it, and claiming it would require unbinding `usblp` and switching away from the printer-class alternate setting, which stops printing. It is not a practical status channel.
- "Paper out with the lid closed" as a distinct combination. Since the printer is silent in the normal lid-closed state as well, this is not expected to change the outcome.
- ASB across a state transition. ASB is change-triggered, and enabling it while the printer is already out of paper produces nothing; the normal-to-out transition was not captured with ASB enabled. This does not affect the queryable commands, and ASB would not solve idle detection because a listener cannot hold the exclusive device while CUPS prints.

## Operational impact

- A paper-out during a job leaves the backend's `cat` blocked on the bulk OUT once the printer's buffer fills. The backend now bounds the write at 300 s, then stops the queue with `offline-report`; `cancel` is no longer the only way out.
- CUPS and AirPrint receive no paper `printer-state-reasons`; the queue cannot report `media-empty`. It can report that the printer is off the USB bus.
- The printer's own self-test still prints, so the printer is otherwise healthy.

## Options

- **Backend watchdog:** time out a job that stops making progress, emit `STATE: +media-empty-warning`, and exit `6` (`CUPS_BACKEND_RETRY`) or `3` (`CUPS_BACKEND_HOLD`). Heuristic and late, but it avoids an unbounded hang. **Implemented as a 300 s write deadline that stops the queue with `offline-report`** (no claim about paper, which the host cannot verify).
- **GPIO sensor:** add a microswitch or IR reflective sensor on the roll/paper path and expose it via MQTT/Home Assistant and/or a backend pre-flight check. This is the only way to get true paper state.
- **Different printer:** choose a printer that implements ESC/POS status or IPP state if status is a requirement.
- **Accept it:** keep the queue and rely on bounded test and cancel tooling.

## Related

- Driver and queue: `roles/zj58`.
- Printing-failure investigation (power supply): [`zj58-printing-2026-12.md`](zj58-printing-2026-12.md).
- USB port wedge and queue-state investigation: [`zj58-usb-wedge-2026-12.md`](zj58-usb-wedge-2026-12.md).
- Nuvoton reference firmware: [`OpenNuvoton/M031BSP` `USBD_Micro_Printer`](https://github.com/OpenNuvoton/M031BSP/tree/master/SampleCode/StdDriver/USBD_Micro_Printer).
- Reverse-engineering notes listing the same VID:PID: [`devilAPI/reverse-engineer-thermal-printer`](https://github.com/devilAPI/reverse-engineer-thermal-printer).
