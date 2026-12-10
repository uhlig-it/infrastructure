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

## Experiments run on 2026-12-10

1. **Dense stream at reduced rate** (1 KB/s, 0.2 KB/s): completes. With the old supply it failed at 12,800 B.
2. **Sustained pure black** (96 / 480 / 960 lines): all complete, 0.5 s / 2.4 s / 4.7 s.
3. **Rate sweep** (2–16 KB/s) and **repeated full-speed writes**: all complete, no errors.

The originally planned experiment against the weak supply was dropped: its 300 mA rating makes it unfit for this printer regardless of any software behaviour.

## Conclusions

- No dot-coverage cap and no output pacing are needed. The filter's output is fine; the shell backend's plain `cat` is fine.
- Keep the 3.75 A supply. The 300 mA unit must not be used.
- The `usblp` unidirectional workaround was a symptom of the same supply fault and has been retired; the printer runs in the default bidirectional mode.
- The remaining known limitation is operational only: a printer power-cycle wedges the Pi's USB port until the Pi reboots.

## Related

- The driver is [`klirichek/zj-58`](https://github.com/klirichek/zj-58) (CUPS filter `rastertozj` plus PPD). The archived [`adafruit/zj-58`](https://github.com/adafruit/zj-58) is an earlier variant of the same approach.
- The role that installs and configures all of this is `roles/zj58`.
- A plan to replace the C filter with an implementation we own is in [`docs/zj58-driver-rust-rewrite.md`](../docs/zj58-driver-rust-rewrite.md).
