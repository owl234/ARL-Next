#!/usr/bin/env bash
# Install skopeo with retry protection against transient Ubuntu apt mirror errors.
set -euo pipefail

if command -v skopeo >/dev/null 2>&1; then
    skopeo --version
    exit 0
fi

RETRY_DELAYS=(5 15 30)
max_attempts=$(( ${#RETRY_DELAYS[@]} + 1 ))

for (( attempt=1; attempt<=max_attempts; attempt++ )); do
    if sudo apt-get update -o Acquire::Retries=5 && \
       sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends skopeo; then
        skopeo --version
        exit 0
    fi
    if [ "$attempt" -lt "$max_attempts" ]; then
        delay="${RETRY_DELAYS[$((attempt - 1))]}"
        echo "::warning::apt-get install skopeo failed (attempt ${attempt}/${max_attempts}), retrying in ${delay}s..." >&2
        sleep "$delay"
    fi
done

echo "::error::Failed to install skopeo after ${max_attempts} attempts." >&2
exit 1
