"""Dual-registry (Aliyun ACR + Docker Hub) delivery and overseas update hardening tests."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import time
import types
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_FILE = REPO_ROOT / ".github" / "workflows" / "release-images.yml"
OLD_WORKFLOW_FILE = REPO_ROOT / ".github" / "workflows" / "aliyun-docker.yml"
PLAN_SCRIPT = REPO_ROOT / ".github" / "scripts" / "plan_release.py"
FANOUT_SCRIPT = REPO_ROOT / ".github" / "scripts" / "push_oci_fanout.sh"
INSTALL_SKOPEO_SCRIPT = REPO_ROOT / ".github" / "scripts" / "install_skopeo.sh"
COMPOSE_PROD = REPO_ROOT / "docker-compose.prod.yml"
START_PROD = REPO_ROOT / "start-prod.sh"
UPDATER_PATH = REPO_ROOT / "updater" / "updater.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _extract_bash_functions(script_text: str, names: list[str]) -> str:
    lines = script_text.splitlines()
    blocks: list[str] = []
    for name in names:
        pattern = re.compile(rf"^{re.escape(name)}\(\)\s*\{{\s*$")
        start_idx = next((i for i, l in enumerate(lines) if pattern.match(l)), None)
        assert start_idx is not None, f"Function not found in start-prod.sh: {name}"
        end_idx = None
        heredoc_delim = None
        for idx in range(start_idx + 1, len(lines)):
            line = lines[idx]
            if heredoc_delim is not None:
                if line == heredoc_delim:
                    heredoc_delim = None
                continue
            hd = re.search(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?\s*$", line)
            if hd:
                heredoc_delim = hd.group(1)
                continue
            if line == "}":
                end_idx = idx
                break
        assert end_idx is not None, f"Closing brace not found for {name}"
        blocks.append("\n".join(lines[start_idx : end_idx + 1]))
    return "\n\n".join(blocks)


def _run_start_prod_funcs(
    tmp_path: Path,
    func_names: list[str],
    body: str,
    *,
    bin_dir: Path | None = None,
    env_extra: dict[str, str] | None = None,
    isolated_path: bool = False,
) -> subprocess.CompletedProcess:
    extracted = _extract_bash_functions(START_PROD.read_text(encoding="utf-8"), func_names)
    runner = f"#!/bin/bash\nset -e\n{extracted}\n{body}\n"
    env = os.environ.copy()
    if isolated_path:
        safe_bin = tmp_path / "safe_bin"
        safe_bin.mkdir(exist_ok=True)
        for tool in ("bash", "sh", "awk", "cat", "chmod", "grep", "head", "mktemp", "mv", "printf", "rm", "sed", "tail", "tee", "timeout", "tr", "umask"):
            resolved = shutil.which(tool)
            if resolved and not (safe_bin / tool).exists():
                (safe_bin / tool).symlink_to(resolved)
        env["PATH"] = f"{bin_dir}:{safe_bin}" if bin_dir else str(safe_bin)
    elif bin_dir:
        env["PATH"] = f"{bin_dir}:/usr/bin:/bin:/usr/sbin:/sbin"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", "-c", runner],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


# ---------------------------------------------------------------------------
# 1. GitHub Workflow & CI scripts
# ---------------------------------------------------------------------------


def test_workflow_structure_hardening_and_rename():
    assert WORKFLOW_FILE.is_file(), "release-images.yml must exist"
    assert not OLD_WORKFLOW_FILE.exists(), "aliyun-docker.yml must be removed after rename"

    raw = WORKFLOW_FILE.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)

    assert data["concurrency"]["cancel-in-progress"] is False
    assert data["permissions"] == {"contents": "read"}
    assert "setup-qemu-action" not in raw

    jobs = data["jobs"]
    expected_jobs = {
        "plan",
        "push-official-images",
        "build-frontend",
        "build-web-worker",
        "build-puppeteer",
        "build-osint",
        "create-github-release",
    }
    assert set(jobs.keys()) == expected_jobs

    # Every job must have an explicit timeout guard, and no job/step if: may reference secrets.*
    # (GitHub Actions rejects the secrets context inside if: expressions at parse time).
    for name, job in jobs.items():
        assert isinstance(job.get("timeout-minutes"), int) and job["timeout-minutes"] > 0, name
        job_if = str(job.get("if") or "")
        assert "secrets." not in job_if, f"job {name} if: must not reference secrets.*"
        for step in job.get("steps", []):
            step_if = str(step.get("if") or "")
            assert "secrets." not in step_if, (
                f"step {step.get('name')!r} in {name} must not reference secrets.* in if:"
            )

    assert "has_dockerhub_creds" in jobs["plan"]["outputs"]
    # Never route public namespaces/prefixes via plan.outputs because GitHub Actions scrubs
    # job outputs containing a secret substring (e.g. DOCKERHUB_USERNAME matching namespace).
    for scrubbed_key in ("aliyun_namespace", "aliyun_prefix", "dockerhub_namespace", "dockerhub_prefix"):
        assert scrubbed_key not in jobs["plan"]["outputs"], scrubbed_key

    # push-official-images must initialize its mktemp authfile with valid JSON before skopeo login.
    mirror_step = next(
        s for s in jobs["push-official-images"]["steps"]
        if "mirror official infra images" in s.get("name", "").lower()
    )
    assert '{"auths":{}}' in mirror_step["run"]

    # Verify isolated GHA build cache scopes across all 4 build jobs.
    scopes = set()
    for bjob in ("build-frontend", "build-web-worker", "build-puppeteer", "build-osint"):
        build_step = next(s for s in jobs[bjob]["steps"] if s.get("uses", "").startswith("docker/build-push-action"))
        cache_from = build_step["with"]["cache-from"]
        cache_to = build_step["with"]["cache-to"]
        assert "scope=" in cache_from and "scope=" in cache_to
        assert build_step["with"]["push"] is False
        assert build_step["with"]["provenance"] is False
        assert build_step["with"]["sbom"] is False
        assert "type=oci" in build_step["with"]["outputs"]
        scope_val = cache_from.split("scope=", 1)[1]
        scopes.add(scope_val)
    assert len(scopes) == 4

    # Pre-push smoke gate must run before fan-out push in build-web-worker.
    ww_step_names = [s.get("name", "") for s in jobs["build-web-worker"]["steps"]]
    smoke_idx = next(i for i, n in enumerate(ww_step_names) if "smoke gate" in n.lower())
    push_idx = next(i for i, n in enumerate(ww_step_names) if "fan-out push" in n.lower())
    assert smoke_idx < push_idx

    # Release gate must handle skipped upstream jobs while blocking failures/cancellations.
    rel_job = jobs["create-github-release"]
    rel_if = rel_job["if"]
    assert "always()" in rel_if
    assert "needs.plan.result == 'success'" in rel_if
    for upstream in ("push-official-images", "build-frontend", "build-web-worker", "build-puppeteer", "build-osint"):
        assert f"needs.{upstream}.result == 'success'" in rel_if
        assert f"needs.{upstream}.result == 'skipped'" in rel_if
    assert rel_job["permissions"] == {"contents": "write"}


def test_plan_release_stable_prerelease_dispatch_and_validation():
    plan_mod = _load_module("plan_release_mod", PLAN_SCRIPT)

    base_env = {
        "GITHUB_REPOSITORY": "owl234/ARL-Next",
        "GITHUB_SHA": "abcdef1234567890",
        "HAS_ACR_CREDS": "true",
        "HAS_DOCKERHUB_CREDS": "true",
    }

    # 1. Stable SemVer tag with both switches enabled pushes <tag> + latest
    stable = plan_mod.compute_plan({
        **base_env,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/tags/v1.4.6",
        "GITHUB_REF_NAME": "v1.4.6",
        "VAR_ENABLE_ACR_BUILD": "true",
        "VAR_ENABLE_DOCKERHUB_BUILD": "true",
    })
    assert stable["enable_acr"] == "true"
    assert stable["enable_dockerhub"] == "true"
    assert stable["enable_official"] == "true"
    assert stable["is_prerelease"] == "false"
    assert stable["tags_csv"] == "v1.4.6,latest"
    assert stable["dockerhub_prefix"] == "docker.io/owl234"

    # 2. Prerelease tag NEVER overwrites :latest
    pre = plan_mod.compute_plan({
        **base_env,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/tags/v1.5.0-rc.1",
        "GITHUB_REF_NAME": "v1.5.0-rc.1",
        "VAR_ENABLE_ACR_BUILD": "false",
        "VAR_ENABLE_DOCKERHUB_BUILD": "true",
    })
    assert pre["enable_acr"] == "false"
    assert pre["enable_official"] == "false"
    assert pre["enable_dockerhub"] == "true"
    assert pre["is_prerelease"] == "true"
    assert pre["push_latest"] == "false"
    assert pre["tags_csv"] == "v1.5.0-rc.1"

    # 3. Both switches off -> succeeds with enable_any=false (allows Release-only)
    off = plan_mod.compute_plan({
        **base_env,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/tags/v1.4.6",
        "GITHUB_REF_NAME": "v1.4.6",
        "VAR_ENABLE_ACR_BUILD": "false",
        "VAR_ENABLE_DOCKERHUB_BUILD": "false",
        "HAS_ACR_CREDS": "false",
        "HAS_DOCKERHUB_CREDS": "false",
    })
    assert off["enable_any"] == "false"
    assert off["tags_csv"] == ""

    # 4. workflow_dispatch subset services + default update_latest=false
    manual = plan_mod.compute_plan({
        **base_env,
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REF_NAME": "main",
        "INPUT_PUSH_ACR": "false",
        "INPUT_PUSH_DOCKERHUB": "true",
        "INPUT_SERVICES": "frontend,osint",
        "INPUT_IMAGE_TAG": "test-smoke",
        "INPUT_UPDATE_LATEST": "false",
    })
    assert manual["build_frontend"] == "true"
    assert manual["build_osint"] == "true"
    assert manual["build_web_worker"] == "false"
    assert manual["build_puppeteer"] == "false"
    assert manual["tags_csv"] == "test-smoke"

    # 5. Missing secret for enabled registry fails fast
    with pytest.raises(ValueError, match="DOCKERHUB_USERNAME"):
        plan_mod.compute_plan({
            **base_env,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_NAME": "main",
            "INPUT_PUSH_DOCKERHUB": "true",
            "HAS_DOCKERHUB_CREDS": "false",
        })

    # 6. Unknown service fails fast
    with pytest.raises(ValueError, match="Invalid services"):
        plan_mod.compute_plan({
            **base_env,
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_NAME": "main",
            "INPUT_PUSH_DOCKERHUB": "true",
            "INPUT_SERVICES": "frontend,invalid-svc",
        })

    # 7. Fork repo disables all builds cleanly
    fork = plan_mod.compute_plan({
        **base_env,
        "GITHUB_REPOSITORY": "someone/ARL-Next",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/tags/v1.4.6",
        "GITHUB_REF_NAME": "v1.4.6",
        "VAR_ENABLE_DOCKERHUB_BUILD": "true",
        "HAS_DOCKERHUB_CREDS": "false",
    })
    assert fork["is_official_repo"] == "false"
    assert fork["enable_any"] == "false"


def _make_fake_oci_dir(tmp_path: Path) -> Path:
    oci_dir = tmp_path / "oci-dir"
    oci_dir.mkdir(exist_ok=True)
    (oci_dir / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}\n', encoding="utf-8")
    (oci_dir / "index.json").write_text('{"schemaVersion":2,"manifests":[]}\n', encoding="utf-8")
    return oci_dir


def test_push_oci_fanout_dual_success_fault_isolation_and_retry(tmp_path):
    assert subprocess.run(["bash", "-n", str(FANOUT_SCRIPT)], capture_output=True).returncode == 0
    assert subprocess.run(["bash", "-n", str(INSTALL_SKOPEO_SCRIPT)], capture_output=True).returncode == 0

    oci_dir = _make_fake_oci_dir(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = tmp_path / "skopeo.log"
    state_file = tmp_path / "attempts.txt"
    summary_file = tmp_path / "summary.md"

    digest_ok = "sha256:" + "a" * 64
    _write_exec(
        bin_dir / "skopeo",
        f"""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> {str(log_file)!r}
cmd="$1"
shift
if [ "$cmd" = "login" ]; then
    cat >/dev/null
    auth_path=""
    prev=""
    for arg in "$@"; do
        if [ "$prev" = "--authfile" ]; then
            auth_path="$arg"
            break
        fi
        prev="$arg"
    done
    if [ -n "$auth_path" ]; then
        python3 -c 'import json, sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$auth_path"
    fi
    if [ "${{FAIL_LOGIN_TARGET:-}}" != "" ] && [[ "$*" == *"${{FAIL_LOGIN_TARGET}}"* ]]; then
        exit 1
    fi
    exit 0
elif [ "$cmd" = "copy" ]; then
    if [ "${{FAIL_COPY_PATTERN:-}}" != "" ] && [[ "$*" == *"${{FAIL_COPY_PATTERN}}"* ]]; then
        exit 1
    fi
    if [ "${{FLAKY_COPY_FAILS:-0}}" -gt 0 ]; then
        cur=0
        [ -f {str(state_file)!r} ] && cur=$(cat {str(state_file)!r})
        cur=$((cur + 1))
        echo "$cur" > {str(state_file)!r}
        if [ "$cur" -le "${{FLAKY_COPY_FAILS}}" ]; then
            exit 1
        fi
    fi
    exit 0
elif [ "$cmd" = "inspect" ]; then
    echo {digest_ok!r}
    exit 0
fi
exit 1
""",
    )

    base_args = [
        "bash", str(FANOUT_SCRIPT),
        "--oci-dir", str(oci_dir),
        "--repos", "arl-web,arl-worker",
        "--tags", "v1.4.6,latest",
        "--enable-acr", "true",
        "--acr-registry", "crpi.example.test",
        "--acr-prefix", "crpi.example.test/ns",
        "--enable-dockerhub", "true",
        "--dockerhub-prefix", "docker.io/owl234",
        "--retry-delays", "0,0,0",
    ]

    def run_fanout(extra_env: dict[str, str]):
        log_file.write_text("", encoding="utf-8")
        state_file.unlink(missing_ok=True)
        summary_file.write_text("", encoding="utf-8")
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env['PATH']}"
        env["ALIYUN_REGISTRY_USER"] = "acr-user"
        env["ALIYUN_REGISTRY_PASSWORD"] = "acr-pass"
        env["DOCKERHUB_USERNAME"] = "owl234"
        env["DOCKERHUB_TOKEN"] = "dh-pat"
        env["GITHUB_STEP_SUMMARY"] = str(summary_file)
        env.update(extra_env)
        return subprocess.run(base_args, env=env, capture_output=True, text=True, timeout=15)

    # Case 1: Dual-registry full success + v2s2 + summary audit table
    res_ok = run_fanout({})
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    calls = log_file.read_text(encoding="utf-8")
    assert "--format v2s2" in calls
    assert "docker://crpi.example.test/ns/arl-web:v1.4.6" in calls
    assert "docker://docker.io/owl234/arl-worker:latest" in calls
    summary = summary_file.read_text(encoding="utf-8")
    assert digest_ok in summary
    assert "docker.io/owl234/arl-web:v1.4.6" in summary

    # Case 2: ACR fails completely -> Docker Hub STILL completes, overall exits non-zero
    res_acr_fail = run_fanout({"FAIL_COPY_PATTERN": "crpi.example.test"})
    assert res_acr_fail.returncode != 0
    summary_acr_fail = summary_file.read_text(encoding="utf-8")
    assert "| Aliyun ACR | `crpi.example.test/ns/arl-web:v1.4.6` | FAILED (push) |" in summary_acr_fail
    assert f"| Docker Hub | `docker.io/owl234/arl-web:v1.4.6` | OK | `{digest_ok}` |" in summary_acr_fail

    # Case 3: Docker Hub fails completely -> ACR STILL completes, overall exits non-zero
    res_dh_fail = run_fanout({"FAIL_LOGIN_TARGET": "docker.io"})
    assert res_dh_fail.returncode != 0
    summary_dh_fail = summary_file.read_text(encoding="utf-8")
    assert f"| Aliyun ACR | `crpi.example.test/ns/arl-web:v1.4.6` | OK | `{digest_ok}` |" in summary_dh_fail
    assert "| Docker Hub | `docker.io/owl234/arl-web:v1.4.6` | FAILED (login) |" in summary_dh_fail

    # Case 4: Transient failure on first 2 attempts self-heals on attempt 3
    res_retry = run_fanout({"FLAKY_COPY_FAILS": "2"})
    assert res_retry.returncode == 0, res_retry.stdout + res_retry.stderr


# ---------------------------------------------------------------------------
# 2. docker-compose.prod.yml parameterization & volume compatibility
# ---------------------------------------------------------------------------


def _expand_compose_var(value: str, env_map: dict[str, str]) -> str:
    def repl(match: re.Match) -> str:
        key, default = match.group(1), match.group(2)
        val = env_map.get(key)
        return val if val else default
    return re.sub(r"\$\{([A-Za-z0-9_]+):-([^}]*)\}", repl, value)


def test_compose_prod_defaults_and_dockerhub_override_preserve_volumes():
    data = yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))
    services = data["services"]

    # Persistent volumes must remain strictly unchanged.
    assert set(data["volumes"].keys()) == {
        "mongo_data_v7",
        "rabbitmq_data",
        "arl_screenshots",
        "arl_app_dicts",
        "arl_poc_plugins",
        "arl_poc_dicts",
        "arl_geoip",
        "arl_backups",
    }

    acr_prefix = "crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod"
    expected_default = {
        "arl-frontend": f"{acr_prefix}/arl-frontend:latest",
        "arl-web": f"{acr_prefix}/arl-web:latest",
        "arl-puppeteer": f"{acr_prefix}/arl-puppeteer:latest",
        "arl-mcp": f"{acr_prefix}/arl-web:latest",
        "arl-worker": f"{acr_prefix}/arl-worker:latest",
        "mongodb": f"{acr_prefix}/mongo:7.0",
        "rabbitmq": f"{acr_prefix}/rabbitmq:3-alpine",
        "osint-service": f"{acr_prefix}/osint-service:latest",
        "autoheal": f"{acr_prefix}/autoheal:latest",
    }
    for svc, expected_img in expected_default.items():
        assert _expand_compose_var(services[svc]["image"], {}) == expected_img

    dh_env = {
        "ARL_IMAGE_REGISTRY": "docker.io/owl234",
        "ARL_IMAGE_TAG": "v1.4.6",
        "ARL_MONGO_IMAGE": "mongo:7.0",
        "ARL_RABBITMQ_IMAGE": "rabbitmq:3-alpine",
        "ARL_AUTOHEAL_IMAGE": "willfarrell/autoheal:latest",
    }
    expected_dh = {
        "arl-frontend": "docker.io/owl234/arl-frontend:v1.4.6",
        "arl-web": "docker.io/owl234/arl-web:v1.4.6",
        "arl-puppeteer": "docker.io/owl234/arl-puppeteer:v1.4.6",
        "arl-mcp": "docker.io/owl234/arl-web:v1.4.6",
        "arl-worker": "docker.io/owl234/arl-worker:v1.4.6",
        "mongodb": "mongo:7.0",
        "rabbitmq": "rabbitmq:3-alpine",
        "osint-service": "docker.io/owl234/osint-service:v1.4.6",
        "autoheal": "willfarrell/autoheal:latest",
    }
    for svc, expected_img in expected_dh.items():
        assert _expand_compose_var(services[svc]["image"], dh_env) == expected_img


# ---------------------------------------------------------------------------
# 3. start-prod.sh registry persistence, 429 fail-fast, strict health probe
# ---------------------------------------------------------------------------


def test_start_prod_help_and_registry_persistence(tmp_path):
    help_proc = subprocess.run(["bash", str(START_PROD), "--help"], capture_output=True, text=True, timeout=10)
    assert help_proc.returncode == 0
    assert "--source" in help_proc.stdout
    assert "--tag" in help_proc.stdout

    env_file = tmp_path / ".env"
    env_file.write_text("ARL_ADMIN_PASSWORD=keep$pecial_password_123\nARL_WEB_WORKERS=2\n", encoding="utf-8")

    # 1. Explicit CLI --source dockerhub persists to .env and keeps existing secrets untouched
    proc = _run_start_prod_funcs(
        tmp_path,
        ["read_env_value", "upsert_env_value", "configure_registry_source"],
        'CLI_REGISTRY_SOURCE="dockerhub"\nCLI_IMAGE_TAG=""\nconfigure_registry_source\nprintf "RES=%s|%s|%s\\n" "$ARL_REGISTRY_SOURCE" "$ARL_IMAGE_REGISTRY" "$ARL_MONGO_IMAGE"',
        env_extra={"ARL_ENV_FILE": str(env_file)},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RES=dockerhub|docker.io/owl234|mongo:7.0" in proc.stdout
    assert (env_file.stat().st_mode & 0o777) == 0o600
    env_text = env_file.read_text(encoding="utf-8")
    assert "ARL_ADMIN_PASSWORD=keep$pecial_password_123" in env_text
    assert "ARL_WEB_WORKERS=2" in env_text
    assert "ARL_REGISTRY_SOURCE=dockerhub" in env_text
    assert "ARL_IMAGE_REGISTRY=docker.io/owl234" in env_text

    # 2. Re-run without args keeps dockerhub persisted
    proc2 = _run_start_prod_funcs(
        tmp_path,
        ["read_env_value", "upsert_env_value", "configure_registry_source"],
        'CLI_REGISTRY_SOURCE=""\nCLI_IMAGE_TAG=""\nconfigure_registry_source\nprintf "RES=%s|%s\\n" "$ARL_REGISTRY_SOURCE" "$ARL_IMAGE_REGISTRY"',
        env_extra={"ARL_ENV_FILE": str(env_file)},
    )
    assert proc2.returncode == 0
    assert "RES=dockerhub|docker.io/owl234" in proc2.stdout

    # 3. Custom private registry in .env is never overwritten when no --source passed
    custom_env = tmp_path / ".env.custom"
    custom_env.write_text("ARL_IMAGE_REGISTRY=harbor.corp.local/sec\nARL_IMAGE_TAG=v1.4.6\n", encoding="utf-8")
    proc3 = _run_start_prod_funcs(
        tmp_path,
        ["read_env_value", "upsert_env_value", "configure_registry_source"],
        'CLI_REGISTRY_SOURCE=""\nCLI_IMAGE_TAG=""\nconfigure_registry_source\nprintf "RES=%s|%s|%s\\n" "$ARL_REGISTRY_SOURCE" "$ARL_IMAGE_REGISTRY" "$ARL_IMAGE_TAG"',
        env_extra={"ARL_ENV_FILE": str(custom_env)},
    )
    assert proc3.returncode == 0
    assert "RES=custom|harbor.corp.local/sec|v1.4.6" in proc3.stdout


def test_start_prod_docker_install_skips_aliyun_mirror_in_dockerhub_mode(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_log = tmp_path / "installer_args.log"
    docker_bin = bin_dir / "docker"
    _write_exec(
        bin_dir / "curl",
        f"""#!/bin/bash
cat <<'__INSTALLER__'
#!/bin/bash
printf '%s\\n' "$*" > {str(args_log)!r}
cat > {str(docker_bin)!r} <<'__DOCKER__'
#!/bin/bash
echo "Docker version 26.0.0"
__DOCKER__
chmod +x {str(docker_bin)!r}
__INSTALLER__
""",
    )
    _write_exec(bin_dir / "systemctl", "#!/bin/bash\nexit 0\n")
    _write_exec(bin_dir / "sleep", "#!/bin/bash\nexit 0\n")

    proc = _run_start_prod_funcs(
        tmp_path,
        ["run_with_spinner", "run_cmd_with_timeout", "check_and_install_docker"],
        "check_and_install_docker",
        bin_dir=bin_dir,
        isolated_path=True,
        env_extra={"ARL_REGISTRY_SOURCE": "dockerhub"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    recorded = args_log.read_text(encoding="utf-8")
    assert "--mirror" not in recorded
    assert "Aliyun" not in recorded


def test_start_prod_pull_429_fail_fast_and_skip_pull(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pull_count_file = tmp_path / "pull_count.txt"
    _write_exec(
        bin_dir / "docker",
        f"""#!/bin/bash
cnt=0
[ -f {str(pull_count_file)!r} ] && cnt=$(cat {str(pull_count_file)!r})
echo $((cnt + 1)) > {str(pull_count_file)!r}
echo "Error response from daemon: toomanyrequests: You have reached your pull rate limit." >&2
exit 1
""",
    )

    # 1. ARL_SKIP_PULL=1 skips docker compose pull entirely
    proc_skip = _run_start_prod_funcs(
        tmp_path,
        ["pull_prod_images"],
        "pull_prod_images",
        bin_dir=bin_dir,
        env_extra={
            "ARL_SKIP_PULL": "1",
            "ARL_IMAGE_REGISTRY": "docker.io/owl234",
            "ARL_IMAGE_TAG": "latest",
        },
    )
    assert proc_skip.returncode == 0
    assert not pull_count_file.exists()

    # 2. 429 / toomanyrequests fails fast on attempt 1 without wasting retries
    proc_429 = _run_start_prod_funcs(
        tmp_path,
        ["pull_prod_images"],
        "pull_prod_images",
        bin_dir=bin_dir,
        env_extra={
            "ARL_SKIP_PULL": "0",
            "ARL_PULL_MAX_RETRIES": "3",
            "ARL_PULL_RETRY_SLEEP": "0",
            "ARL_PULL_LOG": str(tmp_path / "pull.log"),
            "ARL_REGISTRY_SOURCE": "dockerhub",
            "ARL_IMAGE_REGISTRY": "docker.io/owl234",
            "ARL_IMAGE_TAG": "latest",
        },
    )
    assert proc_429.returncode != 0
    assert pull_count_file.read_text(encoding="utf-8").strip() == "1"
    assert "docker login" in proc_429.stdout


def test_start_prod_wait_backend_ready_crash_fast_fail_and_timeout_nonzero(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    probe_count = tmp_path / "probes.txt"
    _write_exec(
        bin_dir / "docker",
        f"""#!/bin/bash
if [ "$1" = "exec" ]; then
    cnt=0
    [ -f {str(probe_count)!r} ] && cnt=$(cat {str(probe_count)!r})
    echo $((cnt + 1)) > {str(probe_count)!r}
    exit 1
elif [ "$1" = "inspect" ]; then
    if [[ "$*" == *"State.Status"* ]]; then
        echo "${{MOCK_WEB_STATUS:-running}}"
    elif [[ "$*" == *"State.Restarting"* ]]; then
        echo "${{MOCK_WEB_RESTARTING:-false}}"
    elif [[ "$*" == *"RestartCount"* ]]; then
        echo "${{MOCK_WEB_RESTARTS:-0}}"
    fi
    exit 0
elif [ "$1" = "logs" ]; then
    echo "Traceback: simulated startup failure"
    exit 0
fi
exit 0
""",
    )

    # 1. Crash-loop exits immediately on first probe (no waiting 120s)
    proc_crash = _run_start_prod_funcs(
        tmp_path,
        ["wait_backend_ready"],
        "wait_backend_ready",
        bin_dir=bin_dir,
        env_extra={
            "ARL_BACKEND_READY_TIMEOUT": "120",
            "ARL_BACKEND_READY_INTERVAL": "0",
            "MOCK_WEB_STATUS": "exited",
            "ARL_IMAGE_REGISTRY": "docker.io/owl234",
            "ARL_IMAGE_TAG": "latest",
        },
    )
    assert proc_crash.returncode != 0
    assert probe_count.read_text(encoding="utf-8").strip() == "1"
    assert "backup-stable" in proc_crash.stdout
    assert "simulated startup failure" in proc_crash.stdout

    # 2. Running container that times out MUST exit non-zero (no false success)
    probe_count.unlink(missing_ok=True)
    proc_timeout = _run_start_prod_funcs(
        tmp_path,
        ["wait_backend_ready"],
        "wait_backend_ready",
        bin_dir=bin_dir,
        env_extra={
            "ARL_BACKEND_READY_TIMEOUT": "4",
            "ARL_BACKEND_READY_INTERVAL": "2",
            "MOCK_WEB_STATUS": "running",
            "ARL_IMAGE_REGISTRY": "docker.io/owl234",
            "ARL_IMAGE_TAG": "latest",
        },
    )
    assert proc_timeout.returncode != 0
    assert "backup-stable" in proc_timeout.stdout


# ---------------------------------------------------------------------------
# 4. updater/updater.py hardening tests
# ---------------------------------------------------------------------------


@pytest.fixture
def updater_mod(tmp_path):
    mod = _load_module("dual_registry_updater", UPDATER_PATH)
    mod.READ_TOKEN_FILE = str(tmp_path / "state" / "read_token.json")
    mod.LOG_FILE = str(tmp_path / "arl_update.log")
    mod.get_base_dir = lambda: str(tmp_path)
    mod.update_thread = None
    mod.set_update_state(status="idle", stage="idle", error_code="")
    return mod


def test_updater_uses_threading_http_server_with_py36_fallback():
    import ast
    import http.server
    import socketserver

    src = UPDATER_PATH.read_text(encoding="utf-8")
    assert "ThreadingHTTPServer((" in src
    assert not re.search(r"(?<!Threading)HTTPServer\(", src)

    # AST static guard: ensure updater.py stays Python 3.6 compatible (CentOS 7 / Ubuntu 18.04)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            assert all(a.name != "annotations" for a in node.names)
        if hasattr(ast, "NamedExpr"):
            assert not isinstance(node, ast.NamedExpr), f"Python 3.8+ walrus at line {node.lineno}"
        if hasattr(ast, "Match"):
            assert not isinstance(node, ast.Match), f"Python 3.10+ match at line {node.lineno}"
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                assert kw.arg not in ("capture_output", "text"), f"Python 3.7+ subprocess kw {kw.arg} at line {node.lineno}"

    # Simulate Python 3.6 environment where http.server has no ThreadingHTTPServer
    orig = getattr(http.server, "ThreadingHTTPServer", None)
    if orig is not None:
        delattr(http.server, "ThreadingHTTPServer")
    try:
        mod36 = _load_module("dual_registry_updater_py36", UPDATER_PATH)
        cls = mod36.ThreadingHTTPServer
        assert issubclass(cls, socketserver.ThreadingMixIn)
        assert issubclass(cls, http.server.HTTPServer)
        assert cls.daemon_threads is True
        srv = cls(("127.0.0.1", 0), mod36.PollingHandler)
        try:
            assert srv.allow_reuse_address == 1
        finally:
            srv.server_close()
    finally:
        if orig is not None:
            http.server.ThreadingHTTPServer = orig


def test_updater_env_resolution_and_injection_guard(updater_mod, tmp_path):
    # Default -> Aliyun ACR
    assert updater_mod.resolve_web_image(str(tmp_path)) == (
        f"{updater_mod.DEFAULT_ALIYUN_REGISTRY}/arl-web:latest"
    )

    # Docker Hub preset
    (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=dockerhub\n", encoding="utf-8")
    assert updater_mod.resolve_web_image(str(tmp_path)) == "docker.io/owl234/arl-web:latest"

    # Custom registry + pinned version tag (with export & quotes)
    (tmp_path / ".env").write_text(
        'export ARL_IMAGE_REGISTRY="harbor.internal/sec/"\nARL_IMAGE_TAG="v1.4.6"\n',
        encoding="utf-8",
    )
    info = updater_mod.get_registry_source_status(str(tmp_path))
    assert info["registry_source"] == "custom"
    assert info["is_pinned_tag"] is True
    assert updater_mod.resolve_web_image(str(tmp_path)) == "harbor.internal/sec/arl-web:v1.4.6"

    # Malicious registry/tag strings fall back safely
    (tmp_path / ".env").write_text(
        "ARL_IMAGE_REGISTRY=evil;rm -rf /\nARL_IMAGE_TAG=bad tag\n",
        encoding="utf-8",
    )
    assert updater_mod.resolve_web_image(str(tmp_path)) == (
        f"{updater_mod.DEFAULT_ALIYUN_REGISTRY}/arl-web:latest"
    )


def test_updater_http_source_status_set_source_and_concurrency_guards(updater_mod, tmp_path, monkeypatch):
    valid_status_tok = "s" * 40
    valid_ctrl_tok = "c" * 40

    def fake_verify(self, provided_token, purpose="control"):
        if purpose == "status":
            return provided_token == valid_status_tok
        return provided_token == valid_ctrl_tok

    monkeypatch.setattr(updater_mod.PollingHandler, "verify_token", fake_verify)
    monkeypatch.setattr(updater_mod.PollingHandler, "_consume_control_token", lambda self: True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), updater_mod.PollingHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"

        # 1. GET /update/source_status requires valid status token; GET /update/set_source -> 405
        assert requests.get(f"{base}/update/source_status", timeout=3).status_code == 403
        assert requests.get(f"{base}/update/set_source", timeout=3).status_code == 405

        r = requests.get(f"{base}/update/source_status", headers={"X-Update-Token": valid_status_tok}, timeout=3)
        assert r.status_code == 200
        assert r.json()["registry_source"] == "aliyun"

        # 2. POST /update/set_source switches cleanly to dockerhub
        r_sw = requests.post(
            f"{base}/update/set_source",
            headers={"X-Update-Token": valid_ctrl_tok},
            json={"source": "dockerhub"},
            timeout=3,
        )
        assert r_sw.status_code == 200
        assert r_sw.json()["registry_source"] == "dockerhub"
        assert "ARL_IMAGE_REGISTRY=docker.io/owl234" in (tmp_path / ".env").read_text(encoding="utf-8")

        # 3. Rejects arbitrary/unsupported registry URL with 400
        r_bad = requests.post(
            f"{base}/update/set_source",
            headers={"X-Update-Token": valid_ctrl_tok},
            json={"source": "evil.example.com/malicious"},
            timeout=3,
        )
        assert r_bad.status_code == 400

        # 4. Rejects overwriting custom private registry with 409
        (tmp_path / ".env").write_text("ARL_IMAGE_REGISTRY=harbor.corp.local/arl\n", encoding="utf-8")
        r_custom = requests.post(
            f"{base}/update/set_source",
            headers={"X-Update-Token": valid_ctrl_tok},
            json={"source": "dockerhub"},
            timeout=3,
        )
        assert r_custom.status_code == 409
        assert r_custom.json()["error_code"] == "custom_registry"

        # 5. Pinned tag blocks POST /update/trigger with 409 pinned_tag
        (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=dockerhub\nARL_IMAGE_TAG=v1.4.6\n", encoding="utf-8")
        r_pin = requests.post(
            f"{base}/update/trigger",
            headers={"X-Update-Token": valid_ctrl_tok},
            timeout=3,
        )
        assert r_pin.status_code == 409
        assert r_pin.json()["error_code"] == "pinned_tag"

        # 6. Concurrent trigger while update running returns 409 and does NOT wipe LOG_FILE
        (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=dockerhub\nARL_IMAGE_TAG=latest\n", encoding="utf-8")
        Path(updater_mod.LOG_FILE).write_text("active update log\n", encoding="utf-8")
        fake_thread = Mock()
        fake_thread.is_alive.return_value = True
        updater_mod.update_thread = fake_thread
        r_busy = requests.post(
            f"{base}/update/trigger",
            headers={"X-Update-Token": valid_ctrl_tok},
            timeout=3,
        )
        assert r_busy.status_code == 409
        assert r_busy.json()["error_code"] == "update_in_progress"
        assert Path(updater_mod.LOG_FILE).read_text(encoding="utf-8") == "active update log\n"
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_updater_staging_pull_429_preserves_host_files_and_basic_auth(updater_mod, tmp_path, monkeypatch):
    # Prepare existing live host files
    (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=dockerhub\n", encoding="utf-8")
    compose_live = tmp_path / "docker-compose.prod.yml"
    compose_live.write_text("live-original-compose\n", encoding="utf-8")
    (tmp_path / "frontend").mkdir()
    nginx_live = tmp_path / "frontend" / "default.conf.prod"
    nginx_live.write_text('server {\n    auth_basic "Restricted Access - AntiScan";\n}\n', encoding="utf-8")

    handler = object.__new__(updater_mod.PollingHandler)
    monkeypatch.setattr(handler, "ensure_docker_daemon", lambda: True)
    monkeypatch.setattr(handler, "_docker_info_ok", lambda: True)
    monkeypatch.setattr(handler, "_run_quiet", lambda *a, **kw: 1)
    monkeypatch.setattr(updater_mod.time, "sleep", lambda *_: None)

    commands_seen = []

    def fake_run_command(cmd, extra_env=None, capture_tail=None, log_failure_as_error=True):
        commands_seen.append((cmd, extra_env))
        # Stage 1 pull core image succeeds
        if cmd[:2] == ["docker", "pull"]:
            return True
        # Stage 2 extract staging compose writes temp compose
        if cmd[:2] == ["docker", "run"] and "/staging" in " ".join(cmd):
            mount = cmd[cmd.index("-v") + 1]
            host_staging = Path(mount.split(":", 1)[0])
            (host_staging / "docker-compose.prod.yml").write_text("new-compose\n", encoding="utf-8")
            return True
        # Stage 2 full-stack compose pull hits Docker Hub 429
        if cmd[:2] == ["docker", "compose"]:
            if capture_tail is not None:
                capture_tail.append("toomanyrequests: You have reached your pull rate limit")
            return False
        raise AssertionError(f"Should not reach later stage after staging pull failure: {cmd}")

    monkeypatch.setattr(handler, "run_command", fake_run_command)
    handler.run_update_task()

    # Live host files must be completely untouched (zero half-upgrade split-brain)
    assert compose_live.read_text(encoding="utf-8") == "live-original-compose\n"
    assert 'auth_basic "Restricted Access - AntiScan";' in nginx_live.read_text(encoding="utf-8")
    state = updater_mod.get_update_state()
    assert state["status"] == "error"
    assert state["error_code"] == "rate_limited"
    # Only 1 compose pull attempt (fail-fast on 429, no wasted retries)
    compose_calls = [c for c, _ in commands_seen if c[:2] == ["docker", "compose"]]
    assert len(compose_calls) == 1

    # Also verify prune_old_compose_backups keeps newest 3 only
    for idx in range(5):
        (tmp_path / f"docker-compose.prod.yml.bak_2026112{idx}120000").write_text("bak", encoding="utf-8")
    updater_mod.prune_old_compose_backups(str(tmp_path), keep=3)
    remaining = sorted(p.name for p in tmp_path.glob("docker-compose.prod.yml.bak_*"))
    assert len(remaining) == 3
    assert remaining == [
        "docker-compose.prod.yml.bak_20261122120000",
        "docker-compose.prod.yml.bak_20261123120000",
        "docker-compose.prod.yml.bak_20261124120000",
    ]


def test_updater_preserves_basic_auth_passes_skip_pull_and_aborts_on_copy_failure(updater_mod, tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=dockerhub\n", encoding="utf-8")
    (tmp_path / "frontend").mkdir()
    nginx_live = tmp_path / "frontend" / "default.conf.prod"
    nginx_live.write_text(
        'server {\n    auth_basic "Restricted Access - AntiScan";\n    auth_basic_user_file /etc/nginx/.htpasswd;\n    location / {}\n}\n',
        encoding="utf-8",
    )
    start_sh = tmp_path / "start-prod.sh"
    start_sh.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")

    handler = object.__new__(updater_mod.PollingHandler)
    monkeypatch.setattr(handler, "ensure_docker_daemon", lambda: True)
    monkeypatch.setattr(handler, "_docker_info_ok", lambda: True)
    monkeypatch.setattr(handler, "_run_quiet", lambda *a, **kw: 1)
    monkeypatch.setattr(updater_mod.time, "sleep", lambda *_: None)
    monkeypatch.setattr(updater_mod.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))

    # 1. copy_cmd fails -> must abort immediately without running start-prod.sh
    deploy_called = []

    def fake_copy_fail(cmd, extra_env=None, capture_tail=None, log_failure_as_error=True):
        if cmd[:2] == ["docker", "pull"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/staging" in " ".join(cmd):
            mount = cmd[cmd.index("-v") + 1]
            (Path(mount.split(":", 1)[0]) / "docker-compose.prod.yml").write_text("compose\n", encoding="utf-8")
            return True
        if cmd[:2] == ["docker", "compose"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/host" in " ".join(cmd):
            return False
        if cmd[0] == "bash":
            deploy_called.append(cmd)
            return True
        return True

    monkeypatch.setattr(handler, "run_command", fake_copy_fail)
    handler.run_update_task()
    assert deploy_called == []
    assert updater_mod.get_update_state()["error_code"] == "copy_failed"

    # 2. Full happy path: copy_cmd overwrites default.conf.prod with auth_basic off -> updater re-enables Basic Auth and passes ARL_SKIP_PULL=1
    deploy_envs = []

    def fake_happy_path(cmd, extra_env=None, capture_tail=None, log_failure_as_error=True):
        if cmd[:2] == ["docker", "pull"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/staging" in " ".join(cmd):
            mount = cmd[cmd.index("-v") + 1]
            (Path(mount.split(":", 1)[0]) / "docker-compose.prod.yml").write_text("compose\n", encoding="utf-8")
            return True
        if cmd[:2] == ["docker", "compose"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/host" in " ".join(cmd):
            # Simulate image extraction overwriting default.conf.prod back to auth_basic off
            nginx_live.write_text(
                "server {\n    auth_basic off;\n    auth_basic_user_file /etc/nginx/.htpasswd;\n    location / {}\n}\n",
                encoding="utf-8",
            )
            return True
        if cmd[0] == "bash":
            deploy_envs.append(dict(extra_env or {}))
            return True
        return True

    monkeypatch.setattr(handler, "run_command", fake_happy_path)
    monkeypatch.setattr(updater_mod.os, "execv", lambda *a: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit) as exc_info:
        handler.run_update_task()
    assert exc_info.value.code == 0
    assert updater_mod.get_update_state()["status"] == "done"
    assert deploy_envs == [{"ARL_SKIP_PULL": "1"}]
    assert updater_mod.check_nginx_auth_status(nginx_live.read_text(encoding="utf-8")) is True


def test_updater_preflight_keeps_old_script_on_incompatible_candidate(updater_mod, tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ARL_REGISTRY_SOURCE=aliyun\n", encoding="utf-8")
    (tmp_path / "updater").mkdir()
    live_updater = tmp_path / "updater" / "updater.py"
    live_updater.write_text("# healthy legacy updater\n", encoding="utf-8")
    candidate_updater = tmp_path / "updater" / ".updater.py.candidate"
    (tmp_path / "start-prod.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")

    handler = object.__new__(updater_mod.PollingHandler)
    monkeypatch.setattr(handler, "ensure_docker_daemon", lambda: True)
    monkeypatch.setattr(handler, "_docker_info_ok", lambda: True)
    monkeypatch.setattr(handler, "_run_quiet", lambda *a, **kw: 1)
    monkeypatch.setattr(updater_mod.time, "sleep", lambda *_: None)

    exit_called = []
    monkeypatch.setattr(updater_mod.os, "_exit", lambda code: exit_called.append(("exit", code)))
    monkeypatch.setattr(updater_mod.os, "execv", lambda *a: exit_called.append(("execv", a)))

    deploy_called = []

    def fake_bad_candidate(cmd, extra_env=None, capture_tail=None, log_failure_as_error=True):
        if cmd[:2] == ["docker", "pull"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/staging" in " ".join(cmd):
            mount = cmd[cmd.index("-v") + 1]
            (Path(mount.split(":", 1)[0]) / "docker-compose.prod.yml").write_text("compose\n", encoding="utf-8")
            return True
        if cmd[:2] == ["docker", "compose"]:
            return True
        if cmd[:2] == ["docker", "run"] and "/host" in " ".join(cmd):
            # Simulate an incompatible new updater.py (e.g. missing stdlib class on Py3.6)
            candidate_updater.write_text("from http.server import NonExistentPy37Class\n", encoding="utf-8")
            return True
        if cmd[0] == "bash":
            deploy_called.append(cmd)
            return True
        return True

    monkeypatch.setattr(handler, "run_command", fake_bad_candidate)
    handler.run_update_task()

    assert deploy_called, "业务容器部署应继续完成"
    assert live_updater.read_text(encoding="utf-8") == "# healthy legacy updater\n"
    assert not candidate_updater.exists()
    assert exit_called == [], "旧版 updater 未被替换时不应自我退出或重启"
    assert updater_mod.get_update_state()["status"] == "done"
    assert "预检失败" in Path(updater_mod.LOG_FILE).read_text(encoding="utf-8")


def test_updater_multislot_status_tokens_utf8_log_head_413_deploy_lock_and_crash_guard(updater_mod, tmp_path, monkeypatch):
    import fcntl

    # 1. Multi-slot status token issuance & verification (concurrent Layout + SystemUpdatePanel)
    token_mod = _load_module("test_updater_token_mod", REPO_ROOT / "backend" / "app" / "utils" / "updater_token.py")
    status_file = tmp_path / "status_token.json"
    ctrl_file = tmp_path / "ctrl_token.json"
    lock_file = tmp_path / "status_token.lock"
    monkeypatch.setattr(token_mod, "TOKEN_PATHS", {"control": str(ctrl_file), "status": str(status_file)})
    monkeypatch.setattr(token_mod, "STATUS_TOKEN_LOCK_PATH", str(lock_file))

    tok1 = token_mod.issue_updater_token("status")
    tok2 = token_mod.issue_updater_token("status")
    assert tok1 != tok2
    assert (status_file.stat().st_mode & 0o777) == 0o600
    saved_doc = json.loads(status_file.read_text(encoding="utf-8"))
    # Top-level token remains backwards compatible with legacy updater.py
    assert saved_doc["token"] == tok2
    assert len(saved_doc["tokens"]) == 2

    handler = object.__new__(updater_mod.PollingHandler)
    monkeypatch.setattr(
        updater_mod.subprocess,
        "run",
        Mock(return_value=types.SimpleNamespace(returncode=0, stdout=status_file.read_text(encoding="utf-8"), stderr="")),
    )
    assert handler.verify_token(tok1, purpose="status") is True
    assert handler.verify_token(tok2, purpose="status") is True
    assert handler.verify_token(tok1, purpose="control") is False

    # 2. Binary UTF-8 prefix decoding never drops partial trailing multi-byte chars
    sample = "⏳ 正在拉取镜像🎉".encode("utf-8")
    part_a, consumed_a = updater_mod._decode_utf8_prefix(sample[:-2])  # cut inside 4-byte emoji
    assert part_a == "⏳ 正在拉取镜像"
    part_b, consumed_b = updater_mod._decode_utf8_prefix(sample[consumed_a:])
    assert part_b == "🎉"
    assert consumed_a + consumed_b == len(sample)

    # 3. Top-level crash guard in run_update_task prevents permanent running state
    monkeypatch.setattr(handler, "_execute_update_task", Mock(side_effect=RuntimeError("simulated disk full")))
    updater_mod.set_update_state(status="running", stage="pull_core", error_code="")
    handler.run_update_task()
    st = updater_mod.get_update_state()
    assert st["status"] == "error"
    assert st["error_code"] == "unexpected_error"

    # 4. HTTP checks: HEAD sends no body, oversized POST returns 413, dead running thread reconciles to error, deploy lock -> 409
    valid_ctrl_tok = "c" * 40
    monkeypatch.setattr(updater_mod.PollingHandler, "verify_token", lambda self, tok, purpose="control": tok == valid_ctrl_tok)
    monkeypatch.setattr(updater_mod.PollingHandler, "_consume_control_token", lambda self: True)

    deploy_lock_path = tmp_path / "arl_deploy.lock"
    updater_mod.DEPLOY_LOCK_FILE = str(deploy_lock_path)
    Path(updater_mod.LOG_FILE).write_text("中文日志✅\n", encoding="utf-8")
    read_tok = updater_mod.issue_log_token()

    server = updater_mod.ThreadingHTTPServer(("127.0.0.1", 0), updater_mod.PollingHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"

        # HEAD returns 200 with empty body
        head_resp = requests.head(f"{base}/update/log?offset=0", headers={"X-Update-Read-Token": read_tok}, timeout=3)
        assert head_resp.status_code == 200
        assert head_resp.content == b""

        # Dead thread with status=running reconciles to worker_crashed
        updater_mod.update_thread = None
        updater_mod.set_update_state(status="running", stage="pull_images", error_code="")
        log_resp = requests.get(f"{base}/update/log?offset=0", headers={"X-Update-Read-Token": read_tok}, timeout=3)
        assert log_resp.status_code == 200
        body = log_resp.json()
        assert body["error"] is True
        assert body["error_code"] == "worker_crashed"
        assert body["chunk"] == "中文日志✅\n"

        # Oversized POST body rejected with 413
        big_resp = requests.post(
            f"{base}/update/set_source",
            headers={"X-Update-Token": valid_ctrl_tok, "Content-Type": "application/json"},
            data="{" + (" " * (updater_mod.MAX_JSON_BODY_BYTES + 10)) + "}",
            timeout=3,
        )
        assert big_resp.status_code == 413

        # Active start-prod.sh flock returns 409 deploy_in_progress
        with open(deploy_lock_path, "wb") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                trig = requests.post(f"{base}/update/trigger", headers={"X-Update-Token": valid_ctrl_tok}, timeout=3)
                assert trig.status_code == 409
                assert trig.json()["error_code"] == "deploy_in_progress"
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_start_prod_deploy_updater_fails_fast_on_broken_script(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    systemctl_log = tmp_path / "systemctl.log"
    systemd_dir = tmp_path / "systemd"
    systemd_dir.mkdir()
    updater_dir = tmp_path / "updater"
    updater_dir.mkdir()
    (updater_dir / "updater.py").write_text("from http.server import NonExistentPy37Class\n", encoding="utf-8")

    _write_exec(
        bin_dir / "systemctl",
        f"#!/bin/bash\nprintf '%s\\n' \"$*\" >> {str(systemctl_log)!r}\nexit 0\n",
    )
    _write_exec(bin_dir / "sleep", "#!/bin/bash\nexit 0\n")

    proc = _run_start_prod_funcs(
        tmp_path,
        [
            "get_systemd_service_main_pid",
            "is_ancestor_or_self_pid",
            "get_port_8888_listener_pids",
            "cleanup_port_8888_conflicts",
            "deploy_and_start_updater",
        ],
        "deploy_and_start_updater",
        bin_dir=bin_dir,
        env_extra={"ARL_SYSTEMD_DIR": str(systemd_dir)},
    )
    assert proc.returncode != 0
    assert "预检" in proc.stdout
    sc_calls = systemctl_log.read_text(encoding="utf-8").splitlines() if systemctl_log.exists() else []
    assert not any(c.startswith("restart ") for c in sc_calls)


def test_ensure_htpasswd_file_enforces_readable_permissions_and_rejects_directory(updater_mod, tmp_path):
    frontend_dir = tmp_path / "frontend"
    htpasswd = frontend_dir / ".htpasswd"

    # 1. Even under strict umask 0077, new directory and .htpasswd must be readable by container nginx (uid 101)
    old_umask = os.umask(0o077)
    try:
        returned_path = updater_mod.ensure_htpasswd_file(str(tmp_path))
    finally:
        os.umask(old_umask)

    assert Path(returned_path) == htpasswd
    assert (stat.S_IMODE(frontend_dir.stat().st_mode) & 0o755) == 0o755
    assert stat.S_IMODE(htpasswd.stat().st_mode) == 0o644

    # 2. Existing 0600 file is healed to 0644 in-place without losing credentials or changing inode
    custom_line = "ops:$apr1$existing$hashvalue\n"
    htpasswd.write_text(custom_line, encoding="utf-8")
    htpasswd.chmod(0o600)
    frontend_dir.chmod(0o700)
    orig_inode = htpasswd.stat().st_ino

    updater_mod.ensure_htpasswd_file(str(tmp_path))
    assert htpasswd.stat().st_ino == orig_inode
    assert htpasswd.read_text(encoding="utf-8") == custom_line
    assert (stat.S_IMODE(frontend_dir.stat().st_mode) & 0o755) == 0o755
    assert stat.S_IMODE(htpasswd.stat().st_mode) == 0o644

    # 3. Overwriting with new credentials keeps inode and enforces 0644
    htpasswd.chmod(0o600)
    updater_mod.ensure_htpasswd_file(str(tmp_path), "secops", "S3cur3Pass!")
    assert htpasswd.stat().st_ino == orig_inode
    assert htpasswd.read_text(encoding="utf-8").startswith("secops:$apr1$")
    assert stat.S_IMODE(htpasswd.stat().st_mode) == 0o644

    # 4. Directory in place of .htpasswd fails clearly instead of silent corruption
    htpasswd.unlink()
    htpasswd.mkdir()
    with pytest.raises(RuntimeError, match="目录"):
        updater_mod.ensure_htpasswd_file(str(tmp_path))


def test_toggle_auth_blocks_unreadable_stale_inode_reload_failure_and_missing_conf(updater_mod, tmp_path, monkeypatch):
    frontend_dir = tmp_path / "frontend"
    frontend_dir.mkdir()
    conf_path = frontend_dir / "default.conf.prod"
    initial_conf = (
        "server {\n"
        "    auth_basic off;\n"
        "    auth_basic_user_file /etc/nginx/.htpasswd;\n"
        "    location / {}\n"
        "}\n"
    )
    conf_path.write_text(initial_conf, encoding="utf-8")
    htpasswd_path = frontend_dir / ".htpasswd"
    htpasswd_path.write_text("admin:$apr1$i/Qqu0mp$6rhjb2tWaFFEqpeDcr4Su/\n", encoding="utf-8")
    htpasswd_path.chmod(0o600)

    valid_ctrl_tok = "t" * 40
    monkeypatch.setattr(updater_mod.PollingHandler, "verify_token", lambda self, tok, purpose="control": tok == valid_ctrl_tok)
    monkeypatch.setattr(updater_mod.PollingHandler, "_consume_control_token", lambda self: True)
    monkeypatch.setattr(updater_mod.time, "sleep", lambda *_: None)

    docker_calls = []
    mode = {"cat": "perm_denied", "reload_rc": 0}

    def fake_subprocess_run(cmd, **kwargs):
        docker_calls.append(list(cmd))
        if cmd[:4] == ["docker", "exec", "-u", "nginx"] and cmd[-2:] == ["cat", "/etc/nginx/.htpasswd"]:
            if mode["cat"] == "perm_denied":
                return types.SimpleNamespace(returncode=1, stdout="", stderr="cat: /etc/nginx/.htpasswd: Permission denied\n")
            if mode["cat"] == "stale":
                return types.SimpleNamespace(returncode=0, stdout="admin:$apr1$stale$oldhash\n", stderr="")
            return types.SimpleNamespace(returncode=0, stdout=htpasswd_path.read_text(encoding="utf-8"), stderr="")
        if cmd[:2] == ["docker", "exec"] and cmd[-2:] == ["nginx", "-t"]:
            return types.SimpleNamespace(returncode=0, stdout="", stderr="nginx: syntax is ok\n")
        if cmd[:2] == ["docker", "exec"] and cmd[-3:] == ["nginx", "-s", "reload"]:
            return types.SimpleNamespace(
                returncode=mode["reload_rc"],
                stdout="",
                stderr="" if mode["reload_rc"] == 0 else "nginx: [error] invalid PID number\n",
            )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(updater_mod.subprocess, "run", fake_subprocess_run)

    server = updater_mod.ThreadingHTTPServer(("127.0.0.1", 0), updater_mod.PollingHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/update/toggle_auth"
        headers = {"X-Update-Token": valid_ctrl_tok}

        # Case A: container nginx cannot read .htpasswd -> 500, config untouched, no nginx -t/reload
        resp_a = requests.post(url, headers=headers, json={"enable": True}, timeout=3)
        assert resp_a.status_code == 500
        assert "Permission denied" in resp_a.json()["message"]
        assert stat.S_IMODE(htpasswd_path.stat().st_mode) == 0o644
        assert conf_path.read_text(encoding="utf-8") == initial_conf
        assert not any(c[-2:] == ["nginx", "-t"] for c in docker_calls)

        # Case B: container bind mount inode mismatch -> 500, config untouched
        docker_calls.clear()
        mode["cat"] = "stale"
        resp_b = requests.post(url, headers=headers, json={"enable": True}, timeout=3)
        assert resp_b.status_code == 500
        assert "inode" in resp_b.json()["message"]
        assert conf_path.read_text(encoding="utf-8") == initial_conf
        assert not any(c[-3:] == ["nginx", "-s", "reload"] for c in docker_calls)

        # Case C: happy path -> 200, config enabled with 0644, nginx -t and reload executed
        docker_calls.clear()
        mode["cat"] = "ok"
        htpasswd_path.chmod(0o600)
        resp_c = requests.post(url, headers=headers, json={"enable": True}, timeout=3)
        assert resp_c.status_code == 200
        assert resp_c.json()["enabled"] is True
        assert stat.S_IMODE(htpasswd_path.stat().st_mode) == 0o644
        assert stat.S_IMODE(conf_path.stat().st_mode) == 0o644
        assert updater_mod.check_nginx_auth_status(conf_path.read_text(encoding="utf-8")) is True
        assert any(c[-2:] == ["nginx", "-t"] for c in docker_calls)
        assert any(c[-3:] == ["nginx", "-s", "reload"] for c in docker_calls)

        # Case D: reload failure rolls back config and returns 500
        before_reload_fail = conf_path.read_text(encoding="utf-8")
        mode["reload_rc"] = 1
        resp_d = requests.post(url, headers=headers, json={"enable": False}, timeout=3)
        assert resp_d.status_code == 500
        assert "热重载失败已回滚" in resp_d.json()["message"]
        assert conf_path.read_text(encoding="utf-8") == before_reload_fail

        # Case E: missing host default.conf.prod fails explicitly instead of returning fake 200
        mode["reload_rc"] = 0
        conf_path.unlink()
        resp_e = requests.post(url, headers=headers, json={"enable": False}, timeout=3)
        assert resp_e.status_code == 500
        assert "default.conf.prod" in resp_e.json()["message"]
    finally:
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_start_prod_frontend_mount_permissions_and_basic_auth_probe(tmp_path):
    script_text = START_PROD.read_text(encoding="utf-8")
    assert "chmod 755 ./certs" in script_text
    assert "chmod 644 ./ssl-certs/arl.key" in script_text

    # 1. ensure_frontend_htpasswd heals strict umask, existing 0600 file, and erroneous directory
    proc_umask = _run_start_prod_funcs(
        tmp_path,
        ["ensure_frontend_htpasswd"],
        "umask 077\nensure_frontend_htpasswd",
    )
    assert proc_umask.returncode == 0, proc_umask.stderr
    htpasswd = tmp_path / "frontend" / ".htpasswd"
    assert stat.S_IMODE((tmp_path / "frontend").stat().st_mode) == 0o755
    assert stat.S_IMODE(htpasswd.stat().st_mode) == 0o644

    htpasswd.write_text("custom:$apr1$keepme$hash\n", encoding="utf-8")
    htpasswd.chmod(0o600)
    (tmp_path / "frontend").chmod(0o700)
    proc_heal = _run_start_prod_funcs(
        tmp_path,
        ["ensure_frontend_htpasswd"],
        "ensure_frontend_htpasswd",
    )
    assert proc_heal.returncode == 0, proc_heal.stderr
    assert htpasswd.read_text(encoding="utf-8") == "custom:$apr1$keepme$hash\n"
    assert stat.S_IMODE((tmp_path / "frontend").stat().st_mode) == 0o755
    assert stat.S_IMODE(htpasswd.stat().st_mode) == 0o644

    # 2. ensure_frontend_nginx_conf replaces bogus directory via --entrypoint cat and sets 0644
    conf_path = tmp_path / "frontend" / "default.conf.prod"
    conf_path.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.log"
    _write_exec(
        bin_dir / "docker",
        (
            "#!/bin/bash\n"
            f"printf '%s\\n' \"$*\" >> {str(docker_log)!r}\n"
            "if [[ \"$*\" == *\"--entrypoint cat\"* ]]; then\n"
            "  printf 'server {\\n    auth_basic off;\\n    location / {}\\n}\\n'\n"
            "  exit 0\n"
            "fi\n"
            "if [[ \"$*\" == *\"exec -u nginx\"* ]]; then\n"
            "  exit \"${MOCK_NGINX_EXEC_RC:-0}\"\n"
            "fi\n"
            "exit 0\n"
        ),
    )

    proc_conf = _run_start_prod_funcs(
        tmp_path,
        ["ensure_frontend_nginx_conf"],
        "ARL_IMAGE_REGISTRY=example.io/arl\nARL_IMAGE_TAG=latest\numask 077\nensure_frontend_nginx_conf",
        bin_dir=bin_dir,
    )
    assert proc_conf.returncode == 0, proc_conf.stderr
    assert conf_path.is_file()
    assert stat.S_IMODE(conf_path.stat().st_mode) == 0o644
    assert "--entrypoint cat" in docker_log.read_text(encoding="utf-8")

    # 3. verify_frontend_basic_auth_readability skips when auth_basic off, warns on unreadable when enabled
    docker_log.write_text("", encoding="utf-8")
    proc_off = _run_start_prod_funcs(
        tmp_path,
        ["verify_frontend_basic_auth_readability"],
        "verify_frontend_basic_auth_readability",
        bin_dir=bin_dir,
        env_extra={"MOCK_NGINX_EXEC_RC": "1"},
    )
    assert proc_off.returncode == 0
    assert docker_log.read_text(encoding="utf-8").strip() == ""

    conf_path.write_text(
        'server {\n    auth_basic "Restricted Access - AntiScan";\n    location / {}\n}\n',
        encoding="utf-8",
    )
    proc_fail = _run_start_prod_funcs(
        tmp_path,
        ["verify_frontend_basic_auth_readability"],
        "verify_frontend_basic_auth_readability",
        bin_dir=bin_dir,
        env_extra={"MOCK_NGINX_EXEC_RC": "1"},
    )
    assert proc_fail.returncode != 0
    assert "nginx(uid 101)" in proc_fail.stdout
    assert "chmod 644 ./frontend/.htpasswd" in proc_fail.stdout

    proc_ok = _run_start_prod_funcs(
        tmp_path,
        ["verify_frontend_basic_auth_readability"],
        "verify_frontend_basic_auth_readability",
        bin_dir=bin_dir,
        env_extra={"MOCK_NGINX_EXEC_RC": "0"},
    )
    assert proc_ok.returncode == 0



