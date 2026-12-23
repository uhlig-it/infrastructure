# RP2350 indicator for the pi5 test keypad

A test indicator for the pi5 home alarm path. The production shop uses a blink(1) on `werkstatt/blink1/cmnd`; this uses a TENSTAR RP2350-Zero board with its onboard WS2812 as a serial LED and a small Go bridge on pi5 that subscribes to MQTT and drives the board over USB CDC.

The bridge subscribes directly to `home/keypad/feedback` and maps `denied` and `locked` to the same patterns as the production `werkstatt` router. It does not exercise `mqtt-router`; the production router mapping is tested separately.

## Hardware

- TENSTAR RP2350-Zero, pin-compatible with the RP2040-Zero layout. The vendor pinout doc puts the onboard WS2812 on GPIO16 (`board.NEOPIXEL` in the CircuitPython build below); the LED test confirmed it.
- The board's ROM bootloader reports `2e8a:000f Raspberry Pi RP2350 Boot` (RP2040 is `2e8a:0003`). The `Waveshare Electronics` / `RP2350-Zero` USB strings and `Board ID:waveshare_rp2350_zero` come from the CircuitPython build, not from the hardware.
- USB-C data cable from the board to pi5. The board is powered from USB.

## Flash CircuitPython

1. Download CircuitPython 11.0.1 for the pin-compatible Waveshare RP2350-Zero: <https://downloads.circuitpython.org/bin/waveshare_rp2350_zero/en_US/adafruit-circuitpython-waveshare_rp2350_zero-en_US-11.0.1.uf2>.
2. Hold the board's BOOT button, press RESET, and release BOOT. The bootloader drive appears (label `RP2350`; `sda1` on pi5).
3. Copy the UF2 to the bootloader drive; the board reboots and appears as `CIRCUITPY`.
4. Copy `firmware/boot.py` and `firmware/code.py` to the `CIRCUITPY` drive and eject it.
5. Replug the board. On pi5, `ls -l /dev/ttyACM*` shows two devices: the CircuitPython console (`ttyACM0`) and the data port (`ttyACM1`). The stable symlinks are under `/dev/serial/by-id/` (`...-if00` console, `...-if02` data); the bridge uses `/dev/ttyACM1` by default and accepts `-device` with the `-if02` symlink if the numbering changes.

`boot.py` enables the second CDC data port. `code.py` drives the WS2812 with `neopixel_write` directly, so no extra CircuitPython libraries are needed.

Two firmware details matter on this board:

- The data loop reads only the bytes currently waiting (`in_waiting`). CircuitPython's `read(n)` waits for `n` bytes by default, so the earlier `read(64)` swallowed short lines such as `color 0 255 0\n` and never ran a command.
- The firmware writes nothing to the USB console. `print()` blocks when no host reads the console CDC, which stalled a blink mid-command (LED stuck on red) until the console was read. Keep the command path silent.

## Firmware protocol

Line-oriented commands on the data port:

- `color R G B` sets the LED to RGB values 0-255.
- `off` sets the LED to black.
- `blink INTERVAL_MS COUNT R G B` blinks the color `COUNT` times at `INTERVAL_MS` per on/off phase.

Test the board before starting the bridge (stop the bridge first if it is running):

```sh
sudo sh -c 'printf "color 0 255 0\n" > /dev/ttyACM1'   # green
sudo sh -c 'printf "off\n" > /dev/ttyACM1'             # off
sudo sh -c 'printf "blink 120 3 255 0 0\n" > /dev/ttyACM1'   # three red blinks
```

The host does not need to assert DTR/RTS; raw termios plus a short line is enough.

## Build and run the bridge

Build on the controller for the pi5:

```sh
cd scripts/rp2040-indicator/bridge
go test ./...
GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go build -o /tmp/rp2040-indicator .
scp /tmp/rp2040-indicator pi5:/tmp/rp2040-indicator
```

Run it on pi5 with the keypad service's existing MQTT credential and the `home` prefix:

```sh
ssh pi5
sudo systemd-run --unit=rp2040-indicator --collect \
  --property=EnvironmentFile=/etc/mqtt-keypad.conf \
  /tmp/rp2040-indicator \
    -device /dev/ttyACM1 \
    -topic home/keypad/feedback \
    -client-id rp2040-indicator-pi5 \
    -verbose
```

Logs: `sudo journalctl -u rp2040-indicator -f`. Stop it with `sudo systemctl stop rp2040-indicator`.

The bridge reads `MQTT_URL`, `MQTT_USER` and `MQTT_PASSWORD` from the environment; the other values in `/etc/mqtt-keypad.conf` (including `KEYPAD_PIN`) are ignored and never logged. The client id is distinct from the production `mqtt-blink1` and `mqtt-router` clients.

## Test the keypad feedback

1. Confirm the home test alarm is `armed_away`; while it is `disarmed` the keypad does not compare the PIN and produces no feedback. The test alarm state is in `/opt/home-alarm/state/state.json` and `docker logs home-alarm`.
2. If the test fixture inputs were cleared, publish them first so the alarm can arm again: `scripts/home-alarm-fixture.sh setup` (from the infrastructure checkout, with the vault password available).
3. Start the bridge as above and watch `sudo journalctl -u rp2040-indicator -f`.
4. Enter a wrong PIN and press Enter on the pi5 keypad. The LED should blink red 3 times at 120 ms; `home/alarm/events` shows a `keypad` event with `result: denied`; the alarm state does not change.
5. Enter a wrong PIN three times. The third attempt publishes `locked` and the LED should blink red 6 times at 120 ms; the keypad then locks out for 60 seconds.
6. To clear the lockout, wait 60 seconds, disarm via the home alarm command path, or restart `mqtt-keypad` on pi5 (`sudo systemctl restart mqtt-keypad`). The in-memory lockout resets on restart.
7. Enter the correct PIN and press Enter. The alarm disarms and `home/alarm/events` shows `action: disarm`, `result: ok`; the LED gives no `denied` pattern.
8. To re-arm, enter `*0` and press Enter while the fixture inputs are set. The alarm goes to `arming` and, after the 5 s exit delay, `armed_away`.

The bridge also accepts the blink(1) JSON command shape (`{"color":...}` and `{"blink":...}`). To test that path, run it with `-topic home/blink1/cmnd` and publish the JSON shape instead of the bare feedback result.
