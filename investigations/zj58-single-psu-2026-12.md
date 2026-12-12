# ZJ-58 and the Pi from one 12 V supply — December 2026

Investigated 2026-12-12 on paper only. **Status: proposed, not built.** The question: can the Pi Zero 2 W host `thermoking` and the ZJ-58 share the printer's 12 V brick, with a 12 V→5 V buck and the Pi mounted inside the printer housing? The answer is yes, and the current budget is not the constraint. The constraints are the tap point, the printer's switching transients on the 12 V rail, and the quality of the 5 V the Pi sees.

## The proposal

Take 12 V from the printer, feed it to a [QIQIAZI 12/24 V → 5 V buck (ASIN B0F9FLF6QB)](https://www.amazon.de/dp/B0F9FLF6QB), and power the Pi from the buck. Mount the Pi inside the printer so there is one cable to the wall and a short USB run to the printer. The listing describes a synchronous buck with 9–36 V input, adjustable 5–5.3 V output, up to 5 A / 30 W, a USB-A output port, sold as a 5-pack.

These figures come from the listing and were not measured; the only hardware verified here is the printer's existing behaviour, recorded below.

## What the existing evidence fixes

Everything the earlier investigations established still applies and bounds this design:

- The printer draws about 750 mA at 12 V on average, with higher peaks while the head fires. The 300 mA supply that shipped with it was the root cause of the stalls, `-EPROTO` errors and USB disconnects; the unit in use is rated 12 V / 3.75 A. See [`zj58-printing-2026-12.md`](zj58-printing-2026-12.md), finding 6.
- A printer power-cycle can wedge the Pi's `dwc_otg` port; a powered hub between Pi and printer is the hardware prevention, and the watchdog reboots the Pi as the software recovery. See [`zj58-usb-wedge-2026-12.md`](zj58-usb-wedge-2026-12.md).
- The runbook's remedy for a wedged printer is to power-cycle it and let the host re-enumerate. See [`docs/zj58-runbook.md`](../docs/zj58-runbook.md).

The peak current was never measured directly. It is inferred from the 300 mA supply collapsing under dense output, which puts the peaks well above 0.75 A but not at a known number. Any budget below therefore treats the printer's peak as an estimate.

## Power budget

The Pi Zero 2 W takes 5 V; Raspberry Pi's own guidance for it is a 2.5 A supply, but the board draws far less. Typical headless load with WiFi is roughly 0.15–0.35 A, with short peaks around 0.6 A. Through a buck at 80–90 % efficiency that is well under a third of an amp at 12 V.

| load | typical | peak (est.) |
| --- | --- | --- |
| ZJ-58 | 0.75 A @ 12 V | 2–2.5 A @ 12 V |
| Pi Zero 2 W via buck (0.15–0.35 A, 0.6 A peak @ 5 V) | 0.17 A @ 12 V | 0.3 A @ 12 V |
| **total** | **~0.9 A** | **~2.7 A** |

Against 3.75 A that leaves about 1 A of headroom at peak and roughly 2.8 A typically. The buck's own dissipation is trivial: 1.75 W at typical load through an 85 % converter is about 0.3 W, and even the 3 W peak is about 0.5 W. Heat is not a design issue.

The caveat is the brick, not the buck. Cheap 12 V bricks are often over-rated, and this host's entire history is a supply that looked adequate and was not. Measure 12 V at the printer's DC jack during a dense print with the Pi attached; if it sags below about 11 V the brick is marginal regardless of its label.

## The module

A 5 A converter driving a ~0.5 A load is derated by an order of magnitude, which is the right way to use a no-name module: the stated rating is not being leaned on. Three things still need doing.

1. **Set the output before the Pi is connected.** Power the buck from 12 V, dial it to about 5.15 V, then re-check with the Pi booted and loaded. The Pi tolerates 4.75–5.25 V at its input, so 5.15 V at the module leaves room for cable drop without overshooting. Seal the trimpot with nail polish or a dab of hot glue afterwards; a vibrating printer is exactly how an unsealed pot drifts.
2. **Add bulk capacitance.** 470 µF/25 V on the input, 1000 µF/10 V plus 100 nF on the output, and 100–470 µF at the Pi end. The printer's head switches high current at kilohertz rates and those transients reach the buck's input.
3. **Fuse the branch.** A 1 A slow-blow fuse or polyfuse on the 12 V tap protects the wiring and limits the energy if the buck fails input-to-output short. A 15 V TVS on the input and a 5 V TVS on the output are optional belt-and-braces; they clamp, they do not guarantee survival, and the fuse is the part that actually matters.

The module's USB-A port is convenient for a short micro-USB lead to the Pi, but the listing also mentions fast charging, so treat the port as unknown until measured: check with a meter that it sits at the set 5.15 V and does not wait for a negotiation before plugging the Pi in. The 5-pack is useful: keep a spare, and replace rather than repair a module that has been cooked.

## Wiring and tap point

- **Tap the raw 12 V at the DC input, before any printer on/off switch.** That is the unregulated input the brick supplies; do not tap an internal regulated rail. Check polarity with a meter (almost certainly centre-positive) before connecting the buck.
- **Ground is already shared** with the printer through the USB cable. The buck's input ground joins the same node at the DC jack, so there is no loop; star it there rather than at two different points.
- **Feed the Pi through its `PWR IN` micro-USB port**, not the GPIO 5 V pins. The GPIO route bypasses the port's input protection, and the Zero's protection is minimal to begin with. Keep the buck→Pi lead short and thick.
- **Use a short, strain-relieved USB data lead** from the Pi's other micro-USB port to the printer. This is a second, smaller win: the wedge investigation points at cable and port as variables, and a short internal cable removes one of them.

The tap point decides what a printer power-cycle does. With the tap before the printer's switch, switching the printer off power-cycles only the printer and leaves the Pi running, which is exactly the runbook's remedy and keeps the watchdog's re-enumeration path meaningful. If the printer has no switch, then unplugging the brick cuts the Pi as well: that guarantees wedge recovery because the Pi reboots, but it is a hard power cut on an SD-card root filesystem every time. Repeated hard cuts risk the card; if that is the only way to power-cycle, either accept the risk knowingly or keep the Pi on its own 5 V supply.

## Mounting inside the housing

- **Antenna.** The Zero 2 W's WiFi antenna is on the board edge. Keep it against the plastic side and away from the printer's metal mechanism and base, then compare RSSI with the current reading. A metal enclosure or a mechanism alongside that antenna will quietly degrade the link the whole design depends on.
- **Vibration.** The feed motor runs constantly. Use rubber grommets or foam tape, zip-tie the USB connectors, and secure the SD card; both walk out under vibration.
- **Heat and EMI.** Keep the Pi away from the print head and motor driver. The head is hot and the motor driver is the noisiest thing on the 12 V rail.
- **Serviceability.** Put the board where the SD card and the `PWR IN` port remain reachable without dismantling the printer, and label the two micro-USB ports; they are identical to look at.

## What could bite

| risk | why | mitigation |
| --- | --- | --- |
| printer transients on 12 V | head and motor switching at kilohertz rates | input bulk cap, ferrite bead, short twisted input leads, TVS |
| buck fails input-to-output short | puts 12 V on the Pi's 5 V rail | 1 A input fuse, 5 V TVS on the output |
| undervoltage at the Pi | thin or long micro-USB lead, 5 V set too low | set 5.15 V under load, short thick lead, 100–470 µF at the Pi |
| WiFi degradation | antenna next to metal | plastic-side mounting, RSSI check |
| hard power cut | brick unplugged or no printer switch | tap before the switch if one exists; otherwise accept or keep a separate 5 V supply |
| shared single point of failure | one brick now feeds both | keep a spare module and a spare brick; the watchdog already handles a printer that is merely absent |

A failed buck is the one failure that can damage the Pi rather than merely stop it. The input fuse and output clamp are cheap and worth fitting even though they are not a guarantee.

## Test plan

Bench the buck first, then bring the system up in stages, using the telemetry the role already provides:

1. **Buck alone.** 12 V in, no load, set 5.15 V; then a 1 A dummy load and check the output holds and the ripple stays under about 100 mV peak-to-peak.
2. **Pi alone.** Boot on the buck, then check `vcgencmd get_throttled` stays `0x0` and `vcgencmd measure_volts` under load.
3. **Printer and Pi together.** Run a dense print and watch `dmesg` for re-enumeration and `get_throttled` for undervoltage bits, alongside `zj58_usb_present` and `zj58_usb_wedged` from `/var/lib/node_exporter/zj58.prom`.

Undervoltage bits (`0x50000`-style values) or repeated re-enumeration almost always mean cable drop or missing bulk capacitance, not a bad module. Raise to 5.2 V and shorten or thicken the run before replacing anything.

## Alternatives

- **An isolated module.** A Mean Well `DDR-15G-5` (9–36 V in, 5 V/3 A, 15 W, 1.5 kV isolation) costs around €20 and breaks the ground path to the printer's noisy rail. For a device that lives inside a printer and is awkward to service, that is the more defensible choice than a no-name module.
- **Keep a separate 5 V supply.** Simplest and isolates faults, at the cost of a second outlet and cable and no reason to put the Pi inside the housing.
- **A powered hub.** Orthogonal but complementary: a 5 V/2 A buck can feed both the Pi and a small powered hub, which addresses the `dwc_otg` wedge at the same time. Check the total against the buck's real continuous rating.

## Conclusions

- The current budget is not the constraint: about 2.7 A at peak against a 3.75 A brick, with the Pi contributing well under a third of an amp at 12 V.
- Tap the 12 V at the DC input, before the printer's switch if it has one, and fuse the branch.
- The Pi needs a clean 5.15 V, not merely 5 A of headroom: set the output under load, add bulk capacitance, and feed the `PWR IN` port.
- The real risks are the printer's transients and a buck that fails short, both mitigated cheaply; the shared brick itself is a single point of failure that the watchdog already tolerates for an absent printer.
- Mounting the Pi inside the housing shortens the USB cable, which helps the known wedge class, but the antenna must stay clear of metal.
- Nothing here is verified until the staged test plan has run; this note records the design and its reasoning, not a result.

## Related

- Power supply root cause and measured printer load: [`zj58-printing-2026-12.md`](zj58-printing-2026-12.md).
- USB port wedge, powered-hub prevention and watchdog recovery: [`zj58-usb-wedge-2026-12.md`](zj58-usb-wedge-2026-12.md).
- Role, wiring notes and the power-supply summary: [`roles/zj58/README.md`](../roles/zj58/README.md).
- Operator cheat sheet, including the power-cycle remedy: [`docs/zj58-runbook.md`](../docs/zj58-runbook.md).
