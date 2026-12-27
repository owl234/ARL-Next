import os
import re

try:
    import geoip2.database
except Exception:
    geoip2 = None

from app.config import Config
from .IPy import IP
from .xdb_searcher import XdbSearcher
from .geo_pinyin import parse_ip2region_record


def _parse_ip_spec(target):
    """
    单一 IP 目标解析器，返回 (version, start_int, end_int, canonical_str, is_v4_task_target)；
    非法输入返回 None。
    - IPv4 区间（a.b.c.d-e.f.g.h / a.b.c.d-e，start <= end）：规整为全写或单 IP，is_v4_task_target=True
    - CIDR（IPv4/IPv6，拒绝数字前缀前导零）：规整为网络地址（/32、/128 收敛为单 IP），
      仅 IPv4 且十进制前缀（0..32）标记 is_v4_task_target=True
    - 单 IP（IPv4/IPv6）：规整为标准地址，仅 IPv4 标记 is_v4_task_target=True
    """
    import ipaddress

    if not isinstance(target, str):
        return None
    raw = target.strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None

    if "-" in raw:
        parts = raw.split("-")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return None
        left, right = parts
        try:
            start_ip = ipaddress.IPv4Address(left)
            if re.fullmatch(r"\d+", right):
                end_ip = ipaddress.IPv4Address(f"{left.rsplit('.', 1)[0]}.{right}")
            else:
                end_ip = ipaddress.IPv4Address(right)
        except ValueError:
            return None
        if int(start_ip) > int(end_ip):
            return None
        canonical = str(start_ip) if start_ip == end_ip else f"{start_ip}-{end_ip}"
        return (4, int(start_ip), int(end_ip), canonical, True)

    if "/" in raw:
        parts = raw.split("/")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return None
        if parts[1].isdigit() and len(parts[1]) > 1 and parts[1].startswith("0"):
            return None
        try:
            net = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            return None
        canonical = str(net.network_address) if net.prefixlen == net.max_prefixlen else str(net)
        is_v4_task = net.version == 4 and bool(re.fullmatch(r"0|[1-9]\d?", parts[1]))
        return (net.version, int(net.network_address), int(net.broadcast_address), canonical, is_v4_task)

    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return None
    return (addr.version, int(addr), int(addr), str(addr), addr.version == 4)


def parse_ip_interval(target):
    """
    将单 IP（IPv4/IPv6）、CIDR（IPv4/IPv6）或 IPv4 区间（a.b.c.d-e.f.g.h / a.b.c.d-e）
    解析为闭区间 (version, start_int, end_int)；非法输入返回 None。
    """
    spec = _parse_ip_spec(target)
    return None if spec is None else (spec[0], spec[1], spec[2])


def normalize_ip_target(target):
    """
    将目标 IP / CIDR / IPv4 区间规整为标准存储表示（无日志副作用）：
    - 单 IP（含 /32、/128 及起止相同的 IPv4 区间）→ 单 IP（如 192.168.0.1）
    - 显式 CIDR → 标准网络地址表示（如 192.168.0.1/28 -> 192.168.0.0/28）
    - IPv4 区间（a.b.c.d-e 或 a.b.c.d-e.f.g.h，start < end）→ 全写区间（如 192.168.0.1-192.168.0.15）
    """
    spec = _parse_ip_spec(target)
    return None if spec is None else spec[3]


def is_vaild_ip_target(ip):
    spec = _parse_ip_spec(ip)
    return bool(spec is not None and spec[4])


def is_v4_ip(ip_str):
    import ipaddress
    try:
        return isinstance(ipaddress.ip_address(str(ip_str).strip("[]")), ipaddress.IPv4Address)
    except (ValueError, TypeError):
        return False


def is_v6_ip(ip_str):
    import ipaddress
    try:
        return isinstance(ipaddress.ip_address(str(ip_str).strip("[]")), ipaddress.IPv6Address)
    except (ValueError, TypeError):
        return False


def transfer_ip_scope(target):
    """
    将目标 IP、CIDR 或 IPv4 区间规整为标准资产范围表示方法
    """
    from . import get_logger
    logger = get_logger()

    normalized = normalize_ip_target(target)
    if normalized is None:
        logger.warning("error on ip_scope {}".format(target))
    return normalized


def expand_ip_target_for_nmap(target):
    """
    将单个目标转换为 Nmap 原生可扫描的目标列表：
    - IPv4 区间（a.b.c.d-e.f.g.h / a.b.c.d-e）通过 summarize_address_range 精确拆分为最少 CIDR（最多 62 段）
    - 单 IP、CIDR 及其他目标原样返回
    """
    import ipaddress

    if not isinstance(target, str):
        return []
    raw = target.strip()
    if not raw:
        return []
    if "-" in raw:
        parsed = parse_ip_interval(raw)
        if parsed is not None and parsed[0] == 4:
            _, start_int, end_int = parsed
            start_ip = ipaddress.IPv4Address(start_int)
            end_ip = ipaddress.IPv4Address(end_int)
            if start_ip == end_ip:
                return [str(start_ip)]
            return [
                str(net.network_address) if net.prefixlen == 32 else str(net)
                for net in ipaddress.summarize_address_range(start_ip, end_ip)
            ]
    return [raw]


def expand_targets_for_nmap(targets):
    """批量展开目标列表（兼容字符串或可迭代对象）为去重保序的 Nmap 目标列表。"""
    if not targets:
        return []
    raw_items = [targets] if isinstance(targets, str) else targets
    result = []
    seen = set()
    for item in raw_items:
        if not item:
            continue
        for token in str(item).split():
            for expanded in expand_ip_target_for_nmap(token):
                if expanded not in seen:
                    seen.add(expanded)
                    result.append(expanded)
    return result


def not_in_black_ips(target):
    """Reject any overlap with a blocked network, including ranges and CIDRs."""
    import ipaddress
    from . import get_logger
    from app.utils.security_policy import get_security_policy
    logger = get_logger()

    def interval(value):
        value = str(value).strip()
        if '-' in value:
            first, last = value.split('-', 1)
            start = ipaddress.ip_address(first)
            if start.version == 4 and last.isdigit():
                last = first.rsplit('.', 1)[0] + '.' + last
            end = ipaddress.ip_address(last)
            if start.version != end.version or int(start) > int(end):
                raise ValueError('Invalid IP range')
            return start.version, int(start), int(end)
        if '/' in value:
            network = ipaddress.ip_network(value, strict=False)
            return network.version, int(network.network_address), int(network.broadcast_address)
        address = ipaddress.ip_address(value)
        if getattr(address, 'ipv4_mapped', None):
            address = address.ipv4_mapped
        return address.version, int(address), int(address)

    try:
        black_ips, _ = get_security_policy()
        version, first, last = interval(target)
        for blocked in black_ips:
            try:
                blocked_version, blocked_first, blocked_last = interval(blocked)
            except Exception as be:
                logger.warning("invalid black_ips entry {}: {}".format(blocked, be))
                continue
            if version == blocked_version and first <= blocked_last and blocked_first <= last:
                return False
    except Exception as e:
        logger.warning("error on check black ip {} {}".format(target, e))
        return False

    return True


import threading

_asn_reader = None
_city_reader = None
_xdb_searcher = None

_asn_lock = threading.Lock()
_city_lock = threading.Lock()
_xdb_lock = threading.Lock()


def _resolve_db_path(configured_path, default_filename):
    """
    智能解析数据库路径：
    1. 优先使用配置文件中的绝对路径（如容器内 /code/backend/GeoLite2/...）
    2. 若文件不存在，自动尝试本地仓库中的相对路径 (../GeoLite2/...)，保证宿主机与容器内外均可运行
    """
    if configured_path and os.path.isfile(configured_path):
        return configured_path

    curr_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(curr_dir, "../../GeoLite2", default_filename),
        os.path.join(os.getcwd(), "backend/GeoLite2", default_filename),
        os.path.join(os.getcwd(), "GeoLite2", default_filename),
        os.path.join("/code/backend/GeoLite2", default_filename),
        os.path.join("/code/GeoLite2", default_filename),
        os.path.join("/data/GeoLite2", default_filename),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p

    return None


def _get_asn_reader():
    global _asn_reader
    if _asn_reader is None:
        with _asn_lock:
            if _asn_reader is None:
                if geoip2 is None:
                    _asn_reader = False
                    return None
                db_path = _resolve_db_path(Config.GEOIP_ASN, "GeoLite2-ASN.mmdb")
                if db_path:
                    try:
                        _asn_reader = geoip2.database.Reader(db_path)
                    except Exception:
                        _asn_reader = False
                else:
                    _asn_reader = False
    return _asn_reader if _asn_reader is not False else None


def _get_city_reader():
    global _city_reader
    if _city_reader is None:
        with _city_lock:
            if _city_reader is None:
                if geoip2 is None:
                    _city_reader = False
                    return None
                db_path = _resolve_db_path(Config.GEOIP_CITY, "GeoLite2-City.mmdb")
                if db_path:
                    try:
                        _city_reader = geoip2.database.Reader(db_path)
                    except Exception:
                        _city_reader = False
                else:
                    _city_reader = False
    return _city_reader if _city_reader is not False else None


def _get_xdb_searcher():
    global _xdb_searcher
    if _xdb_searcher is None:
        with _xdb_lock:
            if _xdb_searcher is None:
                configured = getattr(Config, "GEOIP_IP2REGION", "")
                db_path = _resolve_db_path(configured, "ip2region_v4.xdb")
                if db_path:
                    try:
                        _xdb_searcher = XdbSearcher.load_from_file(db_path)
                    except Exception:
                        _xdb_searcher = False
                else:
                    _xdb_searcher = False
    return _xdb_searcher if _xdb_searcher is not False else None


def get_ip_asn(ip):
    from . import get_logger
    logger = get_logger()
    item = {}
    try:
        reader = _get_asn_reader()
        if reader:
            response = reader.asn(ip)
            item["number"] = response.autonomous_system_number
            item["organization"] = response.autonomous_system_organization
    except Exception as e:
        logger.debug("{} {}".format(e, ip))

    # 若 MaxMind 未能解析出 organization，尝试从 ip2region 获取 ISP 补充
    if not item.get("organization"):
        try:
            xdb = _get_xdb_searcher()
            if xdb:
                raw_info = xdb.search(ip)
                if raw_info:
                    parsed = parse_ip2region_record(raw_info)
                    if parsed.get("isp"):
                        item["organization"] = parsed["isp"]
        except Exception as e:
            logger.debug("xdb asn fallback error: {} {}".format(e, ip))

    return item


def get_ip_city(ip):
    from . import get_logger
    logger = get_logger()
    geo_data = {}

    # 1. 尝试从 MaxMind GeoLite2 获取国际信息与基础经纬度
    try:
        reader = _get_city_reader()
        if reader:
            response = reader.city(ip)
            geo_data = {
                "city": response.city.name,
                "latitude": response.location.latitude,
                "longitude": response.location.longitude,
                "country_name": response.country.name,
                "country_code": response.country.iso_code,
                "region_name": response.subdivisions.most_specific.name,
                "region_code": response.subdivisions.most_specific.iso_code,
            }
    except Exception as e:
        logger.debug("GeoLite2 lookup exception: {} {}".format(e, ip))

    # 2. 尝试从 ip2region 获取高精度国内省份、城市与 ISP
    xdb_geo = {}
    try:
        xdb = _get_xdb_searcher()
        if xdb:
            raw_str = xdb.search(ip)
            if raw_str:
                xdb_geo = parse_ip2region_record(raw_str)
    except Exception as e:
        logger.debug("xdb lookup exception: {} {}".format(e, ip))

    # 3. 双轨结果深度融合 (Dual-Track Graceful Fusion)
    if not geo_data and not xdb_geo:
        return {}

    if not geo_data:
        # GeoLite2 缺失时完全采用 xdb_geo
        return {
            "city": xdb_geo.get("city"),
            "latitude": None,
            "longitude": None,
            "country_name": xdb_geo.get("country_name"),
            "country_code": xdb_geo.get("country_code"),
            "region_name": xdb_geo.get("region_name"),
            "region_code": xdb_geo.get("region_code"),
            "isp": xdb_geo.get("isp"),
        }

    if not xdb_geo:
        # xdb 缺失时采用 geo_data
        return geo_data

    # 两者均存在时进行智能融合：
    # 中国境内 IP 优先使用 ip2region 的省份、城市及国别信息，保留 GeoLite2 的经纬度
    if xdb_geo.get("country_code") == "CN":
        geo_data["country_name"] = "China"
        geo_data["country_code"] = "CN"
        if xdb_geo.get("region_name"):
            geo_data["region_name"] = xdb_geo["region_name"]
        if xdb_geo.get("region_code"):
            geo_data["region_code"] = xdb_geo["region_code"]
        if xdb_geo.get("city"):
            geo_data["city"] = xdb_geo["city"]
        if xdb_geo.get("isp"):
            geo_data["isp"] = xdb_geo["isp"]
    else:
        # 海外 IP：以 GeoLite2 为准，若缺少 city/region 则由 xdb 补充
        if not geo_data.get("city") and xdb_geo.get("city"):
            geo_data["city"] = xdb_geo["city"]
        if not geo_data.get("region_name") and xdb_geo.get("region_name"):
            geo_data["region_name"] = xdb_geo["region_name"]
        if xdb_geo.get("isp"):
            geo_data["isp"] = xdb_geo["isp"]

    return geo_data


def get_ip_type(ip):
    from . import get_logger
    logger = get_logger()
    try:
        # 国内好多企业把这两个段当成内网域名
        if ip.startswith("9.") or ip.startswith("11."):
            return "PRIVATE"

        ip_type = IP(ip).iptype()

        # 为了方便全部设置为 PRIVATE
        if ip_type in ["CARRIER_GRADE_NAT", "LOOPBACK", "RESERVED"]:
            return "PRIVATE"

        return ip_type

    except Exception as e:
        logger.warning("{} {}".format(e, ip))
        return "ERROR"


def ip_in_scope(ip, scope_list):
    """
    基于闭区间并集覆盖判定目标（单 IP / CIDR / IPv4 区间）是否完整落入 scope_list 覆盖范围内。
    """
    target_interval = parse_ip_interval(ip)
    if target_interval is None:
        return False

    target_ver, t_start, t_end = target_interval
    intervals = []
    for item in scope_list or []:
        parsed = parse_ip_interval(item)
        if parsed is not None and parsed[0] == target_ver:
            intervals.append((parsed[1], parsed[2]))

    if not intervals:
        return False

    intervals.sort()
    merged = [intervals[0]]
    for s, e in intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e + 1:
            if e > prev_e:
                merged[-1] = (prev_s, e)
        else:
            merged.append((s, e))

    for m_s, m_e in merged:
        if m_s <= t_start and t_end <= m_e:
            return True
    return False

