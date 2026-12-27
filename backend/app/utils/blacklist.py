import ipaddress
import logging
import os
import re
import threading
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

import tld

from app.config import Config


def _get_logger():
    try:
        from app.utils import get_logger
        return get_logger()
    except Exception:
        return logging.getLogger(__name__)

DEFAULT_SCHEME_PORTS = {
    "http": 80,
    "https": 443,
}

BLACKLIST_DICT_FILES = {
    "black_asset_site.txt",
    "blackdomain.txt",
    "blackhexie.txt",
}

_HOST_ALLOWED_RE = re.compile(r"^[a-z0-9._*?:-]+$")
_DOMAIN_ALLOWED_RE = re.compile(r"^[a-z0-9._*?-]+$")


def _wildcard_to_regex(pattern: str, allow_question: bool = True) -> str:
    """将通配符模式转换为正则片段（避免 ReDoS，只转换 * 与可选 ?）。"""
    parts = []
    for ch in pattern:
        if ch == "*":
            parts.append(".*")
        elif ch == "?" and allow_question:
            parts.append(".")
        else:
            parts.append(re.escape(ch))
    return "".join(parts)


def _is_too_broad_host(pattern: str) -> bool:
    """判定主机通配模式是否过宽（例如 *、*.*、*.、http://* 等无有效字面主体的规则）。"""
    literal = re.sub(r"[*?.\[\]:]", "", pattern)
    if not literal:
        return True
    if ("*" in pattern or "?" in pattern) and ("." not in pattern and ":" not in pattern):
        return True
    return False


def _compile_host_matcher(host_pattern: str):
    """
    编译主机名匹配器：
    - 无通配符：精确匹配该主机名，不误伤子域
    - *.suffix（无额外通配）：匹配任意多级子域，不含裸域 suffix
    - 含其他通配符：锚定正则匹配；以 *. 开头时强制至少包含一级子域与点分隔
    """
    if "*" not in host_pattern and "?" not in host_pattern:
        return ("exact", host_pattern)

    if host_pattern.startswith("*."):
        suffix = host_pattern[2:]
        if "*" not in suffix and "?" not in suffix:
            return ("subdomain_suffix", "." + suffix)
        regex = re.compile(r"^.+\." + _wildcard_to_regex(suffix, allow_question=True) + r"$")
        return ("regex", regex)

    regex = re.compile(r"^" + _wildcard_to_regex(host_pattern, allow_question=True) + r"$")
    return ("regex", regex)


def _match_host(matcher, host: str) -> bool:
    kind, value = matcher
    if kind == "exact":
        return host == value
    if kind == "subdomain_suffix":
        return host.endswith(value) and len(host) > len(value)
    return bool(value.match(host))


@dataclass(frozen=True)
class ParsedSiteTarget:
    raw: str
    scheme: str  # 'http' | 'https' | ''
    host: str    # lowercase, without brackets / trailing dot
    port: Optional[int]
    path: str    # normalized path starting with '/'
    query: str


@dataclass(frozen=True)
class SiteBlacklistRule:
    raw: str
    scheme: Optional[str]        # None means match http/https (or scheme-less)
    host_pattern: str
    host_matcher: tuple
    port: Optional[int]          # None means any port
    path_kind: Optional[str]     # None | 'prefix_boundary' | 'prefix_slash' | 'wildcard' | 'query_prefix'
    path_value: object           # str or compiled regex


@dataclass(frozen=True)
class DomainBlacklistRule:
    raw: str
    pattern: str
    kind: str                    # 'exact_or_suffix' | 'subdomain_suffix' | 'regex'
    value: object                # str or compiled regex


def normalize_site_target(raw_site: str) -> Optional[ParsedSiteTarget]:
    """将站点 URL 或 host[:port][/path] 归一化为结构化目标。"""
    if not raw_site or not isinstance(raw_site, str):
        return None
    text = raw_site.strip().lstrip("\ufeff")
    if not text or any(ch.isspace() for ch in text):
        return None

    has_scheme = "://" in text
    if has_scheme:
        parsed = urlsplit(text)
        scheme = (parsed.scheme or "").lower()
        if scheme not in ("http", "https"):
            return None
    else:
        parsed = urlsplit("http://" + text)
        scheme = ""

    try:
        raw_port = parsed.port
    except ValueError:
        return None

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return None

    if raw_port is not None:
        port = raw_port
    elif scheme:
        port = DEFAULT_SCHEME_PORTS.get(scheme)
    else:
        port = None

    path = parsed.path or "/"
    if not path.startswith("/"):
        path = "/" + path

    return ParsedSiteTarget(
        raw=text,
        scheme=scheme,
        host=hostname,
        port=port,
        path=path,
        query=parsed.query or "",
    )


def _split_authority_host_port(authority: str) -> Tuple[Optional[str], Optional[int], Optional[str]]:
    """
    拆分规则中的 authority 为 (host_pattern, port, error_msg)。
    port 为 None 表示匹配任意端口。
    """
    if not authority:
        return None, None, "主机名不能为空"

    if "@" in authority:
        return None, None, "不支持包含认证信息 (@) 的规则"

    host_raw = authority
    port_raw = None

    if authority.startswith("["):
        end_idx = authority.find("]")
        if end_idx == -1:
            return None, None, "IPv6 主机缺少闭合括号 ]"
        host_raw = authority[1:end_idx]
        rest = authority[end_idx + 1:]
        if rest:
            if not rest.startswith(":"):
                return None, None, "IPv6 主机端口格式不合法"
            port_raw = rest[1:]
    else:
        colon_count = authority.count(":")
        if colon_count == 1:
            host_raw, port_raw = authority.split(":", 1)
        elif colon_count > 1:
            # 尝试作为无括号纯 IPv6 解析
            try:
                ipaddress.IPv6Address(authority)
                host_raw = authority
            except ValueError:
                return None, None, "主机或端口格式不合法"

    host_pattern = host_raw.strip().lower().rstrip(".")
    if not host_pattern:
        return None, None, "主机名不能为空"

    if not _HOST_ALLOWED_RE.match(host_pattern):
        return None, None, f"主机名包含非法字符: {host_pattern}"

    if _is_too_broad_host(host_pattern):
        return None, None, f"规则「{authority}」范围过宽，禁止使用纯通配或无后缀通配规则"

    if port_raw is None or port_raw == "" or port_raw == "*":
        port = None
    else:
        if not port_raw.isdigit():
            return None, None, f"端口号不合法: {port_raw}"
        port = int(port_raw)
        if port < 1 or port > 65535:
            return None, None, f"端口号超出范围 (1-65535): {port_raw}"

    return host_pattern, port, None


def parse_site_blacklist_rule(raw_line: str) -> Tuple[Optional[SiteBlacklistRule], Optional[str]]:
    """
    解析单条 black_asset_site.txt 规则。
    返回 (rule, error_msg)：
    - 空行或 # 注释行返回 (None, None)
    - 合法规则返回 (SiteBlacklistRule, None)
    - 非法或过宽规则返回 (None, error_msg)
    """
    if raw_line is None:
        return None, None
    line = str(raw_line).strip().lstrip("\ufeff")
    if not line or line.startswith("#"):
        return None, None

    if any(ch.isspace() for ch in line):
        return None, f"规则不能包含空白字符: {line}"

    scheme = None
    rest = line
    if "://" in line:
        scheme_part, rest = line.split("://", 1)
        scheme = scheme_part.lower()
        if scheme not in ("http", "https"):
            return None, f"仅支持 http:// 或 https:// 协议（或省略协议）: {line}"

    # 切分 authority 与 path/query（忽略 fragment）
    rest_no_frag = rest.split("#", 1)[0]
    sep_idx = len(rest_no_frag)
    for sep in ("/", "?"):
        idx = rest_no_frag.find(sep)
        if idx != -1 and idx < sep_idx:
            sep_idx = idx

    authority = rest_no_frag[:sep_idx]
    path_and_query = rest_no_frag[sep_idx:]

    host_pattern, port, err = _split_authority_host_port(authority)
    if err:
        return None, err

    host_matcher = _compile_host_matcher(host_pattern)

    path_kind = None
    path_value = None
    if path_and_query and path_and_query != "/":
        if path_and_query.startswith("?"):
            path_and_query = "/" + path_and_query

        if "*" in path_and_query:
            # 路径中仅将 * 作为通配符，保留 ? 作为 URL 查询分隔符字面量
            regex = re.compile(r"^" + _wildcard_to_regex(path_and_query, allow_question=False) + r"$")
            path_kind = "wildcard"
            path_value = regex
        elif "?" in path_and_query:
            path_kind = "query_prefix"
            path_value = path_and_query
        elif path_and_query.endswith("/"):
            path_kind = "prefix_slash"
            path_value = path_and_query
        else:
            path_kind = "prefix_boundary"
            path_value = path_and_query

    return SiteBlacklistRule(
        raw=line,
        scheme=scheme,
        host_pattern=host_pattern,
        host_matcher=host_matcher,
        port=port,
        path_kind=path_kind,
        path_value=path_value,
    ), None


def _match_site_rule(rule: SiteBlacklistRule, target: ParsedSiteTarget) -> bool:
    # 1. 协议检查
    if rule.scheme is not None:
        if not target.scheme or target.scheme != rule.scheme:
            return False

    # 2. 主机名检查
    if not _match_host(rule.host_matcher, target.host):
        return False

    # 3. 端口检查
    if rule.port is not None:
        if target.port is None or target.port != rule.port:
            return False

    # 4. 路径检查
    if rule.path_kind is None:
        return True

    full_path = f"{target.path}?{target.query}" if target.query else target.path
    if rule.path_kind == "wildcard":
        return bool(rule.path_value.match(full_path)) or bool(rule.path_value.match(target.path))
    if rule.path_kind == "query_prefix":
        return full_path.startswith(rule.path_value)
    if rule.path_kind == "prefix_slash":
        return target.path.startswith(rule.path_value)
    if rule.path_kind == "prefix_boundary":
        return target.path == rule.path_value or target.path.startswith(rule.path_value + "/")

    return False


def parse_domain_blacklist_rule(raw_line: str) -> Tuple[Optional[DomainBlacklistRule], Optional[str]]:
    """
    解析单条 blackdomain.txt 规则：
    - 空行 / # 注释行忽略
    - 纯域名 example.com：精确匹配或子域后缀匹配（向下兼容）
    - 通配符 *.example.com：匹配任意多级子域，不含裸域 example.com
    - 通用通配如 test-*.example.com：锚定通配匹配
    """
    if raw_line is None:
        return None, None
    line = str(raw_line).strip().lstrip("\ufeff")
    if not line or line.startswith("#"):
        return None, None

    if any(ch.isspace() for ch in line):
        return None, f"域名黑名单规则不能包含空白字符: {line}"

    if "://" in line or "/" in line or ":" in line:
        return None, f"根域名黑名单请仅填写域名或通配域名（带协议/端口/路径请使用 black_asset_site.txt）: {line}"

    pattern = line.lower().rstrip(".")
    if not pattern or not _DOMAIN_ALLOWED_RE.match(pattern):
        return None, f"域名黑名单包含非法字符: {line}"

    if _is_too_broad_host(pattern):
        return None, f"规则「{line}」范围过宽，禁止使用纯通配或无后缀通配规则"

    if "*" not in pattern and "?" not in pattern:
        return DomainBlacklistRule(
            raw=line,
            pattern=pattern,
            kind="exact_or_suffix",
            value=pattern,
        ), None

    if pattern.startswith("*."):
        suffix = pattern[2:]
        if "*" not in suffix and "?" not in suffix:
            return DomainBlacklistRule(
                raw=line,
                pattern=pattern,
                kind="subdomain_suffix",
                value="." + suffix,
            ), None
        regex = re.compile(r"^.+\." + _wildcard_to_regex(suffix, allow_question=True) + r"$")
        return DomainBlacklistRule(
            raw=line,
            pattern=pattern,
            kind="regex",
            value=regex,
        ), None

    regex = re.compile(r"^" + _wildcard_to_regex(pattern, allow_question=True) + r"$")
    return DomainBlacklistRule(
        raw=line,
        pattern=pattern,
        kind="regex",
        value=regex,
    ), None


def _match_domain_rule(rule: DomainBlacklistRule, domain: str) -> bool:
    if rule.kind == "exact_or_suffix":
        return domain == rule.value or domain.endswith("." + rule.value)
    if rule.kind == "subdomain_suffix":
        return domain.endswith(rule.value) and len(domain) > len(rule.value)
    return bool(rule.value.match(domain))


def parse_hexie_blacklist_rule(raw_line: str) -> Tuple[Optional[str], Optional[str]]:
    """解析单条 blackhexie.txt 敏感词规则。"""
    if raw_line is None:
        return None, None
    line = str(raw_line).strip().lstrip("\ufeff")
    if not line or line.startswith("#"):
        return None, None
    if any(ch.isspace() for ch in line):
        return None, f"敏感词规则不能包含空白字符: {line}"
    if line in ("*", ".", "**", "*.*"):
        return None, f"规则「{line}」过于宽泛，会导致大量正常子域被误拦截"
    return line, None


def validate_blacklist_entries(dict_name: str, content: str) -> List[Tuple[int, str, str]]:
    """
    校验黑名单字典提交内容（供 API /append 与 /create 复用）。
    返回异常条目列表: [(line_no, raw_line, error_msg), ...]
    """
    if dict_name not in BLACKLIST_DICT_FILES or not content:
        return []

    errors = []
    for idx, raw_line in enumerate(content.splitlines(), start=1):
        stripped = raw_line.strip().lstrip("\ufeff")
        if not stripped or stripped.startswith("#"):
            continue
        if dict_name == "black_asset_site.txt":
            _, err = parse_site_blacklist_rule(stripped)
        elif dict_name == "blackdomain.txt":
            _, err = parse_domain_blacklist_rule(stripped)
        elif dict_name == "blackhexie.txt":
            _, err = parse_hexie_blacklist_rule(stripped)
        else:
            err = None

        if err:
            errors.append((idx, stripped, err))
    return errors


class _FileRuleCache:
    """基于文件 (st_ino, st_mtime_ns, st_size) 指纹的线程安全热重载缓存。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._entries = {}  # path -> (signature, compiled_rules)

    def get_rules(self, path: str, parser_fn):
        if not path:
            return ()

        try:
            st = os.stat(path)
            signature = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            with self._lock:
                self._entries.pop(path, None)
            return ()

        with self._lock:
            cached = self._entries.get(path)
            if cached is not None and cached[0] == signature:
                return cached[1]

        rules = []
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for raw_line in f:
                    rule, err = parser_fn(raw_line)
                    if err:
                        _get_logger().warning("skip invalid blacklist rule in %s: %s", os.path.basename(path), err)
                        continue
                    if rule is not None:
                        rules.append(rule)
        except OSError as e:
            _get_logger().warning("failed reading blacklist file %s: %s", path, e)
            return ()

        compiled = tuple(rules)
        with self._lock:
            self._entries[path] = (signature, compiled)
        return compiled

    def clear(self):
        with self._lock:
            self._entries.clear()


_rule_cache = _FileRuleCache()


def clear_blacklist_cache():
    """清空所有黑名单字典的内存缓存（主要用于测试）。"""
    _rule_cache.clear()


def _normalize_domain_target(raw_domain: str) -> str:
    if not raw_domain or not isinstance(raw_domain, str):
        return ""
    text = raw_domain.strip().lstrip("\ufeff")
    if not text:
        return ""
    if "://" in text:
        parsed = urlsplit(text)
        text = parsed.hostname or ""
    else:
        # 兼容 host:port 或 host/path 形式输入（Dry-Run 场景）
        if "/" in text:
            text = text.split("/", 1)[0]
        if text.count(":") == 1:
            host_part, port_part = text.split(":", 1)
            if port_part.isdigit():
                text = host_part
    return text.strip().lower().rstrip(".")


def match_black_asset_site(site: str, rules_override: Optional[List[str]] = None) -> Optional[str]:
    """
    检测站点是否命中 black_asset_site.txt 规则。
    命中时返回原始规则文本，未命中返回 None。
    """
    target = normalize_site_target(site)
    if target is None:
        return None

    if rules_override is not None:
        rules = []
        for raw_line in rules_override:
            rule, _ = parse_site_blacklist_rule(raw_line)
            if rule is not None:
                rules.append(rule)
    else:
        rules = _rule_cache.get_rules(Config.black_asset_site, parse_site_blacklist_rule)

    for rule in rules:
        if _match_site_rule(rule, target):
            return rule.raw
    return None


def is_black_asset_site(site: str) -> bool:
    """判断站点是否命中 black_asset_site.txt。"""
    return match_black_asset_site(site) is not None


def get_black_domain_rules():
    """获取当前热重载缓存的 blackdomain.txt 编译规则元组。"""
    return _rule_cache.get_rules(Config.black_domain_path, parse_domain_blacklist_rule)


def get_black_hexie_rules():
    """获取当前热重载缓存的 blackhexie.txt 敏感词规则元组。"""
    return _rule_cache.get_rules(Config.black_hexie_path, parse_hexie_blacklist_rule)


def match_black_domain(domain: str, rules_override: Optional[List[str]] = None) -> Optional[str]:
    """
    检测域名是否命中 blackdomain.txt 规则。
    命中时返回原始规则文本，未命中返回 None。
    """
    norm_domain = _normalize_domain_target(domain)
    if not norm_domain:
        return None

    if rules_override is not None:
        rules = []
        for raw_line in rules_override:
            rule, _ = parse_domain_blacklist_rule(raw_line)
            if rule is not None:
                rules.append(rule)
    else:
        rules = get_black_domain_rules()

    for rule in rules:
        if _match_domain_rule(rule, norm_domain):
            return rule.raw
    return None


def match_black_hexie(domain: str, rules_override: Optional[List[str]] = None) -> Optional[str]:
    """
    检测域名的子域前缀是否命中 blackhexie.txt 敏感词规则。
    命中时返回原始规则文本，未命中返回 None。
    """
    norm_domain = _normalize_domain_target(domain)
    if not norm_domain:
        return None

    if rules_override is not None:
        rules = []
        for raw_line in rules_override:
            rule, _ = parse_hexie_blacklist_rule(raw_line)
            if rule is not None:
                rules.append(rule)
    else:
        rules = get_black_hexie_rules()

    if not rules:
        return None

    try:
        _, _, subdomain = tld.parse_tld(norm_domain, fix_protocol=True, fail_silently=True)
    except Exception as e:
        _get_logger().warning("Error parsing tld for %s: %s", norm_domain, e)
        return None

    if not subdomain:
        return None

    subdomain_lower = subdomain.lower()
    for rule in rules:
        if rule.lower() in subdomain_lower:
            return rule
    return None


def test_blacklist_match(dict_name: str, target: str) -> dict:
    """
    在线 Dry-Run 匹配测试（供 /api/dictionary/test_match 调用，与生产判定共享单一事实源）。
    """
    raw_target = (target or "").strip()
    if dict_name == "black_asset_site.txt":
        parsed = normalize_site_target(raw_target)
        if parsed is None:
            return {
                "dict_name": dict_name,
                "valid_target": False,
                "normalized_target": "",
                "matched": False,
                "matched_rule": None,
            }
        matched_rule = match_black_asset_site(raw_target)
        scheme_prefix = f"{parsed.scheme}://" if parsed.scheme else ""
        host_fmt = f"[{parsed.host}]" if ":" in parsed.host else parsed.host
        port_suffix = ""
        if parsed.port is not None:
            if not parsed.scheme or parsed.port != DEFAULT_SCHEME_PORTS.get(parsed.scheme):
                port_suffix = f":{parsed.port}"
        path_part = parsed.path if parsed.path != "/" or parsed.query else ""
        query_part = f"?{parsed.query}" if parsed.query else ""
        normalized = f"{scheme_prefix}{host_fmt}{port_suffix}{path_part}{query_part}"
        return {
            "dict_name": dict_name,
            "valid_target": True,
            "normalized_target": normalized,
            "matched": matched_rule is not None,
            "matched_rule": matched_rule,
        }

    if dict_name in ("blackdomain.txt", "blackhexie.txt"):
        norm_domain = _normalize_domain_target(raw_target)
        if not norm_domain or "." not in norm_domain:
            return {
                "dict_name": dict_name,
                "valid_target": False,
                "normalized_target": "",
                "matched": False,
                "matched_rule": None,
            }
        matched_rule = (
            match_black_domain(norm_domain)
            if dict_name == "blackdomain.txt"
            else match_black_hexie(norm_domain)
        )
        return {
            "dict_name": dict_name,
            "valid_target": True,
            "normalized_target": norm_domain,
            "matched": matched_rule is not None,
            "matched_rule": matched_rule,
        }

    return {
        "dict_name": dict_name,
        "valid_target": False,
        "normalized_target": "",
        "matched": False,
        "matched_rule": None,
    }
