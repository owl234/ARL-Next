import re
import time
from urllib.parse import urlparse

from app import utils
from app.services.dns_query import DNSQueryBase

ZEROZONE_DATA_API_URL = "https://0.zone/api/data/"
MAX_PAGE_SIZE = 100
MAX_API_PAGE = 100
_SAN_DNS_RE = re.compile(r"DNS:([A-Za-z0-9*._-]+)", re.IGNORECASE)


def mask_zerozone_key(api_key):
    """对 0.zone API Key 做脱敏展示，避免在日志或报错中泄露明文凭据。"""
    raw = str(api_key or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "****"
    return f"{raw[:4]}****{raw[-4:]}"


def _sanitize_error(message, api_key):
    text = str(message or "")
    raw = str(api_key or "").strip()
    if raw and raw in text:
        text = text.replace(raw, mask_zerozone_key(raw))
    return text


def _coerce_bool(val, default=True):
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return bool(val)
    text = str(val).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _coerce_int(val, default, min_val, max_val):
    try:
        num = int(val)
    except (TypeError, ValueError):
        num = default
    return max(min_val, min(max_val, num))


def _coerce_total(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _extract_host(raw_value):
    text = str(raw_value or "").strip().lower()
    if not text:
        return ""

    host = ""
    if "://" in text:
        try:
            host = (urlparse(text).hostname or "").strip().lower()
        except Exception:
            host = ""
    else:
        # 兼容裸 host:port/path 或 *.example.com 形式
        first_part = text.split("/", 1)[0].strip()
        if first_part.startswith("["):
            return ""
        host = first_part.split(":", 1)[0].strip()

    while host.startswith("*."):
        host = host[2:]
    return host.strip(".")


def _extract_san_domains(ssl_info):
    if not isinstance(ssl_info, dict):
        return []
    found = []
    subject_cn = ssl_info.get("subject_cn")
    if subject_cn:
        found.append(str(subject_cn))
    detail = ssl_info.get("detail")
    if isinstance(detail, str) and detail:
        for match in _SAN_DNS_RE.findall(detail):
            found.append(match)
    return found


def _extract_quota_map(payload):
    counts = payload.get("today_api_search_count")
    if not isinstance(counts, dict):
        return {}
    return {str(k): str(v) for k, v in counts.items() if v is not None}


def probe_zerozone_key(api_key, timeout=(10.1, 20.1)):
    """
    轻量探测 0.zone API Key 连通性与今日配额（固定 pagesize=1，仅消耗 1 次 domain 额度）。
    """
    key = str(api_key or "").strip()
    if not key:
        return {
            "ok": False,
            "message": "请先填写零零信安（0.zone）API Key",
            "quota": {},
        }

    payload = {
        "query": "url=$.0.zone",
        "query_type": "domain",
        "page": 1,
        "pagesize": 1,
        "zone_key_id": key,
    }
    try:
        conn = utils.http_req(
            ZEROZONE_DATA_API_URL,
            method="post",
            json=payload,
            proxy_domain="intel",
            timeout=timeout,
        )
    except Exception as exc:
        return {
            "ok": False,
            "message": f"请求零零信安 API 失败: {_sanitize_error(exc, key)}",
            "quota": {},
        }

    if conn.status_code != 200:
        return {
            "ok": False,
            "message": f"零零信安 API 返回异常状态码: HTTP {conn.status_code}",
            "quota": {},
        }

    try:
        data = conn.json()
    except Exception as exc:
        return {
            "ok": False,
            "message": f"零零信安 API 响应解析失败: {_sanitize_error(exc, key)}",
            "quota": {},
        }

    if not isinstance(data, dict):
        return {
            "ok": False,
            "message": "零零信安 API 响应格式异常",
            "quota": {},
        }

    quota = _extract_quota_map(data)
    if data.get("code") != 0:
        err_msg = _sanitize_error(data.get("message") or "API Key 校验未通过", key)
        return {
            "ok": False,
            "message": err_msg,
            "quota": quota,
        }

    return {
        "ok": True,
        "message": "连接成功",
        "quota": {
            "domain": quota.get("domain", ""),
            "site": quota.get("site", ""),
        },
        "today_api_search_count": quota,
    }


class Query(DNSQueryBase):
    """零零信安（0.zone）被动子域名信息收集插件（支持 domain + site 双源融合）。"""

    def __init__(self):
        super(Query, self).__init__()
        self.source_name = "zerozone"
        self.api_url = ZEROZONE_DATA_API_URL
        self.api_key = None
        self.page_size = MAX_PAGE_SIZE
        self.max_page = 3
        self.enable_site = True
        self.request_interval = 0.3

    def init_key(self, api_key=None, page_size=100, max_page=3, enable_site=True, **kwargs):
        self.api_key = str(api_key or "").strip()
        self.page_size = _coerce_int(page_size, MAX_PAGE_SIZE, 1, MAX_PAGE_SIZE)
        self.max_page = _coerce_int(max_page, 3, 1, MAX_API_PAGE)
        self.enable_site = _coerce_bool(enable_site, default=True)

    def _query_pages(self, query_type, query_expr):
        for curr_page in range(1, self.max_page + 1):
            if curr_page > 1 and self.request_interval > 0:
                time.sleep(self.request_interval)

            payload = {
                "query": query_expr,
                "query_type": query_type,
                "page": curr_page,
                "pagesize": self.page_size,
                "zone_key_id": self.api_key,
            }
            self.logger.debug(
                "zerozone query_type=%s page=%s/%s page_size=%s query=%s",
                query_type,
                curr_page,
                self.max_page,
                self.page_size,
                query_expr,
            )

            try:
                conn = utils.http_req(
                    self.api_url,
                    method="post",
                    json=payload,
                    proxy_domain="intel",
                    timeout=(15.1, 30.1),
                )
            except Exception as exc:
                self.logger.warning(
                    "zerozone %s request error on page %s: %s",
                    query_type,
                    curr_page,
                    _sanitize_error(exc, self.api_key),
                )
                break

            if conn.status_code != 200:
                self.logger.warning(
                    "zerozone %s http status %s on page %s",
                    query_type,
                    conn.status_code,
                    curr_page,
                )
                break

            try:
                data = conn.json()
            except Exception as exc:
                self.logger.warning(
                    "zerozone %s invalid json on page %s: %s",
                    query_type,
                    curr_page,
                    _sanitize_error(exc, self.api_key),
                )
                break

            if not isinstance(data, dict):
                self.logger.warning("zerozone %s unexpected response payload", query_type)
                break

            if data.get("code") != 0:
                err_msg = _sanitize_error(data.get("message") or "unknown error", self.api_key)
                self.logger.warning(
                    "zerozone %s stopped on page %s: code=%s msg=%s",
                    query_type,
                    curr_page,
                    data.get("code"),
                    err_msg,
                )
                break

            items = data.get("data")
            if not isinstance(items, list) or not items:
                break

            yield items

            total = _coerce_total(data.get("total"))
            if len(items) < self.page_size:
                break
            if total is not None and curr_page * self.page_size >= total:
                break

    def sub_domains(self, target):
        base_target = _extract_host(target)
        if not self.api_key or not base_target:
            return []

        suffix = f".{base_target}"
        candidates = set()

        def _collect(raw_value):
            host = _extract_host(raw_value)
            if host and host.endswith(suffix):
                candidates.add(host)

        # 1. 主源：domain 模块按后缀精确匹配，避免 url=$target 误命中非点分边界域名
        domain_query = f"url=$.{base_target}"
        for items in self._query_pages("domain", domain_query):
            for item in items:
                if not isinstance(item, dict):
                    continue
                _collect(item.get("url"))
                _collect(item.get("domain"))

        # 2. 补充源：site 模块提取 URL Host、hostname 及 TLS 证书 SAN 中的子域名
        if self.enable_site:
            site_query = f"url=={base_target}"
            for items in self._query_pages("site", site_query):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    _collect(item.get("url"))
                    _collect(item.get("redirect_url"))
                    _collect(item.get("hostname"))
                    _collect(item.get("ssl_hostname"))
                    for san_domain in _extract_san_domains(item.get("ssl_info")):
                        _collect(san_domain)

        return sorted(candidates)
