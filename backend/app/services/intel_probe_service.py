# -*- coding: utf-8 -*-
"""
情报凭据轻量连通性与反爬探测服务：
- 搜索引擎（360 搜索 / 必应搜索）反爬 Cookie 与匿名可用性探测
- 域名收集扩展插件（QUERY_PLUGIN）分层精准探活：
  * 优先使用免扣额度账号/配额接口（fofa / quake_360 / securitytrails / zoomeye）
  * 其余凭据源与免凭据公网源使用单次最小查询（固定 example.com、无翻页与长重试）
  * 统一显式走 intel 代理域并做凭据脱敏，避免密钥泄漏至响应或日志
"""

from __future__ import annotations

import base64
import concurrent.futures
import re
import time
from urllib.parse import quote, urljoin, urlparse

from pyquery import PyQuery as pq

from app import utils
from app.config import Config

PROBE_TIMEOUT = (5.1, 9.1)
PROBE_DOMAIN = "example.com"
# RFC 2606 保留无效域名：用于 crt.sh（避开 example.com 海量历史证书慢查询）与鹰图零命中探活
PROBE_EMPTY_DOMAIN = "nonexistent-arl-probe.invalid"

# 执行单次最小查询时会消耗平台查询额度/调用频次的凭据插件集合
QUOTA_CONSUMING_PLUGINS = frozenset({
    "zerozone",
    "hunter_qax",
    "virustotal",
    "chaos",
})

# 支持探测的内置域名查询插件白名单
SUPPORTED_QUERY_PLUGINS = frozenset({
    "fofa",
    "quake_360",
    "securitytrails",
    "zoomeye",
    "zerozone",
    "hunter_qax",
    "virustotal",
    "chaos",
    "alienvault",
    "anubis",
    "certspotter",
    "crtsh",
    "hackertarget",
    "rapiddns",
    "wayback",
})

_SECRET_QUERY_RE = re.compile(
    r"([?&](?:key|api[-_]?key|apikey|token|zone_key_id|quake_token)=)([^&\s]+)",
    re.IGNORECASE,
)

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_SO_ANTIBOT_MARKERS = (
    "安全验证",
    "请输入验证码",
    "访问异常",
    "验证中心",
    "antispider",
    "captcha",
    "qihu.com/check",
)

_BING_ANTIBOT_MARKERS = (
    "one last step",
    "please solve the challenge",
    "b_captcha",
    "turnstile",
    "captcha",
    "人机验证",
    "安全验证",
    "verify you are human",
)


def mask_secret(secret: str) -> str:
    raw = str(secret or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "****"
    return f"{raw[:4]}****{raw[-4:]}"


def sanitize_message(message, *secrets) -> str:
    """脱敏错误文案中的明文密钥、Cookie 与 URL 查询串敏感参数。"""
    text = str(message or "")
    for secret in secrets:
        raw = str(secret or "").strip()
        if raw and len(raw) >= 4 and raw in text:
            text = text.replace(raw, mask_secret(raw))
    text = _SECRET_QUERY_RE.sub(r"\1****", text)
    return text.strip()


def _elapsed_ms(start_ts: float) -> int:
    return max(0, int((time.monotonic() - start_ts) * 1000))


def _build_plugin_result(
    plugin: str,
    *,
    status: str,
    message: str,
    probe_mode: str,
    consumes_quota: bool,
    start_ts: float,
    quota_summary: str = "",
    detail: dict | None = None,
) -> dict:
    return {
        "plugin": plugin,
        "ok": status == "ok",
        "status": status,
        "probe_mode": probe_mode,
        "consumes_quota": consumes_quota,
        "latency_ms": _elapsed_ms(start_ts),
        "message": message,
        "quota_summary": quota_summary,
        "detail": detail or {},
    }


def _safe_json(resp):
    try:
        return resp.json(), None
    except Exception as exc:
        return None, exc


def _resolve_draft_plugin_config(plugin: str, config: dict | None) -> dict:
    if isinstance(config, dict):
        return config
    stored = (Config.QUERY_PLUGIN_CONFIG or {}).get(plugin)
    return stored if isinstance(stored, dict) else {}


def _normalize_fofa_origin_key(raw_url: str) -> tuple:
    parsed = urlparse(raw_url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    return (
        scheme,
        parsed.username or "",
        parsed.password or "",
        host,
        port,
        (parsed.path or "").rstrip("/"),
        parsed.params or "",
        parsed.query or "",
        parsed.fragment or "",
    )


def _probe_fofa(fofa_url: str | None, fofa_key: str | None, start_ts: float) -> dict:
    stored_url = str(getattr(Config, "FOFA_URL", "") or "").strip().rstrip("/") or "https://fofa.info"
    base_url = (fofa_url if fofa_url is not None else stored_url) or "https://fofa.info"
    base_url = str(base_url).strip().rstrip("/") or "https://fofa.info"

    is_custom_url = False
    if fofa_url is not None:
        try:
            is_custom_url = _normalize_fofa_origin_key(base_url) != _normalize_fofa_origin_key(stored_url)
        except ValueError:
            is_custom_url = base_url != stored_url

    if fofa_key is None and is_custom_url:
        return _build_plugin_result(
            "fofa",
            status="unconfigured",
            message="使用自定义 FOFA URL 探测时需显式提供 FOFA API Key",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    key = str(fofa_key if fofa_key is not None else getattr(Config, "FOFA_KEY", "") or "").strip()

    if not key:
        return _build_plugin_result(
            "fofa",
            status="unconfigured",
            message="未配置顶部 FOFA API Key",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    url = f"{base_url}/api/v1/info/my"
    try:
        parsed_fofa = urlparse(url)
    except ValueError:
        parsed_fofa = None
    if parsed_fofa is None or parsed_fofa.scheme not in ("http", "https") or not parsed_fofa.hostname:
        return _build_plugin_result(
            "fofa",
            status="unreachable",
            message="FOFA URL 格式非法，需以 http:// 或 https:// 开头",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )
    try:
        resp = utils.http_req(
            url,
            "get",
            params={"key": key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "fofa",
            status="unreachable",
            message=f"请求 FOFA 失败：{sanitize_message(exc, key)}",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "fofa",
            status="auth_error",
            message=f"FOFA 鉴权失败 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "fofa",
            status="rate_limited",
            message="FOFA 请求频率受限 (HTTP 429)",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "fofa",
            status="unreachable",
            message=f"FOFA 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "fofa",
            status="unreachable",
            message="FOFA 响应解析失败",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if data.get("error"):
        errmsg = sanitize_message(data.get("errmsg") or "API Key 校验未通过", key)
        lower_err = errmsg.lower()
        status = "rate_limited" if any(k in lower_err for k in ("limit", "频", "429", "次数", "quota")) else "auth_error"
        return _build_plugin_result(
            "fofa",
            status=status,
            message=errmsg,
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    quota_parts = []
    if data.get("vip_level") is not None:
        quota_parts.append(f"VIP {data.get('vip_level')}")
    if data.get("remain_api_query") is not None:
        quota_parts.append(f"API余量 {data.get('remain_api_query')}")
    elif data.get("fcoin") is not None:
        quota_parts.append(f"F币 {data.get('fcoin')}")

    return _build_plugin_result(
        "fofa",
        status="ok",
        message="FOFA 账号鉴权正常",
        probe_mode="account",
        consumes_quota=False,
        start_ts=start_ts,
        quota_summary=" · ".join(quota_parts),
        detail={
            "vip_level": data.get("vip_level"),
            "fcoin": data.get("fcoin"),
            "remain_api_query": data.get("remain_api_query"),
        },
    )


def _probe_quake(conf: dict, start_ts: float) -> dict:
    token = str(conf.get("quake_token") or "").strip()
    if not token:
        return _build_plugin_result(
            "quake_360",
            status="unconfigured",
            message="未配置 Quake Token",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            "https://quake.360.net/api/v3/user/info",
            "get",
            headers={"X-QuakeToken": token},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "quake_360",
            status="unreachable",
            message=f"请求 Quake 失败：{sanitize_message(exc, token)}",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "quake_360",
            status="auth_error",
            message=f"Quake Token 无效 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "quake_360",
            status="rate_limited",
            message="Quake 请求频率受限 (HTTP 429)",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "quake_360",
            status="unreachable",
            message=f"Quake 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "quake_360",
            status="unreachable",
            message="Quake 响应解析失败",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    code_str = str(data.get("code", "")).strip()
    if code_str != "0":
        msg = sanitize_message(data.get("message") or f"返回错误码 {code_str}", token)
        lower_msg = msg.lower()
        status = "rate_limited" if any(k in lower_msg for k in ("limit", "频", "积分不足", "credit", "429")) else "auth_error"
        return _build_plugin_result(
            "quake_360",
            status=status,
            message=msg,
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"code": data.get("code")},
        )

    user_data = data.get("data") if isinstance(data.get("data"), dict) else {}
    quota_parts = []
    if user_data.get("month_remaining_credit") is not None:
        quota_parts.append(f"月余 {user_data.get('month_remaining_credit')}")
    if user_data.get("credit") is not None:
        quota_parts.append(f"积分 {user_data.get('credit')}")
    elif user_data.get("persistent_credit") is not None:
        quota_parts.append(f"永久积分 {user_data.get('persistent_credit')}")

    return _build_plugin_result(
        "quake_360",
        status="ok",
        message="Quake Token 校验通过",
        probe_mode="account",
        consumes_quota=False,
        start_ts=start_ts,
        quota_summary=" · ".join(quota_parts),
        detail={
            "credit": user_data.get("credit"),
            "month_remaining_credit": user_data.get("month_remaining_credit"),
        },
    )


def _probe_securitytrails(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "securitytrails",
            status="unconfigured",
            message="未配置 SecurityTrails API Key",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            "https://api.securitytrails.com/v1/account/usage",
            "get",
            headers={"Accept": "application/json", "APIKEY": api_key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "securitytrails",
            status="unreachable",
            message=f"请求 SecurityTrails 失败：{sanitize_message(exc, api_key)}",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "securitytrails",
            status="auth_error",
            message=f"SecurityTrails API Key 无效 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "securitytrails",
            status="rate_limited",
            message="SecurityTrails 频率或月额度受限 (HTTP 429)",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "securitytrails",
            status="unreachable",
            message=f"SecurityTrails 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "securitytrails",
            status="unreachable",
            message="SecurityTrails 响应解析失败",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if data.get("message") and "current_monthly_usage" not in data:
        return _build_plugin_result(
            "securitytrails",
            status="auth_error",
            message=sanitize_message(data.get("message"), api_key),
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    used = data.get("current_monthly_usage")
    allowed = data.get("allowed_monthly_usage")
    quota_summary = f"本月 {used}/{allowed}" if used is not None and allowed is not None else ""
    if isinstance(used, int) and isinstance(allowed, int) and allowed > 0 and used >= allowed:
        return _build_plugin_result(
            "securitytrails",
            status="rate_limited",
            message=f"SecurityTrails 本月查询额度已耗尽 ({used}/{allowed})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            quota_summary=quota_summary,
            detail={"current_monthly_usage": used, "allowed_monthly_usage": allowed},
        )

    return _build_plugin_result(
        "securitytrails",
        status="ok",
        message="SecurityTrails API Key 有效",
        probe_mode="account",
        consumes_quota=False,
        start_ts=start_ts,
        quota_summary=quota_summary,
        detail={"current_monthly_usage": used, "allowed_monthly_usage": allowed},
    )


def _probe_zoomeye(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "zoomeye",
            status="unconfigured",
            message="未配置 ZoomEye API Key",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            "https://api.zoomeye.org/v2/userinfo",
            "post",
            headers={"API-KEY": api_key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "zoomeye",
            status="unreachable",
            message=f"请求 ZoomEye 失败：{sanitize_message(exc, api_key)}",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    data, err = _safe_json(resp)
    if resp.status_code in (401, 403):
        detail_msg = ""
        if isinstance(data, dict):
            detail_msg = sanitize_message(data.get("message") or data.get("error") or "", api_key)
        if detail_msg and ("another region" in detail_msg.lower() or "zoomeye.ai" in detail_msg.lower()):
            detail_msg = f"{detail_msg}（请核对 Key 是否有效，或确认是否属于国际版 api.zoomeye.ai 且需配置海外 INTEL 代理）"
        return _build_plugin_result(
            "zoomeye",
            status="auth_error",
            message=detail_msg or f"ZoomEye API Key 无效 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "zoomeye",
            status="rate_limited",
            message="ZoomEye 请求频率受限 (HTTP 429)",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "zoomeye",
            status="unreachable",
            message=f"ZoomEye 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "zoomeye",
            status="unreachable",
            message="ZoomEye 响应解析失败",
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
        )

    code = data.get("code")
    if (code is not None and code != 60000) or (data.get("error") and not data.get("data")):
        err_msg = sanitize_message(data.get("message") or data.get("error") or f"返回错误码 {code}", api_key)
        lower_err = err_msg.lower()
        status = "rate_limited" if any(k in lower_err for k in ("limit", "quota", "429", "频")) else "auth_error"
        return _build_plugin_result(
            "zoomeye",
            status=status,
            message=err_msg,
            probe_mode="account",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"code": code},
        )

    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    sub = payload.get("subscription") if isinstance(payload.get("subscription"), dict) else {}
    quota_info = payload.get("quota_info") if isinstance(payload.get("quota_info"), dict) else {}
    resources = payload.get("resources") if isinstance(payload.get("resources"), dict) else {}
    quota_parts = []
    points = sub.get("points") if sub.get("points") is not None else payload.get("points")
    zm_points = sub.get("zoomeye_points") if sub.get("zoomeye_points") is not None else payload.get("zoomeye_points")
    if points is not None:
        quota_parts.append(f"积分 {points}")
    elif zm_points is not None:
        quota_parts.append(f"积分 {zm_points}")
    elif quota_info.get("remain_total_quota") is not None:
        quota_parts.append(f"剩余额度 {quota_info.get('remain_total_quota')}")
    elif resources.get("search") is not None:
        quota_parts.append(f"查询余量 {resources.get('search')}")
    plan = sub.get("plan") or payload.get("plan")
    if plan:
        quota_parts.append(str(plan))

    return _build_plugin_result(
        "zoomeye",
        status="ok",
        message="ZoomEye API Key 校验通过",
        probe_mode="account",
        consumes_quota=False,
        start_ts=start_ts,
        quota_summary=" · ".join(quota_parts),
        detail={"plan": plan, "points": points, "zoomeye_points": zm_points},
    )


def _probe_zerozone(conf: dict, start_ts: float) -> dict:
    from app.services.dns_query_plugin.zerozone import probe_zerozone_key

    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "zerozone",
            status="unconfigured",
            message="未配置零零信安 API Key",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    res = probe_zerozone_key(api_key, timeout=PROBE_TIMEOUT)
    quota = res.get("quota") if isinstance(res.get("quota"), dict) else {}
    quota_parts = []
    if quota.get("domain"):
        quota_parts.append(f"domain {quota['domain']}")
    if quota.get("site"):
        quota_parts.append(f"site {quota['site']}")
    quota_summary = " · ".join(quota_parts)

    if res.get("ok"):
        return _build_plugin_result(
            "zerozone",
            status="ok",
            message="零零信安 API 连接正常",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            quota_summary=quota_summary,
            detail={"quota": quota, "today_api_search_count": res.get("today_api_search_count") or {}},
        )

    msg = sanitize_message(res.get("message") or "零零信安连接失败", api_key)
    lower_msg = msg.lower()
    if any(k in lower_msg for k in ("429", "次数", "配额", "额度", "频繁", "limit")):
        status = "rate_limited"
    elif any(k in lower_msg for k in ("请求零零信安 api 失败", "异常状态码", "响应解析失败", "响应格式异常", "timeout", "timed out")):
        status = "unreachable"
    else:
        status = "auth_error"

    return _build_plugin_result(
        "zerozone",
        status=status,
        message=msg,
        probe_mode="minimal_query",
        consumes_quota=True,
        start_ts=start_ts,
        quota_summary=quota_summary,
        detail={"quota": quota},
    )


def _probe_hunter(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "hunter_qax",
            status="unconfigured",
            message="未配置奇安信鹰图 API Key",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    # 奇安信鹰图 OpenAPI 仅允许 page_size 为 10/20/50/100；查 .invalid 保留域可 0 命中免扣积分并获取 rest_quota
    search_expr = f'domain="{PROBE_EMPTY_DOMAIN}"'
    params = {
        "search": base64.urlsafe_b64encode(search_expr.encode("utf-8")).decode("ascii"),
        "page": 1,
        "page_size": 10,
        "is_web": "1",
        "api-key": api_key,
    }
    try:
        resp = utils.http_req(
            "https://hunter.qianxin.com/openApi/search",
            "get",
            params=params,
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "hunter_qax",
            status="unreachable",
            message=f"请求鹰图失败：{sanitize_message(exc, api_key)}",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "hunter_qax",
            status="auth_error",
            message=f"鹰图 API Key 无效 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "hunter_qax",
            status="rate_limited",
            message="鹰图请求频率受限 (HTTP 429)",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "hunter_qax",
            status="unreachable",
            message=f"鹰图返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "hunter_qax",
            status="unreachable",
            message="鹰图响应解析失败",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    code = data.get("code")
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rest_quota = str(payload.get("rest_quota") or "").strip()

    if code == 200:
        return _build_plugin_result(
            "hunter_qax",
            status="ok",
            message="鹰图 API 连接正常",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            quota_summary=rest_quota,
            detail={"rest_quota": rest_quota, "consume_quota": payload.get("consume_quota")},
        )

    msg = sanitize_message(data.get("message") or f"返回错误码 {code}", api_key)
    lower_msg = msg.lower()
    if code in (429, 40204, 40205) or any(k in lower_msg for k in ("积分", "太多", "频繁", "限", "quota", "rate")):
        status = "rate_limited"
    else:
        status = "auth_error"

    return _build_plugin_result(
        "hunter_qax",
        status=status,
        message=msg,
        probe_mode="minimal_query",
        consumes_quota=True,
        start_ts=start_ts,
        quota_summary=rest_quota,
        detail={"code": code, "rest_quota": rest_quota},
    )


def _probe_virustotal(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "virustotal",
            status="unconfigured",
            message="未配置 VirusTotal API Key",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            f"https://www.virustotal.com/api/v3/domains/{PROBE_DOMAIN}/subdomains",
            "get",
            params={"limit": 1},
            headers={"x-apikey": api_key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "virustotal",
            status="unreachable",
            message=f"请求 VirusTotal 失败：{sanitize_message(exc, api_key)}",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "virustotal",
            status="auth_error",
            message=f"VirusTotal API Key 无效 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "virustotal",
            status="rate_limited",
            message="VirusTotal 配额或频率受限 (HTTP 429)",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "virustotal",
            status="unreachable",
            message=f"VirusTotal 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "virustotal",
            status="unreachable",
            message="VirusTotal 响应解析失败",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    if data.get("error"):
        err_obj = data["error"] if isinstance(data["error"], dict) else {"message": str(data["error"])}
        err_code = str(err_obj.get("code") or "")
        err_msg = sanitize_message(err_obj.get("message") or err_code or "VirusTotal 校验失败", api_key)
        status = "rate_limited" if "quota" in err_code.lower() or "rate" in err_code.lower() else "auth_error"
        return _build_plugin_result(
            "virustotal",
            status=status,
            message=err_msg,
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"error_code": err_code},
        )

    return _build_plugin_result(
        "virustotal",
        status="ok",
        message="VirusTotal API 连接正常",
        probe_mode="minimal_query",
        consumes_quota=True,
        start_ts=start_ts,
    )


def _probe_chaos(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "chaos",
            status="unconfigured",
            message="未配置 Chaos API Key",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            f"https://dns.projectdiscovery.io/dns/{PROBE_DOMAIN}/subdomains",
            "get",
            headers={"Authorization": api_key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "chaos",
            status="unreachable",
            message=f"请求 Chaos 失败：{sanitize_message(exc, api_key)}",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    data, err = _safe_json(resp)
    if resp.status_code in (400, 401, 403):
        detail_msg = ""
        if isinstance(data, dict):
            detail_msg = sanitize_message(data.get("message") or data.get("error") or "", api_key)
        return _build_plugin_result(
            "chaos",
            status="auth_error",
            message=detail_msg or f"Chaos API Key 无效 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "chaos",
            status="rate_limited",
            message="Chaos 请求频率受限 (HTTP 429)",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 404:
        return _build_plugin_result(
            "chaos",
            status="ok",
            message="Chaos 鉴权正常（测试域名暂无收录）",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": 404},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "chaos",
            status="unreachable",
            message=f"Chaos 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    if err or not isinstance(data, dict):
        return _build_plugin_result(
            "chaos",
            status="unreachable",
            message="Chaos 响应解析失败",
            probe_mode="minimal_query",
            consumes_quota=True,
            start_ts=start_ts,
        )

    return _build_plugin_result(
        "chaos",
        status="ok",
        message="Chaos API 连接正常",
        probe_mode="minimal_query",
        consumes_quota=True,
        start_ts=start_ts,
    )


def _probe_alienvault(conf: dict, start_ts: float) -> dict:
    api_key = str(conf.get("api_key") or "").strip()
    if not api_key:
        return _build_plugin_result(
            "alienvault",
            status="unconfigured",
            message="未配置 AlienVault OTX API Key（OTX 已关闭匿名查询，需填写免费 Key）",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
        )

    try:
        resp = utils.http_req(
            f"https://otx.alienvault.com/api/v1/indicators/domain/{PROBE_DOMAIN}/passive_dns",
            "get",
            headers={"X-OTX-API-KEY": api_key},
            proxy_domain="intel",
            timeout=PROBE_TIMEOUT,
        )
    except Exception as exc:
        return _build_plugin_result(
            "alienvault",
            status="unreachable",
            message=f"请求 AlienVault 失败：{sanitize_message(exc, api_key)}",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if resp.status_code in (401, 403):
        return _build_plugin_result(
            "alienvault",
            status="auth_error",
            message=f"AlienVault OTX API Key 无效或权限不足 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code == 429:
        return _build_plugin_result(
            "alienvault",
            status="rate_limited",
            message="AlienVault 触发频率限制 (HTTP 429)",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )
    if resp.status_code != 200:
        return _build_plugin_result(
            "alienvault",
            status="unreachable",
            message=f"AlienVault 返回异常状态码 (HTTP {resp.status_code})",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
            detail={"http_status": resp.status_code},
        )

    data, err = _safe_json(resp)
    if err or not isinstance(data, dict) or "passive_dns" not in data:
        return _build_plugin_result(
            "alienvault",
            status="unreachable",
            message="AlienVault 响应格式异常",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
        )
    return _build_plugin_result(
        "alienvault",
        status="ok",
        message="AlienVault OTX 连接正常",
        probe_mode="minimal_query",
        consumes_quota=False,
        start_ts=start_ts,
    )


def _probe_free_plugin(plugin: str, start_ts: float) -> dict:
    try:
        if plugin == "anubis":
            resp = utils.http_req(
                f"https://jldc.me/anubis/subdomains/{PROBE_DOMAIN}",
                "get",
                proxy_domain="intel",
                timeout=PROBE_TIMEOUT,
            )
            if resp.status_code == 429:
                return _build_plugin_result(plugin, status="rate_limited", message="Anubis 触发频率限制 (HTTP 429)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code in (301, 302, 307, 308):
                loc = str(resp.headers.get("Location") or "")
                hint = f"（已跳转至 {loc[:80]} 且新域受 Cloudflare 拦截，建议关闭）" if loc else "（建议关闭）"
                return _build_plugin_result(plugin, status="unreachable", message=f"Anubis 接口重定向失效 (HTTP {resp.status_code}){hint}", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code != 200:
                return _build_plugin_result(plugin, status="unreachable", message=f"Anubis 返回异常状态码 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            data, err = _safe_json(resp)
            if err or not isinstance(data, list):
                return _build_plugin_result(plugin, status="unreachable", message="Anubis 响应格式异常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="Anubis 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

        if plugin == "certspotter":
            resp = utils.http_req(
                "https://api.certspotter.com/v1/issuances",
                "get",
                params={"domain": PROBE_DOMAIN, "include_subdomains": "false", "expand": "dns_names"},
                proxy_domain="intel",
                timeout=PROBE_TIMEOUT,
            )
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                hint = f"（Retry-After {retry_after}s）" if retry_after else ""
                return _build_plugin_result(plugin, status="rate_limited", message=f"CertSpotter 触发匿名频率限制{hint}", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            data, err = _safe_json(resp)
            if isinstance(data, dict) and data.get("code") == "rate_limited":
                retry_after = resp.headers.get("Retry-After")
                hint = f"（Retry-After {retry_after}s）" if retry_after else ""
                return _build_plugin_result(plugin, status="rate_limited", message=f"CertSpotter 触发匿名频率限制{hint}", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code != 200 or err or not isinstance(data, list):
                return _build_plugin_result(plugin, status="unreachable", message=f"CertSpotter 响应异常 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="CertSpotter 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

        if plugin == "crtsh":
            # 查 .invalid 保留域以避开 example.com 海量 CT 记录导致的 15s+ 慢查询超时；
            # 仅针对 crt.sh 常见的瞬时 502/503/504 做 1 次快速重试（超时不叠加重试以免拉长耗时）
            resp = None
            for attempt in range(2):
                resp = utils.http_req(
                    "https://crt.sh/",
                    "get",
                    params={"output": "json", "q": PROBE_EMPTY_DOMAIN, "exclude": "expired"},
                    proxy_domain="intel",
                    timeout=PROBE_TIMEOUT,
                )
                if resp.status_code not in (502, 503, 504) or attempt == 1:
                    break
                time.sleep(0.5)
            if resp.status_code == 429:
                return _build_plugin_result(plugin, status="rate_limited", message="crt.sh 触发频率限制 (HTTP 429)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code in (502, 503, 504):
                return _build_plugin_result(
                    plugin,
                    status="unreachable",
                    message=f"crt.sh 上游公共服务临时繁忙 (HTTP {resp.status_code})，非本机或代理故障，可稍后重试",
                    probe_mode="minimal_query",
                    consumes_quota=False,
                    start_ts=start_ts,
                    detail={"http_status": resp.status_code},
                )
            if resp.status_code != 200:
                return _build_plugin_result(plugin, status="unreachable", message=f"crt.sh 返回异常状态码 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts, detail={"http_status": resp.status_code})
            data, err = _safe_json(resp)
            if err or not isinstance(data, list):
                return _build_plugin_result(plugin, status="unreachable", message="crt.sh 响应格式异常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="crt.sh 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

        if plugin == "hackertarget":
            resp = utils.http_req(
                "https://api.hackertarget.com/hostsearch/",
                "get",
                params={"q": PROBE_DOMAIN},
                proxy_domain="intel",
                timeout=PROBE_TIMEOUT,
            )
            if resp.status_code == 429:
                return _build_plugin_result(plugin, status="rate_limited", message="HackerTarget 触发频率限制 (HTTP 429)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code != 200:
                return _build_plugin_result(plugin, status="unreachable", message=f"HackerTarget 返回异常状态码 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            body = (resp.text or "").strip()
            if "API count exceeded" in body:
                return _build_plugin_result(plugin, status="rate_limited", message="HackerTarget 当前出口今日免费额度已用尽", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if not body or ("error" in body.lower() and "," not in body):
                return _build_plugin_result(plugin, status="unreachable", message=f"HackerTarget 响应异常：{body[:120] or '空响应'}", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="HackerTarget 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

        if plugin == "rapiddns":
            resp = utils.http_req(
                f"https://rapiddns.io/subdomain/{PROBE_DOMAIN}?full=1",
                "get",
                proxy_domain="intel",
                timeout=PROBE_TIMEOUT,
            )
            if resp.status_code == 429:
                return _build_plugin_result(plugin, status="rate_limited", message="RapidDNS 触发频率限制 (HTTP 429)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code == 403:
                return _build_plugin_result(plugin, status="rate_limited", message="RapidDNS 拒绝访问或触发 WAF 拦截 (HTTP 403)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code != 200:
                return _build_plugin_result(plugin, status="unreachable", message=f"RapidDNS 返回异常状态码 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            html = resp.text or ""
            lower_html = html.lower()
            if "just a moment" in lower_html or "cf-challenge" in lower_html:
                return _build_plugin_result(plugin, status="rate_limited", message="RapidDNS 触发人机验证拦截", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if "<table" not in lower_html and "rapiddns" not in lower_html:
                return _build_plugin_result(plugin, status="unreachable", message="RapidDNS 页面结构异常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="RapidDNS 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

        if plugin == "wayback":
            resp = utils.http_req(
                "http://web.archive.org/cdx/search/cdx",
                "get",
                params={
                    "url": f"{PROBE_DOMAIN}/*",
                    "output": "json",
                    "collapse": "urlkey",
                    "fl": "original",
                    "limit": "1",
                },
                proxy_domain="intel",
                timeout=PROBE_TIMEOUT,
            )
            if resp.status_code == 429:
                return _build_plugin_result(plugin, status="rate_limited", message="Wayback Machine 触发频率限制 (HTTP 429)", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            if resp.status_code != 200:
                return _build_plugin_result(plugin, status="unreachable", message=f"Wayback Machine 返回异常状态码 (HTTP {resp.status_code})", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            data, err = _safe_json(resp)
            if err or not isinstance(data, list):
                return _build_plugin_result(plugin, status="unreachable", message="Wayback Machine 响应格式异常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)
            return _build_plugin_result(plugin, status="ok", message="Wayback Machine 连通正常", probe_mode="minimal_query", consumes_quota=False, start_ts=start_ts)

    except Exception as exc:
        err_text = sanitize_message(exc)
        if plugin == "crtsh" and "timed out" in err_text.lower():
            return _build_plugin_result(
                plugin,
                status="unreachable",
                message="crt.sh 上游公共库查询超时（属公共服务负载波动，非本机故障，可稍后重试）",
                probe_mode="minimal_query",
                consumes_quota=False,
                start_ts=start_ts,
            )
        proxy_hint = "（请检查 INTEL 代理域出口是否可访问海外站点）" if plugin == "wayback" else ""
        return _build_plugin_result(
            plugin,
            status="unreachable",
            message=f"请求 {plugin} 失败：{err_text}{proxy_hint}",
            probe_mode="minimal_query",
            consumes_quota=False,
            start_ts=start_ts,
        )

    return _build_plugin_result(
        plugin,
        status="unsupported",
        message=f"插件 {plugin} 暂不支持探测",
        probe_mode="none",
        consumes_quota=False,
        start_ts=start_ts,
    )


def probe_query_plugin(
    plugin_name: str,
    config: dict | None = None,
    *,
    fofa_url: str | None = None,
    fofa_key: str | None = None,
) -> dict:
    """对单个域名收集扩展插件执行轻量连通性/鉴权探活（草稿优先，不修改数据库）。"""
    start_ts = time.monotonic()
    plugin = str(plugin_name or "").strip().lower()
    if not plugin or plugin not in SUPPORTED_QUERY_PLUGINS:
        return _build_plugin_result(
            plugin or "unknown",
            status="unsupported",
            message=f"插件 {plugin or 'unknown'} 暂未内置探测实现或当前后端未加载",
            probe_mode="none",
            consumes_quota=False,
            start_ts=start_ts,
        )

    if plugin == "fofa":
        return _probe_fofa(fofa_url=fofa_url, fofa_key=fofa_key, start_ts=start_ts)

    conf = _resolve_draft_plugin_config(plugin, config)
    if plugin == "quake_360":
        return _probe_quake(conf, start_ts)
    if plugin == "securitytrails":
        return _probe_securitytrails(conf, start_ts)
    if plugin == "zoomeye":
        return _probe_zoomeye(conf, start_ts)
    if plugin == "zerozone":
        return _probe_zerozone(conf, start_ts)
    if plugin == "hunter_qax":
        return _probe_hunter(conf, start_ts)
    if plugin == "virustotal":
        return _probe_virustotal(conf, start_ts)
    if plugin == "chaos":
        return _probe_chaos(conf, start_ts)
    if plugin == "alienvault":
        return _probe_alienvault(conf, start_ts)
    return _probe_free_plugin(plugin, start_ts)


def _probe_so_engine(cookie: str) -> dict:
    start_ts = time.monotonic()
    raw_cookie = str(cookie or "").strip()
    has_cookie = bool(raw_cookie)
    headers = {"User-Agent": _BROWSER_UA}
    if has_cookie:
        headers["Cookie"] = raw_cookie

    url = f"https://www.so.com/s?q={quote('site:so.com')}&pn=1"
    try:
        resp = utils.http_req(url, "get", headers=headers, proxy_domain="intel", timeout=PROBE_TIMEOUT)
    except Exception as exc:
        return {
            "engine": "so",
            "ok": False,
            "status": "unreachable",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": f"请求 360 搜索失败：{sanitize_message(exc, raw_cookie)}",
        }

    status_code = resp.status_code
    location = str(resp.headers.get("Location") or "")
    if status_code in (301, 302, 303, 307, 308):
        return {
            "engine": "so",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                "触发 360 重定向/安全验证，Cookie 可能已失效"
                if has_cookie
                else "触发 360 重定向/安全验证，建议配置 Cookie"
            ),
            "detail": {"http_status": status_code, "location": location[:160]},
        }

    if status_code in (403, 429):
        return {
            "engine": "so",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                f"360 搜索拒绝访问 (HTTP {status_code})，请更新 Cookie"
                if has_cookie
                else f"360 搜索触发访问限制 (HTTP {status_code})，建议配置 Cookie"
            ),
            "detail": {"http_status": status_code},
        }

    if status_code != 200:
        return {
            "engine": "so",
            "ok": False,
            "status": "unreachable",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": f"360 搜索返回异常状态码 (HTTP {status_code})",
            "detail": {"http_status": status_code},
        }

    html = resp.text or ""
    lower_html = html.lower()
    if any(marker in lower_html or marker in html for marker in _SO_ANTIBOT_MARKERS):
        return {
            "engine": "so",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                "命中 360 安全验证，Cookie 可能已失效"
                if has_cookie
                else "命中 360 安全验证，建议配置 Cookie"
            ),
        }

    try:
        links = list(pq(html)("h3.res-title a").items())
    except Exception:
        links = []

    if links:
        return {
            "engine": "so",
            "ok": True,
            "status": "ok" if has_cookie else "ok_anonymous",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": len(links),
            "message": (
                f"Cookie 有效（解析到 {len(links)} 条结果）"
                if has_cookie
                else f"免 Cookie 可用（解析到 {len(links)} 条结果）"
            ),
        }

    return {
        "engine": "so",
        "ok": False,
        "status": "anti_bot",
        "has_cookie": has_cookie,
        "latency_ms": _elapsed_ms(start_ts),
        "result_count": 0,
        "message": (
            "未解析到搜索结果，可能触发反爬或 Cookie 已失效"
            if has_cookie
            else "未解析到搜索结果，可能触发反爬（建议配置 Cookie）"
        ),
    }


def _probe_bing_engine(cookie: str) -> dict:
    start_ts = time.monotonic()
    raw_cookie = str(cookie or "").strip()
    has_cookie = bool(raw_cookie)
    headers = {
        "Accept-Language": "zh-cn",
        "User-Agent": _BROWSER_UA,
    }
    if has_cookie:
        headers["Cookie"] = raw_cookie

    url = f"https://cn.bing.com/search?q={quote('site:bing.com')}&qs=n&form=QBRE&sp=-1&first=1"
    try:
        resp = utils.http_req(url, "get", headers=headers, proxy_domain="intel", timeout=PROBE_TIMEOUT)
    except Exception as exc:
        return {
            "engine": "bing",
            "ok": False,
            "status": "unreachable",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": f"请求必应搜索失败：{sanitize_message(exc, raw_cookie)}",
        }

    status_code = resp.status_code
    location = str(resp.headers.get("Location") or "")

    # 仅允许在 bing.com 域名内安全跟随一次常规重定向，并识别是否被跳离中文站或进入验证页
    if status_code in (301, 302, 303, 307, 308) and location:
        try:
            next_url = urljoin(url, location)
            parsed_next = urlparse(next_url)
        except ValueError:
            next_url = location
            parsed_next = None
        next_host = ((parsed_next.hostname if parsed_next else "") or "").lower()
        lower_loc = next_url.lower()
        if any(k in lower_loc for k in ("captcha", "challenge", "verify", "login", "account")):
            return {
                "engine": "bing",
                "ok": False,
                "status": "anti_bot",
                "has_cookie": has_cookie,
                "latency_ms": _elapsed_ms(start_ts),
                "result_count": 0,
                "message": (
                    "触发必应安全验证，Cookie 可能已失效"
                    if has_cookie
                    else "触发必应安全验证，建议配置 Cookie"
                ),
                "detail": {"http_status": status_code, "location": location[:160]},
            }
        if parsed_next is not None and parsed_next.scheme == "https" and (next_host == "bing.com" or next_host.endswith(".bing.com")):
            try:
                resp = utils.http_req(next_url, "get", headers=headers, proxy_domain="intel", timeout=PROBE_TIMEOUT)
                status_code = resp.status_code
            except Exception as exc:
                return {
                    "engine": "bing",
                    "ok": False,
                    "status": "unreachable",
                    "has_cookie": has_cookie,
                    "latency_ms": _elapsed_ms(start_ts),
                    "result_count": 0,
                    "message": f"跟随必应跳转失败：{sanitize_message(exc, raw_cookie)}",
                }
        else:
            return {
                "engine": "bing",
                "ok": False,
                "status": "anti_bot",
                "has_cookie": has_cookie,
                "latency_ms": _elapsed_ms(start_ts),
                "result_count": 0,
                "message": "必应返回异常跳转，可能触发反爬拦截",
                "detail": {"http_status": status_code, "location": location[:160]},
            }

    if status_code in (403, 429):
        return {
            "engine": "bing",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                f"必应拒绝访问 (HTTP {status_code})，请更新 Cookie"
                if has_cookie
                else f"必应触发访问限制 (HTTP {status_code})，建议配置 Cookie"
            ),
            "detail": {"http_status": status_code},
        }

    if status_code in (301, 302, 303, 307, 308):
        return {
            "engine": "bing",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                "必应发生多次重定向，Cookie 可能已失效或触发安全验证"
                if has_cookie
                else "必应发生重定向拦截，建议配置 Cookie"
            ),
            "detail": {"http_status": status_code},
        }

    if status_code != 200:
        return {
            "engine": "bing",
            "ok": False,
            "status": "unreachable",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": f"必应返回异常状态码 (HTTP {status_code})",
            "detail": {"http_status": status_code},
        }

    html = resp.text or ""
    lower_html = html.lower()
    if any(marker in lower_html or marker in html for marker in _BING_ANTIBOT_MARKERS):
        return {
            "engine": "bing",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": 0,
            "message": (
                "命中必应人机验证，Cookie 可能已失效"
                if has_cookie
                else "命中必应人机验证，建议配置 Cookie"
            ),
        }

    try:
        links = [item.attr("href") for item in pq(html)("#b_results > li h2 > a").items() if item.attr("href")]
    except Exception:
        links = []

    has_zh_title = "搜索</title>" in html
    if has_zh_title and links:
        return {
            "engine": "bing",
            "ok": True,
            "status": "ok" if has_cookie else "ok_anonymous",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": len(links),
            "message": (
                f"Cookie 有效（解析到 {len(links)} 条结果）"
                if has_cookie
                else f"免 Cookie 可用（解析到 {len(links)} 条结果）"
            ),
        }

    if links and not has_zh_title:
        return {
            "engine": "bing",
            "ok": False,
            "status": "anti_bot",
            "has_cookie": has_cookie,
            "latency_ms": _elapsed_ms(start_ts),
            "result_count": len(links),
            "message": "返回非中文必应页面（与任务解析规则不匹配，可能受海外出口重定向影响）",
        }

    return {
        "engine": "bing",
        "ok": False,
        "status": "anti_bot",
        "has_cookie": has_cookie,
        "latency_ms": _elapsed_ms(start_ts),
        "result_count": 0,
        "message": (
            "未解析到搜索结果，可能触发反爬或 Cookie 已失效"
            if has_cookie
            else "未解析到搜索结果，可能触发反爬（建议配置 Cookie）"
        ),
    }


def probe_search_engines(
    *,
    so_search_cookie: str | None = None,
    bing_search_cookie: str | None = None,
) -> dict:
    """并发轻量探测 360 搜索与必应搜索的连通性及反爬状态（留空时走匿名探测）。"""
    so_cookie = getattr(Config, "SO_SEARCH_COOKIE", "") if so_search_cookie is None else so_search_cookie
    bing_cookie = getattr(Config, "BING_SEARCH_COOKIE", "") if bing_search_cookie is None else bing_search_cookie

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        so_future = executor.submit(_probe_so_engine, so_cookie)
        bing_future = executor.submit(_probe_bing_engine, bing_cookie)
        so_res = so_future.result()
        bing_res = bing_future.result()

    results = (so_res, bing_res)
    summary = {
        "total": 2,
        "ok": sum(1 for r in results if r["ok"]),
        "anti_bot": sum(1 for r in results if r["status"] == "anti_bot"),
        "unreachable": sum(1 for r in results if r["status"] == "unreachable"),
    }
    return {
        "so": so_res,
        "bing": bing_res,
        "summary": summary,
    }
