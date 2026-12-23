# RP2350 indicator for the pi5 test keypad

A test indicator for the pi5 home alarm path. The production shop uses a blink(1) on `werkstatt/blink1/cmnd`; this uses a TENSTAR RP2350-Zero board with its onboard WS2812 as a serial LED and a small Go bridge on pi5 that subscribes to MQTT and drives the board over a single USB CDC port.

The bridge subscribes directly to `home/keypad/feedback` and maps `denied` and `locked` to the same patterns as the production `werkstatt` router: 3 red blinks at 120 ms for `denied`, 6 red blinks at 120 ms for `locked`. It does not exercise `mqtt-router`; the production router mapping is tested separately. This test indicator deliberately has no feedback for a correct PIN or an arm/disarm transition: `mqtt-keypad` publishes only `denied`/`locked` on `<prefix>/keypad/feedback`, while the production blink(1) receives red on arm and green on disarm directly from `shop-alarm` on `<prefix>/blink1/cmnd`. On pi5 nothing subscribes to `home/blink1/cmnd`.

## Hardware

- TENSTAR RP2350-Zero, pin-compatible with the RP2040-Zero layout. The onboard WS2812 is on GPIO16.
- The ROM bootloader reports `2e8a:000f Raspberry Pi RP2350 Boot`; the flashed C firmware enumerates as a single USB CDC (`2e8a:0009`, product `Pico`) on `/dev/ttyACM0` with the stable symlink `/dev/serial/by-id/usb-Raspberry_Pi_Pico_B82FB9D80B4417BA-if00` on pi5.
- USB-C data cable from the board to pi5. The board is powered from USB.

## Firmware

The firmware is pure C using the Pico SDK, in `firmware-pico/`:

- `main.c`: single USB CDC via `stdio_init_all()` with `pico_enable_stdio_usb(rp2040_indicator 1)`; UART stdio is disabled. The main loop polls `getchar_timeout_us(1000)` and parses line-oriented commands. Blink handling blocks with `sleep_ms`, which is fine for a dedicated indicator.
- `ws2812.pio`: the canonical WS2812 PIO program from `pico-examples`, 800 kHz, GRB byte order.
- `CMakeLists.txt`, `pico_sdk_import.cmake`: SDK build.

Line-oriented protocol on the CDC port (`\n` terminated, `\r` ignored):

- `color R G B` sets the LED to RGB values clamped to 0-255.
- `off` sets the LED to black.
- `blink INTERVAL_MS COUNT R G B` blinks the color `COUNT` times at `INTERVAL_MS` per on/off phase; the interval is clamped to 10-5000 ms and the count to 0-100.
- `boot` enters the RP2350 ROM USB bootloader (`reset_usb_boot(0, 0)`), so the board can be reflashed without holding BOOT and pressing RESET.

The firmware writes nothing back to the USB port. Lines may be split across USB writes; overlong lines are discarded.

## Build the firmware

Prerequisites on the build machine (the Mac, not pi5): CMake, the Arm GNU toolchain (`arm-none-eabi-gcc`, tested with 13.3.rel1), and the Pico SDK (tested with 2.3.1) with the `lib/tinyusb` submodule initialized.

```sh
export PICO_SDK_PATH=/path/to/pico-sdk
cmake -S scripts/rp2040-indicator/firmware-pico -B build-rp2040-indicator -DPICO_BOARD=pico2 -DCMAKE_BUILD_TYPE=Release
cmake --build build-rp2040-indicator -j
```

This produces `build-rp2040-indicator/rp2040_indicator.uf2`. `PICO_BOARD=pico2` selects RP2350; the LED pin is hardcoded to GPIO16 in `main.c`.

## Flash the firmware

From a board not yet running this firmware, enter the ROM bootloader by holding BOOT and pressing RESET, then copy the UF2 to the `RP2350` mass-storage volume and eject it.

From a board already running this firmware, send `boot` to its CDC port; it re-enumerates as the `RP2350` volume. Copy the UF2 and eject; it reboots into the firmware as a single CDC port.

```sh
printf 'boot\n' > /dev/ttyACM0   # on pi5, once the C firmware is running
```

The CDC symlink changes from the old CircuitPython interfaces to the single-CDC one shown under Hardware; point the bridge `-device` at the new symlink.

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
    -device /dev/serial/by-id/usb-Raspberry_Pi_Pico_B82FB9D80B4417BA-if00 \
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
7. Enter the correct PIN and press Enter. The alarm disarms and `home/alarm/events` shows `action: disarm`, `result: ok`; this test indicator gives no feedback for a correct PIN (the production blink(1) turns green from `shop-alarm`'s disarm sequence).
8. To re-arm, enter `*0` and press Enter while the fixture inputs are set. The alarm goes to `arming` and, after the 5 s exit delay, `armed_away`.
9. The bridge also accepts the blink(1) JSON command shape (`{"color":...}` and `{"blink":...}`). To test that path, run it with `-topic home/blink1/cmnd` and publish the JSON shape instead of the bare feedback result.
