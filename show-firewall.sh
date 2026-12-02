#!/bin/bash
# Shows everything the console has stored about one firewall serial number.
# Usage: bash show-firewall.sh SERIAL      (save it with: bash show-firewall.sh SERIAL > firewall.txt)
cd "$(dirname "$0")"
if [ -z "$1" ]; then echo "Usage: bash show-firewall.sh SERIAL"; exit 1; fi
sudo docker compose exec -T collector python -m app.showfw "$1"
