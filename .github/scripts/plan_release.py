#!/usr/bin/env python3
"""Release plan and validation script for dual-registry Docker builds.

Computes registry switches, service build matrix, SemVer/prerelease tag rules,
and performs fast-fail static credential checks before expensive Docker builds.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sys

DEFAULT_EXPECTED_REPO = "owl234/ARL-Next"
DEFAULT_ALIYUN_REGISTRY = "crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com"
DEFAULT_ALIYUN_NAMESPACE = "owl234-arl-prod"
DEFAULT_DOCKERHUB_NAMESPACE = "owl234"

ALL_SERVICES = ("frontend", "web-worker", "puppeteer", "osint")
STABLE_SEMVER_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
PRERELEASE_SEMVER_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+-[0-9A-Za-z.-]+$")
CUSTOM_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
DOCKERHUB_NS_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?$")
REGISTRY_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$")
NAMESPACE_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,127}$")


def _as_bool(raw: str | None) -> bool:
    return str(raw or "").strip().lower() == "true"


def _emit_error(msg: str) -> None:
    print(f"::error::{msg}", file=sys.stderr)


def compute_plan(env: dict[str, str]) -> dict[str, str]:
    event_name = (env.get("GITHUB_EVENT_NAME") or "").strip()
    repo = (env.get("GITHUB_REPOSITORY") or "").strip()
    expected_repo = (env.get("EXPECTED_REPOSITORY") or DEFAULT_EXPECTED_REPO).strip()
    ref = (env.get("GITHUB_REF") or "").strip()
    ref_name = (env.get("GITHUB_REF_NAME") or "").strip()
    sha = (env.get("GITHUB_SHA") or "").strip()

    aliyun_registry = (env.get("VAR_ALIYUN_REGISTRY") or DEFAULT_ALIYUN_REGISTRY).strip().rstrip("/")
    aliyun_namespace = (env.get("VAR_ALIYUN_NAMESPACE") or DEFAULT_ALIYUN_NAMESPACE).strip().strip("/")
    dockerhub_namespace = (env.get("VAR_DOCKERHUB_NAMESPACE") or DEFAULT_DOCKERHUB_NAMESPACE).strip().strip("/")

    if not REGISTRY_HOST_RE.match(aliyun_registry):
        raise ValueError(f"Invalid Aliyun registry host: {aliyun_registry!r}")
    if not NAMESPACE_RE.match(aliyun_namespace):
        raise ValueError(f"Invalid Aliyun namespace: {aliyun_namespace!r}")
    if not DOCKERHUB_NS_RE.match(dockerhub_namespace):
        raise ValueError(
            f"Invalid Docker Hub namespace {dockerhub_namespace!r}: "
            "must be lowercase alphanumeric with optional '-' or '_'."
        )

    is_official_repo = repo == expected_repo
    build_time = (env.get("BUILD_TIME_OVERRIDE") or "").strip() or (
        dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    if not is_official_repo:
        return {
            "is_official_repo": "false",
            "enable_acr": "false",
            "enable_dockerhub": "false",
            "enable_any": "false",
            "enable_official": "false",
            "has_dockerhub_creds": "false",
            "build_frontend": "false",
            "build_web_worker": "false",
            "build_puppeteer": "false",
            "build_osint": "false",
            "version_tag": ref_name or f"sha-{sha[:7] or 'local'}",
            "is_prerelease": "false",
            "push_latest": "false",
            "tags_csv": "",
            "aliyun_registry": aliyun_registry,
            "aliyun_namespace": aliyun_namespace,
            "aliyun_prefix": f"{aliyun_registry}/{aliyun_namespace}",
            "dockerhub_namespace": dockerhub_namespace,
            "dockerhub_prefix": f"docker.io/{dockerhub_namespace}",
            "build_time": build_time,
        }

    if event_name == "workflow_dispatch":
        enable_acr = _as_bool(env.get("INPUT_PUSH_ACR"))
        enable_dockerhub = _as_bool(env.get("INPUT_PUSH_DOCKERHUB"))
        enable_any = enable_acr or enable_dockerhub
        enable_official = enable_acr and _as_bool(env.get("INPUT_PUSH_OFFICIAL_IMAGES"))

        raw_services = (env.get("INPUT_SERVICES") or "all").strip()
        if not raw_services or raw_services.lower() == "all":
            selected_services = set(ALL_SERVICES) if enable_any else set()
        else:
            parsed = [s.strip().lower() for s in raw_services.split(",") if s.strip()]
            invalid = [s for s in parsed if s not in ALL_SERVICES]
            if not parsed or invalid:
                raise ValueError(
                    f"Invalid services input {raw_services!r}. "
                    f"Allowed values: 'all' or comma-separated subset of {', '.join(ALL_SERVICES)}."
                )
            selected_services = set(parsed) if enable_any else set()

        raw_custom_tag = (env.get("INPUT_IMAGE_TAG") or "").strip()
        push_latest = _as_bool(env.get("INPUT_UPDATE_LATEST"))
        if raw_custom_tag:
            if not CUSTOM_TAG_RE.match(raw_custom_tag):
                raise ValueError(
                    f"Invalid custom image_tag {raw_custom_tag!r}: must match [A-Za-z0-9][A-Za-z0-9._-]{{0,127}}."
                )
            version_tag = raw_custom_tag
            is_prerelease = bool(PRERELEASE_SEMVER_RE.match(version_tag))
        elif ref.startswith("refs/tags/v") and ref_name:
            version_tag = ref_name
            is_prerelease = bool(PRERELEASE_SEMVER_RE.match(version_tag))
        else:
            version_tag = f"sha-{sha[:7] or 'manual'}"
            is_prerelease = False

        tags: list[str] = []
        if version_tag != "latest":
            tags.append(version_tag)
        if push_latest or version_tag == "latest":
            push_latest = True
            tags.append("latest")
    else:
        # Tag push event (refs/tags/v*)
        enable_acr = _as_bool(env.get("VAR_ENABLE_ACR_BUILD"))
        enable_dockerhub = _as_bool(env.get("VAR_ENABLE_DOCKERHUB_BUILD"))
        enable_any = enable_acr or enable_dockerhub
        # Official base images (mongo/rabbitmq/autoheal) are mirrored only on a manual
        # workflow_dispatch with push_official_images=true. They use floating upstream tags,
        # so re-mirroring on every release changes their ACR digest and makes Compose
        # recreate the MongoDB/RabbitMQ/autoheal containers on the next one-click update.
        enable_official = False
        selected_services = set(ALL_SERVICES) if enable_any else set()

        if STABLE_SEMVER_RE.match(ref_name):
            version_tag = ref_name
            is_prerelease = False
            push_latest = True
            tags = [version_tag, "latest"]
        elif PRERELEASE_SEMVER_RE.match(ref_name):
            version_tag = ref_name
            is_prerelease = True
            push_latest = False
            tags = [version_tag]
        else:
            raise ValueError(
                f"Unsupported tag format {ref_name!r}: expected vX.Y.Z or vX.Y.Z-<prerelease>."
            )

    # Static credential presence pre-flight (fail fast before long builds;
    # runtime network errors remain isolated per-registry in push_oci_fanout.sh).
    has_acr_creds = _as_bool(env.get("HAS_ACR_CREDS"))
    has_dockerhub_creds = _as_bool(env.get("HAS_DOCKERHUB_CREDS"))
    missing_creds: list[str] = []
    if enable_acr and not has_acr_creds:
        missing_creds.append("ALIYUN_REGISTRY_USER / ALIYUN_REGISTRY_PASSWORD")
    if enable_dockerhub and not has_dockerhub_creds:
        missing_creds.append("DOCKERHUB_USERNAME / DOCKERHUB_TOKEN")
    if missing_creds:
        raise ValueError(
            "Enabled registry is missing required GitHub Secrets: " + "; ".join(missing_creds)
        )

    return {
        "is_official_repo": "true",
        "enable_acr": "true" if enable_acr else "false",
        "enable_dockerhub": "true" if enable_dockerhub else "false",
        "enable_any": "true" if enable_any else "false",
        "enable_official": "true" if enable_official else "false",
        "has_dockerhub_creds": "true" if has_dockerhub_creds else "false",
        "build_frontend": "true" if "frontend" in selected_services else "false",
        "build_web_worker": "true" if "web-worker" in selected_services else "false",
        "build_puppeteer": "true" if "puppeteer" in selected_services else "false",
        "build_osint": "true" if "osint" in selected_services else "false",
        "version_tag": version_tag,
        "is_prerelease": "true" if is_prerelease else "false",
        "push_latest": "true" if push_latest else "false",
        "tags_csv": ",".join(tags) if enable_any else "",
        "aliyun_registry": aliyun_registry,
        "aliyun_namespace": aliyun_namespace,
        "aliyun_prefix": f"{aliyun_registry}/{aliyun_namespace}",
        "dockerhub_namespace": dockerhub_namespace,
        "dockerhub_prefix": f"docker.io/{dockerhub_namespace}",
        "build_time": build_time,
    }


def write_outputs(plan: dict[str, str], output_path: str | None) -> None:
    if not output_path:
        for k, v in plan.items():
            print(f"{k}={v}")
        return
    with open(output_path, "a", encoding="utf-8") as fh:
        for k, v in plan.items():
            fh.write(f"{k}={v}\n")


def write_summary(plan: dict[str, str], summary_path: str | None) -> None:
    if not summary_path:
        return
    services = [
        name
        for name, key in (
            ("frontend", "build_frontend"),
            ("web-worker", "build_web_worker"),
            ("puppeteer", "build_puppeteer"),
            ("osint", "build_osint"),
        )
        if plan.get(key) == "true"
    ]
    lines = [
        "### Release Build Plan",
        "",
        "| Dimension | Value |",
        "| :--- | :--- |",
        f"| Official Repo | `{plan['is_official_repo']}` |",
        f"| Aliyun ACR (`{plan['aliyun_prefix']}`) | `{plan['enable_acr']}` |",
        f"| Docker Hub (`{plan['dockerhub_prefix']}`) | `{plan['enable_dockerhub']}` |",
        f"| Mirror Official Base Images to ACR | `{plan['enable_official']}` |",
        f"| Target Services | `{', '.join(services) if services else 'none'}` |",
        f"| Version Tag | `{plan['version_tag']}` |",
        f"| Pre-release | `{plan['is_prerelease']}` |",
        f"| Push Tags | `{plan['tags_csv'] or 'none'}` |",
        f"| Build Time (UTC) | `{plan['build_time']}` |",
        "",
    ]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> int:
    try:
        plan = compute_plan(dict(os.environ))
    except ValueError as exc:
        _emit_error(str(exc))
        return 1

    write_outputs(plan, os.environ.get("GITHUB_OUTPUT"))
    write_summary(plan, os.environ.get("GITHUB_STEP_SUMMARY"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
