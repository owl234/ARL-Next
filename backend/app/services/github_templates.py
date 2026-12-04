import re
from typing import Any, Dict, List, Optional, Tuple

from app.services.githubSearch import validate_github_code_query

QUERY_MODE_RAW = "raw"
QUERY_MODE_TEMPLATE = "template"
VALID_QUERY_MODES = {QUERY_MODE_RAW, QUERY_MODE_TEMPLATE}

# Pentest-oriented GitHub leak intent templates.
# Each template compiles into REST-compliant /search/code sub-queries (no OR / parentheses).
GITHUB_INTENT_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "creds",
        "label": "通用账号密码",
        "label_en": "Credentials & passwords",
        "description": "检索配置文件与代码中伴随目标出现的明文密码与密钥赋值",
        "patterns": ["password", "secret"],
    },
    {
        "id": "cloud_aksk",
        "label": "云厂商 AKSK",
        "label_en": "Cloud AK/SK keys",
        "description": "定向发现阿里云(LTAI)、AWS(AKIA)、腾讯云等云凭据与 AccessKey",
        "patterns": ["LTAI", "AKIA", "access_key"],
    },
    {
        "id": "db_dsn",
        "label": "数据库与缓存 DSN",
        "label_en": "Database & cache DSNs",
        "description": "检索 JDBC、MongoDB、Redis、MySQL/PostgreSQL 连接串与凭据",
        "patterns": ["jdbc", "mongodb", "redis"],
    },
    {
        "id": "sensitive_files",
        "label": "高危配置文件",
        "label_en": "Sensitive config files",
        "description": "定向检索 .env、docker-compose、tfvars、kubeconfig、.npmrc 等敏感载体",
        "patterns": [
            "filename:.env",
            "filename:docker-compose",
            "extension:tfvars",
            "filename:kubeconfig",
            "filename:.npmrc",
        ],
    },
    {
        "id": "api_internal",
        "label": "内网接口与文档",
        "label_en": "Internal APIs & docs",
        "description": "发现 Postman 集合、Swagger 文档与含 Authorization 头部的测试脚本",
        "patterns": ["filename:postman", "swagger", "Authorization"],
    },
]

INTENT_TEMPLATE_MAP: Dict[str, Dict[str, Any]] = {
    tpl["id"]: tpl for tpl in GITHUB_INTENT_TEMPLATES
}

_QUALIFIER_PREFIX_RE = re.compile(r"^-?(?:org|repo|user|path|filename|language|extension|in):", re.IGNORECASE)


def list_intent_templates() -> List[Dict[str, Any]]:
    """Return serializable metadata for all built-in leak intent templates."""
    return [
        {
            "id": tpl["id"],
            "label": tpl["label"],
            "label_en": tpl["label_en"],
            "description": tpl["description"],
            "subquery_count": len(tpl["patterns"]),
            "patterns": list(tpl["patterns"]),
        }
        for tpl in GITHUB_INTENT_TEMPLATES
    ]


def normalize_target_expr(target_expr: str) -> str:
    """
    Normalize a user target input for template expansion:
    - Keeps explicit qualifiers (org:acme, repo:a/b) or already-quoted strings as-is.
    - Wraps bare single-token domains/identifiers (e.g. corp.example) in double quotes.
    """
    raw = (target_expr or "").strip()
    if not raw:
        return ""
    if '"' in raw or _QUALIFIER_PREFIX_RE.match(raw):
        return raw
    if " " not in raw:
        return f'"{raw}"'
    return raw


def parse_exclude_keywords(raw: Any) -> List[str]:
    """Parse user-configured exclusion paths/keywords into a clean deduplicated list."""
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        candidates = [str(x) for x in raw]
    else:
        candidates = re.split(r"[\r\n,;]+", str(raw))
    cleaned: List[str] = []
    seen = set()
    for item in candidates:
        val = item.strip()
        if not val or val in seen:
            continue
        seen.add(val)
        cleaned.append(val)
    return cleaned[:50]


def compile_github_queries(
    keyword: str = "",
    query_mode: str = QUERY_MODE_RAW,
    target_expr: str = "",
    intent_templates: Optional[List[str]] = None,
    skip_syntax_check: bool = False,
) -> Tuple[List[Dict[str, str]], str, str]:
    """
    Compile either raw keyword mode or target + intent-template pack into REST-compliant queries.

    Returns: (compiled_queries, display_keyword, error_message)
      compiled_queries: [{"query": "...", "intent": "creds" | ""}]
    """
    mode = (query_mode or QUERY_MODE_RAW).strip().lower()
    if mode not in VALID_QUERY_MODES:
        return [], "", f"不支持的检索模式: {query_mode}"

    if mode == QUERY_MODE_RAW:
        raw_kw = (keyword or "").strip()
        if not raw_kw:
            return [], "", "关键字不能为空"
        if not skip_syntax_check:
            ok, err = validate_github_code_query(raw_kw)
            if not ok:
                return [], "", err
        return [{"query": raw_kw, "intent": ""}], raw_kw, ""

    # Template pack mode
    norm_target = normalize_target_expr(target_expr)
    if not norm_target:
        return [], "", "目标表达式不能为空（请输入域名、关键词或 org:xxx）"

    raw_ids = intent_templates if isinstance(intent_templates, list) else []
    selected_ids: List[str] = []
    for tid in raw_ids:
        key = str(tid or "").strip()
        if key in INTENT_TEMPLATE_MAP and key not in selected_ids:
            selected_ids.append(key)

    if not selected_ids:
        return [], "", "模板组模式下请至少选择一个泄露意图模板"

    compiled: List[Dict[str, str]] = []
    seen_q = set()
    for tid in selected_ids:
        tpl = INTENT_TEMPLATE_MAP[tid]
        for pattern in tpl["patterns"]:
            sub_q = f"{norm_target} {pattern}".strip()
            if not skip_syntax_check:
                ok, err = validate_github_code_query(sub_q)
                if not ok:
                    return [], "", f"模板 [{tpl['label']}] 生成的查询不合法: {err}"
            if sub_q not in seen_q:
                seen_q.add(sub_q)
                compiled.append({"query": sub_q, "intent": tid})

    labels = "+".join(INTENT_TEMPLATE_MAP[tid]["label"] for tid in selected_ids)
    display_keyword = f"{norm_target} [{labels}]"
    return compiled, display_keyword, ""
