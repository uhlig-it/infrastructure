package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	mqtt "github.com/eclipse/paho.mqtt.golang"
)

const (
	defaultTopic    = "home/keypad/feedback"
	defaultDevice   = "/dev/ttyACM1"
	defaultClientID = "rp2040-indicator-pi5"
)

type blinkColor struct {
	R int `json:"r"`
	G int `json:"g"`
	B int `json:"b"`
}

type blinkSpec struct {
	IntervalMS int        `json:"interval_ms"`
	Count      int        `json:"count"`
	Color      blinkColor `json:"color"`
}

type blink1Command struct {
	Color *blinkColor `json:"color"`
	Blink *blinkSpec  `json:"blink"`
}

// commandForPayload accepts either the keypad's bare feedback result or the
// blink(1) JSON command shape, so the bridge can test either topic.
func commandForPayload(payload []byte) (string, bool) {
	text := strings.TrimSpace(string(payload))

	switch text {
	case "denied":
		return "blink 120 3 255 0 0", true
	case "locked":
		return "blink 120 6 255 0 0", true
	}

	var cmd blink1Command

	err := json.Unmarshal(payload, &cmd)

	if err != nil {
		return "", false
	}

	if cmd.Color != nil {
		return fmt.Sprintf("color %d %d %d", clamp(cmd.Color.R), clamp(cmd.Color.G), clamp(cmd.Color.B)), true
	}

	if cmd.Blink != nil {
		if cmd.Blink.IntervalMS < 10 || cmd.Blink.Count < 0 || cmd.Blink.Count > 100 {
			return "", false
		}

		return fmt.Sprintf("blink %d %d %d %d %d", cmd.Blink.IntervalMS, cmd.Blink.Count, clamp(cmd.Blink.Color.R), clamp(cmd.Blink.Color.G), clamp(cmd.Blink.Color.B)), true
	}

	return "", false
}

func clamp(value int) int {
	if value < 0 {
		return 0
	}
	if value > 255 {
		return 255
	}

	return value
}

func sendCommand(w io.Writer, payload []byte) bool {
	command, ok := commandForPayload(payload)

	if !ok {
		return false
	}

	_, err := fmt.Fprintf(w, "%s\n", command)

	return err == nil
}

func main() {
	topic := flag.String("topic", defaultTopic, "MQTT topic to subscribe to")
	device := flag.String("device", defaultDevice, "serial device of the RP2040 data port")
	clientID := flag.String("client-id", defaultClientID, "MQTT client id")
	verbose := flag.Bool("verbose", false, "log received MQTT messages")
	flag.Parse()

	port, err := openSerial(*device)

	if err != nil {
		log.Fatalf("open serial %s: %v", *device, err)
	}
	defer port.Close()

	if _, err := port.Write([]byte("color 0 0 0\n")); err != nil {
		log.Fatalf("reset LED: %v", err)
	}

	mqttURL := os.Getenv("MQTT_URL")
	if mqttURL == "" {
		mqttURL = "tcp://localhost:1883"
	}

	opts := mqtt.NewClientOptions().
		AddBroker(mqttURL).
		SetClientID(*clientID).
		SetCleanSession(true).
		SetAutoReconnect(true).
		SetConnectRetry(true).
		SetConnectRetryInterval(5 * time.Second)

	if user := os.Getenv("MQTT_USER"); user != "" {
		opts.SetUsername(user)
		opts.SetPassword(os.Getenv("MQTT_PASSWORD"))
	}

	opts.SetOnConnectHandler(func(client mqtt.Client) {
		log.Printf("connected to MQTT; subscribing to %s", *topic)

		token := client.Subscribe(*topic, 0, func(_ mqtt.Client, msg mqtt.Message) {
			if *verbose {
				log.Printf("received %q on %s", string(msg.Payload()), msg.Topic())
			}

			if !sendCommand(port, msg.Payload()) {
				log.Printf("ignored payload %q on %s", string(msg.Payload()), msg.Topic())
			}
		})

		go func() {
			token.Wait()

			if token.Error() != nil {
				log.Printf("subscribe failed: %v", token.Error())
			}
		}()
	})

	opts.OnConnectionLost = func(_ mqtt.Client, err error) {
		log.Printf("MQTT connection lost: %v", err)
	}

	client := mqtt.NewClient(opts)
	if token := client.Connect(); token.Wait() && token.Error() != nil {
		log.Fatalf("MQTT connect failed: %v", token.Error())
	}

	signals := make(chan os.Signal, 1)
	signal.Notify(signals, syscall.SIGINT, syscall.SIGTERM)
	<-signals

	client.Disconnect(250)
	_, _ = port.Write([]byte("color 0 0 0\n"))
}
