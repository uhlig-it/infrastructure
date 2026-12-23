#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hardware/clocks.h"
#include "hardware/pio.h"
#include "pico/bootrom.h"
#include "pico/stdlib.h"

#include "ws2812.pio.h"

// Onboard WS2812 of the TENSTAR RP2350-Zero (pin-compatible RP2040-Zero).
#define WS2812_PIN 16
#define WS2812_FREQ 800000.0f

#define MAX_BLINK_COUNT 100
#define MIN_INTERVAL_MS 10
#define MAX_INTERVAL_MS 5000

// Long enough for any valid command: "blink 5000 100 255 255 255" is 27 bytes.
#define LINE_BUFFER_SIZE 128

static PIO led_pio;
static uint led_sm;

static void led_put(uint8_t r, uint8_t g, uint8_t b) {
    // WS2812 expects GRB byte order; the PIO program shifts out 24 bits.
    uint32_t grb = ((uint32_t)g << 16) | ((uint32_t)r << 8) | (uint32_t)b;
    pio_sm_put_blocking(led_pio, led_sm, grb << 8u);
    // Hold the line low long enough for the LEDs to latch.
    sleep_us(300);
}

static bool parse_number(const char *text, long *out) {
    char *end = NULL;

    errno = 0;
    long value = strtol(text, &end, 10);

    if (errno != 0 || end == text || *end != '\0') {
        return false;
    }

    *out = value;

    return true;
}

static int clamp_long(long value, int low, int high) {
    if (value < low) {
        return low;
    }

    if (value > high) {
        return high;
    }

    return (int)value;
}

static void handle_line(char *line) {
    char *tokens[8];
    size_t count = 0;
    char *save = NULL;

    for (char *tok = strtok_r(line, " \t\r\n", &save);
         tok != NULL && count < sizeof(tokens) / sizeof(tokens[0]);
         tok = strtok_r(NULL, " \t\r\n", &save)) {
        tokens[count++] = tok;
    }

    if (count == 0) {
        return;
    }

    if (strcmp(tokens[0], "off") == 0) {
        led_put(0, 0, 0);
        return;
    }

    if (strcmp(tokens[0], "boot") == 0) {
        // Reboot into the ROM USB bootloader (RP2350 mass storage) so the
        // board can be reflashed without touching BOOT and RESET.
        led_put(0, 0, 0);
        reset_usb_boot(0, 0);
        return;
    }

    if (strcmp(tokens[0], "color") == 0 && count == 4) {
        long r, g, b;

        if (!parse_number(tokens[1], &r) || !parse_number(tokens[2], &g) || !parse_number(tokens[3], &b)) {
            return;
        }

        led_put((uint8_t)clamp_long(r, 0, 255), (uint8_t)clamp_long(g, 0, 255), (uint8_t)clamp_long(b, 0, 255));
        return;
    }

    if (strcmp(tokens[0], "blink") == 0 && count == 6) {
        long interval, repeats, r, g, b;

        if (!parse_number(tokens[1], &interval) || !parse_number(tokens[2], &repeats) ||
            !parse_number(tokens[3], &r) || !parse_number(tokens[4], &g) || !parse_number(tokens[5], &b)) {
            return;
        }

        int interval_ms = clamp_long(interval, MIN_INTERVAL_MS, MAX_INTERVAL_MS);
        int blink_count = clamp_long(repeats, 0, MAX_BLINK_COUNT);
        uint8_t red = (uint8_t)clamp_long(r, 0, 255);
        uint8_t green = (uint8_t)clamp_long(g, 0, 255);
        uint8_t blue = (uint8_t)clamp_long(b, 0, 255);

        for (int i = 0; i < blink_count; i++) {
            led_put(red, green, blue);
            sleep_ms((uint32_t)interval_ms);
            led_put(0, 0, 0);
            sleep_ms((uint32_t)interval_ms);
        }

        return;
    }
}

int main(void) {
    stdio_init_all();

    led_pio = pio0;
    led_sm = pio_claim_unused_sm(led_pio, true);
    uint offset = pio_add_program(led_pio, &ws2812_program);
    ws2812_program_init(led_pio, led_sm, offset, WS2812_PIN, WS2812_FREQ, false);

    led_put(0, 0, 0);

    char line[LINE_BUFFER_SIZE];
    size_t length = 0;
    bool discarding = false;

    for (;;) {
        int c = getchar_timeout_us(1000);

        if (c == PICO_ERROR_TIMEOUT) {
            continue;
        }

        if (c == '\r') {
            continue;
        }

        if (c == '\n') {
            if (!discarding && length > 0) {
                line[length] = '\0';
                handle_line(line);
            }

            length = 0;
            discarding = false;
            continue;
        }

        if (discarding) {
            continue;
        }

        if (length + 1 >= sizeof(line)) {
            discarding = true;
            length = 0;
            continue;
        }

        line[length++] = (char)c;
    }
}
