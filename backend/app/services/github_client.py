import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.config import Config
from app.utils import get_logger, http_req

logger = get_logger()

GITHUB_API_VERSION = "2022-11-28"
ACCEPT_JSON = "application/vnd.github+json"
ACCEPT_TEXT_MATCH = "application/vnd.github.text-match+json"
ACCEPT_STAR = "application/vnd.github.star+json"

BUCKET_CODE_SEARCH = "code_search"
BUCKET_SEARCH = "search"
BUCKET_CORE = "core"

# Minimum per-token spacing (seconds) for each GitHub REST rate-limit bucket:
# - code_search: 10 req/min => ~6.2s spacing per token
# - search:      30 req/min => ~2.1s spacing per token
# - core:      5000 req/hr  => lightweight 0.15s burst guard
BUCKET_MIN_INTERVAL_SEC = {
    BUCKET_CODE_SEARCH: 6.2,
    BUCKET_SEARCH: 2.1,
    BUCKET_CORE: 0.15,
}

MAX_RATE_LIMIT_SLEEP_SEC = 65
MAX_RETRIES_PER_REQUEST = 3

_TOKEN_PREFIX_RE = re.compile(r"^(?:Bearer|token)\s+", re.IGNORECASE)


class GithubSearchError(Exception):
    """Base error raised by GitHub API operations."""

    def __init__(self, message, status_code=None, retryable=False):
        super().__init__(str(message))
        self.message = str(message)
        self.status_code = status_code
        self.retryable = retryable


class GithubAuthError(GithubSearchError):
    """Unrecoverable token/authentication/permission failure."""


class GithubQuerySyntaxError(GithubSearchError):
    """Unrecoverable GitHub search query syntax failure (HTTP 422)."""


class GithubRateLimitError(GithubSearchError):
    """GitHub API primary or secondary rate limit exhaustion."""


class GithubTransientError(GithubSearchError):
    """Transient network, proxy, or 5xx upstream failure."""


@dataclass
class GithubApiResponse:
    status_code: int
    data: Any
    headers: Dict[str, Any] = field(default_factory=dict)
    etag: str = ""
    not_modified: bool = False
    token_mask: str = ""
    bucket: str = BUCKET_CORE


@dataclass
class _BucketState:
    limit: int = 0
    remaining: int = -1
    reset_ts: float = 0.0
    last_req_ts: float = 0.0
    cooldown_until: float = 0.0


@dataclass
class _TokenSlot:
    token: str
    mask: str
    invalid: bool = False
    buckets: Dict[str, _BucketState] = field(
        default_factory=lambda: {
            BUCKET_CODE_SEARCH: _BucketState(),
            BUCKET_SEARCH: _BucketState(),
            BUCKET_CORE: _BucketState(),
        }
    )


def parse_github_tokens(raw_value: Any) -> List[str]:
    """Parse single or multi-line/comma-separated GitHub PATs, preserving order."""
    if not raw_value:
        return []
    if isinstance(raw_value, (list, tuple)):
        candidates = [str(item) for item in raw_value]
    else:
        text = str(raw_value)
        candidates = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for part in re.split(r"[,;]+", stripped):
                if part.strip():
                    candidates.append(part.strip())

    tokens: List[str] = []
    seen = set()
    for item in candidates:
        cleaned = _TOKEN_PREFIX_RE.sub("", item.strip()).strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        tokens.append(cleaned)
    return tokens


def mask_github_token(token: str) -> str:
    """Mask a GitHub PAT for safe API/UI echo while keeping prefix/suffix recognizable."""
    raw = (token or "").strip()
    if not raw:
        return ""
    if "****" in raw:
        return raw
    if len(raw) <= 4:
        return "****"
    if len(raw) <= 8:
        return f"{raw[:2]}****{raw[-2:]}"
    if raw.startswith("github_pat_") and len(raw) >= 22:
        return f"{raw[:15]}****{raw[-4:]}"
    if len(raw) >= 16:
        return f"{raw[:8]}****{raw[-4:]}"
    return f"{raw[:4]}****{raw[-4:]}"


def mask_github_token_pool(raw_value: Any) -> str:
    """Render all configured tokens as newline-separated masked entries."""
    tokens = parse_github_tokens(raw_value)
    return "\n".join(mask_github_token(tok) for tok in tokens)


def merge_masked_github_tokens(submitted_raw: Any, stored_raw: Any) -> str:
    """
    Merge user-submitted token pool lines with stored plaintext tokens.

    - Unmodified masked lines matching a stored token are restored to the stored value.
    - Deleted masked lines are removed from the pool.
    - Newly added plaintext lines are saved as-is.
    - Unrecognized masked strings are ignored to avoid overwriting real tokens with masks.
    """
    submitted_entries = parse_github_tokens(submitted_raw)
    if not submitted_entries:
        return ""

    stored_tokens = parse_github_tokens(stored_raw)
    mask_buckets: Dict[str, List[str]] = defaultdict(list)
    for tok in stored_tokens:
        mask_buckets[mask_github_token(tok)].append(tok)

    merged: List[str] = []
    seen = set()
    for entry in submitted_entries:
        if "****" in entry:
            matched_list = mask_buckets.get(entry)
            if matched_list:
                resolved = matched_list.pop(0)
            else:
                continue
        else:
            resolved = entry
        if resolved and resolved not in seen:
            seen.add(resolved)
            merged.append(resolved)

    return "\n".join(merged)


def classify_github_bucket(url: str) -> str:
    """Map a GitHub REST URL to its dedicated rate-limit bucket."""
    if not url:
        return BUCKET_CORE
    path = urlparse(str(url)).path.lower().rstrip("/")
    if path.endswith("/search/code") or "/search/code/" in path:
        return BUCKET_CODE_SEARCH
    if "/search/" in path or path.endswith("/search"):
        return BUCKET_SEARCH
    return BUCKET_CORE


def get_header_ci(headers: Optional[Dict[str, Any]], name: str) -> Optional[Any]:
    if not headers:
        return None
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return v
    return None


def is_rate_limit_response(status_code: int, message: str, headers: Optional[Dict[str, Any]]) -> bool:
    if status_code == 429:
        return True
    if status_code != 403:
        return False
    msg_lower = (message or "").lower()
    if any(marker in msg_lower for marker in (
        "rate limit",
        "abuse detection",
        "secondary rate limit",
    )):
        return True
    remaining = get_header_ci(headers, "X-RateLimit-Remaining")
    if remaining is not None and str(remaining).strip() == "0":
        return True
    if get_header_ci(headers, "Retry-After") is not None:
        return True
    return False


def compute_rate_limit_sleep(headers: Optional[Dict[str, Any]], attempt: int) -> int:
    retry_after = get_header_ci(headers, "Retry-After")
    if retry_after is not None:
        try:
            sec = int(float(str(retry_after).strip()))
            return max(2, min(sec, MAX_RATE_LIMIT_SLEEP_SEC))
        except (TypeError, ValueError):
            pass

    reset_hdr = get_header_ci(headers, "X-RateLimit-Reset")
    if reset_hdr is not None:
        try:
            reset_ts = int(float(str(reset_hdr).strip()))
            delta = reset_ts - int(time.time()) + 1
            if delta > 0:
                return max(2, min(delta, MAX_RATE_LIMIT_SLEEP_SEC))
        except (TypeError, ValueError):
            pass

    return min(20 + 15 * attempt, MAX_RATE_LIMIT_SLEEP_SEC)


def format_api_error_detail(data: Any, fallback_msg: str) -> str:
    if not isinstance(data, dict):
        return fallback_msg
    base_msg = data.get("message") or fallback_msg
    errors = data.get("errors")
    if isinstance(errors, list) and errors:
        parts = []
        for err in errors[:2]:
            if isinstance(err, dict):
                detail = err.get("message") or err.get("code")
                if detail:
                    parts.append(str(detail))
            elif err:
                parts.append(str(err))
        if parts:
            return f"{base_msg} ({'; '.join(parts)})"
    return str(base_msg)


class GithubTokenPool:
    """
    Thread-safe GitHub PAT pool with per-bucket rate pacing, automatic failover on
    401/429/403 rate limits, API versioning headers, and ETag conditional requests.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._token_sig: Tuple[str, ...] = ()
        self._slots: List[_TokenSlot] = []
        self._rr_cursor = 0

    def reset(self):
        with self._lock:
            self._token_sig = ()
            self._slots = []
            self._rr_cursor = 0

    def _sync_tokens_locked(self, tokens: List[str]):
        sig = tuple(tokens)
        if sig == self._token_sig:
            return
        existing_by_token = {slot.token: slot for slot in self._slots}
        new_slots: List[_TokenSlot] = []
        for tok in tokens:
            prev = existing_by_token.get(tok)
            if prev is not None:
                # Re-enable previously invalidated slots if config was explicitly updated
                prev.invalid = False
                new_slots.append(prev)
            else:
                new_slots.append(_TokenSlot(token=tok, mask=mask_github_token(tok)))
        self._slots = new_slots
        self._token_sig = sig
        self._rr_cursor = 0

    def _get_configured_tokens(self) -> List[str]:
        return parse_github_tokens(getattr(Config, "GITHUB_TOKEN", ""))

    def _acquire_slot(
        self,
        tokens: List[str],
        bucket: str,
        excluded_tokens: Optional[set] = None,
    ) -> Tuple[_TokenSlot, float, int]:
        now = time.time()
        min_interval = BUCKET_MIN_INTERVAL_SEC.get(bucket, 0.15)
        excluded = excluded_tokens or set()

        with self._lock:
            self._sync_tokens_locked(tokens)
            valid_slots = [s for s in self._slots if not s.invalid]
            if not valid_slots:
                raise GithubAuthError("所有已配置的 GitHub Token 均无效或已过期，请在系统设置中更新")

            candidates = [s for s in valid_slots if s.token not in excluded]
            if not candidates:
                candidates = valid_slots

            n = len(candidates)
            best_slot = None
            best_ready_at = None
            for offset in range(n):
                slot = candidates[(self._rr_cursor + offset) % n]
                st = slot.buckets[bucket]
                ready_at = now
                if st.last_req_ts > 0:
                    ready_at = max(ready_at, st.last_req_ts + min_interval)
                if st.cooldown_until > now:
                    ready_at = max(ready_at, st.cooldown_until)
                if st.remaining == 0 and st.reset_ts > now:
                    ready_at = max(ready_at, st.reset_ts + 1.0)

                if best_ready_at is None or ready_at < best_ready_at - 1e-6:
                    best_ready_at = ready_at
                    best_slot = slot

            self._rr_cursor = (self._rr_cursor + 1) % max(1, len(valid_slots))
            wait_sec = max(0.0, (best_ready_at or now) - now)
            # Reserve slot timestamp so concurrent workers stagger properly
            best_slot.buckets[bucket].last_req_ts = max(now, best_ready_at or now)
            return best_slot, wait_sec, len(valid_slots)

    def _update_slot_headers(self, slot: _TokenSlot, bucket: str, headers: Optional[Dict[str, Any]]):
        if not headers:
            return
        with self._lock:
            st = slot.buckets[bucket]
            limit_hdr = get_header_ci(headers, "X-RateLimit-Limit")
            rem_hdr = get_header_ci(headers, "X-RateLimit-Remaining")
            reset_hdr = get_header_ci(headers, "X-RateLimit-Reset")
            try:
                if limit_hdr is not None:
                    st.limit = int(float(str(limit_hdr).strip()))
            except (TypeError, ValueError):
                pass
            try:
                if rem_hdr is not None:
                    st.remaining = int(float(str(rem_hdr).strip()))
            except (TypeError, ValueError):
                pass
            try:
                if reset_hdr is not None:
                    st.reset_ts = float(str(reset_hdr).strip())
            except (TypeError, ValueError):
                pass

    def _mark_invalid(self, slot: _TokenSlot):
        with self._lock:
            slot.invalid = True

    def _mark_rate_limited(self, slot: _TokenSlot, bucket: str, cooldown_sec: float):
        now = time.time()
        with self._lock:
            st = slot.buckets[bucket]
            st.remaining = 0
            st.cooldown_until = max(st.cooldown_until, now + max(1.0, float(cooldown_sec)))

    def _has_other_valid_slot(self, current_slot: _TokenSlot) -> bool:
        with self._lock:
            return any((not s.invalid) and s.token != current_slot.token for s in self._slots)

    def _has_other_ready_slot(self, current_slot: _TokenSlot, bucket: str) -> bool:
        now = time.time()
        with self._lock:
            for s in self._slots:
                if s.invalid or s.token == current_slot.token:
                    continue
                st = s.buckets[bucket]
                if st.cooldown_until <= now and not (st.remaining == 0 and st.reset_ts > now):
                    return True
        return False

    def request_with_meta(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        accept: str = ACCEPT_JSON,
        etag: Optional[str] = None,
        timeout: Tuple[float, float] = (20.1, 30.1),
        proxy_domain: str = "intel",
        bucket: Optional[str] = None,
        http_fn: Optional[Callable[..., Any]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
        allow_unauthenticated: bool = False,
    ) -> GithubApiResponse:
        tokens = self._get_configured_tokens()
        if not tokens and not allow_unauthenticated:
            raise GithubAuthError("GITHUB_TOKEN 未配置，请在系统设置中配置有效的 GitHub Token")

        resolved_bucket = bucket or classify_github_bucket(url)
        do_http = http_fn or http_req
        do_sleep = sleep_fn or time.sleep

        network_retries = 0
        rate_limit_retries = 0
        server_retries = 0
        excluded_tokens = set()

        while True:
            slot = None
            if tokens:
                slot, wait_sec, _valid_cnt = self._acquire_slot(
                    tokens, resolved_bucket, excluded_tokens=excluded_tokens
                )
                if wait_sec > 0:
                    capped_wait = min(wait_sec, float(MAX_RATE_LIMIT_SLEEP_SEC))
                    do_sleep(capped_wait)

            headers: Dict[str, str] = {
                "Accept": accept or ACCEPT_JSON,
                "X-GitHub-Api-Version": GITHUB_API_VERSION,
            }
            if slot is not None:
                headers["Authorization"] = f"Bearer {slot.token}"
            if etag:
                headers["If-None-Match"] = str(etag).strip()

            try:
                conn = do_http(
                    url,
                    params=params,
                    headers=headers,
                    timeout=timeout,
                    proxy_domain=proxy_domain,
                )
            except Exception as exc:
                if network_retries < MAX_RETRIES_PER_REQUEST:
                    network_retries += 1
                    sleep_time = 5 + 5 * network_retries
                    logger.warning(
                        "Network/Proxy error on %s, retry %s, time sleep %ss: %s",
                        url, network_retries, sleep_time, exc,
                    )
                    do_sleep(sleep_time)
                    continue
                raise GithubTransientError(
                    f"GitHub API 网络或代理异常（重试 {MAX_RETRIES_PER_REQUEST} 次后失败）: {exc}",
                    retryable=True,
                )

            status_code = getattr(conn, "status_code", 0)
            resp_headers = getattr(conn, "headers", None) or {}
            resp_etag = str(get_header_ci(resp_headers, "ETag") or "").strip()

            if slot is not None:
                self._update_slot_headers(slot, resolved_bucket, resp_headers)

            if status_code == 304:
                return GithubApiResponse(
                    status_code=304,
                    data=None,
                    headers=resp_headers,
                    etag=resp_etag or (etag or ""),
                    not_modified=True,
                    token_mask=slot.mask if slot else "",
                    bucket=resolved_bucket,
                )

            try:
                data = conn.json()
            except Exception:
                data = {}

            if status_code == 200:
                return GithubApiResponse(
                    status_code=200,
                    data=data,
                    headers=resp_headers,
                    etag=resp_etag,
                    not_modified=False,
                    token_mask=slot.mask if slot else "",
                    bucket=resolved_bucket,
                )

            detail_msg = format_api_error_detail(data, f"GitHub API HTTP {status_code}")

            if status_code == 401:
                if slot is not None:
                    self._mark_invalid(slot)
                    excluded_tokens.add(slot.token)
                    if self._has_other_valid_slot(slot):
                        logger.warning(
                            "GitHub Token %s returned HTTP 401, failing over to next token in pool",
                            slot.mask,
                        )
                        continue
                raise GithubAuthError(
                    f"GitHub Token 无效或已过期 (HTTP 401): {detail_msg}",
                    status_code=401,
                    retryable=False,
                )

            if status_code == 422:
                raise GithubQuerySyntaxError(
                    f"GitHub 检索语法不被接受 (HTTP 422): {detail_msg}。"
                    "请检查是否包含 REST /search/code 不支持的括号分组 ()、OR、正则 /.../、黑鸟限定符或缺少检索词",
                    status_code=422,
                    retryable=False,
                )

            if is_rate_limit_response(status_code, detail_msg, resp_headers):
                sleep_time = compute_rate_limit_sleep(resp_headers, rate_limit_retries + 1)
                if slot is not None:
                    self._mark_rate_limited(slot, resolved_bucket, sleep_time)
                    excluded_tokens.add(slot.token)
                    if self._has_other_ready_slot(slot, resolved_bucket):
                        logger.warning(
                            "GitHub Token %s hit %s rate limit (HTTP %s), switching to next token",
                            slot.mask, resolved_bucket, status_code,
                        )
                        continue

                if rate_limit_retries < MAX_RETRIES_PER_REQUEST:
                    rate_limit_retries += 1
                    excluded_tokens.clear()
                    logger.warning(
                        "rate-limit retry %s %s, time sleep %ss: %s",
                        rate_limit_retries, params, sleep_time, detail_msg,
                    )
                    do_sleep(sleep_time)
                    # Clear cooldown/reset state after explicit sleep so retry proceeds without double-waiting
                    with self._lock:
                        for s in self._slots:
                            st = s.buckets[resolved_bucket]
                            st.cooldown_until = 0.0
                            st.remaining = -1
                            st.reset_ts = 0.0
                            st.last_req_ts = 0.0
                    continue
                raise GithubRateLimitError(
                    f"GitHub API 触发限流（重试 {MAX_RETRIES_PER_REQUEST} 次后仍受限, HTTP {status_code}）: {detail_msg}",
                    status_code=status_code,
                    retryable=True,
                )

            if status_code == 403:
                raise GithubAuthError(
                    f"GitHub API 拒绝访问 (HTTP 403): {detail_msg}",
                    status_code=403,
                    retryable=False,
                )

            if 400 <= status_code < 500:
                raise GithubSearchError(
                    f"GitHub API 请求异常 (HTTP {status_code}): {detail_msg}",
                    status_code=status_code,
                    retryable=False,
                )

            if server_retries < MAX_RETRIES_PER_REQUEST:
                server_retries += 1
                sleep_time = 5 + 5 * server_retries
                logger.warning(
                    "api 5xx retry %s %s, time sleep %ss: %s",
                    server_retries, params, sleep_time, detail_msg,
                )
                do_sleep(sleep_time)
                continue

            raise GithubTransientError(
                f"GitHub API 服务端异常 (HTTP {status_code}): {detail_msg}",
                status_code=status_code,
                retryable=True,
            )


_GLOBAL_TOKEN_POOL = GithubTokenPool()


def get_github_token_pool() -> GithubTokenPool:
    return _GLOBAL_TOKEN_POOL


def reset_github_token_pool():
    _GLOBAL_TOKEN_POOL.reset()


def github_request(
    url: str,
    params: Optional[Dict[str, Any]] = None,
    accept: str = ACCEPT_JSON,
    etag: Optional[str] = None,
    timeout: Tuple[float, float] = (20.1, 30.1),
    proxy_domain: str = "intel",
    bucket: Optional[str] = None,
    http_fn: Optional[Callable[..., Any]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
    allow_unauthenticated: bool = False,
) -> GithubApiResponse:
    return _GLOBAL_TOKEN_POOL.request_with_meta(
        url=url,
        params=params,
        accept=accept,
        etag=etag,
        timeout=timeout,
        proxy_domain=proxy_domain,
        bucket=bucket,
        http_fn=http_fn,
        sleep_fn=sleep_fn,
        allow_unauthenticated=allow_unauthenticated,
    )
