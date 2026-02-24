#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
cd "$HOME/dev/wax"

# Load env vars (WAX_GMAIL, WAX_HEX_KEY, etc.)
set -a
# shellcheck disable=SC1091
source .env
set +a

export GOG_KEYRING_PASSWORD="${GOG_KEYRING_PASSWORD:-gogclawd}"

LOG="$HOME/.wax/nightly.log"
mkdir -p "$HOME/.wax"

{
    echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

    echo "[sync] starting backup download + decrypt"
    uv run wax sync 2>&1

    echo "[contacts] refreshing contacts from Google"
    uv run python refresh-contacts.py 2>&1

    echo "[media] starting media download"
    uv run wax media 2>&1

    echo "[done] $(date -u +%Y-%m-%dT%H:%M:%SZ)"
} >> "$LOG" 2>&1
