import re
import ipaddress
import tld
from app.config import Config

blackdomain_list = None
blackhexie_list = None


def check_domain_black(domain):
    from app.utils import get_logger
    logger = get_logger()

    if not domain or not isinstance(domain, str):
        return False

    norm_domain = domain.strip().lower().rstrip(".")
    if not norm_domain:
        return False

    global blackdomain_list
    global blackhexie_list

    # 1. blackdomain.txt：默认走文件指纹热加载；若测试/外部显式注入内存列表则向后兼容
    if blackdomain_list is None:
        from app.utils.blacklist import match_black_domain
        if match_black_domain(norm_domain) is not None:
            return True
    else:
        for item in blackdomain_list:
            item = str(item).strip().lstrip("\ufeff").lower().rstrip(".")
            if not item or item.startswith("#"):
                continue
            if "*" in item or "?" in item:
                literal = re.sub(r"[*?.\[\]:]", "", item)
                if not literal or "." not in item:
                    continue
                if item.startswith("*."):
                    suffix = item[2:]
                    if "*" not in suffix and "?" not in suffix:
                        if norm_domain.endswith("." + suffix) and len(norm_domain) > len(suffix) + 1:
                            return True
                        continue
                    pat = r"^.+\." + "".join(".*" if c == "*" else ("." if c == "?" else re.escape(c)) for c in suffix) + r"$"
                else:
                    pat = r"^" + "".join(".*" if c == "*" else ("." if c == "?" else re.escape(c)) for c in item) + r"$"
                if re.match(pat, norm_domain):
                    return True
            elif norm_domain == item or norm_domain.endswith("." + item):
                return True

    # 2. blackhexie.txt：默认走文件指纹热加载；若测试/外部显式注入内存列表则向后兼容
    if blackhexie_list is None:
        from app.utils.blacklist import match_black_hexie
        if match_black_hexie(norm_domain) is not None:
            return True
    else:
        try:
            _, _, subdomain = tld.parse_tld(norm_domain, fix_protocol=True, fail_silently=True)
            if subdomain:
                subdomain_lower = subdomain.lower()
                for item in blackhexie_list:
                    item = str(item).strip().lstrip("\ufeff")
                    if item and not item.startswith("#") and item.lower() in subdomain_lower:
                        return True
        except Exception as e:
            logger.warning("Error on: {}, {}".format(domain, e))
            return False

    return False


def is_forbidden_domain(domain):
    if not domain or not isinstance(domain, str):
        return False

    norm_domain = domain.strip().lower()
    if not norm_domain:
        return False
    if "://" in norm_domain:
        norm_domain = norm_domain.split("://", 1)[1]
    for sep in ("/", "?", "#"):
        if sep in norm_domain:
            norm_domain = norm_domain.split(sep, 1)[0]
    if "@" in norm_domain:
        norm_domain = norm_domain.rsplit("@", 1)[1]
    if ":" in norm_domain and not norm_domain.startswith("["):
        host_part, port_part = norm_domain.rsplit(":", 1)
        if port_part.isdigit():
            norm_domain = host_part
    norm_domain = norm_domain.strip().rstrip(".")
    if not norm_domain:
        return False

    from app.utils.security_policy import get_security_policy
    _, forbidden_domains = get_security_policy()

    for f_domain in forbidden_domains:
        if not f_domain or not isinstance(f_domain, str):
            continue
        norm_forbidden = f_domain.strip().lower().rstrip(".")
        if not norm_forbidden:
            continue
        if norm_domain == norm_forbidden or norm_domain.endswith("." + norm_forbidden):
            return True

    return False


def is_valid_domain(domain):
    from app.utils import domain_parsed
    if not domain or not isinstance(domain, str):
        return False

    if any(ch.isspace() for ch in domain):
        return False

    if "." not in domain or domain.startswith(".") or domain.endswith(".") or ".." in domain:
        return False

    if len(domain) > 253:
        return False

    try:
        ascii_domain = domain.encode("idna").decode("ascii") if not domain.isascii() else domain
    except UnicodeError:
        return False

    if len(ascii_domain) > 253:
        return False

    label_re = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
    for label in ascii_domain.split("."):
        if not label_re.match(label):
            return False

    # 不允许下发特殊二级域名
    if ascii_domain.lower() in ["com.cn", "gov.cn", "edu.cn"]:
        return False

    if domain_parsed(domain):
        return True

    return False


def is_valid_fuzz_domain(domain):
    from app.utils import domain_parsed
    if not domain or not isinstance(domain, str):
        return False

    if "{fuzz}" not in domain:
        return False

    candidate = domain.replace("{fuzz}", "12fuzz12")
    if not is_valid_domain(candidate):
        return False

    parsed = domain_parsed(candidate)
    if not parsed:
        return False

    if "12fuzz12" in parsed['fld']:
        return False

    return True


def extract_fuzz_parent_domain(domain):
    """提取合法 fuzz 域名中位于最后一个 {fuzz} 标签之后的静态父域后缀。"""
    if not domain or not isinstance(domain, str) or "{fuzz}" not in domain:
        return ""

    norm = domain.strip().lower().rstrip(".")
    labels = norm.split(".")
    fuzz_indices = [idx for idx, label in enumerate(labels) if "{fuzz}" in label]
    if not fuzz_indices:
        return ""

    parent_labels = labels[fuzz_indices[-1] + 1:]
    return ".".join(parent_labels)


_ORIG_CHECK_DOMAIN_BLACK = check_domain_black
_ORIG_IS_FORBIDDEN_DOMAIN = is_forbidden_domain


def build_domain_block_checker():
    """
    构建批量域名黑名单/禁止域判定器：
    按批次快照热重载规则与安全策略，避免 MassDNS/AltDNS 大字典写盘时逐条触发
    文件 stat 与策略版本校验；若调用方在测试中 patch 了底层校验函数则自动回退动态调用。
    """
    from app import utils as app_utils
    from app.utils import blacklist as bl
    from app.utils.security_policy import get_security_policy

    check_black_fn = (
        check_domain_black
        if check_domain_black is not _ORIG_CHECK_DOMAIN_BLACK
        else getattr(app_utils, "check_domain_black", check_domain_black)
    )
    forbid_fn = (
        is_forbidden_domain
        if is_forbidden_domain is not _ORIG_IS_FORBIDDEN_DOMAIN
        else getattr(app_utils, "is_forbidden_domain", is_forbidden_domain)
    )
    if check_black_fn is not _ORIG_CHECK_DOMAIN_BLACK or forbid_fn is not _ORIG_IS_FORBIDDEN_DOMAIN:
        return lambda d: bool(check_black_fn(d) or forbid_fn(d))

    try:
        _, raw_forbidden = get_security_policy()
    except Exception:
        raw_forbidden = getattr(Config, "FORBIDDEN_DOMAINS", []) or []

    forbidden_domains = tuple(
        f.strip().lower().rstrip(".")
        for f in (raw_forbidden or [])
        if isinstance(f, str) and f.strip().rstrip(".")
    )

    if blackdomain_list is None:
        domain_rules = bl.get_black_domain_rules()
    else:
        parsed_rules = []
        for raw_line in blackdomain_list:
            rule, _ = bl.parse_domain_blacklist_rule(raw_line)
            if rule is not None:
                parsed_rules.append(rule)
        domain_rules = tuple(parsed_rules)

    if blackhexie_list is None:
        raw_hexie = bl.get_black_hexie_rules()
        hexie_rules = tuple(r.lower() for r in raw_hexie if r)
    else:
        hexie_rules = tuple(
            str(item).strip().lstrip("\ufeff").lower()
            for item in blackhexie_list
            if str(item).strip().lstrip("\ufeff") and not str(item).strip().lstrip("\ufeff").startswith("#")
        )

    if not forbidden_domains and not domain_rules and not hexie_rules:
        return lambda _d: False

    match_domain_rule = bl._match_domain_rule

    def _is_blocked(domain):
        if not domain or not isinstance(domain, str):
            return False
        norm = domain.strip().lower().rstrip(".")
        if not norm:
            return False

        for f_dom in forbidden_domains:
            if norm == f_dom or norm.endswith("." + f_dom):
                return True

        for rule in domain_rules:
            if match_domain_rule(rule, norm):
                return True

        if hexie_rules and any(h in norm for h in hexie_rules):
            try:
                _, _, subdomain = tld.parse_tld(norm, fix_protocol=True, fail_silently=True)
                if subdomain:
                    sub_lower = subdomain.lower()
                    for h in hexie_rules:
                        if h in sub_lower:
                            return True
            except Exception:
                return False

        return False

    return _is_blocked


def is_in_scope(src_domain, target_domain):
    from app.utils import get_fld

    fld1 = get_fld(src_domain)
    fld2 = get_fld(target_domain)

    if not fld1 or not fld2:
        return False

    if fld1 != fld2:
        return False

    if src_domain == target_domain:
        return True

    return src_domain.endswith("."+target_domain)


def is_in_scopes(domain, scopes):
    for target_scope in scopes:
        if is_in_scope(domain, target_scope):
            return True

    return False




def extract_dynamic_ip_from_domain(domain: str):
    """
    从子域名中提取潜在的 IPv4 结构。
    支持格式：
      - 117-187-206-224.example.com
      - 117_187_206_224.example.com
      - node-117-187-206-224.example.com
      - ip-117-187-206-224.example.com
      - edge-117-187-206-224.example.com
    返回标准的 IPv4 字符串，若无则返回 None
    """
    if not domain or not isinstance(domain, str):
        return None
        
    pattern = r'(?:^|[._-])(?:(?:node|ip|edge|host|server|cdn|pcdn)[._-])?(\d{1,3})[-_.](\d{1,3})[-_.](\d{1,3})[-_.](\d{1,3})(?:[._-]|$)'
    m = re.search(pattern, domain.lower())
    if not m:
        return None
        
    try:
        octets = [int(g) for g in m.groups()]
        if all(0 <= o <= 255 for o in octets):
            return '.'.join(map(str, octets))
    except Exception:
        pass
    return None


def is_private_or_reserved_ip(ip_str: str) -> bool:
    """判断是否为 RFC1918 私网/回环/保留 IP（这些 IP 坚决不视为 CDN 噪音，予以豁免保留）"""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        return ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved or ip_obj.is_link_local
    except Exception:
        return False


def is_dynamic_ip_edge_domain(domain: str, resolved_ips=None, strict_dns: bool = True) -> bool:
    """
    双重自指校验：
    1. 域名中提取出有效 IPv4
    2. 该 IP 属于公网 IP（非内网私有 IP，RFC1918 豁免）
    3. 如果提供了 resolved_ips，则要求 extracted_ip 必须存在于 resolved_ips 中（100% 确定性）
    4. 若未提供 resolved_ips 且 strict_dns=True，则保持保守策略返回 False，避免无 DNS 解析下的静态误判
    """
    extracted_ip = extract_dynamic_ip_from_domain(domain)
    if not extracted_ip:
        return False
        
    # RFC 1918 私网 IP 豁免保护（内网资产极高价值，绝不拦截）
    if is_private_or_reserved_ip(extracted_ip):
        return False
        
    # 如果有 DNS 解析结果，必须严格自指匹配
    if resolved_ips is not None:
        if isinstance(resolved_ips, (list, set, tuple)):
            return extracted_ip in resolved_ips
        elif isinstance(resolved_ips, str):
            return extracted_ip == resolved_ips
    elif strict_dns:
        return False
            
    return True

