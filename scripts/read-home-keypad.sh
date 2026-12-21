#!/bin/sh
# Operator helper for the pi5 home-prefix keypad (ADR 0003).
# Reads the `keypad` broker password from the opus vault into a temporary
# mosquitto_sub options file, so the password stays out of the command line
# and shell history. No playbook or role deploys this script.
# Requires mosquitto_sub 2.1 or newer for the -o options file.
#
# Usage:
#   scripts/read-home-keypad.sh
#       Show the retained home/keypad/available message.
#   scripts/read-home-keypad.sh home/alarm/challenge/request home/alarm/proof
#       Watch the signed-command traffic (ADR 0009); the proof carries no PIN.
#   scripts/read-home-keypad.sh 'home/#'
#       Watch every home topic (the pi5 reader has no alarm to answer it).
set -eu

REPO_ROOT="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
VAULT="$REPO_ROOT/inventory/host_vars/opus/secrets.yml"
: "${ANSIBLE_VAULT_PASSWORD_FILE:=$HOME/.ansible-vault-password}"
export ANSIBLE_VAULT_PASSWORD_FILE

if [ ! -r "$ANSIBLE_VAULT_PASSWORD_FILE" ]; then
  echo "vault password file not readable: $ANSIBLE_VAULT_PASSWORD_FILE" >&2
  exit 1
fi

for tool in ansible-vault yq mosquitto_sub; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "required tool not found: $tool" >&2
    exit 1
  fi
done

KEYPAD_PW="$(
  ansible-vault view "$VAULT" |
    yq -r '.mosquitto_users[] | select(.name == "keypad") | .password'
)"

if [ -z "$KEYPAD_PW" ]; then
  echo "keypad password not found in $VAULT" >&2
  exit 1
fi

one_shot=0
if [ "$#" -eq 0 ]; then
  one_shot=1
  set -- home/keypad/available
fi

umask 077
OPTIONS="$(mktemp "${TMPDIR:-/tmp}/read-home-keypad.XXXXXX")"
trap 'rm -f "$OPTIONS"' EXIT HUP INT TERM

{
  printf '%s\n' '-h opus.tailnet-204f.ts.net'
  printf '%s\n' '-p 1883'
  printf '%s\n' '-u keypad'
  printf '%s\n' "-P $KEYPAD_PW"
  printf '%s\n' '-q 1'
  printf '%s\n' '-v'
  if [ "$one_shot" -eq 1 ]; then
    printf '%s\n' '-C 1'
    printf '%s\n' '-W 5'
  fi
  for topic in "$@"; do
    printf '%s\n' "-t $topic"
  done
} > "$OPTIONS"

unset KEYPAD_PW
exec mosquitto_sub -o "$OPTIONS"
