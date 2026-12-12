#!/usr/bin/env bash
# Grants YOUR user passwordless sudo for exactly ONE command: `dmidecode -t memory`.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo "$0" "$@"

TARGET_USER="${SUDO_USER:-root}"
DMI="$(readlink -f "$(command -v dmidecode || echo /usr/sbin/dmidecode)")"
FILE=/etc/sudoers.d/hw-assistant
TMP="$(mktemp)"

echo "$TARGET_USER ALL=(root) NOPASSWD: $DMI -t memory" > "$TMP"
visudo -cf "$TMP"                      # refuse to install an invalid file
install -m 0440 -o root -g root "$TMP" "$FILE"
rm -f "$TMP"
echo "Installed $FILE:"; cat "$FILE"
