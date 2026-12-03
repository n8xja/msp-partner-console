#!/bin/bash
cd "$(dirname "$0")"
# --profile api also stops the Tenant API if it is running
sudo docker compose --profile api down
echo "Stopped. Your data is kept. Start again with bash start.sh"
