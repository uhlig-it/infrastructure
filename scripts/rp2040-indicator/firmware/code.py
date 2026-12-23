import time

import board
import digitalio
import neopixel_write
import usb_cdc

# The onboard WS2812 is on GP16 (board.NEOPIXEL).
LED_PIN = getattr(board, "NEOPIXEL", board.GP16)
LED = digitalio.DigitalInOut(LED_PIN)
LED.direction = digitalio.Direction.OUTPUT
SERIAL = usb_cdc.data
MAX_BLINK_COUNT = 100
MAX_INTERVAL_MS = 5000


def clamp(value, low, high):
    return max(low, min(high, value))


def write_color(r, g, b):
    # WS2812 expects GRB byte order. Do not print here: console writes block
    # when no host reads the console CDC and would stall LED handling.
    neopixel_write.neopixel_write(LED, bytearray([g, r, b]))


def handle(line):
    parts = line.split()
    if not parts:
        return

    if parts[0] == "color" and len(parts) == 4:
        try:
            r, g, b = (clamp(int(value), 0, 255) for value in parts[1:4])
        except ValueError:
            return
        write_color(r, g, b)
        return

    if parts[0] == "off":
        write_color(0, 0, 0)
        return

    if parts[0] == "blink" and len(parts) == 6:
        try:
            interval_ms = clamp(int(parts[1]), 10, MAX_INTERVAL_MS)
            count = clamp(int(parts[2]), 0, MAX_BLINK_COUNT)
            r, g, b = (clamp(int(value), 0, 255) for value in parts[3:6])
        except ValueError:
            return

        delay = interval_ms / 1000.0
        for _ in range(count):
            write_color(r, g, b)
            time.sleep(delay)
            write_color(0, 0, 0)
            time.sleep(delay)


write_color(0, 0, 0)

if SERIAL is None:
    # boot.py did not enable the data port; keep the board alive but idle.
    while True:
        time.sleep(1)

buffer = b""

while True:
    waiting = SERIAL.in_waiting
    if waiting:
        data = SERIAL.read(waiting)
        buffer += data
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            try:
                handle(line.decode("utf-8").strip())
            except Exception:
                pass
    time.sleep(0.01)
