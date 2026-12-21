# ADR 0009: Signed alarm commands with a PIN-verified keypad

- **Status:** Accepted — decision recorded; implementation pending
- **Date:** 2026-12-20
- **Decision owners:** Steffen Uhlig
- **Supersedes:** the ACL-first direction in [ADR 0004](0004-shop-bridge-topic-scope.md)
- **Amends:** the trust-boundary statement in [ADR 0003](0003-keypad-pin-entry.md)
- **Related:** [ADR 0003](0003-keypad-pin-entry.md), [ADR 0004](0004-shop-bridge-topic-scope.md), [ADR 0006](0006-keypad-commands-while-disarmed.md), [mqtt-keypad](https://github.com/uhlig-it/mqtt-keypad), [shop-alarm](https://github.com/uhlig-it/shop-alarm), [`roles/mqtt-keypad`](../../roles/mqtt-keypad), [`roles/shop-alarm`](../../roles/shop-alarm), [`playbooks/services/keypad.yml`](../../playbooks/services/keypad.yml), [`docs/mosquitto-users.md`](../mosquitto-users.md)

## 1. Context

The shop Pi's local broker bridges to `opus` as `mqtt-bridge-shop` with `topic # both 0` and `topic mic/# both 1`, and the `opus` broker uses password authentication without an ACL file. The keypad reader on `shop` connects directly to `opus` as the `keypad` broker user, and the `mqtt-keypad` process reads a wireless USB HID keypad (`062a:4101`) through evdev with an exclusive grab.

ADR 0004 started from the observation that the broad bridge credential lets any process on the shop Pi publish `werkstatt/alarm/cmnd` and thereby bypass the keypad PIN. It proposed an explicit bridge topic allowlist and broker ACLs on `opus`, initially leaving existing users broad and then narrowing them. That direction has a real operating cost: MQTT is the backbone of this private fleet, and every new sensor, actor or topic would have to be reflected in the bridge allowlist and the broker ACL.

The discussion that led to this ADR reconsidered the threat model and the trust boundary. The broker is reachable only inside the Tailscale network; authentication is still required; the human users are trusted family members; and the primary concern is a rogue service or a leaked broker credential, not a fully compromised shop host. Reading the rest of MQTT and controlling non-alarm devices from the shop Pi is accepted. The user prefers MQTT as the single control plane and prefers a public-key, server-issued challenge instead of per-topic ACL management.

The alternative is to make the arm/disarm command trustworthy at the application layer: the keypad signs the command, and the alarm service verifies the signature. That removes the need to enumerate every topic in broker ACLs and directly addresses the original PIN bypass.

There is an established public-key pattern for "the signature proves the user entered the PIN": the verifier sends a random challenge, the authenticator signs it only after local user verification, and the verifier stores only the public key. This is essentially how FIDO2/WebAuthn user verification (W3C WebAuthn Level 3), PIN-protected smart-card/PIV keys and TPM-backed keys work. The PIN is not sent to the relying party; the signature proves possession of the credential and that local user verification succeeded.

A short numeric PIN must not be used to derive the signing key directly: an observer of one challenge and signature could test all PIN guesses offline. PAKE protocols such as SRP (RFC 5054), SPAKE2 (RFC 9382) and OPAQUE (RFC 9807) solve the password-not-sent and offline-guessing problem for session authentication, but they are heavier than this use case requires. The simpler, widespread design is a random high-entropy keypair whose use is gated by local PIN verification, or a hardware key/secure element that performs the user verification.

"The keypad" in this ADR means the `mqtt-keypad` process on the shop Pi plus the wireless HID keypad/receiver. The HID device itself has no secure element and only sends keystrokes; it cannot verify a PIN or hold a signing key. The cryptographic authenticator boundary is therefore the `mqtt-keypad` process and its key storage on the shop Pi. Under the chosen threat model this is acceptable, but it changes the older ADR 0003 statement that the PIN must live on `opus` and must not be stored on the shop Pi: the shop side now holds the PIN verifier and the signing key, while `opus` holds only the public key. A full host compromise or a hostile radio attacker against the wireless HID link is outside the boundary of this decision.

## 2. Decision

Do not implement the fleet-wide default-deny ACL program from ADR 0004 for now. Keep MQTT as the single control plane and keep broker authentication, but protect the arm/disarm command with challenge–response signatures and make the keypad a PIN-verifying authenticator.

- The `mqtt-keypad` process generates or holds a random Ed25519 keypair. The private key stays on the shop Pi, readable only by the keypad service; the public key and a key id are enrolled in the alarm service. The alarm service no longer stores or knows the alarm PIN.
- The keypad stores a PIN verifier or PIN-gated key and checks the PIN locally. A plain PIN entry triggers local verification; only a successful verification causes the keypad to sign a disarm request. The PIN is never published on MQTT, written to logs or included in an audit event.
- On a completed attempt the keypad requests a fresh, single-use challenge from the alarm service, bound to the action, key id and a short expiry. The alarm service generates a random nonce, records it and returns it on MQTT.
- The keypad signs a canonical envelope containing the version, action, key id, nonce and expiry, and publishes the signed proof on MQTT. The alarm service looks up the public key, verifies the signature, consumes the nonce, rejects expired, reused, unknown or invalid proofs, and then applies its existing state and policy rules.
- The signature authenticates the arm/disarm command; the alarm service remains the owner of the state machine and authorization policy. For `cmd:0` (arm) and channel commands allowed without a PIN by ADR 0006, the keypad signs the action after input and the alarm service still enforces the state policy. For `disarm`, local PIN verification gates the signature.
- Each signer gets its own key: the production keypad, the pi5 development keypad, any operator tool, and Home Assistant, which continues to send arm/disarm commands for the panel card, Siri and the door NFC tags. Home Assistant does not share the keypad key; it either has its own keypair or uses a separate trusted local path within the extracted alarm service. The NFC tag stays a trigger whose authority is the Home Assistant login, and this path is not PIN-gated: a disarm from Home Assistant is authenticated by the signature of its key, not by the keypad's PIN verifier.
- The challenge is not secret and need not be encrypted. A forged challenge only produces a proof the alarm rejects; a replayed proof fails because the nonce is single-use and expiring. Challenge issuance and invalid proofs are rate-limited.
- Key material is stored apart from the MQTT credential with restrictive ownership and permissions, is not logged or backed up casually, and has an explicit enrollment, rotation and recovery procedure. If the keypad key is lost, the keypad can no longer disarm; the alarm front end and break-glass path remain available.
- This work may live in the existing `mqtt-keypad`/`shop-alarm` split or in an extracted alarm service that owns the domain logic, challenge registry and state machine with Home Assistant as a front end. The private key for the keypad stays with the keypad component; the alarm service stores public keys, challenges and policy state.

## 3. Security analysis

### What holds under the chosen threat model

- A rogue MQTT service or a leaked bridge, keypad or other broker credential cannot forge a disarm or arm command because it does not have the private key; the old `werkstatt/alarm/cmnd` bypass is closed without per-topic ACLs.
- A captured valid signed command cannot be replayed later because the challenge is single-use and short-lived.
- The PIN is no longer visible to MQTT subscribers or the shop bridge, which currently sees the complete `# both 0` stream, and the alarm service no longer needs to store the PIN.
- New MQTT topics and devices do not require a matching ACL change; only the alarm command path is authenticated.
- The keypad's evdev grab prevents a second ordinary local HID reader from consuming the keystrokes, and the keypad service does not log the buffer, PIN or key.

### What does not hold and is accepted

- The private key and PIN verifier live on the shop Pi, and the wireless HID device has no secure element. A full root compromise of the shop Pi can read the key or observe keystrokes and bypass the PIN gate; a radio attacker in range of the wireless HID link can observe or inject keystrokes. Neither is part of the current primary threat model. A wired keypad and a TPM, secure element or FIDO2/PIV token are the upgrade path if of that changes.
- A copied private key can sign without the PIN unless the key itself is hardware-protected or PIN-encrypted; key custody is therefore a real security property and file permissions/backup hygiene matter.
- A compromised MQTT writer can still read the rest of MQTT, publish forged sensor data or non-alarm commands, and cause availability problems by flooding challenges or suppressing messages. Read isolation and non-alarm access control remain accepted risks and can be revisited with ACLs later.
- The Home Assistant panel card, Siri and door NFC tags remain a disarm path that does not require the keypad PIN. A person who can sign in to Home Assistant, or unlock the phone with the Home Assistant app and tap the outside tag, can disarm; this is the existing trust boundary of the Home Assistant login and is accepted rather than replaced by the keypad's PIN gate.
- The keypad and alarm service gain crypto and challenge-state complexity; implementation and protocol mistakes are now a larger risk than misspelled broker ACL entries.

## 4. Alternatives considered

| Alternative | Why rejected |
|---|---|
| Full bridge allowlist and broker ACLs on `opus` (ADR 0004) | Stronger read isolation and a hard per-topic boundary, but the topic matrix must be maintained for every new fleet service and a missing entry breaks a live function. It is not justified for the current trusted-tailnet threat model; keep ACLs as a later read-isolation option. |
| Derive the signing key from the PIN | Short numeric PINs allow offline brute-force from one observed challenge and signature. A random key with local PIN verification avoids this. |
| Use a PAKE such as SRP, SPAKE2 or OPAQUE | Standardized and useful for password session authentication, but more protocol machinery than an arm/disarm command needs. The public-key challenge-response pattern is simpler and widely used. |
| Require a hardware authenticator now | Would remove the software key boundary and the wireless HID limitation, but adds hardware and provisioning not currently present. Keep the protocol compatible with a later hardware-backed signer. |
| Keep the current plaintext PIN over MQTT | The PIN is visible to MQTT subscribers and the broad bridge, and the alarm service must store it; the bridge bypass remains. |
| Keep only the alarm service's PIN check without signatures | Does not stop a leaked bridge or keypad credential from publishing `werkstatt/alarm/cmnd`; the original ADR 0004 problem remains. |

## 5. Consequences

### Positive

- Removes the PIN from MQTT, the shop bridge and the alarm service configuration.
- Closes the bridge-credential bypass without a fleet-wide broker ACL program.
- Uses a countermeasure with broad prior art: server challenge, public-key signature, local user verification.
- Leaves room for a later move to hardware-backed signing or a separate alarm service without changing the trust model.

### Negative and risks

- The shop Pi now holds a disarm-capable signing key and a PIN verifier, so key protection and service isolation become important.
- Full host compromise, wireless HID interception and loss or theft of the key are accepted limitations and must be understood by operators.
- The protocol needs careful implementation: nonce generation and single use, expiry, canonical encoding, constant-time PIN checks, rate limiting and key rotation/recovery.
- The challenge round trip adds latency and another failure mode to the local disarm path; the alarm must fail closed on invalid proofs while preserving the break-glass front ends.
- This ADR amends the ADR 0003 trust-boundary statement; the shop Pi is now trusted for the PIN verification and signing step, not merely as an untrusted collector of keystrokes.

## 6. Follow-up work

1. Update ADR 0003's trust-boundary note and confirm the public-key enrollment and key-rotation procedure.
2. Define the challenge/proof wire format and topics, including challenge request, challenge, signed proof, expiry, key ids and error results.
3. Implement local PIN verification and lockout, keypair generation/storage and signed challenge responses in `mqtt-keypad`, keeping the PIN out of MQTT and logs.
4. Remove `KEYPAD_PIN` from `shop-alarm` and the vault, add public-key verification and single-use challenge state, and update the alarm's audit records.
5. Decide how Home Assistant and other trusted front ends authenticate; give each a distinct key or a dedicated local path. Keep the existing Home Assistant panel card, Siri and door NFC tag arm/disarm flow working through that path; this path is not PIN-gated.
6. Test valid, invalid, expired, replayed and rate-limited proofs, key rotation/loss and the break-glass path; then update the operator documentation.
7. Revisit broker ACLs only if read isolation or non-alarm integrity becomes a requirement; do not block this change on them.

## 7. References

- [ADR 0003: Keypad PIN entry for the workshop alarm](0003-keypad-pin-entry.md)
- [ADR 0004: Scope the shop MQTT bridge and add broker ACLs](0004-shop-bridge-topic-scope.md)
- [ADR 0006: Keypad commands without a PIN while disarmed](0006-keypad-commands-while-disarmed.md)
- [mqtt-keypad](https://github.com/uhlig-it/mqtt-keypad)
- [shop-alarm](https://github.com/uhlig-it/shop-alarm)
- [Rollout and operations runbook](../signed-alarm-commands.md)
- [W3C Web Authentication Level 3](https://www.w3.org/TR/webauthn-3/)
- [RFC 8032: Edwards-Curve Digital Signature Algorithm (EdDSA)](https://www.rfc-editor.org/rfc/rfc8032)
- [RFC 5054: Using SRP for TLS Authentication](https://www.rfc-editor.org/rfc/rfc5054)
- [RFC 9382: SPAKE2](https://www.rfc-editor.org/rfc/rfc9382)
- [RFC 9807: OPAQUE](https://www.rfc-editor.org/rfc/rfc9807)
