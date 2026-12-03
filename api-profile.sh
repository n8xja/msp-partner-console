#!/bin/bash
# Shared by start.sh, stop.sh, status.sh, update.sh and add-api-client.sh. Not run on its own.
# Tenant API: run its container only when TENANT_API_ENABLED=true in .env
if grep -qiE '^TENANT_API_ENABLED="?(true|1|yes|on)"?\s*$' .env 2>/dev/null; then API_ON=1; PROFILE="--profile api"; else API_ON=; PROFILE=; fi

prepare_api_folders() {
  # The Tenant API keeps its files in two top-level folders that no container can rename or replace:
  #   api-data   the tenant list it shares, and its key store
  #   api-certs  its certificate authority and certificate (only the api container sees this)
  # Refuse to continue if either has been replaced by a link (a tampering sign).
  local d
  for d in api-data api-certs; do
    if [ -L "$d" ] || { [ -e "$d" ] && [ ! -d "$d" ]; }; then
      echo "STOP: $d is not a normal folder (it may have been tampered with). Check it, then try again." >&2
      exit 1
    fi
    sudo mkdir -p "$d"
    sudo chown -h 1000:1000 "$d"
  done
  sudo chmod 750 api-data
  sudo chmod 755 api-certs
}

check_api_network() {
  # The private network must be "internal" (no internet). Stop if a same-named network isn't.
  local net internal
  net=$(grep -E '^TENANT_API_NETWORK=' .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"'"'"' ')
  net=${net:-partner-api}
  internal=$(sudo docker network inspect -f '{{.Internal}}' "$net" 2>/dev/null || true)
  if [ "$internal" = "false" ]; then
    echo "STOP: a Docker network named '$net' already exists and is not internal." >&2
    echo "Remove it (sudo docker network rm $net) or set TENANT_API_NETWORK to another name." >&2
    exit 1
  fi
}
