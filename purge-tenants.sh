#!/bin/bash
# Removes the stored data of tenants Sophos no longer returns (inactive tenants).
# It never removes an active tenant (nor one missing from Sophos for under 30 days), shows what it
# will remove, and asks you to type yes.
# A backup of the database is saved in data/backups first. Billing history is always kept.
#
#   bash purge-tenants.sh                        tenants inactive for TENANT_PURGE_AFTER_DAYS (365)
#   bash purge-tenants.sh --inactive-for 400     tenants inactive for at least 400 days
#   bash purge-tenants.sh --tenant TENANT_ID     one specific inactive tenant
#   add --dry-run to any of these to see what would be removed without removing anything
set -euo pipefail
cd "$(dirname "$0")"
. ./api-profile.sh
prepare_api_folders
sudo docker compose run --rm --no-deps -e OPERATOR="${SUDO_USER:-$USER}" web python -m app.purge "$@"
