package main

import (
	"bytes"
	"testing"
)

func TestCommandForPayload(t *testing.T) {
	tests := []struct {
		name    string
		payload string
		want    string
		ok      bool
	}{
		{name: "denied", payload: "denied", want: "blink 120 3 255 0 0", ok: true},
		{name: "locked", payload: "locked", want: "blink 120 6 255 0 0", ok: true},
		{name: "color", payload: `{"color":{"r":0,"g":255,"b":0}}`, want: "color 0 255 0", ok: true},
		{name: "blink", payload: `{"blink":{"interval_ms":120,"count":3,"color":{"r":255,"g":0,"b":0}}}`, want: "blink 120 3 255 0 0", ok: true},
		{name: "clamped color", payload: `{"color":{"r":300,"g":-1,"b":12}}`, want: "color 255 0 12", ok: true},
		{name: "invalid blink interval", payload: `{"blink":{"interval_ms":1,"count":3,"color":{"r":255,"g":0,"b":0}}}`, ok: false},
		{name: "invalid blink count", payload: `{"blink":{"interval_ms":120,"count":101,"color":{"r":255,"g":0,"b":0}}}`, ok: false},
		{name: "unknown", payload: "ok", ok: false},
		{name: "invalid json", payload: `{`, ok: false},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got, ok := commandForPayload([]byte(tt.payload))

			if ok != tt.ok {
				t.Fatalf("commandForPayload(%q) ok = %v, want %v", tt.payload, ok, tt.ok)
			}

			if got != tt.want {
				t.Fatalf("commandForPayload(%q) = %q, want %q", tt.payload, got, tt.want)
			}
		})
	}
}

func TestSendCommand(t *testing.T) {
	var buf bytes.Buffer

	if !sendCommand(&buf, []byte("denied")) {
		t.Fatal("sendCommand(denied) returned false")
	}

	if got, want := buf.String(), "blink 120 3 255 0 0\n"; got != want {
		t.Fatalf("serial output = %q, want %q", got, want)
	}

	buf.Reset()

	if sendCommand(&buf, []byte("unknown")) {
		t.Fatal("sendCommand(unknown) returned true")
	}

	if buf.Len() != 0 {
		t.Fatalf("serial output = %q, want empty", buf.String())
	}
}
