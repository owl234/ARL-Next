import os
import sys
import json
import time
import subprocess
import threading
import re
import hashlib
import hmac
import secrets
import tempfile
import string
import random
import ipaddress
import shutil
import glob
import codecs
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs

try:
    import fcntl
except ImportError:
    fcntl = None

try:
    from http.server import ThreadingHTTPServer
except ImportError:
    # Python 3.6 兼容（CentOS 7 / Ubuntu 18.04 默认 python3 为 3.6，标准库从 3.7 起才提供 ThreadingHTTPServer）
    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True

TOKEN_FILE = "/tmp/arl_update_token"
STATUS_TOKEN_FILE = '/tmp/arl_update_status_token'
READ_TOKEN_FILE = '/var/lib/arl-updater/read_token.json'
DEPLOY_LOCK_FILE = '/tmp/arl_deploy.lock'
LOG_FILE = "/tmp/arl_update.log"
PORT = 8888
MAX_JSON_BODY_BYTES = 65536
REQUEST_SOCKET_TIMEOUT = 15

DEFAULT_ALIYUN_REGISTRY = "crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod"
DEFAULT_DOCKERHUB_REGISTRY = "docker.io/owl234"
SNAPSHOT_CONTAINER_MAP = (
    ("arl-web", "arl-web-prod"),
    ("arl-worker", "arl-worker-prod"),
    ("arl-frontend", "arl-frontend-prod"),
    ("arl-puppeteer", "arl-puppeteer-prod"),
    ("osint-service", "arl-osint-service-prod"),
)
VALID_REGISTRY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}$")
VALID_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
RATE_LIMIT_RE = re.compile(r"(toomanyrequests|pull rate limit|429 Too Many Requests)", re.IGNORECASE)
REGISTRY_PRESETS = {
    "aliyun": {
        "ARL_REGISTRY_SOURCE": "aliyun",
        "ARL_IMAGE_REGISTRY": DEFAULT_ALIYUN_REGISTRY,
        "ARL_MONGO_IMAGE": f"{DEFAULT_ALIYUN_REGISTRY}/mongo:7.0",
        "ARL_RABBITMQ_IMAGE": f"{DEFAULT_ALIYUN_REGISTRY}/rabbitmq:3-alpine",
        "ARL_AUTOHEAL_IMAGE": f"{DEFAULT_ALIYUN_REGISTRY}/autoheal:latest",
    },
    "dockerhub": {
        "ARL_REGISTRY_SOURCE": "dockerhub",
        "ARL_IMAGE_REGISTRY": DEFAULT_DOCKERHUB_REGISTRY,
        "ARL_MONGO_IMAGE": "mongo:7.0",
        "ARL_RABBITMQ_IMAGE": "rabbitmq:3-alpine",
        "ARL_AUTOHEAL_IMAGE": "willfarrell/autoheal:latest",
    },
}

update_thread = None
dynamic_progress = {}
update_state = {
    "status": "idle",
    "stage": "idle",
    "error_code": "",
}
# 全局锁顺序约定（严格遵守以防死锁）：control_token_lock -> update_lock -> config_lock -> progress_lock
control_token_lock = threading.Lock()
update_lock = threading.Lock()
config_lock = threading.Lock()
progress_lock = threading.Lock()


class _PayloadTooLargeError(Exception):
    pass


def is_deploy_lock_held(lock_path=None):
    """非阻塞探测 start-prod.sh 是否正在终端运行并持有 /tmp/arl_deploy.lock。"""
    if fcntl is None:
        return False
    path = lock_path or DEPLOY_LOCK_FILE
    if not os.path.exists(path):
        return False
    fd = None
    try:
        fd = os.open(path, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except BlockingIOError:
            return True
        except OSError:
            return False
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _decode_utf8_prefix(raw):
    """解码字节流并保留尾部未写完的多字节 UTF-8 残片，返回 (text, consumed_bytes)。"""
    if not raw:
        return "", 0
    end = len(raw)
    check_start = max(0, end - 3)
    for pos in range(end - 1, check_start - 1, -1):
        b = raw[pos]
        if b < 0x80:
            break
        if (b & 0xC0) == 0xC0:
            if (b & 0xE0) == 0xC0:
                seq_len = 2
            elif (b & 0xF0) == 0xE0:
                seq_len = 3
            elif (b & 0xF8) == 0xF0:
                seq_len = 4
            else:
                seq_len = 1
            if end - pos < seq_len:
                end = pos
            break
    return raw[:end].decode("utf-8", errors="ignore"), end


def validate_updater_script(script_path, python_exe=None):
    """使用宿主机当前 Python 解释器对候选 updater.py 做语法编译与导入预检（不启动监听端口）。"""
    exe = python_exe or sys.executable
    if not script_path or not os.path.isfile(script_path) or os.path.getsize(script_path) == 0:
        return False, "candidate updater.py is missing or empty"
    probe_code = (
        "import importlib.util, py_compile, sys; "
        "p = sys.argv[1]; "
        "py_compile.compile(p, doraise=True); "
        "spec = importlib.util.spec_from_file_location('_arl_updater_preflight', p); "
        "mod = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(mod); "
        "assert hasattr(mod, 'ThreadingHTTPServer') and hasattr(mod, 'PollingHandler'), "
        "'missing required HTTP server classes'"
    )
    try:
        res = subprocess.run(
            [exe, "-c", probe_code, script_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=15,
        )
        if res.returncode == 0:
            return True, ""
        err_text = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
        return False, err_text.splitlines()[-1] if err_text else f"exit code {res.returncode}"
    except Exception as exc:
        return False, str(exc)


def _is_managed_by_systemd():
    """精确判定当前进程自身是否由 systemd (arl-updater.service) 托管，兼容 CentOS 7 systemd 219。"""
    if os.environ.get("INVOCATION_ID"):
        return True
    if not os.path.exists("/run/systemd/system"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "show", "-p", "MainPID", "arl-updater.service"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=3,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if line.startswith("MainPID="):
                    val = line.split("=", 1)[1].strip()
                    if val.isdigit() and int(val) == os.getpid():
                        return True
                    return False
    except Exception:
        pass
    return os.getppid() == 1


def set_update_state(status=None, stage=None, error_code=None):
    with progress_lock:
        if status is not None:
            update_state["status"] = status
        if stage is not None:
            update_state["stage"] = stage
        if error_code is not None:
            update_state["error_code"] = error_code


def get_update_state():
    with progress_lock:
        return dict(update_state)


def load_env_file(env_path: str) -> dict:
    """安全解析部署目录 .env 文件，不执行 shell 展开。"""
    values = {}
    if not env_path or not os.path.isfile(env_path):
        return values
    try:
        with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                    continue
                if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                    val = val[1:-1]
                values[key] = val
    except OSError:
        return {}
    return values


def upsert_env_values(env_path: str, updates: dict):
    """原子更新或追加 .env 指定键值，保留注释及其他配置，权限维持 0600。"""
    directory = os.path.dirname(os.path.abspath(env_path))
    os.makedirs(directory, exist_ok=True)
    existing_lines = []
    if os.path.isfile(env_path):
        with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
            existing_lines = f.read().splitlines()

    remaining = dict(updates)
    new_lines = []
    key_pattern = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=")
    seen = set()
    for line in existing_lines:
        m = key_pattern.match(line)
        if m and m.group(1) in updates:
            k = m.group(1)
            if k not in seen:
                new_lines.append(f"{k}={updates[k]}")
                seen.add(k)
                remaining.pop(k, None)
            continue
        new_lines.append(line)

    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")

    content = "\n".join(new_lines) + "\n"
    fd, tmp_path = tempfile.mkstemp(prefix=".arl_env_", dir=directory)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, env_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _is_valid_registry(value: str) -> bool:
    if not value or ".." in value or "://" in value:
        return False
    return bool(VALID_REGISTRY_RE.match(value))


def _is_valid_tag(value: str) -> bool:
    return bool(value and VALID_TAG_RE.match(value))


def _read_registry_source_info(base_dir: str, in_progress: bool) -> dict:
    """读取部署目录 .env 并构造镜像源状态字典（不持有 update_lock，供内部组合加锁调用）。"""
    env_data = load_env_file(os.path.join(base_dir, ".env"))
    raw_source = str(env_data.get("ARL_REGISTRY_SOURCE") or "").strip().lower()
    raw_registry = str(env_data.get("ARL_IMAGE_REGISTRY") or "").strip().rstrip("/")
    raw_tag = str(env_data.get("ARL_IMAGE_TAG") or "").strip()

    if raw_registry and _is_valid_registry(raw_registry):
        image_registry = raw_registry
        if image_registry in (DEFAULT_DOCKERHUB_REGISTRY, "owl234"):
            registry_source = "dockerhub"
            image_registry = DEFAULT_DOCKERHUB_REGISTRY
        elif image_registry == DEFAULT_ALIYUN_REGISTRY:
            registry_source = "aliyun"
        else:
            registry_source = "custom"
    elif raw_source == "dockerhub":
        registry_source = "dockerhub"
        image_registry = DEFAULT_DOCKERHUB_REGISTRY
    else:
        registry_source = "aliyun"
        image_registry = DEFAULT_ALIYUN_REGISTRY

    image_tag = raw_tag if _is_valid_tag(raw_tag) else "latest"
    return {
        "updater_online": True,
        "registry_source": registry_source,
        "image_registry": image_registry,
        "image_tag": image_tag,
        "is_pinned_tag": image_tag != "latest",
        "update_in_progress": bool(in_progress),
    }


def get_registry_source_status(base_dir: str) -> dict:
    """动态读取部署目录 .env 并解析当前镜像源、通道标签与更新运行态。"""
    with update_lock:
        in_progress = bool(update_thread is not None and update_thread.is_alive())
        with config_lock:
            return _read_registry_source_info(base_dir, in_progress)


def resolve_web_image(base_dir: str) -> str:
    info = get_registry_source_status(base_dir)
    return f"{info['image_registry']}/arl-web:{info['image_tag']}"


def apply_registry_source(base_dir: str, target_source: str, *, _in_progress: bool = None) -> dict:
    """受控官方双源切换：仅接受 aliyun/dockerhub 枚举，拒绝覆盖企业私有仓。"""
    normalized = str(target_source or "").strip().lower()
    if normalized not in REGISTRY_PRESETS:
        raise ValueError("Unsupported registry source; only 'aliyun' or 'dockerhub' is allowed")

    if _in_progress is None:
        current = get_registry_source_status(base_dir)
    else:
        current = _read_registry_source_info(base_dir, _in_progress)

    if current["registry_source"] == "custom":
        raise PermissionError("Custom private registry is configured in .env; change it via host CLI or .env")

    env_path = os.path.join(base_dir, ".env")
    upsert_env_values(env_path, REGISTRY_PRESETS[normalized])
    if _in_progress is None:
        return get_registry_source_status(base_dir)
    return _read_registry_source_info(base_dir, _in_progress)


def prune_old_compose_backups(base_dir: str, keep: int = 3):
    pattern = os.path.join(base_dir, "docker-compose.prod.yml.bak_*")
    backups = sorted(glob.glob(pattern), reverse=True)
    for old_path in backups[keep:]:
        try:
            os.unlink(old_path)
        except OSError:
            pass


def issue_log_token():
    """Persist only a digest so polling survives a backend/updater restart."""
    token = secrets.token_urlsafe(32)
    directory = os.path.dirname(READ_TOKEN_FILE)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.read_token_', dir=directory)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump({'digest': hashlib.sha256(token.encode()).hexdigest(),
                       'expires_at': time.time() + 3600}, stream)
        os.replace(temporary, READ_TOKEN_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return token


def verify_log_token(token):
    if not token or len(token) > 128:
        return False
    try:
        with open(READ_TOKEN_FILE) as stream:
            record = json.load(stream)
        return (time.time() < float(record['expires_at'])
                and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), record['digest']))
    except (OSError, ValueError, TypeError, KeyError):
        return False

CGNAT_NET = ipaddress.ip_network('100.64.0.0/10')

def is_trusted_ip(client_ip: str) -> bool:
    """
    基于第一性原理严格判定请求 IP 是否来自本地回环或私有网段 (RFC 1918 / RFC 6598 CGNAT / Link-local)
    杜绝 172.x 公网 IP 误放行与非标私有网段误拦截
    """
    if not client_ip:
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
        return ip.is_loopback or ip.is_private or ip.is_link_local or (ip.version == 4 and ip in CGNAT_NET)
    except ValueError:
        return False

WEB_CONTAINER = "arl-web-prod"
FRONTEND_CONTAINER = "arl-frontend-prod"

def get_web_container():
    return WEB_CONTAINER

def get_frontend_container():
    return FRONTEND_CONTAINER

def get_base_dir():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def generate_apr1_htpasswd(username, password):
    """
    生成标准 Apache MD5 (APR1) 格式的 htpasswd 单行凭据
    """
    # 优先使用系统 openssl 工具生成
    try:
        res = subprocess.run(["openssl", "passwd", "-apr1", password], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        if res.returncode == 0 and res.stdout.strip().startswith("$apr1$"):
            return f"{username}:{res.stdout.strip()}\n"
    except Exception:
        pass

    # 纯 Python 兜底实现 APR1-MD5 算法
    chars = string.ascii_letters + string.digits
    salt = "".join(random.choice(chars) for _ in range(8))[:8]
    
    ctx = hashlib.md5((password + "$apr1$" + salt).encode("utf-8"))
    final = hashlib.md5((password + salt + password).encode("utf-8")).digest()
    
    for i in range(len(password), 0, -16):
        ctx.update(final[:min(i, 16)])
        
    i = len(password)
    while i > 0:
        if i & 1:
            ctx.update(b"\x00")
        else:
            ctx.update(password[:1].encode("utf-8"))
        i >>= 1
        
    final = ctx.digest()
    
    for i in range(1000):
        ctx1 = hashlib.md5()
        if i & 1:
            ctx1.update(password.encode("utf-8"))
        else:
            ctx1.update(final)
        if i % 3:
            ctx1.update(salt.encode("utf-8"))
        if i % 7:
            ctx1.update(password.encode("utf-8"))
        if i & 1:
            ctx1.update(final)
        else:
            ctx1.update(password.encode("utf-8"))
        final = ctx1.digest()
        
    def to64(v, n):
        itoa64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
        res = ""
        while n > 0:
            res += itoa64[v & 0x3f]
            v >>= 6
            n -= 1
        return res
        
    output = "$apr1$" + salt + "$"
    v = (final[0] << 16) | (final[6] << 8) | final[12]
    output += to64(v, 4)
    v = (final[1] << 16) | (final[7] << 8) | final[13]
    output += to64(v, 4)
    v = (final[2] << 16) | (final[8] << 8) | final[14]
    output += to64(v, 4)
    v = (final[3] << 16) | (final[9] << 8) | final[15]
    output += to64(v, 4)
    v = (final[4] << 16) | (final[10] << 8) | final[5]
    output += to64(v, 4)
    v = final[11]
    output += to64(v, 2)
    return f"{username}:{output}\n"

def _ensure_dir_traversable(dir_path: str):
    """确保目录存在且对非 root 容器用户至少具备 0755 遍历权限（不剥夺已有额外组写位）。"""
    os.makedirs(dir_path, exist_ok=True)
    try:
        current_mode = os.stat(dir_path).st_mode & 0o7777
        if (current_mode & 0o755) != 0o755:
            os.chmod(dir_path, current_mode | 0o755)
    except OSError:
        pass


def _has_valid_htpasswd_entry(content: str) -> bool:
    for line in (content or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" in stripped and stripped.split(":", 1)[0].strip() and stripped.split(":", 1)[1].strip():
            return True
    return False


def ensure_htpasswd_file(base_dir: str, username: str = None, password: str = None):
    """
    自愈/生成宿主机 ./frontend/.htpasswd 文件 (原地写入以保持 Docker Bind Mount inode 一致)，
    并显式确保目录至少 0755、文件 0644，避免严格 umask 或存量 0600 导致容器内 nginx(uid 101) 无权读取。
    """
    frontend_dir = os.path.join(base_dir, "frontend")
    htpasswd_path = os.path.join(frontend_dir, ".htpasswd")
    _ensure_dir_traversable(frontend_dir)

    if os.path.isdir(htpasswd_path):
        raise RuntimeError(
            "宿主机 frontend/.htpasswd 是目录而非文件，请删除该异常目录后重新运行 start-prod.sh 重建前端容器。"
        )

    # 若提供了新账密，则原地重写
    if username and password:
        content = generate_apr1_htpasswd(username, password)
        with open(htpasswd_path, "w", encoding="utf-8") as f:
            f.write(content)
    elif not os.path.exists(htpasswd_path) or os.path.getsize(htpasswd_path) == 0:
        # 若未提供自定义账密，且文件不存在或为空，则补齐默认 admin / arl_next
        content = "admin:$apr1$i/Qqu0mp$6rhjb2tWaFFEqpeDcr4Su/\n"
        with open(htpasswd_path, "w", encoding="utf-8") as f:
            f.write(content)

    # 无论新建、覆写还是保留存量文件，均显式校正为 0644 保障跨系统/容器运行时 nginx worker 可读
    os.chmod(htpasswd_path, 0o644)
    return htpasswd_path


def verify_container_htpasswd_readable(frontend_container: str, host_htpasswd_path: str):
    """
    以容器内实际 worker 身份 (nginx / uid 101) 实测读取 /etc/nginx/.htpasswd，
    同时校验权限/SELinux、非空合法格式以及与宿主机文件的一致性（捕获 bind mount inode 脱钩）。
    返回 (ok, error_message)。
    """
    try:
        with open(host_htpasswd_path, "r", encoding="utf-8") as f:
            host_content = f.read()
    except OSError as exc:
        return False, f"无法读取宿主机凭据文件 frontend/.htpasswd: {exc}"

    if not _has_valid_htpasswd_entry(host_content):
        return False, "宿主机凭据文件 frontend/.htpasswd 内容为空或格式无效，已中止切换。"

    try:
        res = subprocess.run(
            ["docker", "exec", "-u", "nginx", frontend_container, "cat", "/etc/nginx/.htpasswd"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=5,
        )
    except Exception as exc:
        return False, f"无法在前端容器 ({frontend_container}) 中校验 .htpasswd 可读性，已中止切换: {exc}"

    if res.returncode != 0:
        err = (res.stderr or "").strip()
        err_lower = err.lower()
        if "permission denied" in err_lower:
            return (
                False,
                "前端容器内 nginx(uid 101) 用户无法读取 /etc/nginx/.htpasswd (Permission denied)，"
                "已中止切换以防全站 500。请检查宿主机权限 (0644)、SELinux 策略，或执行 "
                "docker compose -f docker-compose.prod.yml up -d --force-recreate arl-frontend 刷新挂载。",
            )
        if "is a directory" in err_lower or "no such file" in err_lower:
            return (
                False,
                "前端容器内 /etc/nginx/.htpasswd 挂载异常（文件缺失或被误建为目录），"
                "已中止切换以防全站 500。请重新运行 start-prod.sh 或重建 arl-frontend 容器。",
            )
        return (
            False,
            f"前端容器内 nginx 用户校验 /etc/nginx/.htpasswd 失败，已中止切换: {err or 'exit code ' + str(res.returncode)}",
        )

    container_content = res.stdout or ""
    if not _has_valid_htpasswd_entry(container_content):
        return (
            False,
            "前端容器内 /etc/nginx/.htpasswd 为空或格式无效，已中止切换以防全站 500。",
        )

    if container_content != host_content:
        return (
            False,
            "检测到宿主机 frontend/.htpasswd 与前端容器挂载的文件 inode 不一致（可能曾被删除或替换重建），"
            "新凭据未同步到容器，已中止切换。请执行 "
            "docker compose -f docker-compose.prod.yml up -d --force-recreate arl-frontend 刷新挂载后重试。",
        )

    return True, ""

def check_nginx_auth_status(content: str) -> bool:
    """
    检查 Nginx 配置中的顶层 auth_basic 指令状态
    """
    first_loc = re.search(r'location\s*[\^~=]*\s*/', content)
    server_scope = content[:first_loc.start()] if first_loc else content
    match = re.search(r'^\s*auth_basic\s+([^;]+);', server_scope, re.MULTILINE)
    if match:
        val = match.group(1).strip().strip('"').strip("'")
        return val.lower() != "off"
    return False

def update_nginx_auth_config(content: str, enable: bool) -> str:
    """
    更新 Nginx 配置中的顶层 auth_basic 指令，并确保 /api/ 与 /update_stream/ 等路径保持 auth_basic off
    """
    first_loc = re.search(r'location\s*[\^~=]*\s*/', content)
    if first_loc:
        server_scope = content[:first_loc.start()]
        rest_scope = content[first_loc.start():]
    else:
        server_scope = content
        rest_scope = ""

    new_auth_val = 'auth_basic "Restricted Access - AntiScan";' if enable else 'auth_basic off;'
    
    if re.search(r'^\s*auth_basic\s+[^;]+;', server_scope, re.MULTILINE):
        server_scope = re.sub(
            r'^(\s*)auth_basic\s+[^;]+;',
            rf'\1{new_auth_val}',
            server_scope,
            count=1,
            flags=re.MULTILINE
        )
    else:
        server_scope = re.sub(
            r'(server\s*\{[^\n]*\n)',
            rf'\1    # 开启 HTTP Basic Auth 阻挡被动扫描\n    {new_auth_val}\n    auth_basic_user_file /etc/nginx/.htpasswd;\n',
            server_scope,
            count=1
        )
        
    # 确保 /api/ 块内部的 auth_basic 始终为 off
    rest_scope = re.sub(
        r'(location\s+\^?~?\s*/api/[^{]*\{[^}]*?auth_basic\s+)[^;]+;',
        r'\g<1>off;',
        rest_scope,
        flags=re.DOTALL
    )
    # 确保 /update_stream/ 块内部的 auth_basic 始终为 off
    rest_scope = re.sub(
        r'(location\s+\^?~?\s*/update_stream/[^{]*\{[^}]*?auth_basic\s+)[^;]+;',
        r'\g<1>off;',
        rest_scope,
        flags=re.DOTALL
    )
    # 确保 /mcp/ 块内部的 auth_basic 始终为 off
    rest_scope = re.sub(
        r'(location\s+\^?~?\s*/mcp/[^{]*\{[^}]*?auth_basic\s+)[^;]+;',
        r'\g<1>off;',
        rest_scope,
        flags=re.DOTALL
    )

    return server_scope + rest_scope

class PollingHandler(BaseHTTPRequestHandler):
    timeout = REQUEST_SOCKET_TIMEOUT

    def do_HEAD(self):
        self._suppress_body = True
        try:
            self.do_GET()
        finally:
            self._suppress_body = False

    def _send_cors_headers(self):
        # The frontend uses the same-origin Nginx proxy; no wildcard CORS needed.
        self.send_header('Cache-Control', 'no-store')

    def _send_bytes(self, status_code: int, body: bytes, content_type: str = None):
        self.send_response(status_code)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_cors_headers()
        self.end_headers()
        if body and not getattr(self, "_suppress_body", False):
            self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def _read_json_body(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            return {}
        if content_length <= 0:
            return {}
        if content_length > MAX_JSON_BODY_BYTES:
            raise _PayloadTooLargeError("Request body exceeds maximum allowed size")
        try:
            raw_body = self.rfile.read(content_length).decode('utf-8', errors='ignore')
            parsed = json.loads(raw_body)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def _extract_token(self, parsed_url, body_data=None):
        # 1. Header: Authorization: Bearer <token>
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return auth_header[7:].strip()
        
        # 2. Header: X-Update-Token
        custom_header = self.headers.get("X-Update-Token", "").strip()
        if custom_header:
            return custom_header
            
        # 3. POST JSON Body
        if body_data and isinstance(body_data, dict) and body_data.get("token"):
            return str(body_data.get("token")).strip()
            
        return ''

    def do_POST(self):
        parsed_url = urlparse(self.path)
        
        client_ip = self.client_address[0]
        if not is_trusted_ip(client_ip):
            self._send_bytes(403, b'Forbidden: External IP access denied', 'text/plain; charset=utf-8')
            return

        try:
            body_data = self._read_json_body()
        except _PayloadTooLargeError:
            self._send_json(413, {"status": "error", "message": "Request body too large"})
            return
        
        if parsed_url.path == "/update/toggle_auth":
            self.handle_toggle_auth(parsed_url, body_data)
        elif parsed_url.path == "/update/set_source":
            self.handle_set_source(parsed_url, body_data)
        elif parsed_url.path == "/update/trigger":
            self.handle_trigger(parsed_url, body_data)
        else:
            self._send_bytes(404, b'')

    def do_GET(self):
        parsed_url = urlparse(self.path)
        
        client_ip = self.client_address[0]
        if not is_trusted_ip(client_ip):
            self._send_bytes(403, b'Forbidden: External IP access denied', 'text/plain; charset=utf-8')
            return

        if parsed_url.path in ('/update/trigger', '/update/toggle_auth', '/update/set_source'):
            self.send_response(405)
            self.send_header('Allow', 'POST')
            self._send_cors_headers()
            self.end_headers()
        elif parsed_url.path == "/update/log":
            self.handle_log(parsed_url)
        elif parsed_url.path == "/update/auth_status":
            if self.verify_token(self._extract_token(parsed_url), purpose='status'):
                self.handle_auth_status()
            else:
                self._send_bytes(403, b'')
        elif parsed_url.path == "/update/source_status":
            if self.verify_token(self._extract_token(parsed_url), purpose='status'):
                self.handle_source_status()
            else:
                self._send_bytes(403, b'')
        else:
            self._send_bytes(404, b'')

    def _authorize_token(self, token):
        """Reject unauthenticated requests before any host service mutation."""
        return bool(token) and self.verify_token(token)

    def _consume_control_token(self):
        try:
            res = subprocess.run(
                ['docker', 'exec', get_web_container(), 'rm', TOKEN_FILE],
                timeout=5,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
            )
            if res.returncode == 0:
                return True
            err_msg = (res.stderr or "").lower()
            if "no such file" in err_msg:
                self._send_json(403, {"status": "error", "message": "Token already consumed"})
            else:
                self._send_json(503, {"status": "error", "message": "Unable to consume control token"})
            return False
        except Exception:
            self._send_json(503, {"status": "error", "message": "Unable to consume control token"})
            return False

    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status_code, body, "application/json; charset=utf-8")

    def handle_source_status(self):
        info = get_registry_source_status(get_base_dir())
        self._send_json(200, {"status": "ok", **info})

    def handle_set_source(self, parsed_url, body_data=None):
        token = self._extract_token(parsed_url, body_data)
        target_source = body_data.get("source") if isinstance(body_data, dict) else None

        with control_token_lock:
            if not self._authorize_token(token):
                self._send_json(403, {"status": "error", "message": "Invalid token"})
                return

            with update_lock:
                if update_thread is not None and update_thread.is_alive():
                    self._send_json(409, {
                        "status": "error",
                        "error_code": "update_in_progress",
                        "message": "System update is currently in progress; cannot switch registry source now",
                    })
                    return

                if is_deploy_lock_held():
                    self._send_json(409, {
                        "status": "error",
                        "error_code": "deploy_in_progress",
                        "message": "A host deployment script (start-prod.sh) is currently running; try again after it finishes",
                    })
                    return

                if not self._consume_control_token():
                    return

                with config_lock:
                    try:
                        updated = apply_registry_source(get_base_dir(), target_source, _in_progress=False)
                    except ValueError as exc:
                        self._send_json(400, {"status": "error", "error_code": "invalid_source", "message": str(exc)})
                        return
                    except PermissionError as exc:
                        self._send_json(409, {"status": "error", "error_code": "custom_registry", "message": str(exc)})
                        return
                    except Exception as exc:
                        self._send_json(500, {"status": "error", "message": str(exc)})
                        return

        self._send_json(200, {"status": "ok", "message": "Registry source updated", **updated})

    def handle_trigger(self, parsed_url, body_data=None):
        global update_thread, dynamic_progress
        token = self._extract_token(parsed_url, body_data)

        with control_token_lock:
            if not self._authorize_token(token):
                self._send_json(403, {"status": "error", "message": "Invalid token"})
                return

            with update_lock:
                in_progress = bool(update_thread is not None and update_thread.is_alive())
                with config_lock:
                    source_info = _read_registry_source_info(get_base_dir(), in_progress)

                if source_info["is_pinned_tag"]:
                    self._send_json(409, {
                        "status": "error",
                        "error_code": "pinned_tag",
                        "image_tag": source_info["image_tag"],
                        "message": (
                            f"Version tag is pinned to '{source_info['image_tag']}' in .env. "
                            "Switch back to latest via 'sudo bash start-prod.sh --tag latest' before using online update."
                        ),
                    })
                    return

                if in_progress:
                    self._send_json(409, {
                        "status": "error",
                        "error_code": "update_in_progress",
                        "message": "An update task is already running",
                    })
                    return

                if is_deploy_lock_held():
                    self._send_json(409, {
                        "status": "error",
                        "error_code": "deploy_in_progress",
                        "message": "A host deployment script (start-prod.sh) is already running",
                    })
                    return

                if not self._consume_control_token():
                    return
                log_token = issue_log_token()

                with open(LOG_FILE, 'w', encoding='utf-8') as f:
                    f.write("⏳ 正在初始化更新任务...\n")

                with progress_lock:
                    dynamic_progress.clear()
                    update_state["status"] = "running"
                    update_state["stage"] = "snapshot"
                    update_state["error_code"] = ""

                update_thread = threading.Thread(target=self.run_update_task)
                update_thread.start()

        self._send_json(200, {
            "status": "ok",
            "message": "Update triggered",
            "log_token": log_token,
            "registry_source": source_info["registry_source"],
            "image_registry": source_info["image_registry"],
        })

    def handle_log(self, parsed_url=None):
        if not verify_log_token(self.headers.get('X-Update-Read-Token', '').strip()):
            self._send_bytes(403, b'')
            return
        query_params = parse_qs(parsed_url.query) if parsed_url else {}
        raw_offset = query_params.get("offset", [None])[0]
        
        # 1. 增量 Byte-Offset 日志拉取模式（二进制精确字节偏移 + 多字节 UTF-8 截断保护）
        if raw_offset is not None:
            try:
                offset = max(0, int(raw_offset))
            except ValueError:
                offset = 0
                
            chunk = ""
            new_offset = offset
            
            if os.path.exists(LOG_FILE):
                try:
                    with open(LOG_FILE, 'rb') as f:
                        f.seek(offset)
                        raw_chunk = f.read()
                    chunk, consumed = _decode_utf8_prefix(raw_chunk)
                    new_offset = offset + consumed
                except Exception:
                    pass
                    
            with update_lock:
                thread_alive = bool(update_thread is not None and update_thread.is_alive())
                with progress_lock:
                    if update_state["status"] == "running" and not thread_alive:
                        update_state["status"] = "error"
                        update_state["stage"] = "error"
                        if not update_state["error_code"]:
                            update_state["error_code"] = "worker_crashed"
                    current_progress = dynamic_progress.copy()
                    state_snapshot = dict(update_state)

            if state_snapshot["status"] == "running":
                is_done = False
                is_error = False
            elif state_snapshot["status"] == "done":
                is_done = True
                is_error = False
            elif state_snapshot["status"] == "error":
                is_done = False
                is_error = True
            else:
                # 守护进程重启后才按需从持久化日志文件兜底还原终态，避免 running 期间高频全量重读
                full_log = ""
                if os.path.exists(LOG_FILE):
                    try:
                        with open(LOG_FILE, 'r', encoding='utf-8', errors='ignore') as f:
                            full_log = f.read()
                    except Exception:
                        pass
                is_done = "[DONE]" in full_log
                is_error = (not is_done) and ("[ERROR]" in full_log)

            resp_data = {
                "offset": new_offset,
                "chunk": chunk,
                "progress": current_progress,
                "stage": state_snapshot["stage"],
                "status": state_snapshot["status"],
                "error_code": state_snapshot["error_code"],
                "done": is_done,
                "error": is_error,
            }
            
            self._send_json(200, resp_data)
            return

        # 2. 全量日志纯文本回退兼容模式
        content = ""
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        else:
            content = "Waiting for logs...\n"
            
        with progress_lock:
            progress_items = list(dynamic_progress.items())
        for layer, prog in progress_items:
            content += f"🔄 {layer}: {prog}\n"
            
        self._send_bytes(200, content.encode('utf-8'), "text/plain; charset=utf-8")

    def handle_auth_status(self):
        enabled = False
        base_dir = get_base_dir()
        conf_prod = os.path.join(base_dir, "frontend", "default.conf.prod")
        
        # 1. 优先读取宿主机上的 default.conf.prod
        content = None
        if os.path.exists(conf_prod):
            try:
                with open(conf_prod, "r", encoding="utf-8") as f:
                    content = f.read()
            except Exception:
                pass

        # 2. 如果宿主机文件未读取到，尝试从前端容器中读取
        if not content:
            frontend_container = get_frontend_container()
            try:
                result = subprocess.run(["docker", "exec", frontend_container, "cat", "/etc/nginx/conf.d/default.conf"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
                if result.returncode == 0:
                    content = result.stdout
            except Exception:
                pass

        if content:
            enabled = check_nginx_auth_status(content)

        self._send_json(200, {"status": "ok", "enabled": enabled})

    def handle_toggle_auth(self, parsed_url, body_data=None):
        token = self._extract_token(parsed_url, body_data)
        
        # 解析 enable 状态
        enable = True
        username = None
        password = None
        if body_data and isinstance(body_data, dict):
            if "enable" in body_data:
                enable = bool(body_data["enable"])
            username = body_data.get("username")
            password = body_data.get("password")
        else:
            query_params = parse_qs(parsed_url.query)
            enable = query_params.get("enable", ["true"])[0].lower() == "true"
            username = query_params.get("username", [None])[0]
            password = query_params.get("password", [None])[0]
        
        with control_token_lock:
            if not self._authorize_token(token):
                self._send_json(403, {"status": "error", "message": "Invalid token"})
                return

            if not self._consume_control_token():
                return

        with config_lock:
            base_dir = get_base_dir()
            frontend_dir = os.path.join(base_dir, "frontend")
            conf_prod = os.path.join(frontend_dir, "default.conf.prod")
            frontend_container = get_frontend_container()

            # 开启时先自愈宿主机 .htpasswd 权限，并在改写 Nginx 配置前以容器内 nginx(uid 101) 身份实测可读性
            if enable:
                try:
                    htpasswd_path = ensure_htpasswd_file(base_dir, username, password)
                except Exception as exc:
                    self._send_json(500, {"status": "error", "message": str(exc)})
                    return

                readable_ok, readable_err = verify_container_htpasswd_readable(frontend_container, htpasswd_path)
                if not readable_ok:
                    self._send_json(500, {"status": "error", "message": readable_err})
                    return

            # 1. 校验并读取宿主机 Nginx 配置文件（宿主机文件缺失或误为目录时拒绝假成功）
            if not os.path.isfile(conf_prod):
                self._send_json(
                    500,
                    {
                        "status": "error",
                        "message": "宿主机未找到有效的 Nginx 配置文件 frontend/default.conf.prod，无法切换 Basic Auth，请先运行 start-prod.sh 恢复配置。",
                    },
                )
                return

            try:
                with open(conf_prod, "r", encoding="utf-8") as f:
                    content = f.read()
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": f"读取宿主机 Nginx 配置文件失败: {exc}"})
                return

            if not content.strip():
                self._send_json(500, {"status": "error", "message": "宿主机 Nginx 配置文件 frontend/default.conf.prod 为空，无法切换 Basic Auth。"})
                return

            # 2. 生成新配置
            original_content = content
            new_content = update_nginx_auth_config(content, enable)

            # 3. 原地重写宿主机配置文件 (保持 Linux Bind Mount 的 inode 一致，容器内部即刻同步生效)
            try:
                _ensure_dir_traversable(frontend_dir)
                with open(conf_prod, "w", encoding="utf-8") as f:
                    f.write(new_content)
                os.chmod(conf_prod, 0o644)
            except Exception as exc:
                self._send_json(500, {"status": "error", "message": f"写入宿主机 Nginx 配置文件失败: {exc}"})
                return

            def _rollback_conf():
                try:
                    with open(conf_prod, "w", encoding="utf-8") as f:
                        f.write(original_content)
                    os.chmod(conf_prod, 0o644)
                except Exception:
                    pass

            # 4. 执行 nginx -t 语法校验
            try:
                test_res = subprocess.run(
                    ["docker", "exec", frontend_container, "nginx", "-t"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    timeout=10,
                )
                if test_res.returncode != 0:
                    _rollback_conf()
                    err_msg = f"Nginx 语法测试失败已回滚: {test_res.stderr.strip()}"
                    self._send_json(500, {"status": "error", "message": err_msg})
                    return

                # 5. 语法校验通过，执行热重载；reload 失败同样回滚，避免配置与运行态漂移
                reload_res = subprocess.run(
                    ["docker", "exec", frontend_container, "nginx", "-s", "reload"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    timeout=10,
                )
                if reload_res.returncode != 0:
                    _rollback_conf()
                    err_msg = f"Nginx 热重载失败已回滚: {reload_res.stderr.strip() or 'exit code ' + str(reload_res.returncode)}"
                    self._send_json(500, {"status": "error", "message": err_msg})
                    return

                # 给予 Nginx worker 进程平滑切换生效的时间 (500ms)
                time.sleep(0.5)

                self._send_json(200, {"status": "ok", "message": "Basic Auth updated successfully", "enabled": enable})
            except Exception as e:
                _rollback_conf()
                self._send_json(500, {"status": "error", "message": str(e)})

    def log_append(self, text):
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(text + "\n")

    def _run_quiet(self, cmd, timeout=None):
        """静默执行命令并返回退出码；命令缺失/超时/执行异常一律视为失败，绝不抛出。"""
        try:
            return subprocess.run(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=timeout
            ).returncode
        except Exception:
            return 1

    def _docker_info_ok(self):
        """探测 Docker 守护进程是否就绪（异常场景返回 False，避免线程静默崩溃）。
        timeout=3 兜底：卡死态 daemon（socket 存在但无响应）会让 docker info 无限阻塞，
        必须显式超时才能让上层自愈链路闭环。"""
        return self._run_quiet(["docker", "info"], timeout=3) == 0

    def _wait_docker_daemon(self, timeout=15):
        """轮询探测 Docker 守护进程就绪（最多 15 轮 × 每轮 ≤3 秒探测，避免慢启动误判）"""
        for _ in range(timeout):
            if self._docker_info_ok():
                return True
            time.sleep(1)
        return False

    def ensure_docker_daemon(self):
        """确保 Docker 守护进程在运行；未运行则尝试启动。返回是否就绪。"""
        if self._docker_info_ok():
            return True

        self.log_append("[WARN] ⚠️ Docker 守护进程未在运行，尝试自动启动...")

        # 方式一：systemd 服务托管
        if shutil.which("systemctl"):
            self._run_quiet(["systemctl", "start", "docker"], timeout=30)
            if self._wait_docker_daemon():
                self.log_append("[INFO] ✅ Docker 守护进程启动成功！")
                return True

        # 方式二：SysV init 服务（仅无 systemd 时使用，避免与托管实例竞争）
        if not shutil.which("systemctl") and shutil.which("service"):
            self._run_quiet(["service", "docker", "start"], timeout=30)
            if self._wait_docker_daemon():
                self.log_append("[INFO] ✅ Docker 守护进程启动成功！")
                return True

        # 兜底：仅在没有 systemd/service 托管的极简环境下直接启动 dockerd
        if not shutil.which("systemctl") and not shutil.which("service") and shutil.which("dockerd"):
            # 防竞争：若已有 dockerd 进程在运行（如 start-prod.sh 刚拉起），直接等待其就绪，
            # 避免两个 dockerd 争抢 /var/run/docker.sock 与 /var/lib/docker 造成数据损坏
            if shutil.which("pgrep") and self._run_quiet(["pgrep", "-x", "dockerd"]) == 0:
                self.log_append("[INFO] 检测到 dockerd 进程已在运行，等待其就绪...")
                if self._wait_docker_daemon():
                    self.log_append("[INFO] ✅ Docker 守护进程已就绪！")
                    return True
                self.log_append("[ERROR] ❌ 已检测到 dockerd 进程但无法就绪，可能存在异常状态，请手动排查。")
                return False
            try:
                # Popen 仅取文件对象 fd 传给子进程，with 块退出关闭父进程副本即可，
                # 子进程持有 dup fd 继续写日志，无句柄泄漏
                with open("/tmp/arl_dockerd.log", "a", encoding="utf-8") as dockerd_log:
                    subprocess.Popen(
                        ["dockerd"],
                        stdout=dockerd_log, stderr=subprocess.STDOUT,
                        # start_new_session=True 等价于 nohup 语义：脱离父进程会话，
                        # 避免 updater 所在终端/会话关闭时 SIGHUP 杀掉 dockerd
                        start_new_session=True
                    )
            except Exception:
                pass
            if self._wait_docker_daemon():
                self.log_append("[INFO] ✅ Docker 守护进程通过 dockerd 直接启动成功！")
                return True

        self.log_append("[ERROR] ❌ Docker 守护进程无法启动，请手动排查：")
        self.log_append("[ERROR]    1. 执行 'journalctl -u docker' 查看日志找出原因")
        self.log_append("[ERROR]    2. 检查 'df -h' 确认磁盘未满")
        self.log_append("[ERROR]    3. 检查 /var/lib/docker 目录权限")
        return False

    def _create_pre_pull_snapshots(self, registry: str, tag: str):
        """在拉取新镜像前对当前实际运行的容器版本打上 backup-stable 回滚快照（切源后仍准确捕获运行态镜像）。"""
        self.log_append("[INFO] 🐳 正在为当前运行版本创建稳定备份快照...")
        for svc, container_name in SNAPSHOT_CONTAINER_MAP:
            source_image = ""
            try:
                res = subprocess.run(
                    ["docker", "inspect", "--format", "{{.Image}}", container_name],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    timeout=5,
                )
                if res.returncode == 0 and res.stdout.strip():
                    source_image = res.stdout.strip()
            except Exception:
                pass

            if not source_image:
                fallback_img = f"{registry}/{svc}:{tag}"
                if self._run_quiet(["docker", "image", "inspect", fallback_img], timeout=5) == 0:
                    source_image = fallback_img

            if source_image and self._run_quiet(["docker", "tag", source_image, f"{svc}:backup-stable"], timeout=5) == 0:
                self.log_append(f"  📦 已为 {svc} 创建稳定快照 ({svc}:backup-stable)")

    def _pull_with_resilience(self, cmd, label: str, extra_env=None, max_retries: int = 3):
        """执行镜像拉取：区分 429 限流（立即 fail-fast）、Daemon 异常（自愈）与网络波动（退避重试）。"""
        retry_count = 0
        daemon_retry = 0
        max_daemon_retry = 2

        while retry_count < max_retries:
            captured = []
            if self.run_command(cmd, extra_env=extra_env, capture_tail=captured, log_failure_as_error=False):
                return True, ""

            joined_output = "\n".join(captured)
            if RATE_LIMIT_RE.search(joined_output):
                self.log_append(f"[ERROR] ❌ {label}触发 Docker Hub 匿名拉取限流 (429 Too Many Requests / toomanyrequests)，已立即中止以避免耗尽配额。")
                self.log_append("[ERROR] 👉 解决建议：在宿主机执行 'docker login' 登录免费 Docker Hub 账号提升配额，或切换至阿里云国内镜像源后重试。")
                return False, "rate_limited"

            if not self._docker_info_ok():
                daemon_retry += 1
                if daemon_retry > max_daemon_retry:
                    self.log_append(f"[ERROR] ❌ Docker 守护进程反复异常，已尝试恢复 {max_daemon_retry} 次仍失败。已中止更新。")
                    return False, "daemon_error"
                self.log_append(f"[WARN] ⚠️ Docker 守护进程在拉取中途异常断开，正在尝试自愈恢复 (第 {daemon_retry}/{max_daemon_retry} 次)...")
                if self.ensure_docker_daemon():
                    self.log_append(f"[INFO] 🔄 Docker 守护进程已成功恢复，正在重新尝试{label}...")
                    continue
                self.log_append("[ERROR] ❌ Docker 守护进程恢复失败，已中止更新流程。")
                return False, "daemon_error"

            retry_count += 1
            if retry_count >= max_retries:
                self.log_append(f"[ERROR] ❌ 多次{label}失败，请检查服务器网络或镜像源连通性后重试。已中止更新。")
                return False, "pull_failed"
            wait_sec = 5 * retry_count
            self.log_append(f"[WARN] ⚠️ {label}遇到网络波动，正在进行第 {retry_count}/{max_retries - 1} 次重试 (等待 {wait_sec} 秒)...")
            time.sleep(wait_sec)

        return False, "pull_failed"

    def run_update_task(self):
        try:
            self._execute_update_task()
        except Exception as exc:
            try:
                self.log_append(f"[ERROR] ❌ 更新任务执行过程中发生未预期异常: {exc}")
            except Exception:
                pass
            set_update_state(status="error", stage="error", error_code="unexpected_error")

    def _execute_update_task(self):
        self.log_append("[INFO] ✅ Token 验证成功，后台任务已启动...")

        if not self.ensure_docker_daemon():
            set_update_state(status="error", stage="error", error_code="daemon_error")
            time.sleep(2)
            return

        base_dir = get_base_dir()
        script_name = "start-prod.sh"
        script_path = os.path.abspath(os.path.join(base_dir, script_name))
        with config_lock:
            source_info = _read_registry_source_info(base_dir, True)
            env_file_path = os.path.join(base_dir, ".env")
            env_data = load_env_file(env_file_path)
        image_registry = source_info["image_registry"]
        image_tag = source_info["image_tag"]
        image_name = f"{image_registry}/arl-web:{image_tag}"

        self.log_append(
            f"[INFO] 🌐 当前镜像源: {source_info['registry_source']} ({image_registry}, 标签: {image_tag})"
        )

        # 阶段 1：拉取新镜像前先对当前运行容器打稳定回滚快照（避免拉取新镜像后覆盖回滚基准）
        set_update_state(stage="snapshot")
        self._create_pre_pull_snapshots(image_registry, image_tag)

        # 阶段 1：拉取核心镜像（识别 429 立即 fail-fast）
        set_update_state(stage="pull_core")
        self.log_append(f"[INFO] 📦 [阶段 1/3] 正在拉取核心镜像 ({image_name}) 以提取最新架构配置...")
        pull_ok, err_code = self._pull_with_resilience(["docker", "pull", image_name], "核心镜像拉取")
        if not pull_ok:
            set_update_state(status="error", stage="error", error_code=err_code)
            time.sleep(2)
            return

        # 阶段 2：在部署目录内暂存提取新 docker-compose.prod.yml 并拉取全量服务镜像
        # 放到 base_dir 下规避 Snap Docker / 私有 /tmp 挂载隔离，且在全部镜像落盘前绝不改动正式文件
        set_update_state(stage="pull_images")
        self.log_append(f"[INFO] 🐳 [阶段 2/3] 正在预拉取全量微服务镜像 (源: {image_registry}, 标签: {image_tag})...")
        with tempfile.TemporaryDirectory(prefix=".arl_staging_", dir=base_dir) as staging_dir:
            staged_compose = os.path.join(staging_dir, "docker-compose.prod.yml")
            extract_compose_cmd = [
                "docker", "run", "--rm",
                "-v", f"{staging_dir}:/staging",
                image_name,
                "bash", "-c",
                "cp /code/docker-compose.prod.yml /staging/docker-compose.prod.yml",
            ]
            if not self.run_command(extract_compose_cmd, log_failure_as_error=False) or not os.path.isfile(staged_compose) or os.path.getsize(staged_compose) == 0:
                self.log_append("[ERROR] ❌ 从核心镜像提取暂存编排文件失败，宿主机原文件未被修改。已中止更新。")
                set_update_state(status="error", stage="error", error_code="extract_failed")
                time.sleep(2)
                return

            compose_pull_cmd = ["docker", "compose"]
            if os.path.isfile(env_file_path):
                compose_pull_cmd.extend(["--env-file", env_file_path])
            compose_pull_cmd.extend(["-f", staged_compose, "pull"])

            pull_env = {}
            preset = REGISTRY_PRESETS.get(source_info["registry_source"])
            if preset:
                for k, v in preset.items():
                    if not env_data.get(k):
                        pull_env[k] = v
            pull_env["ARL_IMAGE_REGISTRY"] = image_registry
            pull_env["ARL_IMAGE_TAG"] = image_tag

            all_pulled, err_code = self._pull_with_resilience(
                compose_pull_cmd,
                "全量微服务镜像拉取",
                extra_env=pull_env,
            )
            if not all_pulled:
                self.log_append("[INFO] 🛡️ 宿主机编排文件与运行中容器均保持原状，未产生半升级状态。")
                set_update_state(status="error", stage="error", error_code=err_code)
                time.sleep(2)
                return

        self.log_append("[INFO] ✅ 所有微服务镜像拉取完成！")

        # 阶段 2：原子提取宿主机架构文件（校验返回值 + 备份轮转 + 新 updater 预检防自毁 + 无损保留 Basic Auth）
        set_update_state(stage="extract_files")
        self.log_append("[INFO] 📦 核心镜像拉取完成，正在提取并更新宿主机基础架构文件...")

        conf_prod = os.path.join(base_dir, "frontend", "default.conf.prod")
        updater_host_path = os.path.join(base_dir, "updater", "updater.py")
        updater_candidate_path = os.path.join(base_dir, "updater", ".updater.py.candidate")
        prev_auth_enabled = False
        if os.path.isfile(conf_prod):
            try:
                with open(conf_prod, "r", encoding="utf-8", errors="ignore") as f:
                    prev_auth_enabled = check_nginx_auth_status(f.read())
            except OSError:
                prev_auth_enabled = False

        copy_cmd = [
            "docker", "run", "--rm",
            "-v", f"{base_dir}:/host",
            image_name,
            "bash", "-euo", "pipefail", "-c",
            """
            if [ -f /host/docker-compose.prod.yml ]; then
                cp /host/docker-compose.prod.yml "/host/docker-compose.prod.yml.bak_$(date +%Y%m%d%H%M%S)"
            fi
            cp /code/start-prod.sh /host/start-prod.sh
            mkdir -p /host/updater && cp /code/updater/updater.py /host/updater/.updater.py.candidate
            mkdir -p /host/tools && cp -r /code/tools/. /host/tools/
            cp /code/docker-compose.prod.yml /host/docker-compose.prod.yml
            cp /code/version.txt /host/version.txt
            cp /code/CHANGELOG.md /host/CHANGELOG.md
            cp /code/CHANGELOG_en.md /host/CHANGELOG_en.md
            mkdir -p /host/frontend
            chmod 755 /host/frontend
            if [ -d /host/frontend/default.conf.prod ]; then
                rm -rf /host/frontend/default.conf.prod
            fi
            if [ -f /host/frontend/default.conf.prod ]; then
                cat /code/frontend/default.conf.prod > /host/frontend/default.conf.prod
            else
                cp /code/frontend/default.conf.prod /host/frontend/default.conf.prod
            fi
            chmod 644 /host/frontend/default.conf.prod
            """
        ]
        if not self.run_command(copy_cmd, log_failure_as_error=False):
            if os.path.exists(updater_candidate_path):
                try:
                    os.unlink(updater_candidate_path)
                except OSError:
                    pass
            self.log_append("[ERROR] ❌ 基础架构文件提取失败，已中止更新以避免半升级状态！")
            set_update_state(status="error", stage="error", error_code="copy_failed")
            time.sleep(2)
            return

        # 宿主机 Python 解释器预检新版 updater.py：防止不兼容脚本覆盖自身引发自杀式升级
        updater_upgraded = True
        if os.path.isfile(updater_candidate_path):
            ok_preflight, preflight_err = validate_updater_script(updater_candidate_path)
            if ok_preflight:
                try:
                    os.replace(updater_candidate_path, updater_host_path)
                    self.log_append("[INFO] ✅ 新版更新服务脚本 (updater.py) 已通过宿主机 Python 预检并原子生效。")
                except OSError as exc:
                    updater_upgraded = False
                    self.log_append(f"[WARN] ⚠️ 替换宿主机 updater.py 失败 ({exc})，已保留既有版本继续部署。")
            else:
                updater_upgraded = False
                py_ver = ".".join(str(x) for x in sys.version_info[:3])
                self.log_append(
                    f"[WARN] ⚠️ 新版 updater.py 在当前宿主机 Python {py_ver} 下预检失败 ({preflight_err})，"
                    "已保留既有可运行的 updater.py 不覆盖，继续完成业务容器升级。"
                )
            if os.path.exists(updater_candidate_path):
                try:
                    os.unlink(updater_candidate_path)
                except OSError:
                    pass

        prune_old_compose_backups(base_dir, keep=3)

        # 无损继承升级前的 Basic Auth 开关状态
        if prev_auth_enabled and os.path.isfile(conf_prod):
            try:
                ensure_htpasswd_file(base_dir)
                with open(conf_prod, "r", encoding="utf-8") as f:
                    new_nginx_conf = f.read()
                restored_conf = update_nginx_auth_config(new_nginx_conf, True)
                with open(conf_prod, "w", encoding="utf-8") as f:
                    f.write(restored_conf)
                os.chmod(conf_prod, 0o644)
                self.log_append("[INFO] 🔒 已自动保留既有 Nginx Basic Auth 防护开启状态。")
            except Exception as exc:
                self.log_append(f"[WARN] ⚠️ 恢复 Basic Auth 配置状态时出现异常 ({exc})，部署后请在顶部安全开关核对。")

        subprocess.run(["chmod", "+x", script_path])

        # 阶段 3：执行部署脚本（透传 ARL_SKIP_PULL=1 避免重复消耗 Docker Hub 配额）
        set_update_state(stage="deploy")
        self.log_append("[INFO] 📦 基础架构同步完毕，开始执行全量多服务部署...")
        self.log_append(f"[INFO] 🚀 开始执行 {script_name}，这可能需要几分钟...")

        success = self.run_command(
            ["bash", script_path],
            extra_env={"ARL_SKIP_PULL": "1"},
            log_failure_as_error=False,
        )
        if success:
            set_update_state(status="done", stage="done", error_code="")
            self.log_append("[DONE] 🎉 系统更新与部署已全部完成！请刷新页面体验新版本。")
            if not updater_upgraded:
                # 既有 updater.py 未被替换，保持当前进程平稳服务，无需触发重启
                return
            time.sleep(5)

            if _is_managed_by_systemd():
                os._exit(0)
            else:
                try:
                    os.execv(sys.executable, [sys.executable] + sys.argv)
                except Exception:
                    os._exit(0)
        else:
            set_update_state(status="error", stage="error", error_code="deploy_failed")
            self.log_append("[ERROR] ❌ 部署脚本执行失败，部分服务异常，请仔细检查上述日志！")

    def run_command(self, cmd, extra_env=None, capture_tail=None, log_failure_as_error=True):
        global dynamic_progress
        import pty
        ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
        
        env = os.environ.copy()
        env["ARL_UPDATER_SKIP_RESTART"] = "1"
        if extra_env:
            env.update(extra_env)
        cwd = get_base_dir()
        
        master, slave = pty.openpty()
        process = None
        last_progress_log_time = time.time()
        try:
            try:
                process = subprocess.Popen(
                    cmd,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    close_fds=True,
                    cwd=cwd,
                    env=env
                )
            except Exception:
                # Popen 失败（如 docker 二进制缺失）时回收 slave fd，避免 fd 泄漏
                try:
                    os.close(slave)
                except OSError:
                    pass
                raise
            os.close(slave)
            
            buffer = ""
            utf8_decoder = codecs.getincrementaldecoder("utf-8")("ignore")
            while True:
                try:
                    raw_data = os.read(master, 1024)
                    if not raw_data:
                        buffer += utf8_decoder.decode(b"", final=True)
                        break
                    
                    data = ansi_escape.sub('', utf8_decoder.decode(raw_data, final=False))
                    buffer += data
                    buffer = buffer.replace('\r\n', '\n').replace('\r', '\n')
                    
                    while '\n' in buffer:
                        line, buffer = buffer.split('\n', 1)
                        line = line.strip()
                        if not line:
                            continue
                            
                        match = re.search(r'([a-zA-Z0-9_-]+)(?:\s+|:\s+)(Downloading|Extracting|Waiting|Pulling|Already exists|Pull complete|Download complete|Pulled)', line, re.IGNORECASE)
                        if match:
                            layer_id = match.group(1)
                            status_word = match.group(2).lower()
                            
                            active_items = []
                            total_layers_count = 0
                            with progress_lock:
                                # If it's a completion state, remove from dynamic_progress
                                if any(x in status_word for x in ['complete', 'pulled', 'downloaded', 'exists']):
                                    if layer_id in dynamic_progress:
                                        del dynamic_progress[layer_id]
                                else:
                                    # Not complete, update progress
                                    dynamic_progress[layer_id] = line[match.start(2):].strip()
                                
                                total_layers_count = len(dynamic_progress)
                                if total_layers_count > 0:
                                    active_items = [f"{k[:8]}: {v}" for k, v in list(dynamic_progress.items())[:3]]
                            
                            # 聚合分层进度摘要（每3秒输出一次到日志，规避网络下载中长时间无日志造成的卡死焦虑）
                            now_t = time.time()
                            if now_t - last_progress_log_time >= 3.0 and active_items:
                                summary_str = " | ".join(active_items)
                                if total_layers_count > 3:
                                    summary_str += f" (以及其他 {total_layers_count - 3} 个分层)"
                                self.log_append(f"  ⚡ [分层传输] {summary_str}")
                                last_progress_log_time = now_t

                            continue
                        
                        if any(x in line for x in ['Pulling fs layer', 'Already exists', 'Pull complete', 'Download complete', 'Digest:', 'Status: Downloaded newer image', 'Status: Image is up to date']):
                            continue
                            
                        if capture_tail is not None:
                            capture_tail.append(line)
                            if len(capture_tail) > 80:
                                del capture_tail[:-80]

                        self.log_append(line)
                except OSError:
                    buffer += utf8_decoder.decode(b"", final=True)
                    break

            trailing = buffer.strip()
            if trailing:
                if capture_tail is not None:
                    capture_tail.append(trailing)
                    if len(capture_tail) > 80:
                        del capture_tail[:-80]
                self.log_append(trailing)
                    
            if process:
                process.wait()
                if process.returncode != 0:
                    prefix = "[ERROR]" if log_failure_as_error else "[WARN]"
                    self.log_append(f"{prefix} ⚠️ 命令执行退出异常，退出码: {process.returncode}")
                    return False
            return True
        except Exception as e:
            prefix = "[ERROR]" if log_failure_as_error else "[WARN]"
            self.log_append(f"{prefix} ❌ 执行异常: {str(e)}")
            if capture_tail is not None:
                capture_tail.append(str(e))
            if process and process.poll() is None:
                try:
                    process.kill()
                    process.wait()
                except Exception:
                    pass
            return False
        finally:
            # 无论成功、失败或发生未捕获异常，始终安全关闭 master fd 并重置动态进度
            try:
                os.close(master)
            except OSError:
                pass
            with progress_lock:
                dynamic_progress.clear()

    def verify_token(self, provided_token, purpose='control'):
        if not provided_token or len(provided_token) > 128:
            return False
        try:
            path = STATUS_TOKEN_FILE if purpose == 'status' else TOKEN_FILE
            result = subprocess.run(["docker", "exec", get_web_container(), "cat", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=5)
            if result.returncode == 0:
                record = json.loads(result.stdout)
                if not isinstance(record, dict) or record.get('purpose') != purpose:
                    return False
                now_ts = time.time()
                provided_bytes = provided_token.encode('utf-8')
                candidates = []
                if purpose == 'status' and isinstance(record.get('tokens'), list):
                    for item in record.get('tokens'):
                        if isinstance(item, dict):
                            candidates.append((item.get('token', ''), item.get('expires_at')))
                if record.get('token') and record.get('expires_at') is not None:
                    candidates.append((record.get('token', ''), record.get('expires_at')))
                for valid_token, exp_raw in candidates:
                    if not isinstance(valid_token, str) or len(valid_token) < 32:
                        continue
                    try:
                        if now_ts >= float(exp_raw):
                            continue
                    except (TypeError, ValueError):
                        continue
                    if hmac.compare_digest(provided_bytes, valid_token.encode('utf-8')):
                        return True
                return False
            else:
                print(f"[WARN] Failed to read token file: {result.stderr.strip()}", file=sys.stderr)
        except Exception as e:
            print(f"[ERROR] Exception during verify_token: {str(e)}", file=sys.stderr)
        return False

if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), PollingHandler)
    print(f"Update server started on port {PORT}...")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()
