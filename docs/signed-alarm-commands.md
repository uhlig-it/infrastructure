# Runbook: signed alarm commands (ADR 0009)

Rolling out, verifying, rotating and troubleshooting the signed alarm command path described in [ADR 0009](adr/0009-signed-alarm-commands.md). The code lives in `github.com/uhlig-it/shop-alarm` and `github.com/uhlig-it/mqtt-keypad`; the roles and the Home Assistant package are in this repository.

## 1. What changes

Before ADR 0009, `mqtt-keypad` forwarded a plaintext PIN on `werkstatt/keypad/input`, `shop-alarm` compared it, and Home Assistant published `ARM_AWAY`/`DISARM`/`ACK`/`REARM` to `werkstatt/alarm/cmnd`. After ADR 0009:

* `mqtt-keypad` holds the Ed25519 signing key and an Argon2id PIN verifier on the shop Pi (legacy PBKDF2-SHA256 verifiers are migrated on the next keypad deploy with `KEYPAD_PIN`). A plain PIN is verified locally; only a successful verification signs a disarm. The challenge request is published concurrently with verification, so the network round trip overlaps Argon2id; no proof is signed until the PIN verifies. `*0` (arm) and channel commands are signed without a PIN.
* `shop-alarm` stores only public keys (`SIGNER_KEYS`), issues single-use challenges, verifies proofs and consumes the nonce under the same lock as the state transition. Plaintext `werkstatt/alarm/cmnd` is rejected and audited as `rejected_unsigned`.
* Home Assistant keeps its panel-card replacement scripts, Siri shortcuts and door NFC tags. They call the token-protected local `POST /command` endpoint on `opus` (`http://localhost:9101/command`), which is the trusted local path allowed by ADR 0009. The MQTT alarm panel is display-only: discovery advertises no arm modes and points the required `command_topic` at the legacy `werkstatt/alarm/cmnd` topic, which `shop-alarm` rejects and audits as `rejected_unsigned`.

### Command vs action

* **Command** — the four alarm verbs `ARM_AWAY`, `DISARM`, `ACK`, `REARM` (`Cmd*` in `shop-alarm/internal/alarm/state.go`). They were the plaintext strings on `<root>/alarm/cmnd`; they remain valid as signed actions and local-path actions.
* **Action** — the single verb in the signed envelope's `action=` field and bound to the challenge. The action vocabulary is the union of the keypad actions (`disarm`, `cmd:0`, `cmd:<channel><sign>`) and the alarm commands (`ARM_AWAY`, `DISARM`, `ACK`, `REARM`).
* Every command is an action, but not every action is a command. A challenge issued for one action cannot be used to sign another (`disarm` cannot become `cmd:0` or `DISARM`). The result's `action` is the resolved label (`cmd:0` reports `arm`); the audit event keeps the raw `command: cmd:0`.

## 2. Preconditions

* You have the vault password (`~/.ansible-vault-password` by default) and the `ansible-vault` CLI.
* The infrastructure changes from ADR 0009 are on `main` **before** any CI deploy runs: both app deploy workflows check out `uhlig-it/infrastructure@main`.
* `vault_shop_alarm_pin` already exists in `inventory/group_vars/all/secrets.yml` (verified on 2026-12-21). The new `vault_shop_alarm_command_token` does not exist yet.

## 3. Rollout order

Do the steps in this order: token, infrastructure `main`, keypad, enrollment, shop-alarm/HA, verification.

### Step 1 — Add the Home Assistant command token

The token protects the local `POST /command` endpoint and is rendered into the HA package as the bearer token. It is not an MQTT credential and never travels over MQTT.

```sh
openssl rand -hex 32          # copy the output
ansible-vault edit inventory/group_vars/all/secrets.yml
```

Add the line (the file is `inventory/group_vars/all/secrets.yml`, not `host_vars/opus/secrets.yml`):

```yaml
vault_shop_alarm_command_token: <the token>
```

Verify without printing the value:

```sh
ansible-vault view inventory/group_vars/all/secrets.yml \
  | yq 'has("vault_shop_alarm_command_token")'   # should print true
```

### Step 2 — Get the infrastructure changes onto `main`

Merge/push the infrastructure commit that updates `roles/shop-alarm`, `roles/mqtt-keypad`, `inventory/host_vars/opus/main.yml` and the docs. The deploy workflows in the app repositories use `infrastructure@main`, so a deploy before this merge will fail on the new role variables or miss the HA package changes.

### Step 3 — Deploy the keypad first

The keypad must generate its keypair before `shop-alarm` can enroll the public key.

Manual deploy from the worktree (builds the binary from `app_source` and installs it):

```sh
cd .../infrastructure
ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password \
  ansible-playbook \
    -e app_source=/Users/suhlig/workspace/adr-0009-signed-alarm-commands/github.com/uhlig-it/mqtt-keypad \
    playbooks/services/keypad.yml
```

Alternatively push the `mqtt-keypad` commit and tag a release (`v0.4.0` or later); the `deploy` workflow runs `playbooks/services/keypad.yml` against the `keypads` group.

Notes:

* The play targets both `shop` and `pi5`. `shop` gets key id `shop-keypad`; `pi5` gets `pi5-keypad` and has no alarm to answer its challenge requests, which is harmless for the development reader.
* The role creates `/var/lib/mqtt-keypad` (owner `keypad`, mode `0700`) and passes the vault PIN so the reader derives/rotates `/var/lib/mqtt-keypad/pin.json`.
* If the `keypad` user does not exist yet on a brand-new host, create it before this play or run the play again after the systemd role has created it.

### Step 4 — Read the public key

On `shop`:

```sh
ssh shop 'journalctl -u mqtt-keypad -n 30 --no-pager | grep signer_key'
```

The startup line contains `signer_key=shop-keypad=<base64url>`. Check the key and verifier files:

```sh
ssh shop 'sudo ls -l /var/lib/mqtt-keypad && sudo stat -c "%a %U %n" /var/lib/mqtt-keypad/keypair.json /var/lib/mqtt-keypad/pin.json'
```

Both files must be mode `600`, owner `keypad`. The PIN itself is never printed; `pin.json` holds the verifier.

### Step 5 — Enroll the public key in `shop-alarm`

Edit `inventory/host_vars/opus/main.yml` and set the printed line (only the shop key is needed for the workshop alarm):

```yaml
alarm_core_signer_keys: "shop-keypad=<base64url>"
```

`alarm_core_keypad_enabled` stays `true`. The `shop-alarm` deploy asserts that `alarm_core_signer_keys` is non-empty when the keypad is enabled.

### Step 6 — Deploy `shop-alarm` and the Home Assistant package

The container image is `ghcr.io/uhlig-it/shop-alarm:latest`, built from `main`; the playbook does **not** build the image from `app_source` (it uses `app_source` for the HA package and dashboard).

* Normal path: merge/push the `shop-alarm` commit to `main`. The `Build and publish image` workflow runs tests, `govulncheck`, builds and pushes the image, then calls `infrastructure/.github/workflows/deploy.yml` with `service: shop-alarm`. Watchtower on `opus` also pulls `latest`.
* Manual path after the image exists on GHCR:

```sh
cd .../infrastructure
ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password \
  ansible-playbook \
    -e app_source=/Users/suhlig/workspace/adr-0009-signed-alarm-commands/github.com/uhlig-it/shop-alarm \
    playbooks/services/shop-alarm.yml
```

The deploy asserts `COMMAND_HTTP_TOKEN` is set and, with the keypad enabled, `SIGNER_KEYS` is non-empty; a missing value fails before the container is touched. It also renders `ha/shop_alarm.yaml.j2` with `shop_alarm_ha_command_url` and `shop_alarm_ha_command_token` and restarts Home Assistant.

### Step 7 — Verify

Run the checks in section 4. Do not leave the system without confirming at least one keypad disarm and one HA script disarm.

## 4. Verification checklist

**On `opus`:**

* `docker logs shop-alarm --tail 80` shows a clean start with no configuration error; `docker logs shop-alarm --tail 80 | grep -i error` has nothing new.
* `curl -fsS http://localhost:9101/metrics | grep werkstatt_alarm_state` returns the expected state.
* The HA package loaded: `script.werkstatt_alarm_arm`, `script.werkstatt_alarm_disarm`, `script.werkstatt_alarm_ack`, `script.werkstatt_alarm_rearm` exist; the `alarm_control_panel.werkstatt` entity is available with `supported_features: 0` and its required `command_topic` pointing at the rejected legacy `werkstatt/alarm/cmnd` topic (no arm modes); the old `button.werkstatt_alarm_ack` and `button.werkstatt_alarm_rearm` entities are gone. Remove or replace dashboard cards that still reference the removed discovery buttons with script buttons (`script.werkstatt_alarm_disarm`, `_arm`, `_ack`, `_rearm`).
* From HA, run `script.werkstatt_alarm_disarm` while the alarm is armed (or use the outside NFC tag / Siri shortcut): state goes to `disarmed`, the audit topic shows a `command` event with `action: DISARM`, `result: ok`, `source: ha`.
* A plaintext command is rejected and does not change state: `mosquitto_pub -h opus -u <user> -P <pass> -t werkstatt/alarm/cmnd -m DISARM`; `werkstatt/alarm/events` shows `result: rejected_unsigned`, and the state stays as it was.

**On `shop`:**

* `journalctl -u mqtt-keypad -n 30 --no-pager` shows the service started and `signer_key=shop-keypad=...`; it does not log the PIN.
* Arm with `*0` + Enter: the alarm enters `arming` (then `armed_away` after the door closes), and `werkstatt/alarm/events` shows a `keypad` event with `action: arm`, `command: cmd:0`, `key_id: shop-keypad`, `result: ok`.
* Disarm with the PIN + Enter: state goes to `disarmed`; the audit event shows `action: disarm`, `key_id: shop-keypad`, `result: ok`. The result topic `werkstatt/alarm/result` carries `result: ok`.
* On Enter the keypad publishes `verifying` on `werkstatt/keypad/feedback` (the router turns it into a blue blink(1) pulse) while Argon2id and the challenge round trip run. A wrong PIN publishes `denied` (3-blink red pattern), the alarm state does not change, and `werkstatt/alarm/events` shows a `keypad` event with `result: denied` and a failure count, never the PIN. Three wrong PINs publish `locked` (6-blink red pattern). Per-stage timings (`verify_ms`, `challenge_ms`, `result_ms`, `total_ms`) are logged by the keypad without the PIN.
* A channel command (for example `3-` + Enter) while disarmed: `werkstatt/keypad/channel` carries `3-` and the result is `ok`.

**Optional checks:**

* While disarmed, a plain PIN attempt is ignored without a comparison; the keypad does not become a PIN oracle.
* Check the clock on `shop` and `opus` (`timedatectl`); challenge expiry is wall-clock Unix seconds on both sides. Clock skew makes challenges expire early or reject as invalid.
* Automated coverage: `go test ./...`, `go test -race ./...`, `go vet ./...`, `go tool gosec ./...` and `go test -run=^$ -fuzz=FuzzParseEnvelope -fuzztime=2s ./internal/alarm` in `shop-alarm`; `go test ./...`, `go vet ./...` and the armv7/arm64 builds in `mqtt-keypad`.

## 5. Rotation

### PIN rotation

1. Update `vault_shop_alarm_pin` in `inventory/group_vars/all/secrets.yml`.
2. Redeploy the keypad playbook (`playbooks/services/keypad.yml`). The reader verifies the new PIN against the existing verifier; on mismatch it derives and writes a new verifier to `/var/lib/mqtt-keypad/pin.json` and restarts.
3. Verify one successful and one failed PIN attempt. The in-memory lockout resets on restart.

### Signing key rotation

1. Stop the reader or remove its keypair: `ssh shop 'sudo rm /var/lib/mqtt-keypad/keypair.json && sudo systemctl restart mqtt-keypad'`.
2. Read the new `signer_key=shop-keypad=<base64url>` from `journalctl -u mqtt-keypad`.
3. Update `alarm_core_signer_keys` in `inventory/host_vars/opus/main.yml` and redeploy `shop-alarm` (or update the container env and restart it).
4. Verify a keypad disarm. The old key stops being accepted once it is removed from `SIGNER_KEYS`; keep a record of the retired key id if an operator tool also signs.

### Command token rotation

1. Generate a new token and update `vault_shop_alarm_command_token`.
2. Redeploy `shop-alarm` (container env `COMMAND_HTTP_TOKEN` and the HA package both render the same vault variable; HA restarts via the handler).
3. Run one HA script action to verify.

## 6. Rollback

* **Keypad:** redeploy the previous `mqtt-keypad` binary/tag; the old binary expects the removed `keypad/input` topic and the old `shop-alarm`, so roll both sides together.
* **shop-alarm/HA:** revert the `shop-alarm` commit on `main` (or redeploy the previous image tag). Reverting reopens the plaintext `werkstatt/alarm/cmnd` bypass and removes the HA scripts; the HA package reverts with the app checkout.
* **Key material:** removing `keypair.json` and redeploying generates a new key; enroll it before expecting keypad disarms to work again. The HA local path does not use the keypad key.
* The vault token and signer-key entries can stay when rolling back; the previous `shop-alarm` ignores them.

## 7. Troubleshooting

| Symptom | Check |
|---|---|
| `shop-alarm` container exits at start | `KEYPAD_ENABLED=true` with empty `SIGNER_KEYS`, or malformed `SIGNER_KEYS` (expects `key_id=<base64url 32-byte public key>`, comma-separated). Check `docker logs shop-alarm`. |
| `shop-alarm` play fails before starting the container | The assert for `alarm_core_command_http_token` or `alarm_core_signer_keys` fired. Add the vault token / enroll the `signer_key` line. |
| HA scripts fail with a connection or 401 error | `COMMAND_HTTP_TOKEN` and `vault_shop_alarm_command_token` must be the same vault value and the HA package must have been re-rendered; check HA logs for `rest_command`. Test from `opus`: `curl -i -X POST http://localhost:9101/command -H "Authorization: Bearer <token>" -H 'Content-Type: application/json' -d '{"action":"DISARM"}'`. |
| Keypad times out or reports invalid | `shop-alarm` is not yet updated/subscribed to the challenge topics, the key id is not enrolled (`unknown_key` on `werkstatt/alarm/result`), the shop Pi clock is skewed, or the challenge expired (`expired`). Check `werkstatt/alarm/result` and `werkstatt/alarm/events`. |
| Keypad always says denied | The PIN verifier was derived from a different vault PIN; update `vault_shop_alarm_pin` and redeploy the keypad role, or remove `pin.json` and redeploy. |
| Keypad cannot read its key/PIN files | `/var/lib/mqtt-keypad` and its files must be owned by `keypad`; the service runs as `keypad` in group `input`. |
| `pi5` reader has no effect | Expected: it has no home alarm to answer `home/alarm/challenge/request`; it only publishes availability and challenge requests. |
| `alarm_control_panel.werkstatt` is `unavailable` | Check HA's system log for `required key not provided at 'command_topic'`; the installed discovery payload is missing the required `command_topic`. Deploy a current `shop-alarm` (it publishes `command_topic` on the rejected legacy topic) or restart it so it republishes discovery. |
| Old HA ACK/REARM buttons missing | Expected: the unsigned discovery buttons are cleared; use `script.werkstatt_alarm_ack` and `script.werkstatt_alarm_rearm`. |

## 8. Home test alarm (pi5)

`pi5` runs a test instance of `shop-alarm` under the `home` topic prefix, paired with the development keypad (`pi5-keypad`). It uses isolated test Frigate/door topics (`home/test/...`) and discovery prefix `homeassistant-home`, so it cannot touch the production `werkstatt` alarm or Home Assistant entities. The `shop-alarm` image is built for `linux/amd64` and `linux/arm64`; the home alarm is the arm64 consumer.

Setup:

1. Bring `pi5` online and deploy its keypad first (the role targets both keypads, so limit it):
   ```sh
   cd .../infrastructure
   ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password \
     ansible-playbook -e app_source=/Users/suhlig/workspace/adr-0009-signed-alarm-commands/github.com/uhlig-it/mqtt-keypad \
     playbooks/services/keypad.yml --limit pi5
   ```
2. Read the pi5 public key and enroll it in `inventory/host_vars/pi5/main.yml`:
   ```sh
   ssh pi5 'journalctl -u mqtt-keypad -n 30 --no-pager | grep signer_key'
   ```
   Set `home_alarm_signer_keys: "pi5-keypad=<base64url>"` (the `pi5-keypad` key is never added to the production `alarm_core_signer_keys`).
3. Deploy the test alarm:
   ```sh
   ANSIBLE_VAULT_PASSWORD_FILE=~/.ansible-vault-password \
     ansible-playbook playbooks/services/home-alarm.yml
   ```
4. Publish the retained test inputs that satisfy the arming preconditions:
   ```sh
   scripts/home-alarm-fixture.sh setup
   ```

Test flow:

* Check `home/alarm/state` is `disarmed` and `home/alarm/available` is `online`; the container listens on `:9102` and logs to `docker logs home-alarm`.
* On the pi5 keypad enter `*0` + Enter. The alarm enters `arming` and, with the fake door closed and the 5 s exit delay, `armed_away`. `home/alarm/events` shows the `keypad` event with `action: arm`, `command: cmd:0`, `key_id: pi5-keypad`, `result: ok`.
* Enter the PIN + Enter. The keypad verifies it locally, signs the disarm proof, and the alarm returns to `disarmed`; `home/alarm/events` shows `action: disarm`, `result: ok`, and `home/alarm/result` carries the result.
* A wrong PIN while `armed_away` produces local `denied`/`locked` events on `home/alarm/events`, publishes the bare result on `home/keypad/feedback`, and causes no state change; the PIN never appears in logs or MQTT.
* After testing, clear the fixture with `scripts/home-alarm-fixture.sh clear` and (optionally) stop the container with `docker rm -f home-alarm`.

The test alarm is not deployed by the app release workflows; it is an explicit `playbooks/services/home-alarm.yml` run on `pi5`.

## 9. References

* [ADR 0009: Signed alarm commands with a PIN-verified keypad](adr/0009-signed-alarm-commands.md)
* [ADR 0003: Keypad PIN entry for the workshop alarm](adr/0003-keypad-pin-entry.md)
* [ADR 0006: Keypad commands without a PIN while disarmed](adr/0006-keypad-commands-while-disarmed.md)
* `github.com/uhlig-it/shop-alarm` — `README.md`, `docs/runbook.md`, `docs/siri-and-nfc.md`
* `github.com/uhlig-it/mqtt-keypad` — `README.md`
* [`roles/shop-alarm`](../roles/shop-alarm), [`roles/mqtt-keypad`](../roles/mqtt-keypad), [`playbooks/services/shop-alarm.yml`](../playbooks/services/shop-alarm.yml), [`playbooks/services/keypad.yml`](../playbooks/services/keypad.yml)
