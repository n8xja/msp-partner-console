#!/bin/bash
# Manages the keys other tools use to read the Tenant API (see API.md).
#   bash add-api-client.sh add NAME [--days N]   create a key for a tool (shown once)
#   bash add-api-client.sh rotate NAME           new key; the old one keeps working for 7 days
#   bash add-api-client.sh revoke NAME           stop the tool's keys immediately
#   bash add-api-client.sh list                  show tools, expiry and last use
set -euo pipefail
cd "$(dirname "$0")"
if [ -z "${1:-}" ]; then sed -n '2,6p' "$0" | sed 's/^# //'; exit 1; fi
. ./api-profile.sh
prepare_api_folders
WHO="${SUDO_USER:-$USER}"
if [ "$1" = "add" ] || [ "$1" = "rotate" ]; then
  # The new key is written to a private one-time file and shown here, so it never enters Docker's logs
  NAME="key-$(date +%s)-$$"
  trap 'sudo rm -f "api-data/$NAME"' EXIT
  sudo docker compose run --rm --no-deps -T -e OPERATOR="$WHO" -e KEY_OUT="/data/api/$NAME" web python -m app.apikeys "$@"
  if sudo test -s "api-data/$NAME"; then
    echo
    echo "API key (shown ONCE; copy it now into that tool's settings):"
    echo
    echo "    $(sudo cat "api-data/$NAME")"
    echo
  fi
else
  sudo docker compose run --rm --no-deps -T -e OPERATOR="$WHO" web python -m app.apikeys "$@"
fi
