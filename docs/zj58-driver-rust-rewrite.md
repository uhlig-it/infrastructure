# Replacing `rastertozj` with a Rust driver — plan

Status: planned, not started. The investigation that prompted it is complete and its outcome matters here: [`investigations/zj58-printing-2026-12.md`](../investigations/zj58-printing-2026-12.md) found the printing failures were caused by an underpowered printer supply, not by the filter. **No defect in `rastertozj` is known**, and no filter change is required today. This plan is therefore a maintainability decision — own the code, control its behaviour, and make it testable — rather than a fix for a live problem.

## Why own the driver

The ZJ-58 support we depend on is [`klirichek/zj-58`](https://github.com/klirichek/zj-58): a CUPS filter (`rastertozj`, written in C) plus a PPD. It has been dormant since 2019. It works, but we own none of it, cannot test it, and have already hit two of its rough edges:

- it crashes with a segmentation fault when the `PPD` environment variable is unset (which makes debugging filters harder than it needs to be),
- its behaviour (blank-line handling, block height, page feeding) is fixed and undocumented in the code, so any future printer quirk has to be worked around outside the filter.

Patching a pinned upstream commit works for a one-off change, but not for a codebase we want to test and evolve. The archived [`adafruit/zj-58`](https://github.com/adafruit/zj-58) is an earlier variant of the same design and is not an alternative.

The driver's job is small and well understood: read CUPS raster on stdin, write ESC/POS on stdout. Most of the value is in owning it and in the test harness.

## Scope

In scope:

- A CUPS filter that replaces `rastertozj` byte-for-byte for the ZJ-58 (and, by extension, the other ESC/POS printers the upstream filter supports).
- Configuration knobs, defaulting to current behaviour.
- A golden-file harness comparing the new filter against the upstream one.

Out of scope:

- The CUPS backend. Transport stays with the `zj58` backend in `roles/zj58` (writes to `/dev/usb/lp0`); a filter cannot and should not do that.
- PPD generation. The existing `zj58.ppd` stays authoritative; we may add a task to patch its defaults, as the role already does for the page size.
- Other printer families, network transports, IPP Everywhere.

## Interface

CUPS starts a filter as `filter job-id user title copies options [file]`, with the PPD available through the `PPD` environment variable. `rastertozj` relies on both; note that it segfaults when `PPD` is unset, which the new implementation must not do.

- Input: the file named as the last argument, otherwise stdin.
- Output: device data on stdout, diagnostics on stderr, non-zero exit only for real failures.
- Options: parsed from the options argument, plus the per-page settings the CUPS raster header carries (the upstream filter reads page settings from the header, not from the PPD each time).

## Data formats

Input is CUPS raster v3 (`RaS3`), which is what the PPD advertises via `application/vnd.cups-raster`. Implementation notes:

- The 1796-byte page header is emitted once per page; field endianness follows the magic (`RaS3` little-endian, `RaS4`? — handle both, read the magic backwards).
- The ZJ-58 path is 1 bit per pixel, chunky, at 203×203 dpi; width comes from the raster (`cupsWidth`), the maximum width from the PPD's `cupsModelNumber` (384 dots for this printer).
- Bytes per line can exceed the printable width; the upstream filter compresses each line to the head width and pads short reads with zeroes. Both behaviours must be preserved.

Output is the ESC/POS subset the upstream filter uses, and no more:

- `ESC @` at job start,
- `GS v 0` raster blocks of at most 24 lines, each followed by a flush,
- `ESC J n` for runs of blank lines (n ≤ 24, units of 1/44 inch),
- `GS V 1` for cuts, `ESC p` for the two cash drawers, when the PPD selects them.

Matching the upstream output exactly matters more than improving it: the printer has shown itself to react to small changes in block structure.

## Optional knobs

None of these is needed today; the 2026-12 investigation retired the density-cap and pacing hypotheses. They are listed so the design keeps room for them, and they stay off by default so a drop-in replacement is byte-identical:

- `--max-block-lines N` (default 24) — raster block height. Useful only for experiments against a printer whose buffering behaves differently.
- `--max-ink-percent P` (default: disabled) — thin scanlines above P percent dot coverage. This was the suspected mitigation for dense pages; it turned out the printer was under-powered, so this is a diagnostic, not a fix.
- `--pace-bytes-per-second B` (default: disabled) — write in chunks with a pause. Also a diagnostic: with an adequate supply the printer keeps up at full speed.

Knobs are passed as filter options (so the queue can set them via `lpadmin -o`), with a compiled-in default.

## Validation

A golden-file harness is milestone zero and outranks the implementation:

1. Collect CUPS rasters covering the interesting shapes: the one-line test page, the trip plan at 65 mm and 105 mm, a dense screenshot page, an all-blank page, a multi-page document, and a page whose width exceeds the head.
2. Run `rastertozj` and the new filter on each, with the same PPD and options, and compare stdout byte for byte.
3. Record per-block ink statistics in the harness, so a future density cap can be asserted numerically.

On-device checks after parity:

- print the same corpus through both filters on `thermoking`, with the USB error counter as the metric;
- keep the upstream filter installed as a fallback for one release, selected by changing the PPD's `cupsFilter` line.

## Milestones

- **M0** — harness plus raster reader plus CLI. Independently useful; no change to the appliance.
- **M1** — ESC/POS emitter with byte-identical output on the corpus.
- **M2** — knobs added behind options, defaults unchanged; harness extended to cover them.
- **M3** — role switches to the new filter; upstream remains available as a fallback for one release.

## Risks

- **Semantic drift.** The upstream filter encodes a decade of small decisions (blank tails, page feeding, option handling). The golden harness is the mitigation; without it, this rewrite should not proceed.
- **CUPS raster corner cases.** Big-endian rasters, 8-bit colour, and rasters wider than the head are untested paths today; the harness should cover at least the first and third.
- **Performance.** A Pi Zero 2 W runs this on every page; a simple per-line loop is far below the printer's own speed, so this is not expected to be a constraint.
- **Packaging.** The role currently builds the upstream project with CMake. A Rust filter means a toolchain on the build host or cross-compiled artefacts; decide this in M0, since it affects how the role installs the binary.

## Decision points

- After M1: whether parity is achievable on the whole corpus, or whether some pages legitimately need a different structure.
- Before M3: whether to keep the PPD generated by upstream `ppdc`, or maintain our own copy.
- Packaging: whether the role gains a Rust toolchain or consumes a pre-built binary.
