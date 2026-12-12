# ZJ-58 thermal printer printing failures — December 2026

Investigated 2026-12-09 and 2026-12-10 on the Raspberry Pi Zero 2 W host `thermoking`. **Status: resolved.** The root cause was an underpowered 12 V supply (rated 300 mA). With an adequate supply every failure disappears, including the dense pages that were initially blamed on content.

## Symptom

The CUPS queue `Thermoking` (Zijiang ZJ-58 via `/dev/usb/lp0`, a direct thermal printer: there is no ink, the head heats the paper's coating) accepted jobs but produced nothing, then later printed a few millimetres and failed, and occasionally the printer fell off the USB bus entirely:

- `Backend zj58 returned status 2 (authentication required)` — CUPS' generic mapping of a backend exit code, not an actual authentication problem.
- `cat: write error: Input/output error`, then `Backend zj58 returned status 1 (failed)`.
- `usblp0: nonzero write bulk status received: -71` (`-EPROTO`), sometimes followed by `usb 1-1: USB disconnect` and `usb usb1-port1: attempt power cycle`.

The printer's built-in self-test (hold feed while powering on) always printed perfectly.

## Findings

### 1. The backend used the wrong argument (fixed)

cupsd invokes a backend as `backend job-id user title copies options [file]` and exports the device URI as `DEVICE_URI`. The original backend treated `$1` as the URI, so under cupsd it ran `cat > "10"` (the job id) and reported `cannot create 10: Permission denied`. Manual tests had passed because they supplied the URI as `$1` and did not check `cat`'s exit status, which hid the real error.

The backend now reads `DEVICE_URI`, accepts the spool file from `$6` (falling back to stdin), and refuses to write anywhere that is not an absolute `/dev/...` character device.

### 2. `usblp` appeared to bind the wrong alternate setting (diagnosed, workaround retired)

Early on, `usblp`'s default bidirectional mode (alt 1) failed its status read (`usblp0: failed reading printer status (-32)`) and writes errored out. Pinning the unidirectional setting (alt 0) via `/etc/modprobe.d/zj58-usblp.conf` (`options usblp proto_bias=1`) made printing work, so the workaround was kept.

**It was retired on 2026-12-10 after re-testing on the adequate supply.** In bidirectional mode the status reads now work, the dense stream writes at full speed (`cat exit=0`) and a CUPS job completes with zero read or write errors. The original symptom was another manifestation of the failing 300 mA supply, not a property of the printer's IN endpoint. The modprobe.d file was removed; the role no longer configures `usblp` beyond loading it.

### 3. LAN clients could not reach the queue (fixed)

`<Location />` in `cupsd.conf` shipped as `Order allow,deny` with no `Allow`, so only localhost was permitted. macOS failed to add or print the shared queue (`lpstat -h <lan-ip>:631` returned `Forbidden`). Fixed by inserting `Allow @LOCAL`, which also covers the tailnet interface.

### 4. Page accounting was silently disabled (fixed)

The packaged `cupsd.conf` contains a bare `PageLogFormat` directive with no format string. cupsd parses it as `CUPSD_VARTYPE_NULLSTRING`, which yields NULL, and `cupsdLogPage()` returns before opening the log. `/var/log/cups/page_log` was therefore never created. Fixed by supplying the format documented in `cupsd-logs(5)`.

**Corrected on 2026-12-10:** it is the bare directive that disables logging, not the absence of the directive. An A/B with the line commented out showed a print still adding a line to `page_log` (32 → 33), because cupsd falls back to its built-in default format when the directive is absent. Both a value and a removed line work; the role sets a value deliberately.

### 5. macOS page-size requests do not match PPD choices (worked around)

macOS sends `PageSize` as a millimetre string (e.g. `57.86x105.13mm`, which is the PPD's 164×298 pt size). `cups-filters` cannot map that string back to a PPD choice, and because `PageSize` takes precedence over `media`, the job falls back to the PPD's default page size. `media` itself is mapped correctly.

Consequence: whichever size is named as the PPD default is what AirPrint clients get, regardless of the size chosen in the dialog. The default is now `X48MMY105MM` for readable text.

### 6. The power supply was the root cause (fixed)

The unit shipped with a 12 V supply rated at 300 mA (3.6 W). Under load the printer draws about 750 mA with higher peaks, so the supply was overloaded by design. Identical streams on the same host:

| test | 300 mA supply | 3.75 A supply |
|---|---|---|
| solid black raster, 4,654 B | failed at 1,280–1,536 B | 4,654 B written, no errors |
| trip plan at 105 mm, 49,474 B | failed at 3,584 B | 49,474 B written, no errors |
| dense 2-page document, 32,955 B | failed at 12,800 B | completes at every rate from 1 to 16 KB/s and via a plain `cat` |
| 26 KB stream with bitmaps blanked | passed | passed |

This also explains the `-EPROTO` stalls, the `USB disconnect` and the wedged port: `-EPROTO` is a bus-level error, and the failures correlated with dot coverage (i.e. current draw), not with data volume. A 4 MB NUL transfer ran at 219 KB/s with no errors, and blank raster streams of 26 KB passed throughout.

**Operational note:** power-cycling the printer while attached wedges the Pi's USB port (`attempt power cycle` and then silence). A Pi reboot recovers it. A powered hub between Pi and printer may avoid the wedge.

### 7. Dense content: not a printer limit (retracted)

Mid-investigation the failures looked like a dot-coverage threshold: with the 300 mA supply, streams whose raster blocks exceeded roughly 26 % coverage stalled, while lighter ones passed. That inference was wrong. It was the supply: dense lines draw more current, and the overloaded supply collapsed under exactly those loads.

With the adequate supply, dot coverage does not matter:

- a 33 KB stream whose blocks reach 83 % coverage completes at 1, 2, 4, 6, 8, 10, 12 and 16 KB/s;
- the same stream completes via a plain `cat` at full speed, three times back-to-back (cold, warm, hot head);
- 960 lines of solid black (100 % coverage, 120 mm of paper) complete in 4.7 s;
- the dense two-page document prints through CUPS with `total 2` and no USB errors.

Note that job 41, which originally triggered this section, failed at 21:06 while the original supply was connected, and the later passes happened after the switch back to the adequate supply.

### 8. cupsd bound its listen addresses before the address existed (fixed)

After a reboot cupsd was listening only on `127.0.0.1:631`, so LAN clients and AirPrint could not reach the queue, and `cups.socket` only exposes the local Unix socket, so a remote client cannot wake it either.

The cause is a startup race: `cupsd` binds every `Listen` address once and gives up on addresses that do not exist yet (`Unable to open listen socket for address 192.168.10.236:631 - Cannot assign requested address`). The stock unit orders only after `network.target`, while this host obtains its WiFi address later via NetworkManager. Restarting cups by hand after boot restored the listener, which made the fault easy to miss.

Fixed with a systemd drop-in for `cups.service` ordering it `After=network-online.target` and `Wants=network-online.target`. Verified by rebooting: the LAN listener is present immediately after boot, the error log contains no bind failures, and a job submitted to `192.168.10.236:631` completed.

The packaged file had also accumulated six copies of the LAN `Listen` line, a side effect of repeated `cupsctl` rewrites, so every cupsd start logged `Duplicate listen address "192.168.10.236" ignored` five times. The role now collapses duplicates, keeping the one inside its managed block; `cupsd -t` is clean and both listeners survive the restart.

## Experiments run on 2026-12-10

1. **Dense stream at reduced rate** (1 KB/s, 0.2 KB/s): completes. With the old supply it failed at 12,800 B.
2. **Sustained pure black** (96 / 480 / 960 lines): all complete, 0.5 s / 2.4 s / 4.7 s.
3. **Rate sweep** (2–16 KB/s) and **repeated full-speed writes**: all complete, no errors.

The originally planned experiment against the weak supply was dropped: its 300 mA rating makes it unfit for this printer regardless of any software behaviour.

## Claim audit: what survives the supply explanation (2026-12-10)

Every requirement in the role was written while the 300 mA supply was still in place, so "it was needed at the time" proves nothing: the supply could have produced the same symptom. This audit therefore dates each claim against the supply diagnosis (finding 6, 2026-12-10 13:27) and re-tests it with an A/B whose result cannot depend on the printer's power state.

| claim | first written | predates the supply diagnosis | re-tested 2026-12-10 | result |
| --- | --- | --- | --- | --- |
| the backend reads `DEVICE_URI` and `$6`, not `$1` | 22a15be, 12-09 | yes | four invocations, no device writes | holds |
| `<Location />` needs `Allow @LOCAL` | 22a15be, 12-09 | yes | line commented out, cupsd reloaded, LAN client retried | holds |
| `PageLogFormat` needs a value | 22a15be, 12-09 | yes | value, bare, value, one page each | holds |
| the PPD default is the size clients get | 22a15be, 12-09 | yes | millimetre `PageSize` against a `media` choice | holds |
| cupsd starts after `network-online.target` | a194828, 12-10 | no | ordering, listeners and error log on the current boot | holds |

The first four exercise no printer I/O at all, so the supply cannot influence them; the fifth is a systemd ordering property. Details:

- **Backend arguments.** With no `DEVICE_URI` the backend exits 1 with `DEVICE_URI='' does not name a device`, including when `$1` is `/dev/usb/lp0` — so `$1` is ignored, not merely unused. With `DEVICE_URI=zj58:/dev/zj58null` (a `mknod` stand-in for the printer) and the payload in `$6` it exits 0 and creates no file named after the job id. A non-device URI is refused.
- **`Allow @LOCAL`.** With the line, `lpstat -h 192.168.10.236:631 -p Thermoking` reports the queue. With it commented out and cupsd reloaded, the same call answers `lpstat: Invalid destination name in list "Thermoking"`: cupsd's 403 reaches `lpstat` as "no such queue", so a check for the word `Forbidden` misses it. Restoring the line restores the queue.
- **`PageLogFormat`.** With the role's format string, printing one page grew `page_log` from 36 to 37 lines. With the directive reduced to bare `PageLogFormat`, the next page left it at 37. Restoring the value grew it to 38.
- **Page size.** `PageSize=57.86x65.13mm` produced an 840-row (105 mm) raster, identical to `PageSize=57.86x105.13mm`, while `media=X48MMY65MM` produced 513 rows. The millimetre string is discarded and the PPD default is used; a `media` choice is honoured.
- **Boot ordering.** `After=network-online.target` is present, cupsd is active, both the loopback and the `192.168.10.236:631` listeners exist, and this boot logged no `Unable to open listen socket`.

**Colord masking** was re-tested the same day: unmasking colord, letting it become active and printing gave the same one-second job as with it masked, and colord stayed active afterwards. The D-Bus activation stall this once worked around does not reproduce on this host and version, so the masking was not load-bearing and its task was removed from the role.

## Incident: continuous blank feed from a hand-built test stream (2026-12-10)

While re-testing the supply claim I wrote a hand-built ESC/POS stream straight to `/dev/usb/lp0`: `ESC @`, then one `GS v 0` block declaring 960 rows of 48 bytes, filled with `0xFF`, repeated three times. The first pass completed in 2 s. During the second pass the run was stopped and the writer killed, at which point the printer began feeding blank paper and kept going until its buffer drained. Nothing on the host was still writing to the device (`fuser` showed no holder), and the kernel logged no `-EPROTO` and made no power-cycle attempt; the printer stayed enumerated throughout.

Two things went wrong, and both are now rules:

1. **A direct write has no cancel.** The stream never entered a CUPS job, so `cancel -a` had nothing to act on. Removing the printer's power is the only guaranteed stop, and a printer power-cycle can wedge the Pi's USB port. Test printing now goes through the queue with a page bound and an automatic cancel deadline: [`tools/zj58-print-test.sh`](../tools/zj58-print-test.sh).
2. **The block size was outside anything the printer has been shown to accept.** `rastertozj` does not emit large blocks: it emits `ESC @`, `ESC J 5`, then repeated `GS v 0` blocks whose header declares at most 19 rows (912 bytes). A single 46 KB block is untested territory, and what the printer did with the leftover bytes was an undefined state, not a print. Any content-stress test must be built from the driver's own output for this reason.

The full-speed solid-black control passed once (46 KB written in 2 s, exit 0) and was abandoned rather than repeated, so the supply claim rests on finding 6 and the 33 KB density runs recorded in finding 7, not on this incident.

## Conclusions

- No dot-coverage cap and no output pacing are needed. The filter's output is fine; the shell backend's plain `cat` is fine.
- Keep the 3.75 A supply. The 300 mA unit must not be used.
- The `usblp` unidirectional workaround was a symptom of the same supply fault and has been retired; the printer runs in the default bidirectional mode.
- cupsd must start after the network is online, otherwise it boots without a LAN listener (finding 8).
- Every requirement in the role predates the supply diagnosis and was re-confirmed afterwards by an A/B that does not touch the device, so none of them is a PSU artefact.
- Test printing goes through the queue, never to the device: a CUPS job can be cancelled, a raw write cannot (see the incident above).
- The remaining known limitation is operational only: a printer power-cycle can wedge the Pi's USB port until the Pi reboots. The role now detects the missing printer, stops the queue with `offline-report`, and reboots the Pi automatically once the printer was present earlier in the boot and jobs are waiting; see [`zj58-usb-wedge-2026-12.md`](zj58-usb-wedge-2026-12.md).

## Related

- The driver is [`klirichek/zj-58`](https://github.com/klirichek/zj-58) (CUPS filter `rastertozj` plus PPD). The archived [`adafruit/zj-58`](https://github.com/adafruit/zj-58) is an earlier variant of the same approach.
- The role that installs and configures all of this is `roles/zj58`.
- Replacing the C filter with our own implementation was considered and rejected on 2026-12-11; the reasoning is recorded in [`docs/zj58-driver-rust-rejected.md`](../docs/zj58-driver-rust-rejected.md).
- The printer exposes no paper status to the host: [`zj58-paper-status-2026-12.md`](zj58-paper-status-2026-12.md).
- The USB port wedge and the misleading idle queue, and the watchdog that now reports and recovers them: [`zj58-usb-wedge-2026-12.md`](zj58-usb-wedge-2026-12.md).
- Sharing the printer's 12 V supply with the Pi, including the power budget, wiring and test plan: [`zj58-single-psu-2026-12.md`](zj58-single-psu-2026-12.md).
