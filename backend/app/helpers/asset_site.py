from app import utils
from .scope import get_scope_by_scope_id


def build_show_filed_map(fields):
    q = {}
    for field in fields:
        q[field] = 1

    return q


def find_site_info_by_scope_id(scope_id):
    query = {
        "scope_id": scope_id
    }
    fields = ["site", "title", "status", "body_length", "simhash", "tag", "consecutive_error_count"]
    show_map = build_show_filed_map(fields)
    items = utils.conn_db('asset_site').find(query, show_map)
    return items


def find_site_by_scope_id(scope_id):
    query = {
        "scope_id": scope_id
    }
    items = utils.conn_db('asset_site').distinct("site", query)
    return list(items)


# 检查用户提交的站点，判断是否符合范围（支持域名后缀、单 IP、CIDR 与 IPv4 区间并集覆盖）
def check_asset_site_in_scope(site: str, scope_array: list) -> bool:
    import ipaddress
    from urllib.parse import urlparse
    from app.utils.ip import ip_in_scope, parse_ip_interval
    from app.utils.domain import is_in_scopes

    raw = str(site or "").strip()
    if not raw or not scope_array:
        return False

    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        host = urlparse(candidate).hostname
    except ValueError:
        return False

    if not host:
        return False

    host = host.strip().lower().rstrip(".")
    if not host:
        return False

    try:
        ip_obj = ipaddress.ip_address(host)
        if getattr(ip_obj, "ipv4_mapped", None):
            host = str(ip_obj.ipv4_mapped)
        is_ip_host = True
    except ValueError:
        is_ip_host = False

    if is_ip_host:
        return bool(ip_in_scope(host, scope_array))

    domain_scopes = [
        str(s).strip().lower().rstrip(".")
        for s in scope_array
        if s and parse_ip_interval(str(s)) is None
    ]
    return bool(domain_scopes and is_in_scopes(host, domain_scopes))


# 用户提交的站点，判断出哪些是不符合范围的
def find_asset_site_not_in_scope(sites: list, scope_id: str) -> list:
    from .scope import _extract_scope_arrays

    ret = []
    scopes = get_scope_by_scope_id(scope_id)
    if not scopes:
        return list(sites or [])
    domain_array, ip_array = _extract_scope_arrays(scopes)
    scope_array = list(dict.fromkeys(domain_array + ip_array))
    for site in sites:
        if not check_asset_site_in_scope(site, scope_array):
            ret.append(site)

    return ret

