#!/bin/sh
# Operator helper for the pi5 home test alarm (ADR 0009).
# Publishes or clears the retained fake Frigate/door inputs that satisfy the
# test alarm's arming preconditions. No playbook or role deploys this script.
#
# Usage:
#   scripts/home-alarm-fixture.sh setup
#       Publish the retained test inputs (Frigate online, door closed, bridge up).
#   scripts/home-alarm-fixture.sh clear
#       Clear those retained test inputs again.
set -eu

REPO_ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
VAULT="$REPO_ROOT/inventory/host_vars/opus/secrets.yml"
: "${ANSIBLE_VAULT_PASSWORD_FILE:=$HOME/.ansible-vault-password}"
export ANSIBLE_VAULT_PASSWORD_FILE

if [ ! -r "$ANSIBLE_VAULT_PASSWORD_FILE" ]; then
  echo "vault password file not readable: $ANSIBLE_VAULT_PASSWORD_FILE" >&2
  exit 1
fi

for tool in ansible-vault yq mosquitto_pub; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "required tool not found: $tool" >&2
    exit 1
  fi
done

mode="${1:-}"
case "$mode" in
  setup|clear) ;;
  *)
    echo "usage: $0 setup|clear" >&2
    exit 2
    ;;
esac

KEYPAD_PW="$(
  ansible-vault view "$VAULT" |
    yq -r '.mosquitto_users[] | select(.name == "keypad") | .password'
)"

if [ -z "$KEYPAD_PW" ]; then
  echo "keypad password not found in $VAULT" >&2
  exit 1
fi

umask 077
OPTIONS="$(mktemp "${TMPDIR:-/tmp}/home-alarm-fixture.XXXXXX")"
trap 'rm -f "$OPTIONS"' EXIT HUP INT TERM

{
  printf '%s\n' '-h opus.tailnet-204f.ts.net'
  printf '%s\n' '-p 1883'
  printf '%s\n' '-u keypad'
  printf '%s\n' "-P $KEYPAD_PW"
  printf '%s\n' '-q 1'
} > "$OPTIONS"
unset KEYPAD_PW

publish() {
  mosquitto_pub -o "$OPTIONS" -r -t "$1" -m "$2"
}

clear_topic() {
  mosquitto_pub -o "$OPTIONS" -r -n -t "$1"
}

if [ "$mode" = "setup" ]; then
  publish home/test/frigate/available online
  publish home/test/door closed
  publish home/test/bridge/state 1
  publish home/test/frigate/werkstatt/status/detect online
  publish home/test/frigate/werkstatt/detect/state OFF
  publish home/test/frigate/werkstatt/recordings/state OFF
else
  clear_topic home/test/frigate/available
  clear_topic home/test/door
  clear_topic home/test/bridge/state
  clear_topic home/test/frigate/werkstatt/status/detect
  clear_topic home/test/frigate/werkstatt/detect/state
  clear_topic home/test/frigate/werkstatt/recordings/state
fi
