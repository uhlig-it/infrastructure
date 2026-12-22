# MQTT broker users (`mosquitto_users`)

This page inventories the broker identities the fleet uses and explains how to keep `mosquitto_users` in step with the live brokers. Both lists were seeded from the consumers in December 2026; the vaults are now the only copy of the passwords.

## How `mosquitto_users` is used

`mosquitto_users` is a **list of mappings**, each with `name` and `password`:

```yaml
mosquitto_users:
  - name: shop-alarm
    password: "..."
  - name: keypad
    password: "..."
```

Two different roles consume the same variable name:

- `roles/mosquitto` on **opus** renders `/opt/mosquitto/config/passwd` by running `mosquitto_passwd -b` for every entry, then runs the broker with `allow_anonymous false`.
- The external `uhlig-it.ansible-role-mosquitto-bridge` on **shop** does the same for `/etc/mosquitto/passwd` on the shop-local broker.

Treat `mosquitto_users` as the **master list**: the broker roles hash it, and consumers read their password from it. Do not keep a second copy in a service variable or URL.

## The list is desired state; the passwd file is live state

`mosquitto_passwd -b` only **adds or updates** users. Both broker roles loop `mosquitto_users`, never delete entries, and `file: state: touch` does not truncate the passwd file. Consequences:

- Adding an entry and running the broker's machine play creates or updates that user. Until the play runs, the entry exists only in the vault.
- Removing or renaming an entry does **not** revoke access; the hash stays in `/opt/mosquitto/config/passwd` (opus) or `/etc/mosquitto/passwd` (shop) until you delete it by hand.
- An empty list on a running broker locks nobody out: the existing passwd file keeps its users. It just cannot rebuild the host or rotate anything, and the keypad/shop-alarm deploys fail their assertions.

So the passwd file is the live state and the vault list is the desired/DR state. Keep the list complete enough to rebuild either broker from scratch.

## Scope: opus vs shop

The lists live with their brokers, not in `group_vars/all`:

- `inventory/host_vars/opus/secrets.yml` → `mosquitto_users` for the opus broker.
- `inventory/host_vars/shop/secrets.yml` → `mosquitto_users` for the shop-local broker.

Each broker role loops its own host's list, so every broker host must define it (use `[]` for none).

A consumer on another host reads the broker's list through `hostvars`:

- `inventory/host_vars/pi5/main.yml` sets `mqtt_broker_users: "{{ hostvars['opus'].mosquitto_users }}"` because pi5 publishes to opus.
- `inventory/host_vars/shop/main.yml` sets `mqtt_broker_users: "{{ mosquitto_users }}"` because shop uses its local broker.
- `roles/mqtt-keypad/defaults/main.yml` reads `hostvars['opus'].mosquitto_users` directly because the reader connects to opus.

`mqtt_broker_users` is the per-host pointer to "the broker I use"; plays that rebuild a URL password read it instead of hard-coding a host.

## Opus broker identities

| Broker user | Consumers | Where the password is configured |
|---|---|---|
| `shop-alarm` | the shop-alarm container (`roles/shop-alarm`) | opus list; the role reads it |
| `frigate` | Frigate, the availability guard (`mosquitto_stale_lwt_user`), the pi5 GPIO sensor, and the TouchKio kiosk on `ha-kiosk` | opus list; the three Ansible-managed consumers read it, the kiosk keeps a copy in `Arguments.json` |
| `github-heartbeat` | the heartbeat container (`playbooks/services/github-heartbeat.yml`) | opus list; read by the play |
| `mic-detector` | the `mic-smoke-test` helper (`playbooks/services/esp32-mic-node.yml`) | opus list; read by the play |
| `keypad` | the mqtt-keypad readers on `shop` (production) and `pi5` (development) (`mqtt_keypad_mqtt_url`) | opus list; the role reads it via `hostvars['opus']` |
| `mosquitto-exporter` | `mosquitto-prometheus-exporter` on opus | opus list; the play reads it (`mqtt` holds only endpoint/username) |
| `mqtt-router` | `mqtt-router` on opus | opus list; the play rebuilds the URL |
| `mqtt-bridge-shop` | the shop→opus bridge's `remote_username` | opus list; `machines/shop.yml` injects it into `mqtt_bridges` |
| `home-assistant` | Home Assistant's MQTT integration | opus list, entered once in the HA UI (not managed here) |
| `mic-node` | the ESP32 mic node firmware (home node uses opus) | flashed into the node's `secrets.h`; the same name appears in shop's list for the shop node |
| `gosund`, `sonoff`, `sds011`, `wled` | Tasmota, Sonoff, SDS011 and WLED devices pointing at opus | entered on the device (not managed here) |
| `uptime-kuma` | an MQTT monitor inside Uptime Kuma | entered in the Uptime Kuma UI |
| `geofency-mqtt-exporter` | a geofence→MQTT bridge that is not in this repo | external service config |
| `kiosk` | no consumer found; the TouchKio kiosk authenticates as `frigate` | verify on the device before pruning |

TouchKio on `ha-kiosk` is not a separate broker identity: its `Arguments.json` has `mqtt_user: frigate` (observed 2026-12-06), so it uses the `frigate` entry. There is no `touchkio` user to add, and the existing `kiosk` user is not used by TouchKio.

## Shop broker identities

| Broker user | Consumers | Where the password is configured |
|---|---|---|
| `shopalarm` | the door sensor on shop (`mqtt-gpio-binary-sensor`) | shop list; the play reads `mqtt_broker_users` |
| `blink1` | the blink(1) service on shop | shop list; the play rebuilds the URL |
| `switchbot` | `switchbot-mqtt` (`switchbot.username` in the shop vault) | shop list; the service template reads it |
| `mic-node` | the shop ESP32 mic node | flashed into the node's `secrets.h` |
| `gosund`, `sonoff`, `sds011` | devices on the shop LAN | entered on the device (not managed here) |

`mqtt-router` runs on **opus**, not shop, so it belongs to the opus list even though it routes workshop actors. Device usernames (`gosund`, `sonoff`, `sds011`, `mic-node`) appear in both lists because each broker needs the accounts of the devices that connect to it; the two entries may hold different passwords, which is why the lists are per-broker rather than global.

## Adding a broker user

1. Pick the broker the consumer connects to. `192.168.10.164` and `opus.tailnet-204f.ts.net` are opus; `127.0.0.1` and the shop LAN are the shop-local broker.
2. Add the entry to that broker's list with `ansible-vault edit inventory/host_vars/opus/secrets.yml` (or `host_vars/shop`):

   ```yaml
   mosquitto_users:
     - name: new-consumer
       password: "..."
   ```

3. Point the consumer at the list, never at a copy. Read the entry with `mosquitto_users | selectattr('name', 'equalto', 'new-consumer') | map(attribute='password') | first`, or keep the vaulted URL password-free and have the play rebuild it from `urlsplit` parts plus the list entry (see `playbooks/services/mqtt-router.yml` or `mqtt-blink1.yml`).
4. Regenerate the broker's passwd file: `ansible-playbook playbooks/machines/opus.yml --tags mosquitto,mqtt`, or `playbooks/machines/shop.yml`. The broker re-creates and connections drop briefly.
5. Deploy the consumer and verify with `mosquitto_sub` (below).

### Rebuilding a list from scratch

The passwd files hold hashes, so they cannot give the plaintext back. If a vault is lost, recover each password from a consumer that still has it and add it to the list in one `ansible-vault edit`:

- `docker inspect shop-alarm | grep MQTT_PASSWORD`, and the same for `github-heartbeat`.
- `sudo cat /etc/mic-smoke-test.conf` (opus).
- `sudo sed -n '/^mqtt:/,/^[^ ]/p' /opt/frigate/config/config.yml` (opus).
- `sudo cat /etc/mosquitto-prometheus-exporter.conf` (opus).
- `sudo systemctl cat mqtt-router` (opus).
- `sudo cat /etc/mqtt-gpio-binary-sensor.conf` and `/etc/mqtt-blink1.conf` (the respective hosts).
- `sudo sed -n 's/^remote_password //p' /etc/mosquitto/mosquitto.conf` (shop; treat as secret).
- Home Assistant: `sudo jq '.data.entries[] | select(.domain=="mqtt")' /opt/homeassistant/.storage/core.config_entries` (treat as secret).
- TouchKio: `Arguments.json` → `mqtt_password` is the **frigate** password (see below).

If you cannot recover a password and do not want to rotate it, **omit that identity**. The roles only add/update, so the existing hash survives; a placeholder would overwrite it and lock the consumer out.

## Verify after a change

- opus: `docker exec mosquitto mosquitto_sub -h 127.0.0.1 -u <user> -P '<pass>' -t '$SYS/broker/version' -C 1` for each identity.
- shop: the equivalent `mosquitto_sub` against `127.0.0.1:1883` for each local identity.
- `$SYS/broker/connection/shop.shop/state` is `1` on opus.
- Home Assistant's MQTT integration is loaded; the kiosk is connected; the Tasmota plugs read `Online`.
- After the readers are deployed, `werkstatt/keypad/available` is `online` on shop and `home/keypad/available` is `online` on pi5. The pi5 reader is paired with the home test alarm (`playbooks/services/home-alarm.yml`, ADR 0009), which answers `home/alarm/challenge/request`.
- Use `scripts/read-home-keypad.sh` to read `home/keypad/available` and other home keypad topics without putting the broker password on the command line.

## Pruning a user

The roles never delete. Remove a stale user by hand (`mosquitto_passwd -D /mosquitto/config/passwd <user>` on opus, `/etc/mosquitto/passwd` on shop) after confirming no consumer uses it, then delete the vault entry so a rebuild does not bring it back. Leave unknown-but-working users (Home Assistant, Tasmota) until each is mapped.

## Recovering the kiosk's MQTT password

On `ha-kiosk`, `Arguments.json` has `mqtt_user: frigate` and `mqtt_url: mqtt://192.168.10.164:1883` (observed 2026-12-06), so decrypting `mqtt_password` yields the **frigate** broker password, not a separate TouchKio credential. The value is stored as base64 of `ivHex:cipherHex`, encrypted with AES-256-CBC and a key derived from `scrypt(/etc/machine-id, "touchkio", 32)`. On the kiosk, as the kiosk user, this prints the password:

```sh
node -e 'const fs=require("fs"),crypto=require("crypto");const a=JSON.parse(fs.readFileSync(process.env.HOME+"/.config/touchkio/Arguments.json","utf8"));const k=crypto.scryptSync(fs.readFileSync("/etc/machine-id","utf8").trim(),"touchkio",32);const [iv,...ct]=Buffer.from(a.mqtt_password,"base64").toString("utf8").split(":");const d=crypto.createDecipheriv("aes-256-cbc",k,Buffer.from(iv,"hex"));process.stdout.write(d.update(Buffer.from(ct.join(":"),"hex"),"binary","utf8")+d.final("utf8"));'
```

This is the `frigate` MQTT **broker** password, not the Home Assistant login. It is obfuscation rather than a hard secret: anyone who can read the kiosk's `/etc/machine-id` can decrypt it, so the kiosk holds a credential that is also used by Frigate and the availability guard. Re-running `touchkio --setup` is the supported alternative.

No `node` on the kiosk? This Python 3 script derives the key with the standard library and decrypts with `cryptography`, `PyCryptodome`, or `openssl`:

```python
#!/usr/bin/env python3
import base64, hashlib, json, pathlib, subprocess, sys, tempfile

args_path = pathlib.Path.home() / ".config/touchkio/Arguments.json"
machine_id_path = pathlib.Path("/etc/machine-id")
if len(sys.argv) > 1:
    args_path = pathlib.Path(sys.argv[1])
if len(sys.argv) > 2:
    machine_id_path = pathlib.Path(sys.argv[2])

args = json.loads(args_path.read_text())
machine_id = machine_id_path.read_text().strip()
key = hashlib.scrypt(machine_id.encode(), salt=b"touchkio", n=16384, r=8, p=1, dklen=32)

iv_hex, ct_hex = base64.b64decode(args["mqtt_password"]).decode().split(":", 1)
iv, ct = bytes.fromhex(iv_hex), bytes.fromhex(ct_hex)

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = dec.update(ct) + dec.finalize()
except ImportError:
    try:
        from Crypto.Cipher import AES
        plain = AES.new(key, AES.MODE_CBC, iv).decrypt(ct)
    except ImportError:
        path = pathlib.Path(tempfile.gettempdir()) / "touchkio-ct.bin"
        path.write_bytes(ct)
        subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc",
                        "-K", key.hex(), "-iv", iv.hex(), "-in", str(path)], check=True)
        sys.exit(0)

pad = plain[-1]
print(plain[:-pad].decode())
```

If you copied the files to another machine, pass the paths: `python3 decrypt-touchkio.py /path/Arguments.json /path/machine-id`. The machine-id must be the kiosk's.

## Rotating a password

Every Ansible-managed consumer reads `mosquitto_users`. The vaulted URLs keep only scheme/user/host/port and the plays rebuild the password into them, so there is one value to change.

1. `ansible-vault edit inventory/host_vars/<broker>/secrets.yml` and change the entry.
2. Regenerate the passwd file with that broker's machine play (`playbooks/machines/opus.yml --tags mosquitto,mqtt`, or `playbooks/machines/shop.yml`).
3. Re-run the consumer's play so its rendered unit or config picks up the new value:
   - opus: `services/shop-alarm.yml`, `services/github-heartbeat.yml`, `services/mosquitto-exporter.yml`, `services/mqtt-router.yml`, `services/esp32-mic-node.yml`, and `machines/opus.yml` (also renders Frigate and the availability guard).
   - shop: `services/mqtt-blink1.yml`, `services/mqtt-gpio-binary-sensor.yml`, and `machines/shop.yml` (also renders switchbot and the bridge).
   - keypads (`shop` and `pi5`): `services/keypad.yml` (re-renders the reader unit from opus's list).
   - pi5: `services/mqtt-gpio-binary-sensor.yml` (reads opus's list, runs locally).
4. Update the consumers Ansible does not manage, by hand: Home Assistant's MQTT integration (UI), Tasmota devices pointing at either broker, and the mic node firmware if it holds `mic-detector`. TouchKio on `ha-kiosk` shares `frigate`, so rotating `frigate` also means `touchkio --setup` (or editing and re-encrypting `Arguments.json`). The Home Assistant login is a separate credential and is unaffected.

## Gotchas

- The availability guard (`roles/mosquitto/templates/availability-guard.sh.j2`) publishes as `frigate`. Once ADR 0004 adds ACLs, that user needs write access to every guarded topic, or the guard needs its own identity. Do not assume the current broad access survives the ACL change.
- `$SYS` topics are not covered by `topic readwrite #` in Mosquitto ACLs; ADR 0004 must add explicit `read $SYS/#` rules for shop-alarm and the bridge.
- The deploy workflow decrypts `inventory/group_vars/all/secrets.yml` only to extract the SSH key; host vaults are decrypted when a play targets a host. `mosquitto_users` living in host vaults does not affect the workflow.
- An entry only reaches a broker when that broker's machine play runs. Adding `keypad` to opus's vault changes nothing on the broker until `playbooks/machines/opus.yml` regenerates the passwd file, and the keypad play's assertion checks the vault, not the live broker.
- The pi5 keypad reader is a development instance with `TOPIC_PREFIX=home`; it uses the same `keypad` broker user as shop. When ADR 0004 adds ACLs, either include `home/keypad/*` for that user or give pi5 a separate identity.
- Four consumers get the password by rebuilding a URL at render time: `mqtt-router`, `mqtt-blink1`, and `mqtt-gpio-binary-sensor` on pi5 and shop. The plays URL-encode the user and password (`urlencode`, plus `%2F` because Ansible's filter leaves `/` bare) and re-append the URL path, so a rotated password may contain `@ : / # % ?` or spaces and the URL still parses.
- `mqtt_gpio_binary_sensor_mqtt_url` is not only a broker address: the app takes its publish topic from the URL **path** and exits with `no topic provided` when it is empty. Keep `/werkstatt/door` on shop and `/home/pi5/button` on pi5. The play preserves whatever path the URL carries; do not "clean up" the URL by dropping it.
- Two consumers take the password as a bare config token, where URL encoding cannot help: the bridge writes `remote_password <value>` and the switchbot unit passes `--mqtt-password <value>`. Both are whitespace-delimited, so those two passwords must not contain whitespace. The URL consumers have no such restriction.
- Never put a real password in `secrets.yml.example`, a playbook, or a command line that lands in shell history; use `ansible-vault edit` and the existing `no_log` tasks.
- The passwd file is not in the B2 backup set. The vault list is the only thing that can restore a rebuilt broker.
