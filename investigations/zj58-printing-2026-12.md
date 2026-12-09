# ZJ-58 thermal printer printing failures — December 2026

Investigated 2026-12-09 on the Raspberry Pi Zero 2 W host `thermoking`. **Status: printing works for sparse and medium content; pages with very dense image blocks (74–83 % dot coverage) still stall the printer.** The cause of that remaining limit is not yet identified (see [Open questions](#open-questions)).

## Symptom

The CUPS queue `Thermoking` (Zijiang ZJ-58 via `/dev/usb/lp0`) accepted jobs but produced nothing, then later printed a few millimetres and failed, and occasionally the printer fell off the USB bus entirely:

- `Backend zj58 returned status 2 (authentication required)` — CUPS' generic mapping of a backend exit code, not an actual authentication problem.
- `cat: write error: Input/output error`, then `Backend zj58 returned status 1 (failed)`.
- `usblp0: nonzero write bulk status received: -71` (`-EPROTO`), sometimes followed by `usb 1-1: USB disconnect` and `usb usb1-port1: attempt power cycle`.

The same printer's built-in self-test (hold feed while powering on) always printed perfectly, and CUPS' small test page printed once the earlier faults were fixed.

## Findings

### 1. The backend used the wrong argument (fixed)

cupsd invokes a backend as `backend job-id user title copies options [file]` and exports the device URI as `DEVICE_URI`. The original backend treated `$1` as the URI, so under cupsd it ran `cat > "10"` (the job id) and reported `cannot create 10: Permission denied`. Manual tests had passed because they supplied the URI as `$1` and did not check `cat`'s exit status, which hid the real error.

The backend now reads `DEVICE_URI`, accepts the spool file from `$6` (falling back to stdin), and refuses to write anywhere that is not an absolute `/dev/...` character device.

### 2. `usblp` bound the wrong alternate setting (fixed)

The printer advertises alt 0 (unidirectional, bulk-OUT only) and alt 1 (bidirectional, bulk-OUT plus a bulk-IN endpoint that never answers). `usblp` prefers bidirectional, then fails its status read (`usblp0: failed reading printer status (-32)`) and refuses writes.

Fixed with `/etc/modprobe.d/zj58-usblp.conf`: `options usblp proto_bias=1`, which pins the unidirectional setting. This unit still needs it.

### 3. LAN clients could not reach the queue (fixed)

`<Location />` in `cupsd.conf` shipped as `Order allow,deny` with no `Allow`, so only localhost was permitted. macOS failed to add or print the shared queue (`lpstat -h <lan-ip>:631` returned `Forbidden`). Fixed by inserting `Allow @LOCAL`, which also covers the tailnet interface.

### 4. Page accounting was silently disabled (fixed)

The packaged `cupsd.conf` contains a bare `PageLogFormat` directive with no format string. cupsd parses it as `CUPSD_VARTYPE_NULLSTRING`, which yields NULL, and `cupsdLogPage()` returns before opening the log. `/var/log/cups/page_log` was therefore never created. Fixed by supplying the format documented in `cupsd-logs(5)`.

### 5. macOS page-size requests do not match PPD choices (worked around)

macOS sends `PageSize` as a millimetre string (e.g. `57.86x105.13mm`, which is the PPD's 164×298 pt size). `cups-filters` cannot map that string back to a PPD choice, and because `PageSize` takes precedence over `media`, the job falls back to the PPD's default page size. `media` itself is mapped correctly.

Consequence: whichever size is named as the PPD default is what AirPrint clients get, regardless of the size chosen in the dialog. The default is now `X48MMY105MM` for readable text; 58×65 mm also prints (smaller).

### 6. The power supply could not sustain peak head current (fixed)

The unit shipped with a 12 V supply that could not deliver enough current while the print head fired densely. Identical streams, same host, same filter, same backend:

| test | original supply | stronger supply |
|---|---|---|
| solid black raster, 4,654 B | failed at 1,280–1,536 B | 4,654 B written, no errors |
| trip plan at 105 mm, 49,474 B | failed at 3,584 B | 49,474 B written, no errors (twice) |
| 26 KB stream with bitmaps blanked | passed | passed |

This also explains the `-EPROTO` stalls, the `USB disconnect` and the wedged port: `-EPROTO` is a bus-level error, and the failures correlated with dot density (i.e. current draw), not with data volume. A 4 MB NUL transfer ran at 219 KB/s with no errors, and blank raster streams of 26 KB passed throughout.

**Operational note:** power-cycling the printer while attached wedges the Pi's USB port (`attempt power cycle` and then silence). A Pi reboot recovers it. A powered hub between Pi and printer may avoid the wedge.

### 7. Very dense image content still stalls the printer (open)

With the good supply the ceiling moved but did not disappear. Ink statistics of the driver's raster blocks (percentage of set dots per block):

| stream | max ink | result |
|---|---|---|
| CUPS test page | 20 % | prints |
| trip plan at 105 mm | 34 % | prints |
| "Creating a New Workspace" at 105 mm | 83 % (several blocks at 74–83 %) | stalls at ~12,800 B |

A 96-line solid-black burst (100 % ink) passes on the good supply, so this is not a simple per-block ceiling; it appears to depend on sustained density.

## Open questions

Whether the remaining limit is still current delivery (the same axis as finding 6) or a thermal/firmware limit of the printer is **not established**. The planned experiments below are designed to separate the two.

## Experiments to run

1. **Pace the 83 % stream right down.** Send the failing stream on the good supply at ~1 KB/s and ~0.2 KB/s. Completes → time-averaged limit (heat or throughput). Still fails at the same offset → hard density-triggered limit.
2. **Sustained pure black.** Send 96 (passes today), 480 and 960 lines of solid black on the good supply. Measures the sustained limit rather than guessing a percentage.
3. **Density-capped 83 % stream on the original supply.** If capping lets the original supply pass where it previously failed, then density and supply are interchangeable levers and a density cap is a power workaround, not a fix for a separate defect.

Only after these results should a density cap be added to the filter, and its threshold chosen from measurement.

## Workaround until then

Print image-heavy pages with images and backgrounds disabled (Safari Reader view, or "print backgrounds" off). Text-heavy pages print reliably.

## Related

- The driver is [`klirichek/zj-58`](https://github.com/klirichek/zj-58) (CUPS filter `rastertozj` plus PPD). The archived [`adafruit/zj-58`](https://github.com/adafruit/zj-58) is an earlier variant of the same approach.
- The role that installs and configures all of this is `roles/zj58`.
- A plan to replace the C filter with an implementation we own is in [`docs/zj58-driver-rust-rewrite.md`](../docs/zj58-driver-rust-rewrite.md).
