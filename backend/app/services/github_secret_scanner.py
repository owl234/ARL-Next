import hashlib
import ipaddress
import os
import re
from typing import Any, Dict, List, Set, Tuple
from urllib.parse import urlsplit

from app.utils import get_logger

logger = get_logger()

RISK_HIGH = "high"
RISK_MEDIUM = "medium"
RISK_LOW = "low"
RISK_RANK = {RISK_HIGH: 3, RISK_MEDIUM: 2, RISK_LOW: 1}
VALID_RISK_LEVELS = {RISK_HIGH, RISK_MEDIUM, RISK_LOW}
VALID_PUSH_MIN_RISKS = {"all", RISK_MEDIUM, RISK_HIGH}

# Rule severity classification aligned with WIH rules + GitHub-specific secret patterns
HIGH_SEVERITY_RULES: Set[str] = {
    "Aliyun_AK_ID",
    "QCloud_AK_ID",
    "JDCloud_AK_ID",
    "AWS_AK_ID",
    "VolcanoEngine_AK_ID",
    "Kingsoft_AK_ID",
    "GCP_AK_ID",
    "qcloud_api_gateway_appkey",
    "github_token",
    "gitlab_v2_token",
    "grafana_api_key",
    "grafana_cloud_api_token",
    "grafana_service_account_token",
    "private_key",
    "private_key_header",
    "db_dsn_cred",
    "wechat_webhookurl",
    "dingtalk_webhookurl",
    "feishu_webhookurl",
    "slack_webhookurl",
    "openai_api_key",
}

MEDIUM_SEVERITY_RULES: Set[str] = {
    "secret_key",
    "password",
    "secret_assignment",
    "app_key",
    "jwt_token",
    "bearer_token",
    "basic_token",
    "auth_token",
    "wechat_appid",
    "wechat_corpid",
    "internal_ip_endpoint",
    "sensitive_config_file",
}

SENSITIVE_CONFIG_PATH_MARKERS = (
    ".env",
    "kubeconfig",
    "docker-compose",
    "id_rsa",
    "id_ed25519",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".git-credentials",
    "credentials",
    "secrets.",
    "application.yml",
    "application.yaml",
    "application.properties",
    "application-prod",
    "settings.xml",
    "terraform.tfvars",
    ".tfvars",
    ".ovpn",
    ".pem",
    ".ppk",
)

SENSITIVE_CONFIG_EXTS = (
    ".env",
    ".yml",
    ".yaml",
    ".properties",
    ".conf",
    ".config",
    ".ini",
    ".cfg",
    ".tf",
    ".tfvars",
    ".toml",
    ".xml",
    ".pem",
    ".key",
    ".ovpn",
)

PLACEHOLDER_SUBSTRINGS = (
    "example",
    "sample",
    "placeholder",
    "changeme",
    "change_me",
    "change-me",
    "your_",
    "your-",
    "<your",
    "dummy",
    "fake_",
    "mock_",
    "test_key",
    "test_secret",
    "test_pass",
    "demo_",
    "replace_me",
    "replace-me",
    "insert_",
    "todo",
    "fixme",
    "redacted",
    "xxxxxx",
    "******",
)

PLACEHOLDER_EXACT: Set[str] = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "secret_key",
    "token",
    "apikey",
    "api_key",
    "access_key",
    "admin",
    "root",
    "test",
    "demo",
    "default",
    "null",
    "none",
    "nil",
    "undefined",
    "true",
    "false",
    "empty",
    "1234",
    "12345",
    "123456",
    "12345678",
    "123456789",
    "abcdef",
    "qwerty",
    "string",
    "value",
}

_TEMPLATE_VAR_RE = re.compile(
    r"(?:\$\{[^}\s]+|\{\{[^}\s]+|<[^>\s]{1,40}>|%\([^)]+\)s|\$[A-Z_][A-Z0-9_]{2,}|"
    r"os\.environ|os\.getenv|process\.env|System\.getenv|env\()",
    re.IGNORECASE,
)

# Supplementary GitHub-specific patterns complementing WIH rules
_PRIVATE_KEY_HEADER_RE = re.compile(
    r"-----\s*BEGIN\s+(?:RSA |DSA |EC |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY\s*-----"
)
_DB_DSN_CRED_RE = re.compile(
    r"(?:jdbc:[a-z0-9:]+://|mongodb(?:\+srv)?://|rediss?://|mysql://|postgres(?:ql)?://|amqp://)"
    r"([^/\s'\"<>:@]{1,64}):([^@\s'\"<>]{3,128})@([^\s'\"<>]{3,160})",
    re.IGNORECASE,
)
_OPENAI_KEY_RE = re.compile(r"\bsk-(?:proj-|live-)?[A-Za-z0-9_-]{24,120}\b")
_FALLBACK_CLOUD_PATTERNS = [
    ("Aliyun_AK_ID", re.compile(r"\bLTAI[A-Za-z\d]{12,30}\b")),
    ("QCloud_AK_ID", re.compile(r"\bAKID[A-Za-z\d]{13,40}\b")),
    ("AWS_AK_ID", re.compile(r"\b(?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{30,255}\b")),
    ("gitlab_v2_token", re.compile(r"\bglpat-[A-Za-z0-9\-=_]{20,40}\b")),
    ("dingtalk_webhookurl", re.compile(r"\bhttps://oapi\.dingtalk\.com/robot/send\?access_token=[a-z0-9]{32,80}\b")),
    ("feishu_webhookurl", re.compile(r"\bhttps://open\.feishu\.cn/open-apis/bot/v2/hook/[a-z0-9\-]{20,60}\b")),
    ("wechat_webhookurl", re.compile(r"\bhttps://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[a-zA-Z0-9\-]{20,60}\b")),
    ("slack_webhookurl", re.compile(r"\bhttps://hooks\.slack\.com/services/[A-Za-z0-9\-_]{6,16}/[A-Za-z0-9\-_]{6,16}/[A-Za-z0-9\-_]{15,32}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_/+\-]{10,}={0,2}\.[A-Za-z0-9_/+\-]{15,}={0,2}\.[A-Za-z0-9_/+\-]{10,}={0,2}\b")),
]
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|db_pass|db_password|redis_password|mysql_password|"
    r"secret|secret_key|app_secret|client_secret|access_secret|access_key_secret|"
    r"api_key|apikey|access_token|auth_token|private_key)\b\s*[:=]\s*['\"]?([^\s'\"`#;,)}\]]{4,128})['\"]?"
)
_INTERNAL_IP_ENDPOINT_RE = re.compile(
    r"(?:https?://)?\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3})(?::\d{1,5})?\b"
)

# Asset extraction regexes (domains, URLs, IPv4)
_URL_EXTRACT_RE = re.compile(r"https?://[A-Za-z0-9.\-_:\[\]]+(?:/[^\s'\"<>`)\]}]*)?", re.IGNORECASE)
_DOMAIN_EXTRACT_RE = re.compile(
    r"\b(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)+"
    r"(?:com|cn|org|net|edu|gov|io|co|cc|me|top|xyz|vip|ltd|site|tech|online|store|pro|club|app|dev|cloud|ai|tv|hk|tw|jp|uk|us|de|fr|info|biz|xin|work|internal|local|corp)\b",
    re.IGNORECASE,
)
_IPV4_EXTRACT_RE = re.compile(r"(?<![.\dA-Za-z])(\d{1,3}(?:\.\d{1,3}){3})(?![.\dA-Za-z])")

_NOISE_DOMAINS: Set[str] = {
    "example.com", "example.org", "example.net", "localhost",
    "w3.org", "www.w3.org", "schema.org", "github.com", "gist.github.com",
    "raw.githubusercontent.com", "api.github.com", "gitlab.com",
    "google.com", "googleapis.com", "gstatic.com", "baidu.com", "qq.com",
    "taobao.com", "alipay.com", "jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com",
    "apache.org", "mozilla.org", "maven.org", "springframework.org", "npmjs.org",
    "pypi.org", "docker.io", "hub.docker.com", "sentry.io", "cloudflare.com",
    "microsoft.com", "apple.com", "oracle.com", "redhat.com", "ubuntu.com",
    "debian.org", "python.org", "golang.org", "nodejs.org", "reactjs.org",
    "vuejs.org", "antdv.com", "stackoverflow.com", "ietf.org", "rfc-editor.org",
}

_NON_DOMAIN_FILE_EXTS = {
    ".js", ".ts", ".jsx", ".tsx", ".vue", ".py", ".go", ".java", ".jsp", ".php",
    ".rb", ".rs", ".cs", ".cpp", ".c", ".h", ".sh", ".bat", ".sql", ".json",
    ".yml", ".yaml", ".xml", ".toml", ".ini", ".cfg", ".conf", ".config", ".env",
    ".md", ".txt", ".csv", ".log", ".html", ".htm", ".css", ".scss", ".less",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2", ".map",
    ".pem", ".key", ".crt", ".ppk", ".tf", ".tfvars", ".lock", ".min",
}

_WIH_ENGINE_LOADED = False
_WIH_ENGINE = None


def _get_wih_engine():
    global _WIH_ENGINE_LOADED, _WIH_ENGINE
    if _WIH_ENGINE_LOADED:
        return _WIH_ENGINE
    _WIH_ENGINE_LOADED = True
    try:
        from app.services.wih.rule_engine import WihRuleEngine
        basedir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        rule_path = os.path.join(basedir, "dicts", "wih_rules.yml")
        if os.path.exists(rule_path):
            _WIH_ENGINE = WihRuleEngine(rule_path)
    except Exception as exc:
        logger.debug("WIH rule engine unavailable for github secret scanner, using built-in rules: %s", exc)
        _WIH_ENGINE = None
    return _WIH_ENGINE


def is_placeholder_secret(value: str) -> bool:
    """Return True if a candidate secret looks like a template variable, dummy, or example."""
    raw = (value or "").strip().strip("'\"`")
    if not raw or len(raw) < 4:
        return True
    if _TEMPLATE_VAR_RE.search(raw):
        return True
    lower = raw.lower()
    if lower in PLACEHOLDER_EXACT:
        return True
    if any(marker in lower for marker in PLACEHOLDER_SUBSTRINGS):
        return True
    # Uniform repeated characters like "xxxx", "000000", "******"
    if len(set(lower)) <= 2:
        return True
    # Pure punctuation or simple path without credential entropy
    if re.fullmatch(r"[/._\-:*#]+", raw):
        return True
    return False


def mask_secret_value(raw_value: str) -> str:
    """Mask sensitive credential values while retaining enough structure for triage."""
    text = (raw_value or "").strip()
    if not text:
        return ""
    if "PRIVATE KEY" in text.upper():
        first_line = text.splitlines()[0].strip()
        return f"{first_line} [REDACTED]"

    dsn_match = _DB_DSN_CRED_RE.search(text)
    if dsn_match:
        user_part, pass_part, host_part = dsn_match.group(1), dsn_match.group(2), dsn_match.group(3)
        prefix = text[:dsn_match.start(1)]
        return f"{prefix}{user_part}:****@{host_part}"

    # Webhook URL query/path token masking
    if text.lower().startswith(("http://", "https://")) and any(
        h in text.lower() for h in ("dingtalk.com", "feishu.cn", "weixin.qq.com", "hooks.slack.com")
    ):
        if len(text) > 36:
            return f"{text[:32]}****{text[-4:]}"
        return f"{text[:16]}****"

    # key=value / key: value
    kv_match = re.match(r"^([A-Za-z0-9_.\-\"'\[\]]+\s*[:=]\s*['\"]?)([^\s'\"]+)(['\"]?)$", text)
    if kv_match:
        k_part, v_part, quote_end = kv_match.group(1), kv_match.group(2), kv_match.group(3)
        if len(v_part) <= 6:
            masked_v = "****"
        elif len(v_part) <= 10:
            masked_v = f"{v_part[:2]}****{v_part[-2:]}"
        else:
            masked_v = f"{v_part[:4]}****{v_part[-4:]}"
        return f"{k_part}{masked_v}{quote_end}"

    if len(text) <= 6:
        return "****"
    if len(text) <= 11:
        return f"{text[:2]}****{text[-2:]}"
    return f"{text[:4]}****{text[-4:]}"


def mask_text_secrets(text: str, raw_secrets: List[str]) -> str:
    """Mask occurrences of detected plaintext secrets inside an alert preview snippet."""
    if not text or not raw_secrets:
        return text or ""
    masked = text
    for secret in sorted({s for s in raw_secrets if s and len(s) >= 6}, key=len, reverse=True):
        masked = masked.replace(secret, mask_secret_value(secret))
    return masked


def is_sensitive_config_path(path: str) -> bool:
    p = (path or "").strip().lower()
    if not p:
        return False
    base = p.rsplit("/", 1)[-1]
    if any(marker in p for marker in SENSITIVE_CONFIG_PATH_MARKERS):
        return True
    return any(base.endswith(ext) for ext in SENSITIVE_CONFIG_EXTS)


def extract_assets_from_code(content: str, limit: int = 30) -> Dict[str, List[str]]:
    """Extract candidate domains, HTTP(S) URLs, and IPv4 endpoints from leaked code."""
    if not content:
        return {"domains": [], "urls": [], "ips": []}

    domains: List[str] = []
    urls: List[str] = []
    ips: List[str] = []
    seen_domains: Set[str] = set()
    seen_urls: Set[str] = set()
    seen_ips: Set[str] = set()

    def _is_noise_domain(host: str) -> bool:
        h = host.lower().strip(".")
        if not h or "." not in h or len(h) > 253:
            return True
        if h in _NOISE_DOMAINS:
            return True
        if any(h.endswith("." + nd) for nd in _NOISE_DOMAINS):
            return True
        if any(h.endswith(ext) for ext in _NON_DOMAIN_FILE_EXTS):
            return True
        return False

    for m in _URL_EXTRACT_RE.finditer(content):
        raw_url = m.group(0).rstrip(".,;:)'\"`]>}")
        try:
            parsed = urlsplit(raw_url)
            host = (parsed.hostname or "").lower()
        except Exception:
            continue
        if not host:
            continue
        is_ip = False
        try:
            ip_obj = ipaddress.ip_address(host)
            is_ip = True
            if ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_multicast:
                continue
        except ValueError:
            if _is_noise_domain(host):
                continue

        if raw_url not in seen_urls and len(urls) < limit:
            seen_urls.add(raw_url)
            urls.append(raw_url)
        if not is_ip and host not in seen_domains and len(domains) < limit:
            seen_domains.add(host)
            domains.append(host)
        if is_ip and host not in seen_ips and len(ips) < limit:
            seen_ips.add(host)
            ips.append(host)

    for m in _DOMAIN_EXTRACT_RE.finditer(content):
        dom = m.group(0).lower().strip(".")
        if _is_noise_domain(dom):
            continue
        if dom not in seen_domains and len(domains) < limit:
            seen_domains.add(dom)
            domains.append(dom)

    for m in _IPV4_EXTRACT_RE.finditer(content):
        ip_str = m.group(1)
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_multicast or ip_str == "255.255.255.255":
            continue
        if ip_str not in seen_ips and len(ips) < limit:
            seen_ips.add(ip_str)
            ips.append(ip_str)

    return {"domains": domains, "urls": urls, "ips": ips}


def meets_push_threshold(risk_level: str, push_min_risk: str = "all") -> bool:
    """Return True if a finding's risk level satisfies the policy's push threshold."""
    threshold = (push_min_risk or "all").strip().lower()
    if threshold not in VALID_PUSH_MIN_RISKS or threshold == "all":
        return True
    finding_rank = RISK_RANK.get((risk_level or RISK_LOW).strip().lower(), 1)
    min_rank = RISK_RANK.get(threshold, 1)
    return finding_rank >= min_rank


def scan_github_content(content: str, path: str = "", keyword: str = "") -> Dict[str, Any]:
    """
    Scan leaked file content using WIH rules + GitHub-specific secret patterns,
    filter placeholders, assign risk_level (high/medium/low), produce masked previews,
    and extract candidate domains/URLs/IPs.
    """
    text = content or ""
    matched_rules: List[str] = []
    secret_previews: List[Dict[str, str]] = []
    raw_secrets: List[str] = []
    secret_sigs: List[str] = []
    seen_rule_vals: Set[Tuple[str, str]] = set()
    highest_rank = RISK_RANK[RISK_LOW]
    config_file = is_sensitive_config_path(path)

    def _record(rule_id: str, raw_val: str, severity: str):
        nonlocal highest_rank
        val_clean = (raw_val or "").strip()
        if not val_clean:
            return
        dedup_key = (rule_id, val_clean)
        if dedup_key in seen_rule_vals:
            return
        seen_rule_vals.add(dedup_key)

        if rule_id not in matched_rules:
            matched_rules.append(rule_id)
        rank = RISK_RANK.get(severity, 1)
        if rank > highest_rank:
            highest_rank = rank
        raw_secrets.append(val_clean)
        sig = hashlib.sha1(f"{rule_id}:{val_clean}".encode("utf-8", errors="ignore")).hexdigest()[:12]
        if sig not in secret_sigs:
            secret_sigs.append(sig)
        if len(secret_previews) < 10:
            secret_previews.append({
                "rule": rule_id,
                "severity": severity,
                "masked": mask_secret_value(val_clean),
            })

    # 1. Reuse WIH Rule Engine (skip generic domain/id_card rules for secret scoring)
    wih_engine = _get_wih_engine()
    if wih_engine is not None and text:
        try:
            wih_hits = wih_engine.extract_from_text(text)
        except Exception:
            wih_hits = []
        for rule_id, hit_val in wih_hits:
            if rule_id in ("domain", "ip", "path", "api_endpoint", "domain_url", "ip_url", "email", "phone", "id_card"):
                continue
            cleaned_val = str(hit_val or "").strip().strip("'\"")
            if rule_id not in ("private_key",) and is_placeholder_secret(cleaned_val):
                continue
            if rule_id in HIGH_SEVERITY_RULES:
                sev = RISK_HIGH
            elif rule_id in MEDIUM_SEVERITY_RULES:
                sev = RISK_HIGH if (rule_id in ("password", "secret_key") and config_file) else RISK_MEDIUM
            else:
                sev = RISK_MEDIUM
            _record(rule_id, cleaned_val, sev)

    # 2. Always run supplementary GitHub high-value patterns (covers environments without YAML / partial blocks)
    if text:
        for m in _PRIVATE_KEY_HEADER_RE.finditer(text):
            _record("private_key_header", m.group(0), RISK_HIGH)

        for m in _DB_DSN_CRED_RE.finditer(text):
            pwd_val = m.group(2)
            if not is_placeholder_secret(pwd_val):
                _record("db_dsn_cred", m.group(0), RISK_HIGH)

        for m in _OPENAI_KEY_RE.finditer(text):
            if not is_placeholder_secret(m.group(0)):
                _record("openai_api_key", m.group(0), RISK_HIGH)

        for rule_id, pattern in _FALLBACK_CLOUD_PATTERNS:
            for m in pattern.finditer(text):
                val = m.group(0)
                if is_placeholder_secret(val):
                    continue
                sev = RISK_HIGH if rule_id in HIGH_SEVERITY_RULES else RISK_MEDIUM
                _record(rule_id, val, sev)

        for m in _SECRET_ASSIGN_RE.finditer(text):
            key_name, val_part = m.group(1), m.group(2)
            if is_placeholder_secret(val_part):
                continue
            # Promote non-trivial credentials inside sensitive config files to high
            has_mixed = any(c.isdigit() for c in val_part) and any(c.isalpha() for c in val_part)
            sev = RISK_HIGH if (config_file and len(val_part) >= 8 and has_mixed) else RISK_MEDIUM
            _record("secret_assignment", f"{key_name}={val_part}", sev)

        # Internal IP endpoints signal internal architecture exposure (medium)
        internal_match = _INTERNAL_IP_ENDPOINT_RE.search(text)
        if internal_match:
            if "internal_ip_endpoint" not in matched_rules:
                matched_rules.append("internal_ip_endpoint")
            if RISK_RANK[RISK_MEDIUM] > highest_rank:
                highest_rank = RISK_RANK[RISK_MEDIUM]

    if config_file and any(
        marker in (path or "").lower()
        for marker in (".env", "kubeconfig", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", ".git-credentials", ".tfvars", ".ovpn")
    ):
        if "sensitive_config_file" not in matched_rules:
            matched_rules.append("sensitive_config_file")
        if RISK_RANK[RISK_MEDIUM] > highest_rank:
            highest_rank = RISK_RANK[RISK_MEDIUM]

    rank_to_level = {3: RISK_HIGH, 2: RISK_MEDIUM, 1: RISK_LOW}
    risk_level = rank_to_level.get(highest_rank, RISK_LOW)
    extracted_assets = extract_assets_from_code(text)

    return {
        "risk_level": risk_level,
        "matched_rules": matched_rules,
        "secret_previews": secret_previews,
        "secret_sigs": sorted(secret_sigs),
        "raw_secrets": raw_secrets,
        "extracted_assets": extracted_assets,
    }
