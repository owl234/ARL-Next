#!/usr/bin/env bash
# Decoupled OCI layout fan-out pusher for Aliyun ACR and Docker Hub.
#
# Guarantees:
# 1. Build-once artifact parity: both registries receive Docker v2s2 manifests
#    produced from the exact same local OCI layout directory.
# 2. Fault isolation: a failure in Aliyun ACR never skips Docker Hub push and
#    vice versa; non-zero exit is raised only after all enabled registries have
#    been attempted and summarized.
# 3. Exponential backoff retries + remote digest verification via skopeo inspect.
set -euo pipefail

OCI_DIR=""
REPOS_CSV=""
TAGS_CSV=""
ENABLE_ACR="false"
ACR_REGISTRY=""
ACR_PREFIX=""
ENABLE_DOCKERHUB="false"
DOCKERHUB_PREFIX=""
TARGET_ARCH="amd64"
RETRY_DELAYS_CSV="5,15,30"

usage() {
    cat <<'EOF' >&2
Usage: push_oci_fanout.sh --oci-dir <dir> --repos <csv> --tags <csv> \
  --enable-acr <true|false> --acr-registry <host> --acr-prefix <host/ns> \
  --enable-dockerhub <true|false> --dockerhub-prefix <docker.io/ns> \
  [--arch amd64] [--retry-delays 5,15,30]
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --oci-dir) OCI_DIR="${2:-}"; shift 2 ;;
        --repos) REPOS_CSV="${2:-}"; shift 2 ;;
        --tags) TAGS_CSV="${2:-}"; shift 2 ;;
        --enable-acr) ENABLE_ACR="${2:-false}"; shift 2 ;;
        --acr-registry) ACR_REGISTRY="${2:-}"; shift 2 ;;
        --acr-prefix) ACR_PREFIX="${2:-}"; shift 2 ;;
        --enable-dockerhub) ENABLE_DOCKERHUB="${2:-false}"; shift 2 ;;
        --dockerhub-prefix) DOCKERHUB_PREFIX="${2:-}"; shift 2 ;;
        --arch) TARGET_ARCH="${2:-amd64}"; shift 2 ;;
        --retry-delays) RETRY_DELAYS_CSV="${2:-5,15,30}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "::error::Unknown option: $1" >&2; usage; exit 2 ;;
    esac
done

if [ -z "$OCI_DIR" ] || [ ! -f "${OCI_DIR}/oci-layout" ] || [ ! -f "${OCI_DIR}/index.json" ]; then
    echo "::error::Invalid OCI layout directory: ${OCI_DIR:-<empty>}" >&2
    exit 1
fi
if [ -z "$REPOS_CSV" ] || [ -z "$TAGS_CSV" ]; then
    echo "::error::--repos and --tags must both be non-empty" >&2
    exit 1
fi

IFS=',' read -r -a REPOS <<< "$REPOS_CSV"
IFS=',' read -r -a TAGS <<< "$TAGS_CSV"
IFS=',' read -r -a RETRY_DELAYS <<< "$RETRY_DELAYS_CSV"

AUTHFILE="$(mktemp)"
chmod 600 "$AUTHFILE"
printf '{"auths":{}}\n' > "$AUTHFILE"
DIGEST_TMP="$(mktemp)"
SUMMARY_ROWS="$(mktemp)"
trap 'rm -f "$AUTHFILE" "$DIGEST_TMP" "$SUMMARY_ROWS"' EXIT

retry_cmd() {
    local desc="$1"
    shift
    local max_attempts=$(( ${#RETRY_DELAYS[@]} + 1 ))
    local attempt=1
    while true; do
        if "$@"; then
            return 0
        fi
        if [ "$attempt" -ge "$max_attempts" ]; then
            echo "::error::${desc} failed after ${max_attempts} attempts." >&2
            return 1
        fi
        local delay="${RETRY_DELAYS[$((attempt - 1))]}"
        echo "::warning::${desc} failed (attempt ${attempt}/${max_attempts}), retrying in ${delay}s..." >&2
        if [ "${delay:-0}" -gt 0 ] 2>/dev/null; then
            sleep "$delay"
        fi
        attempt=$((attempt + 1))
    done
}

skopeo_login_registry() {
    local registry_host="$1"
    local username="$2"
    local password="$3"
    printf '%s' "$password" | skopeo login \
        --authfile "$AUTHFILE" \
        --username "$username" \
        --password-stdin \
        "$registry_host" >/dev/null
}

inspect_remote_digest() {
    local target_ref="$1"
    local out_file="$2"
    local digest=""
    digest="$(skopeo inspect \
        --authfile "$AUTHFILE" \
        --override-os linux \
        --override-arch "$TARGET_ARCH" \
        --format '{{.Digest}}' \
        "docker://${target_ref}")"
    if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Unexpected digest format for ${target_ref}: ${digest:-<empty>}" >&2
        return 1
    fi
    printf '%s' "$digest" > "$out_file"
}

push_registry() {
    local label="$1"
    local registry_host="$2"
    local prefix="$3"
    local username="$4"
    local password="$5"

    if [ -z "$registry_host" ] || [ -z "$prefix" ]; then
        echo "::error::[${label}] Missing registry host or image prefix." >&2
        for repo in "${REPOS[@]}"; do
            for tag in "${TAGS[@]}"; do
                printf '| %s | `%s/%s:%s` | FAILED (missing prefix) | - |\n' \
                    "$label" "${prefix:-<empty>}" "$repo" "$tag" >> "$SUMMARY_ROWS"
            done
        done
        return 1
    fi

    if [ -z "$username" ] || [ -z "$password" ]; then
        echo "::error::[${label}] Missing credentials for ${registry_host}." >&2
        for repo in "${REPOS[@]}"; do
            for tag in "${TAGS[@]}"; do
                printf '| %s | `%s/%s:%s` | FAILED (missing creds) | - |\n' \
                    "$label" "$prefix" "$repo" "$tag" >> "$SUMMARY_ROWS"
            done
        done
        return 1
    fi

    echo "=== [${label}] Logging into ${registry_host} ==="
    if ! retry_cmd "[${label}] login ${registry_host}" skopeo_login_registry "$registry_host" "$username" "$password"; then
        for repo in "${REPOS[@]}"; do
            for tag in "${TAGS[@]}"; do
                printf '| %s | `%s/%s:%s` | FAILED (login) | - |\n' \
                    "$label" "$prefix" "$repo" "$tag" >> "$SUMMARY_ROWS"
            done
        done
        return 1
    fi

    local reg_failed=0
    for repo in "${REPOS[@]}"; do
        local first_digest=""
        for tag in "${TAGS[@]}"; do
            local target_ref="${prefix}/${repo}:${tag}"
            echo "=== [${label}] Pushing ${target_ref} (linux/${TARGET_ARCH}, v2s2) ==="
            if ! retry_cmd "[${label}] push ${target_ref}" \
                skopeo copy \
                    --authfile "$AUTHFILE" \
                    --override-os linux \
                    --override-arch "$TARGET_ARCH" \
                    --format v2s2 \
                    "oci:${OCI_DIR}" \
                    "docker://${target_ref}"; then
                printf '| %s | `%s` | FAILED (push) | - |\n' "$label" "$target_ref" >> "$SUMMARY_ROWS"
                reg_failed=1
                continue
            fi

            local digest_out
            digest_out="$(mktemp)"
            if ! retry_cmd "[${label}] inspect ${target_ref}" inspect_remote_digest "$target_ref" "$digest_out"; then
                rm -f "$digest_out"
                printf '| %s | `%s` | FAILED (verify) | - |\n' "$label" "$target_ref" >> "$SUMMARY_ROWS"
                reg_failed=1
                continue
            fi
            local digest
            digest="$(cat "$digest_out")"
            rm -f "$digest_out"

            if [ -z "$first_digest" ]; then
                first_digest="$digest"
            elif [ "$digest" != "$first_digest" ]; then
                echo "::error::[${label}] Digest mismatch within ${repo}: ${tag}=${digest} vs first=${first_digest}" >&2
                printf '| %s | `%s` | FAILED (digest drift) | `%s` |\n' "$label" "$target_ref" "$digest" >> "$SUMMARY_ROWS"
                reg_failed=1
                continue
            fi

            printf '%s\t%s\t%s\t%s\n' "$label" "$repo" "$tag" "$digest" >> "$DIGEST_TMP"
            printf '| %s | `%s` | OK | `%s` |\n' "$label" "$target_ref" "$digest" >> "$SUMMARY_ROWS"
        done
    done

    return "$reg_failed"
}

acr_rc=0
dh_rc=0
any_enabled=0

if [ "$ENABLE_ACR" = "true" ]; then
    any_enabled=1
    if ! push_registry \
        "Aliyun ACR" \
        "$ACR_REGISTRY" \
        "$ACR_PREFIX" \
        "${ALIYUN_REGISTRY_USER:-}" \
        "${ALIYUN_REGISTRY_PASSWORD:-}"; then
        acr_rc=1
    fi
fi

if [ "$ENABLE_DOCKERHUB" = "true" ]; then
    any_enabled=1
    if ! push_registry \
        "Docker Hub" \
        "docker.io" \
        "$DOCKERHUB_PREFIX" \
        "${DOCKERHUB_USERNAME:-}" \
        "${DOCKERHUB_TOKEN:-}"; then
        dh_rc=1
    fi
fi

if [ "$any_enabled" -eq 0 ]; then
    echo "No target registry enabled; skipping fan-out push."
    exit 0
fi

# Verify cross-registry digest parity whenever both registries pushed the same repo:tag.
cross_mismatch=0
if [ "$ENABLE_ACR" = "true" ] && [ "$ENABLE_DOCKERHUB" = "true" ] && [ "$acr_rc" -eq 0 ] && [ "$dh_rc" -eq 0 ]; then
    for repo in "${REPOS[@]}"; do
        for tag in "${TAGS[@]}"; do
            acr_d="$(awk -F'\t' -v r="$repo" -v t="$tag" '$1=="Aliyun ACR" && $2==r && $3==t {print $4}' "$DIGEST_TMP" | head -n 1)"
            dh_d="$(awk -F'\t' -v r="$repo" -v t="$tag" '$1=="Docker Hub" && $2==r && $3==t {print $4}' "$DIGEST_TMP" | head -n 1)"
            if [ -n "$acr_d" ] && [ -n "$dh_d" ] && [ "$acr_d" != "$dh_d" ]; then
                echo "::error::Cross-registry digest mismatch for ${repo}:${tag}: ACR=${acr_d} vs DockerHub=${dh_d}" >&2
                cross_mismatch=1
            fi
        done
    done
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    {
        echo "### Image Fan-Out Delivery (${REPOS_CSV})"
        echo ""
        echo "| Registry | Target Image | Status | Remote Digest |"
        echo "| :--- | :--- | :--- | :--- |"
        cat "$SUMMARY_ROWS"
        echo ""
    } >> "$GITHUB_STEP_SUMMARY"
fi

if [ "$acr_rc" -ne 0 ] || [ "$dh_rc" -ne 0 ] || [ "$cross_mismatch" -ne 0 ]; then
    failed_list=()
    [ "$acr_rc" -ne 0 ] && failed_list+=("Aliyun ACR")
    [ "$dh_rc" -ne 0 ] && failed_list+=("Docker Hub")
    [ "$cross_mismatch" -ne 0 ] && failed_list+=("Cross-registry digest parity")
    echo "::error::Fan-out push completed with failures: ${failed_list[*]}" >&2
    exit 1
fi

echo "All enabled registries pushed and verified successfully."
