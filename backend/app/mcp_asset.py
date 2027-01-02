#coding: utf-8
"""
全链路资产画像聚合核心逻辑 (从 app/routes/mcp.py 下沉独立解耦)
供 REST API (/api/mcp/asset_profile) 与 原生异步 MCP SSE 服务 (app/mcp_server.py) 共同复用。
"""

import copy
import datetime
import ipaddress
import os
import re
import threading
import time
from bson import ObjectId
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

from app import utils
from app.utils import get_logger
from app.helpers.asset_scope_filter import (
    ScopeFilterError,
    UNASSIGNED_GROUP_ID,
    enrich_items_with_scope_meta,
    resolve_asset_scope_filter,
)

logger = get_logger()

_SUMMARY_CACHE_LOCK = threading.Lock()
_SUMMARY_CACHE: dict[tuple, tuple[float, dict]] = {}
_SUMMARY_CACHE_MAX_SIZE = 128
_PROFILE_CACHE_LOCK = threading.Lock()
_PROFILE_CACHE: dict[tuple, tuple[float, dict]] = {}
_PROFILE_CACHE_MAX_SIZE = 256
MCP_DISPATCH_DEDUP_WINDOW_SECONDS = 600
MCP_SKIPPED_SEED_SITES_HINT = (
    " The addresses in skipped_seed_sites were not probed by this call; pass force=true to submit them in a new task."
    " Addresses on a port excluded by the policy or in the site blacklist will still not be probed."
)
MCP_MAX_PAGE = 10_000
MCP_MAX_SKIP = 1_000_000
MCP_VULN_FALLBACK_MAX_SCAN = 10_000


def _get_summary_cache_ttl() -> float:
    raw = os.environ.get("ARL_MCP_SUMMARY_CACHE_TTL", "30").strip()
    try:
        return max(0.0, min(300.0, float(raw)))
    except ValueError:
        return 30.0


def _get_profile_cache_ttl() -> float:
    raw = os.environ.get("ARL_MCP_PROFILE_CACHE_TTL", "30").strip()
    try:
        return max(0.0, min(300.0, float(raw)))
    except ValueError:
        return 30.0


def clear_mcp_summary_cache():
    """清空攻击面鸟瞰短期缓存（供测试或主动刷新使用）。"""
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE.clear()


def clear_mcp_profile_cache():
    """清空单目标资产画像短期缓存（供测试或主动刷新使用）。"""
    with _PROFILE_CACHE_LOCK:
        _PROFILE_CACHE.clear()


def _clean_empty(val):
    """递归剥离字典/列表中的空值，并将 BSON 时间等非原生 JSON 类型安全格式化"""
    if isinstance(val, dict):
        cleaned = {k: _clean_empty(v) for k, v in val.items()}
        return {k: v for k, v in cleaned.items() if v not in (None, "", [], {})}
    if isinstance(val, list):
        cleaned = [_clean_empty(v) for v in val]
        return [v for v in cleaned if v not in (None, "", [], {})]
    if isinstance(val, datetime.datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, datetime.date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, str):
        s = val.strip()
        return s if s and s not in ("-", "None", "null") else None
    if isinstance(val, ObjectId):
        return None
    return val


def build_asset_profile(target: str, task_id: str = "", scope_id: str = ""):
    """全链路资产画像聚合器：单次查询跨集合关联 IP、端口服务、Web指纹、证书、漏洞与泄露。
    支持传入可选 scope_id 限定资产组 asset_* 集合范围并内置短期内存缓存。"""
    target = str(target or "").strip()
    task_id = str(task_id or "").strip()
    scope_id = str(scope_id or "").strip()
    if not target:
        return {"code": 400, "message": "Target parameter is required"}
    if task_id and scope_id:
        return {"code": 400, "status": "error", "message": "scope_id and task_id cannot be specified together"}
    if task_id and (len(task_id) != 24 or not ObjectId.is_valid(task_id)):
        return {"code": 400, "status": "error", "message": "Invalid 24-character task_id"}
    if scope_id and (len(scope_id) != 24 or not ObjectId.is_valid(scope_id)):
        return {"code": 400, "status": "error", "message": "Invalid 24-character scope_id"}

    cache_ttl = _get_profile_cache_ttl()
    cache_key = None
    if cache_ttl > 0:
        anchor_coll = utils.conn_db("asset_site" if scope_id else "site")
        cache_key = (id(anchor_coll), target.lower(), task_id, scope_id)
        now_mono = time.monotonic()
        with _PROFILE_CACHE_LOCK:
            cached_entry = _PROFILE_CACHE.get(cache_key)
            if cached_entry and (now_mono - cached_entry[0]) < cache_ttl:
                return copy.deepcopy(cached_entry[1])

    # 1. 规范化输入标的（支持 IPv4 / IPv6 / 域名 / URL）
    def _is_valid_ip(val: str) -> bool:
        if not val:
            return False
        try:
            ipaddress.ip_address(val.strip("[]"))
            return True
        except ValueError:
            return False

    is_ip = _is_valid_ip(target)
    hostname = None
    target_ip = None
    url_target = None

    if "://" in target or target.startswith(("http:", "https:")):
        parsed = urlparse(target)
        hostname = (parsed.hostname or "").strip("[]").lower()
        url_target = target
        if _is_valid_ip(hostname):
            target_ip = hostname
    elif is_ip:
        target_ip = target.strip("[]")
    else:
        if ":" in target and not target.startswith("[") and not target.endswith(":"):
            hostname = target.split(":", 1)[0].strip()
        else:
            hostname = target.strip("[]").strip()
        # 防御形如 example.com/api/v1 的无协议头 URL 路径残留
        hostname = hostname.split("/")[0].strip().rstrip(".").lower()

    task_filter = {}
    if task_id and len(task_id) == 24:
        task_filter["task_id"] = task_id
    scope_filter = {"scope_id": scope_id} if scope_id else {}

    def _query_collection(base_name: str, query_dict: dict, *, projection=None, limit: int = 20):
        """按 scope_id / task_id / 全局优先级查询对应集合，传入 scope_id 时直接命中 asset_* 索引切片。"""
        if scope_filter:
            scoped_q = {**query_dict, **scope_filter}
            coll = utils.conn_db(f"asset_{base_name}")
            cur = coll.find(scoped_q, projection) if projection else coll.find(scoped_q)
            return list(cur.sort("_id", -1).limit(limit))
        base_q = {**query_dict, **task_filter} if task_filter else query_dict
        base_coll = utils.conn_db(base_name)
        cur = base_coll.find(base_q, projection) if projection else base_coll.find(base_q)
        docs = list(cur.sort("_id", -1).limit(limit))
        if not docs and not task_filter:
            asset_coll = utils.conn_db(f"asset_{base_name}")
            cur_asset = asset_coll.find(query_dict, projection) if projection else asset_coll.find(query_dict)
            docs = list(cur_asset.sort("_id", -1).limit(limit))
        return docs

    profile = {"target": target}
    resolved_ips = set()
    if target_ip:
        resolved_ips.add(target_ip)

    related_domains = set()
    if hostname:
        related_domains.add(hostname)

    # 2. DNS / Domain 解析层
    if hostname:
        domain_docs = _query_collection("domain", {"domain": hostname}, limit=5)

        for doc in domain_docs:
            ips = doc.get("ips") or []
            if isinstance(ips, list):
                for ip in ips:
                    if isinstance(ip, str) and ip.strip():
                        resolved_ips.add(ip.strip())
            elif isinstance(ips, str) and ips.strip():
                resolved_ips.add(ips.strip())

            rec_val = doc.get("record_value") or doc.get("record")
            if rec_val:
                if isinstance(rec_val, list):
                    for v in rec_val:
                        if isinstance(v, str) and _is_valid_ip(v.strip()):
                            resolved_ips.add(v.strip())
                elif isinstance(rec_val, str) and _is_valid_ip(rec_val.strip()):
                    resolved_ips.add(rec_val.strip())
        # 若 domain/asset_domain 未命中，兜底从 site/asset_site 提取该主机的解析 IP（先精确 hostname 命中索引）
        if not resolved_ips:
            site_ip_docs = _query_collection("site", {"hostname": hostname}, projection={"ip": 1}, limit=5)
            if not site_ip_docs:
                site_ip_docs = _query_collection(
                    "site",
                    {"site": {"$regex": f"^https?://{re.escape(hostname)}(:[0-9]+)?(/.*)?$"}},
                    projection={"ip": 1},
                    limit=5,
                )
            for sdoc in site_ip_docs:
                sip = str(sdoc.get("ip") or "").strip()
                if _is_valid_ip(sip):
                    resolved_ips.add(sip)
    elif is_ip:
        domain_docs = _query_collection(
            "domain",
            {"$or": [{"ips": target_ip}, {"record_value": target_ip}, {"record": target_ip}]},
            limit=10,
        )
        for doc in domain_docs:
            d = doc.get("domain")
            if d:
                related_domains.add(d)

    if resolved_ips:
        profile["resolved_ips"] = sorted(list(resolved_ips))
    if related_domains and not hostname:
        profile["related_domains"] = sorted(list(related_domains))

    all_ips_to_query = list(resolved_ips)

    # 构造左锚定（Left-Anchored）URL 正则，利用 B-Tree 索引前缀加速，规避无锚点正则全表扫描
    dom_url_prefix = None
    if hostname:
        escaped_dom = re.escape(hostname)
        dom_url_prefix = f"^https?://(?:[^/@:]*@)?(?:[a-zA-Z0-9.-]+\\.)?{escaped_dom}(?::\\d+)?(?:/|$)"

    ips_url_prefix = None
    if all_ips_to_query:
        valid_ips = [re.escape(ip) for ip in all_ips_to_query[:15] if ip]
        if valid_ips:
            ips_url_prefix = f"^https?://(?:[^/@:]*@)?(?:{'|'.join(valid_ips)})(?::\\d+)?(?:/|$)"

    url_prefixes = [p for p in (dom_url_prefix, ips_url_prefix) if p]
    combined_url_prefix = "|".join(url_prefixes) if url_prefixes else f"^https?://(?:[^/@:]*@)?{re.escape(target)}(?::\\d+)?(?:/|$)"

    exact_targets = {target}
    if hostname:
        exact_targets.add(hostname)
    if url_target:
        exact_targets.add(url_target)
        exact_targets.add(url_target.rstrip("/"))
    for ip in all_ips_to_query:
        exact_targets.add(ip)
    exact_target_list = list(exact_targets)

    # 精确 site URL 候选集（用于 fileleak/wih 优先命中 B-Tree site 索引）
    exact_site_set = set(exact_targets)
    if hostname:
        exact_site_set.add(f"http://{hostname}")
        exact_site_set.add(f"https://{hostname}")
    for ip in all_ips_to_query[:10]:
        exact_site_set.add(f"http://{ip}")
        exact_site_set.add(f"https://{ip}")
    exact_site_candidates = list(exact_site_set)

    # 3~6. 并行查询 IP/服务、Web站点/证书、漏洞、文件泄露与 WIH
    def _fetch_network():
        ports_map = {}
        geo_parts = []
        asn_info = None
        os_info_name = None
        if not all_ips_to_query:
            return geo_parts, asn_info, os_info_name, ports_map

        ip_docs = _query_collection("ip", {"ip": {"$in": all_ips_to_query}}, limit=20)

        for doc in ip_docs:
            if not geo_parts:
                geo = doc.get("geo_city", {})
                if isinstance(geo, dict):
                    parts = [p for p in [geo.get("country_name"), geo.get("region_name"), geo.get("city")] if p and str(p) not in ('None', 'null', '0')]
                    clean_geo = []
                    for g in parts:
                        if not clean_geo or clean_geo[-1] != g:
                            clean_geo.append(g)
                    if clean_geo:
                        geo_parts = clean_geo
            if not asn_info:
                asn = doc.get("geo_asn", {})
                if isinstance(asn, dict) and asn.get("organization"):
                    asn_info = asn.get("organization")
            if not os_info_name:
                os_doc = doc.get("os_info", {})
                if isinstance(os_doc, dict) and os_doc.get("name"):
                    os_info_name = os_doc.get("name")
            port_list = doc.get("port_info", [])
            if isinstance(port_list, list):
                for p in port_list:
                    if isinstance(p, dict) and "port_id" in p:
                        pid = p.get("port_id")
                        ports_map[pid] = {
                            "port": pid,
                            "service": p.get("service_name"),
                            "product": p.get("product"),
                            "version": p.get("version")
                        }

        srv_docs = _query_collection(
            "service",
            {"$or": [{"service_info.ip": {"$in": all_ips_to_query}}, {"ip": {"$in": all_ips_to_query}}]},
            limit=50,
        )
        for s in srv_docs:
            srv_info = s.get("service_info", {}) if isinstance(s.get("service_info"), dict) else {}
            pid = srv_info.get("port_id") or s.get("port_id") or s.get("port")
            if pid:
                p_item = ports_map.get(pid, {"port": pid})
                p_item["service"] = s.get("service_name") or srv_info.get("service_name") or p_item.get("service")
                p_item["product"] = srv_info.get("product") or s.get("product") or p_item.get("product")
                p_item["version"] = srv_info.get("version") or s.get("version") or p_item.get("version")
                ports_map[pid] = p_item
        return geo_parts, asn_info, os_info_name, ports_map

    def _fetch_web_and_cert():
        primary_exact = []
        if hostname:
            primary_exact.append({"hostname": hostname})
        if url_target:
            primary_exact.append({"site": url_target})

        ip_conditions = []
        if target_ip:
            ip_conditions.append({"ip": target_ip})
        elif resolved_ips:
            ip_conditions.append({"ip": {"$in": list(resolved_ips)}})

        web_list = []
        same_ip_sites = []
        same_ip_sites_total = 0
        cert_list = []
        seen_sites = set()
        site_proj = {"favicon.data": 0, "body": 0, "header": 0, "headers": 0}

        def _extract_site_entry(s):
            fingers = []
            f_data = s.get("finger", [])
            if isinstance(f_data, list):
                for f in f_data:
                    if isinstance(f, dict) and f.get("name"):
                        fingers.append(f.get("name"))
                    elif isinstance(f, str) and f.strip():
                        fingers.append(f.strip())
            return {
                "url": s.get("site"),
                "status": s.get("status"),
                "title": s.get("title"),
                "fingerprints": fingers,
            }

        def _extract_ssl_cert(s):
            ssl_info = s.get("ssl_cert", {})
            if isinstance(ssl_info, dict) and ssl_info:
                cert_item = {
                    "subject": ssl_info.get("subject_dn") or ssl_info.get("subject"),
                    "issuer": ssl_info.get("issuer_dn") or ssl_info.get("issuer"),
                    "sans": ssl_info.get("extensions", {}).get("subjectAltName") if isinstance(ssl_info.get("extensions"), dict) else None,
                    "end_date": ssl_info.get("validity", {}).get("end") if isinstance(ssl_info.get("validity"), dict) else None
                }
                if any(cert_item.values()):
                    return cert_item
            return None

        if hostname:
            # 1. 优先精确命中当前 hostname / url_target（利用 B-Tree 索引），无命中时再兜底正则
            primary_exact_q = {"$or": primary_exact} if len(primary_exact) > 1 else primary_exact[0]
            primary_docs = _query_collection("site", primary_exact_q, projection=site_proj, limit=20)
            if not primary_docs:
                primary_docs = _query_collection(
                    "site",
                    {"site": {"$regex": f"^https?://{re.escape(hostname)}(:[0-9]+)?(/.*)?$"}},
                    projection=site_proj,
                    limit=20,
                )
            for s in primary_docs:
                s_url = s.get("site")
                if not s_url or s_url in seen_sites:
                    continue
                seen_sites.add(s_url)
                web_list.append(_extract_site_entry(s))
                c_item = _extract_ssl_cert(s)
                if c_item:
                    cert_list.append(c_item)

            # 2. 同 IP 旁站单独归入 same_ip_sites（最多展示 10 条），兼顾旁站视野与主画像纯净度
            if ip_conditions:
                sibling_q = {"$or": ip_conditions} if len(ip_conditions) > 1 else ip_conditions[0]
                sibling_docs = _query_collection("site", sibling_q, projection=site_proj, limit=30)
                for s in sibling_docs:
                    s_url = s.get("site")
                    if not s_url or s_url in seen_sites:
                        continue
                    s_host = (s.get("hostname") or urlparse(s_url).hostname or "").strip("[]").lower()
                    seen_sites.add(s_url)
                    if s_host == hostname:
                        web_list.append(_extract_site_entry(s))
                        c_item = _extract_ssl_cert(s)
                        if c_item:
                            cert_list.append(c_item)
                    else:
                        same_ip_sites_total += 1
                        if len(same_ip_sites) < 10:
                            same_ip_sites.append(_extract_site_entry(s))
        elif ip_conditions:
            # 纯 IP 查询保持原有口径：该 IP 上全部站点归入 web
            ip_q = {"$or": ip_conditions} if len(ip_conditions) > 1 else ip_conditions[0]
            site_docs = _query_collection("site", ip_q, projection=site_proj, limit=20)
            for s in site_docs:
                s_url = s.get("site")
                if not s_url or s_url in seen_sites:
                    continue
                seen_sites.add(s_url)
                web_list.append(_extract_site_entry(s))
                c_item = _extract_ssl_cert(s)
                if c_item:
                    cert_list.append(c_item)

        # 只读透出站点人工时间线笔记（控制条数与单条长度，避免画像上下文膨胀）
        if web_list or same_ip_sites:
            try:
                from app.services import site_note_service

                all_site_urls = [entry.get("url") for entry in web_list + same_ip_sites if entry.get("url")]
                all_keys = [site_note_service.normalize_site_key(u) for u in all_site_urls]
                summaries_map = site_note_service.get_site_note_summaries_map(all_keys)
                primary_keys = [site_note_service.normalize_site_key(entry.get("url") or "") for entry in web_list if entry.get("url")]
                notes_map = (
                    site_note_service.get_site_notes_map(
                        primary_keys,
                        max_per_site=site_note_service.MCP_PROFILE_MAX_NOTES,
                    )
                    if primary_keys
                    else {}
                )
                for entry in web_list:
                    key = site_note_service.normalize_site_key(entry.get("url") or "")
                    summary = summaries_map.get(key)
                    if summary and summary.get("note_count", 0) > 0:
                        entry["note_count"] = summary["note_count"]
                        entry["notes"] = site_note_service.format_notes_for_mcp_profile(notes_map.get(key, []))
                for entry in same_ip_sites:
                    key = site_note_service.normalize_site_key(entry.get("url") or "")
                    summary = summaries_map.get(key)
                    if summary and summary.get("note_count", 0) > 0:
                        entry["note_count"] = summary["note_count"]
                        entry["latest_note"] = summary.get("latest_note") or ""
            except Exception as note_err:
                logger.warning("build_asset_profile enrich site notes error: %s", note_err)

        if not cert_list and all_ips_to_query:
            cert_docs = _query_collection("cert", {"ip": {"$in": all_ips_to_query}}, limit=5)
            for c in cert_docs:
                c_data = c.get("cert", {}) if isinstance(c.get("cert"), dict) else {}
                cert_item = {
                    "subject": c_data.get("subject_dn") or c_data.get("subject"),
                    "issuer": c_data.get("issuer_dn") or c_data.get("issuer"),
                    "sans": c_data.get("extensions", {}).get("subjectAltName") if isinstance(c_data.get("extensions"), dict) else None,
                    "end_date": c_data.get("validity", {}).get("end") if isinstance(c_data.get("validity"), dict) else None
                }
                if any(cert_item.values()):
                    cert_list.append(cert_item)
                    break
        return web_list, same_ip_sites, same_ip_sites_total, cert_list

    def _fetch_vulns():
        vulns_list = []
        vuln_or = [
            {"target": {"$in": exact_target_list}},
            {"target": {"$regex": combined_url_prefix, "$options": "i"}},
            {"url": {"$regex": combined_url_prefix, "$options": "i"}},
        ]
        if hostname:
            vuln_or.append({"target": {"$regex": f"^{re.escape(hostname)}(?::\\d+)?$", "$options": "i"}})

        vuln_docs = _query_collection("vuln", {"$or": vuln_or}, limit=100)
        for v in vuln_docs:
            vulns_list.append({
                "name": v.get("vul_name") or v.get("vuln_name"),
                "category": v.get("vul_category") or v.get("vuln_type"),
                "severity": v.get("severity", "high"),
                "target": v.get("target")
            })

        nuclei_or = [
            {"target": {"$in": exact_target_list}},
            {"host": {"$in": exact_target_list}},
            {"target": {"$regex": combined_url_prefix, "$options": "i"}},
            {"vuln_url": {"$regex": combined_url_prefix, "$options": "i"}},
        ]
        if hostname:
            dom_hp = f"^(?:[a-zA-Z0-9.-]+\\.)?{re.escape(hostname)}(?::\\d+)?$"
            nuclei_or.append({"target": {"$regex": dom_hp, "$options": "i"}})
            nuclei_or.append({"vuln_url": {"$regex": dom_hp, "$options": "i"}})
        if all_ips_to_query:
            valid_ips = [re.escape(ip) for ip in all_ips_to_query[:15] if ip]
            if valid_ips:
                ip_hp = f"^(?:\\[?(?:{'|'.join(valid_ips)})\\]?)(?::\\d+)?$"
                nuclei_or.append({"target": {"$regex": ip_hp}})
                nuclei_or.append({"vuln_url": {"$regex": ip_hp}})
        nuclei_docs = _query_collection("nuclei_result", {"$or": nuclei_or}, limit=100)
        for n in nuclei_docs:
            vulns_list.append({
                "name": n.get("vuln_name"),
                "severity": n.get("vuln_severity"),
                "target": n.get("vuln_url") or n.get("target"),
                "template_id": n.get("template_id"),
                "template_source": n.get("template_source") or "community",
                "plugin": "nuclei"
            })
        return vulns_list

    def _fetch_leaks():
        leaks_list = []
        # 优先使用精确 site / url B-Tree 索引点查，未命中再回退前缀正则，大幅减少全表扫描
        leak_docs = _query_collection(
            "fileleak",
            {"$or": [{"site": {"$in": exact_site_candidates}}, {"url": {"$in": exact_target_list}}]},
            limit=50,
        )
        if not leak_docs:
            leak_docs = _query_collection(
                "fileleak",
                {"url": {"$regex": combined_url_prefix, "$options": "i"}},
                limit=50,
            )
        for lk in leak_docs:
            leaks_list.append({
                "url": lk.get("url"),
                "title": lk.get("title"),
                "status": lk.get("status_code")
            })

        wih_docs = _query_collection("wih", {"site": {"$in": exact_site_candidates}}, limit=50)
        if not wih_docs:
            wih_docs = _query_collection(
                "wih",
                {
                    "$or": [
                        {"site": {"$regex": combined_url_prefix, "$options": "i"}},
                        {"url": {"$regex": combined_url_prefix, "$options": "i"}},
                    ]
                },
                limit=50,
            )
        for w in wih_docs:
            leaks_list.append({
                "type": w.get("record_type"),
                "content": w.get("content")
            })
        return leaks_list

    tasks = {
        "network": _fetch_network,
        "web_cert": _fetch_web_and_cert,
        "vulns": _fetch_vulns,
        "leaks": _fetch_leaks,
    }
    task_results = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        future_map = {executor.submit(fn): name for name, fn in tasks.items()}
        for future in as_completed(future_map):
            name = future_map[future]
            try:
                task_results[name] = future.result()
            except Exception as ex:
                logger.warning(f"MCP build_asset_profile subtask {name} error: {ex}")

    geo_parts, asn_info, os_info_name, ports_map = task_results.get("network", ([], None, None, {}))
    if geo_parts:
        profile["geo"] = "/".join(geo_parts)
    if asn_info:
        profile["asn"] = asn_info
    if os_info_name:
        profile["os"] = os_info_name
    if ports_map:
        sorted_ports = sorted(ports_map.values(), key=lambda x: x.get("port", 0))
        if len(sorted_ports) > 100:
            profile["ports"] = sorted_ports[:100]
            profile["_meta_ports_total"] = len(sorted_ports)
            profile["_meta_ports_truncated"] = True
        else:
            profile["ports"] = sorted_ports

    web_list, same_ip_sites, same_ip_sites_total, cert_list = task_results.get("web_cert", ([], [], 0, []))
    if web_list:
        profile["web"] = web_list[0] if len(web_list) == 1 else web_list
    if same_ip_sites:
        profile["same_ip_sites"] = same_ip_sites
        if same_ip_sites_total > len(same_ip_sites):
            profile["_meta_same_ip_sites_total"] = same_ip_sites_total
    if cert_list:
        profile["cert"] = cert_list[0] if len(cert_list) == 1 else cert_list

    vulns_list = task_results.get("vulns", [])
    if vulns_list:
        seen_vuln = set()
        dedup_vulns = []
        for v in vulns_list:
            key = (v.get("name"), v.get("target"))
            if key not in seen_vuln:
                seen_vuln.add(key)
                dedup_vulns.append(v)
        if len(dedup_vulns) > 100:
            profile["vulns"] = dedup_vulns[:100]
            profile["_meta_vulns_total"] = len(dedup_vulns)
            profile["_meta_vulns_truncated"] = True
        else:
            profile["vulns"] = dedup_vulns

    leaks_list = task_results.get("leaks", [])
    if leaks_list:
        profile["leaks"] = leaks_list

    # 7. 递归剔除 null 与空结构
    clean_profile = _clean_empty(profile)

    if not clean_profile or list(clean_profile.keys()) == ["target"]:
        result_payload = {
            "status": "not_found",
            "target": target,
            "tip": "未在 ARL 检索到该资产记录"
        }
    else:
        result_payload = clean_profile

    if cache_key is not None and cache_ttl > 0:
        now_mono = time.monotonic()
        with _PROFILE_CACHE_LOCK:
            if len(_PROFILE_CACHE) >= _PROFILE_CACHE_MAX_SIZE:
                expired_keys = [k for k, (ts, _) in _PROFILE_CACHE.items() if (now_mono - ts) >= cache_ttl]
                for ek in expired_keys:
                    _PROFILE_CACHE.pop(ek, None)
                while len(_PROFILE_CACHE) >= _PROFILE_CACHE_MAX_SIZE:
                    oldest_key = min(_PROFILE_CACHE, key=lambda k: _PROFILE_CACHE[k][0])
                    _PROFILE_CACHE.pop(oldest_key, None)
            _PROFILE_CACHE[cache_key] = (now_mono, copy.deepcopy(result_payload))

    return result_payload


def build_enterprise_profile(target: str, category: str = "all", page: int = 1, size: int = 20, task_id: str = "") -> dict:
    """企业生态资产画像聚合器：自适应识别企业标的、关联资产组态势，并提供总览与分维度下钻"""
    target = (target or "").strip()
    task_id = (task_id or "").strip()
    category = (category or "all").strip().lower()

    allowed_categories = {"all", "web", "app", "mapp", "wechat", "weibo", "kapp", "invest"}
    if category not in allowed_categories:
        return {"code": 400, "status": "error", "message": f"Unsupported category '{category}'. Allowed: {sorted(list(allowed_categories))}"}

    try:
        page = min(2_147_483_647, max(1, int(page or 1)))
    except (ValueError, TypeError, OverflowError):
        page = 1

    try:
        size = min(max(1, int(size or 20)), 100)
    except (ValueError, TypeError, OverflowError):
        size = 20

    if not target and not task_id:
        return {"code": 400, "status": "error", "message": "Target parameter is required"}

    # 1. 任务/标的解析与定位
    task_doc = None
    if task_id:
        if not ObjectId.is_valid(task_id):
            return {'code': 400, 'status': 'error', 'message': 'Invalid enterprise task_id'}
        task_doc = utils.conn_db('icp_task').find_one({'_id': ObjectId(task_id)})
        if not task_doc:
            return {'status': 'not_found', 'task_id': task_id, 'message': 'Enterprise task not found'}

    if not task_doc:
        # 1a. 检查 target 是否为域名/URL（如 qq.com，自动反查归属企业主体）
        hostname = None
        if "://" in target or target.startswith(("http:", "https:")):
            parsed = urlparse(target)
            hostname = (parsed.hostname or "").strip("[]").lower()
        elif "." in target and not re.search(r'[\u4e00-\u9fa5\s]', target):
            hostname = target.split("/")[0].split(":")[0].strip().lower()

        if hostname:
            base_domain = hostname[4:] if hostname.startswith("www.") else hostname
            domain_query = {
                "query_type": "web",
                "$or": [{"domain": hostname}, {"domain": base_domain}, {"ym": hostname}, {"ym": base_domain}]
            }
            domain_doc = utils.conn_db('icp_asset').find_one(domain_query, sort=[("_id", -1)])
            if domain_doc:
                ent_name = domain_doc.get("companyName") or domain_doc.get("unitName")
                if ent_name:
                    target = ent_name
                if not task_doc and domain_doc.get("task_id"):
                    try:
                        task_doc = utils.conn_db('icp_task').find_one({"_id": ObjectId(domain_doc["task_id"])})
                    except Exception:
                        pass

        # 1b. 在 icp_task 中检索（优先精确匹配）
        if not task_doc:
            exact_query = {
                "$or": [
                    {"company_name": target},
                    {"target": target},
                    {"name": target}
                ]
            }
            task_doc = utils.conn_db('icp_task').find_one(exact_query, sort=[("_id", -1)])

        # 1c. 模糊检索与多候选识别
        if not task_doc:
            reg = {"$regex": re.escape(target), "$options": "i"}
            candidate_tasks = list(utils.conn_db('icp_task').find({
                "$or": [
                    {"company_name": reg},
                    {"name": reg},
                    {"target": reg}
                ]
            }).sort("_id", -1).limit(10))

            if len(candidate_tasks) == 1:
                task_doc = candidate_tasks[0]
            elif len(candidate_tasks) > 1:
                # 按企业名称去重
                distinct_tasks = {}
                for t in candidate_tasks:
                    c_name = (t.get("company_name") or t.get("target") or t.get("name") or "").strip()
                    if c_name and c_name not in distinct_tasks:
                        distinct_tasks[c_name] = t
                if len(distinct_tasks) == 1:
                    task_doc = list(distinct_tasks.values())[0]
                else:
                    candidates = []
                    for c_name, t in distinct_tasks.items():
                        t_id = str(t["_id"])
                        cnt = utils.conn_db('icp_asset').count_documents({"task_id": t_id})
                        candidates.append({
                            "name": c_name,
                            "task_id": t_id,
                            "asset_count": cnt,
                            "task_status": t.get("status", "done")
                        })
                    return {
                        "status": "multiple_candidates",
                        "target": target,
                        "tip": "检索到多家匹配的企业，请在下一次调用中使用更精确的企业全称或传入具体的 task_id",
                        "candidates": candidates
                    }

        # 1d. 在 asset_scope 中检索企业绑定信息
        if not task_doc:
            reg = {"$regex": re.escape(target), "$options": "i"}
            scope_doc = utils.conn_db('asset_scope').find_one({
                "$or": [
                    {"enterprise_name": reg},
                    {"name": reg}
                ]
            }, sort=[("_id", -1)])
            if scope_doc and scope_doc.get("synced_icp_task_id"):
                try:
                    task_doc = utils.conn_db('icp_task').find_one({"_id": ObjectId(scope_doc["synced_icp_task_id"])})
                except Exception:
                    pass

        # 1e. 在 icp_asset 中直接检索归属记录
        if not task_doc:
            reg = {"$regex": re.escape(target), "$options": "i"}
            sample_asset = utils.conn_db('icp_asset').find_one({
                "$or": [{"companyName": reg}, {"unitName": reg}]
            }, sort=[("_id", -1)])
            if sample_asset and sample_asset.get("task_id"):
                try:
                    task_doc = utils.conn_db('icp_task').find_one({"_id": ObjectId(sample_asset["task_id"])})
                except Exception:
                    pass

    # 依然未检索到企业数据 -> 明确返回只读 not_found 与操作指引
    if not task_doc:
        return {
            "status": "not_found",
            "target": target,
            "message": f"未在 ARL 资产库中检索到与【{target}】匹配的企业测绘记录",
            "suggestion": "可前往 ARL Web 控制台【资产组 -> 新建资产组 -> 企业全景测绘建组】，或确认名称/域名无误后重试"
        }

    resolved_task_id = str(task_doc["_id"])
    company_name = task_doc.get("company_name") or task_doc.get("target") or task_doc.get("name") or target

    # 2. 查询绑定的资产组网络暴露面态势 (ASM 协同)
    bound_scope_info = None
    synced_scope_id = task_doc.get("synced_scope_id")
    scope_record = None
    if synced_scope_id and len(str(synced_scope_id)) == 24:
        try:
            scope_record = utils.conn_db('asset_scope').find_one({"_id": ObjectId(synced_scope_id)})
        except Exception:
            pass

    if not scope_record:
        scope_record = utils.conn_db('asset_scope').find_one({
            "$or": [
                {"synced_icp_task_id": resolved_task_id},
                {"enterprise_name": company_name}
            ]
        })

    if scope_record:
        s_id = str(scope_record["_id"])
        domain_arr = scope_record.get("domain_array") or scope_record.get("scope_array") or []
        managed_domains = len(domain_arr) if isinstance(domain_arr, list) else 0
        live_sites = utils.conn_db('asset_site').count_documents({"scope_id": s_id})
        vulns_cnt = utils.conn_db('asset_vuln').count_documents({"scope_id": s_id}) + utils.conn_db('asset_nuclei_result').count_documents({"scope_id": s_id})
        bound_scope_info = {
            "scope_id": s_id,
            "scope_name": scope_record.get("name", ""),
            "managed_domains": managed_domains,
            "live_sites": live_sites,
            "unresolved_risks": vulns_cnt
        }

    # 3. 总览模式 (category == "all")
    if category == "all":
        categories_list = ["web", "app", "mapp", "wechat", "weibo", "kapp", "invest"]
        counts = {}
        for cat in categories_list:
            counts[cat] = utils.conn_db('icp_asset').count_documents({"task_id": resolved_task_id, "query_type": cat})
        counts["total"] = sum(counts.values())

        # 采集高频核心样本 Top 3~5
        samples = {}
        web_docs = list(utils.conn_db('icp_asset').find({"task_id": resolved_task_id, "query_type": "web"}).limit(5))
        if web_docs:
            samples["web_top"] = [
                {
                    "domain": d.get("domain") or d.get("ym"),
                    "service_name": d.get("serviceName") or d.get("webName"),
                    "licence": d.get("serviceLicence") or d.get("liscense")
                }
                for d in web_docs
            ]

        app_docs = list(utils.conn_db('icp_asset').find({"task_id": resolved_task_id, "query_type": "app"}).limit(3))
        if app_docs:
            samples["app_top"] = [
                {
                    "name": d.get("name") or d.get("serviceName"),
                    "category": d.get("category")
                }
                for d in app_docs
            ]

        mapp_docs = list(utils.conn_db('icp_asset').find({"task_id": resolved_task_id, "query_type": "mapp"}).limit(3))
        if mapp_docs:
            samples["mapp_top"] = [
                {
                    "name": d.get("name") or d.get("serviceName"),
                    "unit_name": d.get("unitName") or d.get("companyName")
                }
                for d in mapp_docs
            ]

        wechat_docs = list(utils.conn_db('icp_asset').find({"task_id": resolved_task_id, "query_type": "wechat"}).limit(3))
        if wechat_docs:
            samples["wechat_top"] = [
                {
                    "name": d.get("name") or d.get("title"),
                    "wechat_id": d.get("wechatId") or d.get("publicNum")
                }
                for d in wechat_docs
            ]

        invest_docs = list(utils.conn_db('icp_asset').find({"task_id": resolved_task_id, "query_type": "invest"}).limit(5))
        if invest_docs:
            samples["invest_top"] = [
                {
                    "company_name": d.get("name") or d.get("companyName"),
                    "ratio": d.get("percent") or d.get("ratio"),
                    "legal_person": d.get("legalPerson") or d.get("legalPersonName")
                }
                for d in invest_docs
            ]

        ent_info = {
            "name": company_name,
            "task_id": resolved_task_id,
            "task_status": task_doc.get("status", "done"),
            "task_type": task_doc.get("task_type", "icp"),
            "gid": task_doc.get("gid", ""),
            "bound_scope": bound_scope_info
        }

        overview = {
            "status": "success",
            "enterprise_info": ent_info,
            "asset_counts": counts,
            "samples": samples,
            "drilldown_guidance": {
                "tip": f"当前为【{company_name}】全景生态资产总览画像。若需查看某维度的完整资产列表，请传入对应 category 参数下钻查询（例如 category='web' 查询全量备案域名；category='invest' 查询子公司架构）；若需对特定域名探查开放端口与漏洞风险，请调用 get_asset_profile(target='xxx.com')。"
            }
        }
        return _clean_empty(overview)

    # 4. 维度明细下钻模式 (category in ["web", "app", "mapp", "wechat", "weibo", "kapp", "invest"])
    query_cond = {"task_id": resolved_task_id, "query_type": category}
    total = utils.conn_db('icp_asset').count_documents(query_cond)
    skip = (page - 1) * size
    cursor = [] if skip >= total else utils.conn_db('icp_asset').find(query_cond).skip(skip).limit(size)

    items = []
    for raw in cursor:
        item = {}
        if category == "web":
            item = {
                "domain": raw.get("domain") or raw.get("ym", ""),
                "service_name": raw.get("serviceName") or raw.get("webName") or raw.get("name", ""),
                "service_licence": raw.get("serviceLicence") or raw.get("liscense", ""),
                "unit_name": raw.get("unitName") or raw.get("companyName", ""),
                "update_time": raw.get("updateRecordTime") or raw.get("examineDate", ""),
                "home_url": raw.get("homeUrl", "")
            }
        elif category == "app":
            item = {
                "name": raw.get("name") or raw.get("serviceName", ""),
                "category": raw.get("category", ""),
                "service_licence": raw.get("serviceLicence") or raw.get("liscense", ""),
                "unit_name": raw.get("unitName") or raw.get("companyName", ""),
                "brief": raw.get("brief", "")
            }
        elif category == "mapp":
            item = {
                "name": raw.get("name") or raw.get("serviceName", ""),
                "category": raw.get("category", ""),
                "unit_name": raw.get("unitName") or raw.get("companyName", ""),
                "service_licence": raw.get("serviceLicence") or raw.get("liscense", "")
            }
        elif category == "wechat":
            item = {
                "name": raw.get("name") or raw.get("title", ""),
                "wechat_id": raw.get("wechatId") or raw.get("publicNum", ""),
                "unit_name": raw.get("unitName") or raw.get("companyName", ""),
                "brief": raw.get("brief", "")
            }
        elif category == "weibo":
            item = {
                "name": raw.get("name", ""),
                "home_url": raw.get("homeUrl", ""),
                "brief": raw.get("brief", "")
            }
        elif category == "kapp":
            item = {
                "name": raw.get("name") or raw.get("serviceName", ""),
                "unit_name": raw.get("unitName") or raw.get("companyName", ""),
                "service_licence": raw.get("serviceLicence", ""),
                "main_licence": raw.get("mainLicence", ""),
                "content_type": raw.get("contentTypeName", ""),
                "category": raw.get("category", "")
            }
        elif category == "invest":
            item = {
                "company_name": raw.get("name") or raw.get("companyName", ""),
                "ratio": raw.get("percent") or raw.get("ratio", ""),
                "legal_person": raw.get("legalPerson") or raw.get("legalPersonName", ""),
                "reg_status": raw.get("regStatus") or raw.get("status", ""),
                "reg_capital": raw.get("amount") or raw.get("regCapital", "")
            }
        cleaned_item = _clean_empty(item)
        if cleaned_item:
            items.append(cleaned_item)

    detail_result = {
        "status": "success",
        "enterprise_name": company_name,
        "task_id": resolved_task_id,
        "category": category,
        "pagination": {
            "page": page,
            "size": size,
            "total": total,
            "has_more": skip + len(items) < total
        },
        "items": items,
        "tip": f"已返回第 {page} 页数据（共 {total} 条）。若需探测特定资产技术暴露面，可调用 get_asset_profile(target='...')"
    }
    return _clean_empty(detail_result)


TOOL_GET_ASSET_PROFILE = {
    "name": "get_asset_profile",
    "description": "获取指定目标（站点URL/IP/子域名）的综合资产画像，包括解析IP、开放端口与服务、Web指纹与标题、SSL证书、已知漏洞及敏感泄露等关联情报。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "资产标的，支持域名 (如 example.com)、IP (如 192.0.2.1) 或站点 URL (如 https://example.com:8443)"
            },
            "task_id": {
                "type": "string",
                "description": "可选。24位任务 ID（与 scope_id 互斥）。若指定则锁定该任务上下文，未指定则智能匹配最新任务或全局资产"
            },
            "scope_id": {
                "type": "string",
                "description": "可选。24位资产组 ID（与 task_id 互斥）。传入时直接限定检索该资产组集合 asset_*，显著降低跨全库扫描开销；已知资产组时推荐传入"
            }
        },
        "required": ["target"]
    }
}

TOOL_GET_ENTERPRISE_PROFILE = {
    "name": "get_enterprise_profile",
    "description": "获取指定企业标的（企业全称、简称、备案域名如 qq.com 或备案号）的全景生态资产画像与组织架构（包括工商背景、ICP备案网站、移动APP、微信小程序、公众号、企业微博、快应用及投资控股关系）。支持按资产分类下钻分页查询。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "企业标的，支持企业工商全称（如'深圳市腾讯计算机系统有限公司'）、企业商业简称（如'腾讯'）、根域名（如'qq.com'，自动反查所属企业）或 ICP 备案主体/备案号"
            },
            "category": {
                "type": "string",
                "enum": ["all", "web", "app", "mapp", "wechat", "weibo", "kapp", "invest"],
                "default": "all",
                "description": "查询维度：'all'（默认总览画像与各维度统计指标）；'web'（网站备案域名）；'app'（移动应用）；'mapp'（微信小程序）；'wechat'（微信公众号）；'weibo'（企业微博）；'kapp'（快应用）；'invest'（对外投资与控股子公司）"
            },
            "page": {
                "type": "integer",
                "default": 1,
                "description": "下钻指定 category 时的页码（从 1 开始）"
            },
            "size": {
                "type": "integer",
                "default": 20,
                "description": "下钻指定 category 时每页记录条数（默认 20，最大 100）"
            },
            "task_id": {
                "type": "string",
                "description": "可选。24位企业测绘任务 ID。若指定则直接锁定该任务历史数据"
            }
        },
        "required": ["target"]
    }
}

MCP_MAX_SEARCH_LIMIT_MIN = 1
MCP_MAX_SEARCH_LIMIT_DEFAULT = 50
MCP_MAX_SEARCH_LIMIT_MAX = 1000
MCP_SEARCH_DEFAULT_LIMIT = 10
MCP_SEARCH_ASSET_TYPES = (
    "site",
    "domain",
    "ip",
    "vuln",
    "service",
    "fileleak",
    "wih",
    "url",
    "cert",
    "npoc_service",
)

TOOL_SEARCH_ASSETS = {
    "name": "search_assets",
    "description": "按关键字、结构化条件、任务 ID、资产组 ID（单个或多个）或集团 ID 分页检索 ARL 10 类资产与情报记录（site/domain/ip/vuln[含Nuclei]/service/fileleak/wih/url/cert/npoc_service），返回精简条目、本页条数（total/returned）与精确匹配总数（total_matched）。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "可选。检索关键字（site 支持 URL/标题/指纹/server；ip 支持 IP/端口号/服务名/产品；service 支持服务名/端口/产品/IP；vuln 同时检索 PoC 与 Nuclei；wih 支持内容/类型/站点；fileleak/url 支持 URL/站点/标题；cert 支持主体/颁发者/SAN/IP/端口；npoc_service 支持协议/主机/端口）"
            },
            "asset_type": {
                "type": "string",
                "enum": list(MCP_SEARCH_ASSET_TYPES),
                "default": "site",
                "description": "资产类别，默认为 site（可选 site, domain, ip, vuln, service, fileleak, wih, url, cert, npoc_service；其中 vuln 同时检索 PoC 漏洞与 Nuclei 结果）"
            },
            "task_id": {
                "type": "string",
                "description": "可选。24 位扫描任务 ID；传入时限定检索该任务产出的对应集合（与 scope_id / scope_ids / group_id 互斥）"
            },
            "scope_id": {
                "type": "string",
                "description": "可选。单个 24 位资产组 ID；传入时自动切换检索对应资产组集合 asset_*（与 task_id / scope_ids / group_id 互斥）"
            },
            "scope_ids": {
                "type": "string",
                "description": "可选。多个 24 位资产组 ID，逗号分隔（最多 100 个）；传入时联合检索所选资产组的 asset_* 集合（与 task_id / scope_id / group_id 互斥）"
            },
            "group_id": {
                "type": "string",
                "description": "可选。24 位集团 ID（或 'unassigned' 表示未归属集团）；传入时展开该集团下属资产组并检索对应 asset_* 集合（与 task_id / scope_id / scope_ids 互斥）"
            },
            "finger": {
                "type": "string",
                "description": "可选（适用于 site）。按 Web 指纹名称筛选（如 apollo-adminservice、Tengine、sunlogin、Spring Boot）"
            },
            "status_code": {
                "type": "integer",
                "description": "可选（适用于 site / fileleak / url）。按精确 HTTP 状态码筛选（如 200、403、302）"
            },
            "port": {
                "type": "integer",
                "minimum": 1,
                "maximum": 65535,
                "description": "可选（适用于 ip / service / cert / npoc_service）。按精确端口号筛选（如 5601、8088、22、6379）"
            },
            "service_name": {
                "type": "string",
                "description": "可选（适用于 ip / service / npoc_service）。按服务/协议名称筛选（如 ssh、http-proxy、mysql、socks5）"
            },
            "record_type": {
                "type": "string",
                "description": "可选（适用于 wih / domain）。wih 按记录类别筛选（如 password、secret_key、GCP_AK_ID、jwt_token、domain）；domain 按 DNS 解析类型筛选（如 A、CNAME）"
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "可选。分页页码（从 1 开始，默认 1）"
            },
            "limit": {
                "type": "integer",
                "minimum": MCP_MAX_SEARCH_LIMIT_MIN,
                "maximum": MCP_MAX_SEARCH_LIMIT_DEFAULT,
                "default": MCP_SEARCH_DEFAULT_LIMIT,
                "description": f"每页返回条目上限（{MCP_MAX_SEARCH_LIMIT_MIN}-{MCP_MAX_SEARCH_LIMIT_DEFAULT}，默认 {MCP_SEARCH_DEFAULT_LIMIT}）"
            }
        },
        "required": []
    }
}

TOOL_GET_TASK_STATUS = {
    "name": "get_task_status",
    "description": "查询指定 24 位任务 ID 的扫描进度、运行状态与资产统计摘要。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "24 位 ARL 扫描任务 ID"
            }
        },
        "required": ["task_id"]
    }
}

TOOL_LIST_TASKS = {
    "name": "list_tasks",
    "description": "分页列出 ARL 扫描任务，支持按名称/目标关键词与运行状态筛选，便于获取 task_id 及资产产出概况。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "可选。按任务名称或扫描目标模糊筛选"
            },
            "status": {
                "type": "string",
                "enum": ["all", "active", "running", "waiting", "done", "stop", "error", "abnormal"],
                "default": "all",
                "description": "可选。任务状态筛选，默认为 all（active=进行中+排队中，abnormal=异常失败+已停止）"
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "可选。页码（从 1 开始，默认 1）"
            },
            "size": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 20,
                "description": "可选。每页条数（1-50，默认 20）"
            }
        },
        "required": []
    }
}

TOOL_LIST_ASSET_GROUPS = {
    "name": "list_asset_groups",
    "description": "分页列出 ARL 资产组（含 scope_id、纳管范围预览及全维度资产精确计数：site/domain/ip/service/vuln/nuclei_result/fileleak/wih/url/stat_finger/cert/cip/npoc_service），便于后续按 scope_id 鸟瞰或检索暴露面。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "可选。按资产组名称、关联企业名或资产范围条目模糊筛选"
            },
            "scope_type": {
                "type": "string",
                "enum": ["all", "domain", "ip", "mixed"],
                "default": "all",
                "description": "可选。资产组类别，默认 all（domain=含域名资产组，ip=含 IP 资产组，mixed=混合资产组）"
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "可选。页码（从 1 开始，默认 1）"
            },
            "size": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 20,
                "description": "可选。每页条数（1-50，默认 20）"
            }
        },
        "required": []
    }
}

TOOL_LIST_POLICIES = {
    "name": "list_policies",
    "description": "分页列出 ARL 扫描策略模板（含 policy_id、是否默认与核心探测能力摘要），便于在 create_scan_task 中指定合适策略。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "可选。按策略名称或描述模糊筛选"
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "可选。页码（从 1 开始，默认 1）"
            },
            "size": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 20,
                "description": "可选。每页条数（1-50，默认 20）"
            }
        },
        "required": []
    }
}

TOOL_GET_ATTACK_SURFACE_SUMMARY = {
    "name": "get_attack_surface_summary",
    "description": "一跳获取指定资产组（scope_id / scope_ids）、集团（group_id）或扫描任务（task_id）的攻击面全局鸟瞰：全维度资产计数、Top Web 指纹分布（stat_finger）、Top 非标端口与网络服务分布、JS 情报（WIH）敏感类别计数、Top C 段（cip）、弱口令服务协议分布及漏洞摘要。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "scope_id": {
                "type": "string",
                "description": "可选。单个 24 位资产组 ID（与 scope_ids / group_id / task_id 互斥）"
            },
            "scope_ids": {
                "type": "string",
                "description": "可选。多个 24 位资产组 ID，逗号分隔（最多 100 个；与 scope_id / group_id / task_id 互斥）"
            },
            "group_id": {
                "type": "string",
                "description": "可选。24 位集团 ID（或 'unassigned' 表示未归属集团；与 scope_id / scope_ids / task_id 互斥）"
            },
            "task_id": {
                "type": "string",
                "description": "可选。24 位扫描任务 ID（与 scope_id / scope_ids / group_id 互斥）"
            },
            "top_n": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 15,
                "description": "可选。各聚合维度返回的 Top 条数上限（1-50，默认 15）"
            }
        },
        "required": []
    }
}

TOOL_LIST_ENTERPRISES = {
    "name": "list_enterprises",
    "description": "分页列出 ARL 资产库中全部企业全景测绘任务（icp_task，包括尚未创建资产组的企业），返回 task_id、企业名称、测绘状态、资产统计与关联资产组信息，便于进一步调用 get_enterprise_profile 下钻。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "可选。按企业名称、任务名、目标标识或关联资产组名模糊筛选"
            },
            "status": {
                "type": "string",
                "enum": ["all", "active", "running", "waiting", "done", "stop", "error", "abnormal"],
                "default": "all",
                "description": "可选。企业测绘任务状态筛选，默认 all"
            },
            "page": {
                "type": "integer",
                "minimum": 1,
                "default": 1,
                "description": "可选。页码（从 1 开始，默认 1）"
            },
            "size": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 20,
                "description": "可选。每页条数（1-50，默认 20）"
            }
        },
        "required": []
    }
}

TOOL_CREATE_SCAN_TASK = {
    "name": "create_scan_task",
    "description": "【受控调度】向 ARL 调度队列提交新的资产扫描任务（需启用工具开关并具备 task:dispatch 权限；内置 10 分钟同目标幂等去重，传入 scope_id 可强制校验目标处于该资产组范围内）。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "扫描任务名称"
            },
            "target": {
                "type": "string",
                "description": "扫描目标（多个目标以换行、空格或逗号分隔；支持域名、IPv4/CIDR/IP 区间及 http/https URL，URL 按主机名建任务，非缺省端口或路径会作为站点直接探测，探测时不带查询参数）"
            },
            "policy_id": {
                "type": "string",
                "description": "可选。24位扫描策略模板 ID；未传则使用系统默认策略"
            },
            "scope_id": {
                "type": "string",
                "description": "可选。24位授权资产组 ID；传入时强制执行资产组范围白名单校验并关联该资产组"
            },
            "force": {
                "type": "boolean",
                "default": False,
                "description": "可选。是否跳过 10 分钟同目标活跃/近期任务幂等去重（默认 false）；去重按主机判断，返回 skipped_seed_sites 时，其中的地址没有探测，传 true 会为它们新建任务，端口被策略排除或命中站点黑名单的仍不探测"
            }
        },
        "required": ["name", "target"]
    }
}

TOOL_STOP_SCAN_TASK = {
    "name": "stop_scan_task",
    "description": "【受控调度】紧急终止正在排队或进行中的 ARL 扫描任务。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "task_id": {
                "type": "string",
                "description": "24 位 ARL 扫描任务 ID"
            }
        },
        "required": ["task_id"]
    }
}

MCP_TOOL_DEFINITIONS = (
    TOOL_GET_ASSET_PROFILE,
    TOOL_GET_ENTERPRISE_PROFILE,
    TOOL_SEARCH_ASSETS,
    TOOL_GET_TASK_STATUS,
    TOOL_LIST_TASKS,
    TOOL_LIST_ASSET_GROUPS,
    TOOL_LIST_POLICIES,
    TOOL_GET_ATTACK_SURFACE_SUMMARY,
    TOOL_LIST_ENTERPRISES,
    TOOL_CREATE_SCAN_TASK,
    TOOL_STOP_SCAN_TASK,
)


def build_mcp_tool_definitions(max_search_limit: int = MCP_MAX_SEARCH_LIMIT_DEFAULT) -> list[dict]:
    """按当前全局策略构建 MCP 工具定义列表，确保 search_assets.limit 上限与策略实时一致"""
    try:
        parsed_max = int(max_search_limit)
    except (TypeError, ValueError):
        parsed_max = MCP_MAX_SEARCH_LIMIT_DEFAULT
    effective_max = min(MCP_MAX_SEARCH_LIMIT_MAX, max(MCP_MAX_SEARCH_LIMIT_MIN, parsed_max))
    effective_default = min(MCP_SEARCH_DEFAULT_LIMIT, effective_max)
    tools = []
    for tool in MCP_TOOL_DEFINITIONS:
        if tool.get("name") == "search_assets":
            search_tool = copy.deepcopy(tool)
            limit_prop = search_tool["inputSchema"]["properties"]["limit"]
            limit_prop["minimum"] = MCP_MAX_SEARCH_LIMIT_MIN
            limit_prop["maximum"] = effective_max
            limit_prop["default"] = effective_default
            limit_prop["description"] = (
                f"返回条目上限（{MCP_MAX_SEARCH_LIMIT_MIN}-{effective_max}，默认 {effective_default}）"
            )
            tools.append(search_tool)
        else:
            tools.append(tool)
    return tools


MCP_TASK_STATUS_LABEL = {
    "running": "进行中",
    "waiting": "排队中",
    "done": "已完成",
    "stop": "已停止",
    "error": "异常失败",
}


def _format_task_status_label(raw_status: str) -> str:
    """将后端任务状态值映射为全项目唯一中文文案，阶段状态显式标注为「进行中 · <阶段名>」。"""
    status_val = str(raw_status or "").strip()
    if not status_val:
        return "进行中"
    if status_val in MCP_TASK_STATUS_LABEL:
        return MCP_TASK_STATUS_LABEL[status_val]
    return f"进行中 · {status_val}"


def _max_page_for_size(bounded_size: int) -> int:
    return min(MCP_MAX_PAGE, (MCP_MAX_SKIP // max(1, bounded_size)) + 1)


def _parse_pagination(page, size, max_size: int = 50, default_size: int = 20):
    if isinstance(page, bool):
        return None, None, "Invalid integer parameter: page"
    if isinstance(size, bool):
        return None, None, "Invalid integer parameter: size"
    try:
        parsed_page = 1 if page in (None, "") else int(page)
    except (TypeError, ValueError, OverflowError):
        return None, None, "Invalid integer parameter: page"
    try:
        parsed_size = default_size if size in (None, "") else int(size)
    except (TypeError, ValueError, OverflowError):
        return None, None, "Invalid integer parameter: size"
    bounded_size = min(max_size, max(1, parsed_size))
    max_page = _max_page_for_size(bounded_size)
    bounded_page = min(max_page, max(1, parsed_page))
    return bounded_page, bounded_size, None


ASSET_GROUP_COUNT_COLLECTIONS = (
    ("site", "asset_site"),
    ("domain", "asset_domain"),
    ("ip", "asset_ip"),
    ("service", "asset_service"),
    ("vuln", "asset_vuln"),
    ("nuclei_result", "asset_nuclei_result"),
    ("fileleak", "asset_fileleak"),
    ("wih", "asset_wih"),
    ("url", "asset_url"),
    ("stat_finger", "asset_stat_finger"),
    ("cert", "asset_cert"),
    ("cip", "asset_cip"),
    ("npoc_service", "asset_npoc_service"),
)

_WIH_GENERIC_RECORD_TYPES = frozenset((
    "domain",
    "sub_domain",
    "subdomain",
    "ip",
    "path",
    "url",
    "email",
    "phone",
    "id_card",
    "icp",
    "link",
))


def _safe_count(coll, query: dict, fallback=None):
    """安全调用 count_documents，避免测试替身返回非整数时抛出异常。"""
    count_fn = getattr(coll, "count_documents", None)
    if callable(count_fn):
        try:
            val = count_fn(query)
            if isinstance(val, int) and not isinstance(val, bool):
                return val
        except Exception:
            pass
    return fallback


def _parse_optional_int(value, field_name: str, min_val: int, max_val: int):
    if value in (None, ""):
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid integer parameter: {field_name}"
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"Invalid integer parameter: {field_name}"
    if parsed < min_val or parsed > max_val:
        return None, f"Parameter {field_name} must be between {min_val} and {max_val}"
    return parsed, None


def _truncate_text(value, max_len: int = 160):
    if not isinstance(value, str):
        return value
    s = value.strip()
    if len(s) <= max_len:
        return s
    return s[:max_len] + "..."


def _count_by_scope_ids(collection_name: str, scope_ids: list[str]) -> dict[str, int]:
    """按 scope_id 列表批量统计资产组关联资产数量，优先单次聚合并在替身集合缺失 aggregate 时降级计数。"""
    if not scope_ids:
        return {}
    coll = utils.conn_db(collection_name)
    if hasattr(coll, "aggregate"):
        try:
            pipeline = [
                {"$match": {"scope_id": {"$in": scope_ids}}},
                {"$group": {"_id": "$scope_id", "count": {"$sum": 1}}},
            ]
            return {
                str(row["_id"]): int(row.get("count", 0))
                for row in coll.aggregate(pipeline)
                if isinstance(row, dict) and row.get("_id") is not None
            }
        except Exception:
            pass
    return {sid: int(_safe_count(coll, {"scope_id": sid}, fallback=0) or 0) for sid in scope_ids}


def _extract_finger_names(raw_finger) -> list[str]:
    names = []
    seen = set()
    if isinstance(raw_finger, list):
        for entry in raw_finger:
            if isinstance(entry, dict):
                name = str(entry.get("name") or "").strip()
            elif isinstance(entry, str):
                name = entry.strip()
            else:
                name = ""
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _compact_search_item(
    asset_type: str,
    doc: dict,
    *,
    scoped: bool = False,
    source_tag: str = "",
    match_port=None,
    match_service: str = "",
):
    """按资产类别裁剪冗余大字段，确保单页 50 条返回体积远低于客户端上下文阈值。"""
    if not isinstance(doc, dict):
        return None
    doc_id = str(doc["_id"]) if doc.get("_id") is not None else ""

    if asset_type == "site":
        compact = {
            "_id": doc_id,
            "site": doc.get("site"),
            "ip": doc.get("ip"),
            "title": _truncate_text(doc.get("title"), 120),
            "status": doc.get("status"),
            "http_server": _truncate_text(doc.get("http_server"), 80),
            "fingerprints": _extract_finger_names(doc.get("finger")),
            "tag": doc.get("tag"),
            "save_date": doc.get("save_date"),
            "updated_at": doc.get("updated_at"),
        }
        fav = doc.get("favicon")
        if isinstance(fav, dict) and fav.get("hash") is not None:
            compact["favicon"] = {"hash": fav.get("hash")}
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "domain":
        rec = doc.get("record")
        ips = doc.get("ips")
        compact = {
            "_id": doc_id,
            "domain": doc.get("domain"),
            "type": doc.get("type"),
            "record": rec[:10] if isinstance(rec, list) else rec,
            "ips": ips[:10] if isinstance(ips, list) else ips,
            "source": doc.get("source"),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "ip":
        raw_ports = doc.get("port_info") if isinstance(doc.get("port_info"), list) else []
        matched_ports = []
        other_ports = []
        svc_lower = match_service.lower() if match_service else ""
        for p in raw_ports:
            if not isinstance(p, dict) or p.get("port_id") is None:
                continue
            p_item = _clean_empty({
                "port": p.get("port_id"),
                "service": p.get("service_name"),
                "product": _truncate_text(p.get("product"), 60),
                "version": _truncate_text(p.get("version"), 40),
            })
            if not p_item:
                continue
            is_match = False
            if match_port is not None and p.get("port_id") == match_port:
                is_match = True
            elif svc_lower and (
                svc_lower in str(p.get("service_name") or "").lower()
                or svc_lower in str(p.get("product") or "").lower()
            ):
                is_match = True
            if is_match:
                matched_ports.append(p_item)
            else:
                other_ports.append(p_item)
        ordered_ports = (matched_ports + other_ports)[:30]
        geo_city = doc.get("geo_city") if isinstance(doc.get("geo_city"), dict) else {}
        geo_parts = []
        for g_part in (geo_city.get("country_name"), geo_city.get("region_name"), geo_city.get("city")):
            if g_part and str(g_part) not in ("None", "null", "0") and (not geo_parts or geo_parts[-1] != g_part):
                geo_parts.append(str(g_part))
        geo_asn = doc.get("geo_asn") if isinstance(doc.get("geo_asn"), dict) else {}
        os_info = doc.get("os_info") if isinstance(doc.get("os_info"), dict) else {}
        domains = doc.get("domain")
        compact = {
            "_id": doc_id,
            "ip": doc.get("ip"),
            "domain": domains[:10] if isinstance(domains, list) else domains,
            "ports": ordered_ports,
            "port_count": len(raw_ports) if raw_ports else None,
            "os": os_info.get("name"),
            "geo": "/".join(geo_parts) if geo_parts else None,
            "asn": geo_asn.get("organization"),
            "cdn_name": doc.get("cdn_name"),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "service":
        compact = {
            "_id": doc_id,
            "ip": doc.get("ip"),
            "port_id": doc.get("port_id"),
            "service_name": doc.get("service_name"),
            "product": _truncate_text(doc.get("product"), 80),
            "version": _truncate_text(doc.get("version"), 60),
            "target": doc.get("target"),
            "sources": doc.get("sources")[:5] if isinstance(doc.get("sources"), list) else doc.get("sources"),
            "save_date": doc.get("save_date"),
        }
        if compact.get("ip") is None and isinstance(doc.get("service_info"), list):
            compact["service_info"] = [
                _clean_empty({
                    "ip": si.get("ip"),
                    "port_id": si.get("port_id"),
                    "product": _truncate_text(si.get("product"), 60),
                    "version": _truncate_text(si.get("version"), 40),
                })
                for si in doc["service_info"][:10]
                if isinstance(si, dict)
            ]
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "vuln":
        compact = {
            "_id": doc_id,
            "source": source_tag or ("nuclei" if doc.get("template_id") else "poc"),
            "vul_name": doc.get("vul_name") or doc.get("vuln_name"),
            "severity": doc.get("severity") or doc.get("vuln_severity"),
            "template_id": doc.get("template_id"),
            "plugin_name": doc.get("plugin_name"),
            "app_name": doc.get("app_name"),
            "target": doc.get("target"),
            "vuln_url": _truncate_text(doc.get("vuln_url"), 240),
            "verify_data": _truncate_text(doc.get("verify_data"), 240),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "fileleak":
        compact = {
            "_id": doc_id,
            "url": _truncate_text(doc.get("url"), 260),
            "site": doc.get("site"),
            "status_code": doc.get("status_code"),
            "title": _truncate_text(doc.get("title"), 100),
            "content_length": doc.get("content_length"),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "wih":
        compact = {
            "_id": doc_id,
            "record_type": doc.get("record_type"),
            "content": _truncate_text(doc.get("content"), 200),
            "site": doc.get("site"),
            "source": _truncate_text(doc.get("source"), 200),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "url":
        compact = {
            "_id": doc_id,
            "url": _truncate_text(doc.get("url"), 280),
            "site": doc.get("site"),
            "status_code": doc.get("status_code"),
            "title": _truncate_text(doc.get("title"), 100),
            "content_length": doc.get("content_length"),
            "source": doc.get("source"),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "cert":
        cert_obj = doc.get("cert") if isinstance(doc.get("cert"), dict) else {}
        validity = cert_obj.get("validity") if isinstance(cert_obj.get("validity"), dict) else {}
        extensions = cert_obj.get("extensions") if isinstance(cert_obj.get("extensions"), dict) else {}
        compact = {
            "_id": doc_id,
            "ip": doc.get("ip"),
            "port": doc.get("port"),
            "subject_dn": _truncate_text(cert_obj.get("subject_dn"), 160),
            "issuer_dn": _truncate_text(cert_obj.get("issuer_dn"), 140),
            "not_before": validity.get("start"),
            "not_after": validity.get("end"),
            "san": _truncate_text(extensions.get("subjectAltName"), 240),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    if asset_type == "npoc_service":
        compact = {
            "_id": doc_id,
            "scheme": doc.get("scheme"),
            "host": doc.get("host"),
            "port": doc.get("port"),
            "target": doc.get("target"),
            "save_date": doc.get("save_date"),
        }
        if not scoped:
            compact["task_id"] = doc.get("task_id")
            compact["scope_id"] = doc.get("scope_id")
        return _clean_empty(compact)

    fallback = dict(doc)
    if doc_id:
        fallback["_id"] = doc_id
    return _clean_empty(fallback)


def search_mcp_assets(
    query: str = "",
    asset_type: str = "site",
    limit: int = MCP_SEARCH_DEFAULT_LIMIT,
    max_search_limit: int = MCP_MAX_SEARCH_LIMIT_DEFAULT,
    task_id: str = "",
    scope_id: str = "",
    page: int = 1,
    finger: str = "",
    status_code=None,
    port=None,
    service_name: str = "",
    record_type: str = "",
    scope_ids=None,
    group_id: str = "",
):
    """按关键词、结构化条件、任务 ID、资产组 ID（单/多选）或集团 ID 跨 10 类资产集合受限分页检索，供 Streamable HTTP / SSE / REST 通道共用"""
    raw_query = str(query or "").strip()
    tid = str(task_id or "").strip()
    sid = str(scope_id or "").strip()
    gid = str(group_id or "").strip()
    finger_kw = str(finger or "").strip()
    service_kw = str(service_name or "").strip()
    record_type_kw = str(record_type or "").strip()

    coll_name = str(asset_type or "site").strip().lower()
    if coll_name not in MCP_SEARCH_ASSET_TYPES:
        return {
            "status": "error",
            "message": f"Unsupported asset_type '{coll_name}'. Allowed: {list(MCP_SEARCH_ASSET_TYPES)}",
        }, True

    parsed_status_code, status_err = _parse_optional_int(status_code, "status_code", 100, 599)
    if status_err:
        return {"status": "error", "message": status_err}, True
    parsed_port, port_err = _parse_optional_int(port, "port", 1, 65535)
    if port_err:
        return {"status": "error", "message": port_err}, True

    try:
        resolved_scope = resolve_asset_scope_filter(
            scope_id=sid,
            scope_ids=scope_ids,
            group_id=gid,
            task_id=tid,
            strict_single_scope_id=True,
            allow_task_id=False,
            db_getter=utils.conn_db,
        )
    except ScopeFilterError as e:
        return {"status": "error", "message": str(e)}, True

    has_scope_filter = resolved_scope["has_scope_filter"]
    if not any((raw_query, tid, has_scope_filter, finger_kw, parsed_status_code is not None, parsed_port is not None, service_kw, record_type_kw)):
        return {
            "status": "error",
            "message": "At least one filter (query, task_id, scope_id, scope_ids, group_id, finger, status_code, port, service_name, or record_type) is required",
        }, True
    if tid and (len(tid) != 24 or not ObjectId.is_valid(tid)):
        return {"status": "error", "message": "Invalid 24-character task_id"}, True

    if isinstance(limit, bool):
        return {"status": "error", "message": "Invalid integer parameter: limit"}, True
    try:
        requested_limit = int(limit if limit not in (None, "") else MCP_SEARCH_DEFAULT_LIMIT)
    except (TypeError, ValueError, OverflowError):
        return {"status": "error", "message": "Invalid integer parameter: limit"}, True
    try:
        parsed_max = int(max_search_limit)
    except (TypeError, ValueError):
        parsed_max = MCP_MAX_SEARCH_LIMIT_DEFAULT
    effective_max = min(MCP_MAX_SEARCH_LIMIT_MAX, max(MCP_MAX_SEARCH_LIMIT_MIN, parsed_max))
    bounded_limit = min(max(requested_limit, MCP_MAX_SEARCH_LIMIT_MIN), effective_max)

    if isinstance(page, bool):
        return {"status": "error", "message": "Invalid integer parameter: page"}, True
    try:
        parsed_page = 1 if page in (None, "") else int(page)
    except (TypeError, ValueError, OverflowError):
        return {"status": "error", "message": "Invalid integer parameter: page"}, True
    max_page = _max_page_for_size(bounded_limit)
    bounded_page = min(max_page, max(1, parsed_page))
    skip = (bounded_page - 1) * bounded_limit

    use_asset_coll = has_scope_filter
    is_multi_scope = resolved_scope["filter_kind"] in ("scope_ids", "group_id")

    if resolved_scope["is_empty"]:
        db_coll_label = "asset_vuln+asset_nuclei_result" if coll_name == "vuln" else f"asset_{coll_name}"
        empty_payload = {
            "items": [],
            "total": 0,
            "returned": 0,
            "total_matched": 0,
            "type": coll_name,
            "page": bounded_page,
            "limit": bounded_limit,
            "max_search_limit": effective_max,
            "has_more": False,
            "truncated": False,
            "collection": db_coll_label,
            "group_id": resolved_scope["group_id"],
            "scope_ids": [],
        }
        return empty_payload, False

    clauses = []
    if tid:
        clauses.append({"task_id": tid})
    if use_asset_coll:
        clauses.append({"scope_id": resolved_scope["mongo_condition"]})

    query_port_int = None
    if raw_query.isascii() and raw_query.isdigit():
        parsed_q_port = int(raw_query)
        if 1 <= parsed_q_port <= 65535:
            query_port_int = parsed_q_port

    if coll_name == "site":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"site": {"$regex": escaped, "$options": "i"}},
                    {"title": {"$regex": escaped, "$options": "i"}},
                    {"hostname": {"$regex": escaped, "$options": "i"}},
                    {"finger.name": {"$regex": escaped, "$options": "i"}},
                    {"http_server": {"$regex": escaped, "$options": "i"}},
                    {"ip": {"$regex": escaped, "$options": "i"}},
                ]
            })
        if finger_kw:
            finger_clause = {"finger.name": {"$regex": re.escape(finger_kw), "$options": "i"}}
            # 优先借助体量极小的 stat_finger / asset_stat_finger 将大小写不敏感指纹名反解为精确键集合，
            # 命中 (scope_id, finger.name, status) 复合多键索引，规避万级站点全表正则扫描。
            if use_asset_coll or tid:
                stat_coll_name = "asset_stat_finger" if use_asset_coll else "stat_finger"
                stat_scope = {"scope_id": resolved_scope["mongo_condition"]} if use_asset_coll else {"task_id": tid}
                try:
                    stat_rows = list(
                        utils.conn_db(stat_coll_name)
                        .find(
                            {**stat_scope, "name": {"$regex": re.escape(finger_kw), "$options": "i"}},
                            {"name": 1},
                        )
                        .limit(50)
                    )
                    exact_names = [
                        str(r["name"])
                        for r in stat_rows
                        if isinstance(r, dict) and r.get("name")
                    ]
                    if exact_names:
                        finger_clause = (
                            {"finger.name": exact_names[0]}
                            if len(exact_names) == 1
                            else {"finger.name": {"$in": exact_names}}
                        )
                except Exception:
                    pass
            clauses.append(finger_clause)
        if parsed_status_code is not None:
            clauses.append({"status": parsed_status_code})
        if service_kw:
            clauses.append({"http_server": {"$regex": re.escape(service_kw), "$options": "i"}})
        if parsed_port is not None:
            clauses.append({"site": {"$regex": f":{parsed_port}(?:/|$)", "$options": "i"}})

    elif coll_name == "domain":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"domain": {"$regex": escaped, "$options": "i"}},
                    {"record": {"$regex": escaped, "$options": "i"}},
                    {"ips": {"$regex": escaped, "$options": "i"}},
                ]
            })
        if record_type_kw:
            clauses.append({"type": {"$regex": f"^{re.escape(record_type_kw)}$", "$options": "i"}})

    elif coll_name == "ip":
        if raw_query:
            escaped = re.escape(raw_query)
            ip_or = [
                {"ip": {"$regex": escaped, "$options": "i"}},
                {"domain": {"$regex": escaped, "$options": "i"}},
                {"port_info.service_name": {"$regex": escaped, "$options": "i"}},
                {"port_info.product": {"$regex": escaped, "$options": "i"}},
                {"os_info.name": {"$regex": escaped, "$options": "i"}},
            ]
            if query_port_int is not None:
                ip_or.append({"port_info.port_id": query_port_int})
            clauses.append({"$or": ip_or})
        if parsed_port is not None and service_kw:
            svc_esc = re.escape(service_kw)
            clauses.append({
                "port_info": {
                    "$elemMatch": {
                        "port_id": parsed_port,
                        "$or": [
                            {"service_name": {"$regex": svc_esc, "$options": "i"}},
                            {"product": {"$regex": svc_esc, "$options": "i"}},
                        ],
                    }
                }
            })
        elif parsed_port is not None:
            clauses.append({"port_info.port_id": parsed_port})
        elif service_kw:
            svc_esc = re.escape(service_kw)
            clauses.append({
                "$or": [
                    {"port_info.service_name": {"$regex": svc_esc, "$options": "i"}},
                    {"port_info.product": {"$regex": svc_esc, "$options": "i"}},
                ]
            })

    elif coll_name == "service":
        if raw_query:
            escaped = re.escape(raw_query)
            svc_or = [
                {"service_name": {"$regex": escaped, "$options": "i"}},
                {"product": {"$regex": escaped, "$options": "i"}},
                {"version": {"$regex": escaped, "$options": "i"}},
                {"ip": {"$regex": escaped, "$options": "i"}},
                {"target": {"$regex": escaped, "$options": "i"}},
                {"service_info.ip": {"$regex": escaped, "$options": "i"}},
                {"service_info.product": {"$regex": escaped, "$options": "i"}},
            ]
            if query_port_int is not None:
                svc_or.append({"port_id": query_port_int})
                svc_or.append({"service_info.port_id": query_port_int})
            clauses.append({"$or": svc_or})
        if parsed_port is not None:
            clauses.append({"$or": [{"port_id": parsed_port}, {"service_info.port_id": parsed_port}]})
        if service_kw:
            svc_esc = re.escape(service_kw)
            clauses.append({
                "$or": [
                    {"service_name": {"$regex": svc_esc, "$options": "i"}},
                    {"product": {"$regex": svc_esc, "$options": "i"}},
                ]
            })

    elif coll_name == "vuln":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"target": {"$regex": escaped, "$options": "i"}},
                    {"vul_name": {"$regex": escaped, "$options": "i"}},
                    {"vuln_name": {"$regex": escaped, "$options": "i"}},
                    {"vuln_url": {"$regex": escaped, "$options": "i"}},
                    {"template_id": {"$regex": escaped, "$options": "i"}},
                    {"plugin_name": {"$regex": escaped, "$options": "i"}},
                    {"app_name": {"$regex": escaped, "$options": "i"}},
                    {"severity": {"$regex": escaped, "$options": "i"}},
                    {"vuln_severity": {"$regex": escaped, "$options": "i"}},
                ]
            })

    elif coll_name == "fileleak":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"url": {"$regex": escaped, "$options": "i"}},
                    {"site": {"$regex": escaped, "$options": "i"}},
                    {"title": {"$regex": escaped, "$options": "i"}},
                ]
            })
        if parsed_status_code is not None:
            clauses.append({"status_code": parsed_status_code})

    elif coll_name == "wih":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"content": {"$regex": escaped, "$options": "i"}},
                    {"record_type": {"$regex": escaped, "$options": "i"}},
                    {"site": {"$regex": escaped, "$options": "i"}},
                    {"source": {"$regex": escaped, "$options": "i"}},
                ]
            })
        if record_type_kw:
            clauses.append({"record_type": {"$regex": re.escape(record_type_kw), "$options": "i"}})

    elif coll_name == "url":
        if raw_query:
            escaped = re.escape(raw_query)
            clauses.append({
                "$or": [
                    {"url": {"$regex": escaped, "$options": "i"}},
                    {"site": {"$regex": escaped, "$options": "i"}},
                    {"title": {"$regex": escaped, "$options": "i"}},
                    {"source": {"$regex": escaped, "$options": "i"}},
                ]
            })
        if parsed_status_code is not None:
            clauses.append({"status_code": parsed_status_code})

    elif coll_name == "cert":
        if raw_query:
            escaped = re.escape(raw_query)
            cert_or = [
                {"ip": {"$regex": escaped, "$options": "i"}},
                {"cert.subject_dn": {"$regex": escaped, "$options": "i"}},
                {"cert.issuer_dn": {"$regex": escaped, "$options": "i"}},
                {"cert.extensions.subjectAltName": {"$regex": escaped, "$options": "i"}},
            ]
            if query_port_int is not None:
                cert_or.append({"port": query_port_int})
            clauses.append({"$or": cert_or})
        if parsed_port is not None:
            clauses.append({"port": parsed_port})

    elif coll_name == "npoc_service":
        if raw_query:
            escaped = re.escape(raw_query)
            npoc_or = [
                {"scheme": {"$regex": escaped, "$options": "i"}},
                {"host": {"$regex": escaped, "$options": "i"}},
                {"target": {"$regex": escaped, "$options": "i"}},
                {"port": {"$regex": escaped, "$options": "i"}},
            ]
            if query_port_int is not None:
                npoc_or.append({"port": {"$in": [query_port_int, str(query_port_int)]}})
            clauses.append({"$or": npoc_or})
        if parsed_port is not None:
            clauses.append({"port": {"$in": [parsed_port, str(parsed_port)]}})
        if service_kw:
            clauses.append({"scheme": {"$regex": re.escape(service_kw), "$options": "i"}})

    if len(clauses) == 1:
        filter_cond = clauses[0]
    elif len(clauses) > 1:
        filter_cond = {"$and": clauses}
    else:
        filter_cond = {}

    scoped_flag = bool(tid or (sid and not is_multi_scope))
    items = []

    if coll_name == "vuln":
        poc_coll_name = "asset_vuln" if use_asset_coll else "vuln"
        nuc_coll_name = "asset_nuclei_result" if use_asset_coll else "nuclei_result"
        db_coll_label = f"{poc_coll_name}+{nuc_coll_name}"
        poc_coll = utils.conn_db(poc_coll_name)
        nuc_coll = utils.conn_db(nuc_coll_name)

        poc_total = _safe_count(poc_coll, filter_cond)
        nuc_total = _safe_count(nuc_coll, filter_cond)
        if poc_total is not None and nuc_total is not None:
            total_matched = poc_total + nuc_total
            poc_rows = []
            if skip < poc_total:
                poc_cursor = poc_coll.find(filter_cond).sort("_id", -1)
                if skip > 0:
                    poc_cursor = poc_cursor.skip(skip)
                poc_rows = list(poc_cursor.limit(bounded_limit))
            remaining = bounded_limit - len(poc_rows)
            nuc_rows = []
            if remaining > 0 and nuc_total > 0:
                nuc_skip = max(0, skip - poc_total)
                if nuc_skip < nuc_total:
                    nuc_cursor = nuc_coll.find(filter_cond).sort("_id", -1)
                    if nuc_skip > 0:
                        nuc_cursor = nuc_cursor.skip(nuc_skip)
                    nuc_rows = list(nuc_cursor.limit(remaining))
            for doc in poc_rows:
                cleaned = _compact_search_item("vuln", doc, scoped=scoped_flag, source_tag="poc")
                if cleaned:
                    items.append(cleaned)
            for doc in nuc_rows:
                cleaned = _compact_search_item("vuln", doc, scoped=scoped_flag, source_tag="nuclei")
                if cleaned:
                    items.append(cleaned)
            has_more = (skip + len(items)) < total_matched
        else:
            if skip > MCP_VULN_FALLBACK_MAX_SCAN:
                return {
                    "status": "error",
                    "message": f"Pagination offset exceeds limit ({MCP_VULN_FALLBACK_MAX_SCAN}) when exact count is unavailable",
                }, True
            fetch_cap = skip + bounded_limit + 1
            poc_rows = list(poc_coll.find(filter_cond).sort("_id", -1).limit(fetch_cap))
            nuc_rows = list(nuc_coll.find(filter_cond).sort("_id", -1).limit(fetch_cap))
            combined = [(d, "poc") for d in poc_rows] + [(d, "nuclei") for d in nuc_rows]
            has_more = len(combined) > (skip + bounded_limit)
            for doc, src in combined[skip:skip + bounded_limit]:
                cleaned = _compact_search_item("vuln", doc, scoped=scoped_flag, source_tag=src)
                if cleaned:
                    items.append(cleaned)
            total_matched = len(combined) if not has_more else (skip + len(items) + 1)
    else:
        db_coll_label = f"asset_{coll_name}" if use_asset_coll else coll_name
        proj = None
        if coll_name == "site":
            proj = {
                "favicon.data": 0,
                "body": 0,
                "header": 0,
                "headers": 0,
                "screenshot": 0,
                "simhash": 0,
                "update_diff": 0,
            }
        elif coll_name == "service":
            proj = {
                "ip": 1,
                "port_id": 1,
                "service_name": 1,
                "product": 1,
                "version": 1,
                "target": 1,
                "sources": 1,
                "service_info": 1,
                "save_date": 1,
                "task_id": 1,
                "scope_id": 1,
            }
        coll = utils.conn_db(db_coll_label)
        exact_total = _safe_count(coll, filter_cond)
        if exact_total is not None and skip >= exact_total:
            rows = []
            has_more = False
        else:
            cursor = coll.find(filter_cond, proj).sort("_id", -1)
            if skip > 0:
                cursor = cursor.skip(skip)
            rows = list(cursor.limit(bounded_limit + 1))
            has_more = len(rows) > bounded_limit
        for doc in rows[:bounded_limit]:
            cleaned = _compact_search_item(
                coll_name,
                doc,
                scoped=scoped_flag,
                match_port=parsed_port,
                match_service=service_kw,
            )
            if cleaned:
                items.append(cleaned)
        if exact_total is not None:
            total_matched = exact_total
            has_more = (skip + len(items)) < exact_total
        else:
            total_matched = (skip + len(items)) if not has_more else (skip + len(items) + 1)

    if coll_name == "site" and items:
        try:
            from app.services import site_note_service

            site_keys = [
                site_note_service.normalize_site_key(it.get("site") or "")
                for it in items
                if isinstance(it, dict) and it.get("site")
            ]
            summaries_map = site_note_service.get_site_note_summaries_map(site_keys)
            for it in items:
                if not isinstance(it, dict) or not it.get("site"):
                    continue
                key = site_note_service.normalize_site_key(it.get("site") or "")
                summary = summaries_map.get(key)
                if summary and summary.get("note_count", 0) > 0:
                    it["note_count"] = summary["note_count"]
                    if summary.get("latest_note"):
                        it["latest_note"] = summary["latest_note"]
                    if summary.get("latest_note_at"):
                        it["latest_note_at"] = summary["latest_note_at"]
        except Exception as note_err:
            logger.warning("search_mcp_assets enrich site notes error: %s", note_err)

    if is_multi_scope and items:
        enrich_items_with_scope_meta(items, db_getter=utils.conn_db)

    raw_has_more = bool(has_more)
    can_advance_page = raw_has_more and bounded_page < max_page
    payload = {
        "items": items,
        "total": len(items),
        "returned": len(items),
        "total_matched": total_matched,
        "type": coll_name,
        "page": bounded_page,
        "limit": bounded_limit,
        "max_search_limit": effective_max,
        "has_more": can_advance_page,
        "truncated": raw_has_more,
    }
    if tid:
        payload["task_id"] = tid
        payload["collection"] = db_coll_label
    elif resolved_scope["filter_kind"] == "scope_id":
        payload["scope_id"] = sid
        payload["collection"] = db_coll_label
    elif resolved_scope["filter_kind"] == "scope_ids":
        payload["scope_ids"] = resolved_scope["scope_ids"]
        payload["collection"] = db_coll_label
    elif resolved_scope["filter_kind"] == "group_id":
        payload["group_id"] = resolved_scope["group_id"]
        payload["scope_ids"] = resolved_scope["scope_ids"]
        payload["collection"] = db_coll_label
    return payload, False


def list_mcp_tasks(keyword: str = "", status: str = "all", page: int = 1, size: int = 20):
    """分页列出扫描任务，严格复用 task.py 的聚合状态筛选与项目基准状态词表。"""
    kw = str(keyword or "").strip()
    status_val = str(status or "all").strip().lower()
    allowed_statuses = {"all", "active", "running", "waiting", "done", "stop", "error", "abnormal"}
    if status_val not in allowed_statuses:
        return {
            "status": "error",
            "message": f"Unsupported status '{status_val}'. Allowed: {sorted(allowed_statuses)}",
        }, True

    bounded_page, bounded_size, err = _parse_pagination(page, size, max_size=50, default_size=20)
    if err:
        return {"status": "error", "message": err}, True

    clauses = []
    if kw:
        escaped = re.escape(kw)
        clauses.append({
            "$or": [
                {"name": {"$regex": escaped, "$options": "i"}},
                {"target": {"$regex": escaped, "$options": "i"}},
            ]
        })

    # 与 app/routes/task.py 保持单一事实源聚合筛选口径
    aggregate_status = {
        "active": {"$nin": ["done", "error", "stop"]},
        "abnormal": {"$in": ["error", "stop"]},
        "running": {"$nin": ["done", "error", "stop", "waiting"]},
    }
    if status_val in aggregate_status:
        clauses.append({"status": aggregate_status[status_val]})
    elif status_val != "all":
        clauses.append({"status": status_val})

    query = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
    coll = utils.conn_db("task")
    total = int(coll.count_documents(query))
    skip = (bounded_page - 1) * bounded_size
    proj = {
        "name": 1,
        "target": 1,
        "status": 1,
        "task_tag": 1,
        "start_time": 1,
        "end_time": 1,
        "statistic": 1,
    }
    rows = [] if skip >= total else list(coll.find(query, proj).sort("_id", -1).skip(skip).limit(bounded_size))

    items = []
    for doc in rows:
        raw_status = str(doc.get("status") or "").strip()
        item = _clean_empty({
            "task_id": str(doc.get("_id")),
            "name": doc.get("name"),
            "target": doc.get("target"),
            "status": raw_status,
            "status_label": _format_task_status_label(raw_status),
            "task_tag": doc.get("task_tag"),
            "start_time": str(doc.get("start_time", "")) if doc.get("start_time") is not None else "",
            "end_time": str(doc.get("end_time", "")) if doc.get("end_time") is not None else "",
            "statistic": doc.get("statistic") if isinstance(doc.get("statistic"), dict) else None,
        })
        if item:
            items.append(item)

    return {
        "status": "success",
        "items": items,
        "pagination": {
            "page": bounded_page,
            "size": bounded_size,
            "total": total,
            "has_more": (skip + len(items) < total) and bounded_page < _max_page_for_size(bounded_size),
        },
    }, False


def list_mcp_asset_groups(keyword: str = "", scope_type: str = "all", page: int = 1, size: int = 20):
    """分页列出资产组，返回 scope_id、范围预览及关联资产精确计数（含 PoC 漏洞与 Nuclei 漏洞）。"""
    kw = str(keyword or "").strip()
    stype = str(scope_type or "all").strip().lower()
    if stype not in ("all", "domain", "ip", "mixed"):
        return {"status": "error", "message": f"Unsupported scope_type '{stype}'. Allowed: ['all', 'domain', 'ip', 'mixed']"}, True

    bounded_page, bounded_size, err = _parse_pagination(page, size, max_size=50, default_size=20)
    if err:
        return {"status": "error", "message": err}, True

    clauses = []
    if stype == "mixed":
        clauses.append({"scope_type": "mixed"})
    elif stype == "domain":
        clauses.append({
            "$or": [
                {"scope_type": "domain"},
                {"domain_array.0": {"$exists": True}},
            ]
        })
    elif stype == "ip":
        clauses.append({
            "$or": [
                {"scope_type": "ip"},
                {"ip_array.0": {"$exists": True}},
            ]
        })
    if kw:
        escaped = re.escape(kw)
        clauses.append({
            "$or": [
                {"name": {"$regex": escaped, "$options": "i"}},
                {"enterprise_name": {"$regex": escaped, "$options": "i"}},
                {"scope": {"$regex": escaped, "$options": "i"}},
                {"scope_array": {"$regex": escaped, "$options": "i"}},
                {"domain_array": {"$regex": escaped, "$options": "i"}},
                {"ip_array": {"$regex": escaped, "$options": "i"}},
            ]
        })

    query = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
    coll = utils.conn_db("asset_scope")
    total = int(coll.count_documents(query))
    skip = (bounded_page - 1) * bounded_size
    rows = [] if skip >= total else list(coll.find(query).sort("_id", -1).skip(skip).limit(bounded_size))

    scope_ids = [str(doc["_id"]) for doc in rows if doc.get("_id") is not None]
    counts_by_key = {
        key: _count_by_scope_ids(coll_name, scope_ids)
        for key, coll_name in ASSET_GROUP_COUNT_COLLECTIONS
    }

    items = []
    for doc in rows:
        sid = str(doc.get("_id"))
        raw_entries = []
        seen_entries = set()
        for field in ("scope_array", "domain_array", "ip_array"):
            vals = doc.get(field)
            if isinstance(vals, list):
                for v in vals:
                    s = str(v).strip()
                    if s and s not in seen_entries:
                        seen_entries.add(s)
                        raw_entries.append(s)
        if not raw_entries and isinstance(doc.get("scope"), str):
            for part in re.split(r"[\s,]+", doc["scope"]):
                s = part.strip()
                if s and s not in seen_entries:
                    seen_entries.add(s)
                    raw_entries.append(s)

        item = {
            "scope_id": sid,
            "name": doc.get("name", ""),
            "scope_type": doc.get("scope_type", ""),
            "scope_count": len(raw_entries),
            "scope_preview": raw_entries[:20],
            "asset_counts": {
                key: counts_by_key[key].get(sid, 0)
                for key, _ in ASSET_GROUP_COUNT_COLLECTIONS
            },
        }
        ent_name = str(doc.get("enterprise_name") or "").strip()
        if ent_name:
            item["enterprise_name"] = ent_name
        items.append(item)

    return {
        "status": "success",
        "items": items,
        "pagination": {
            "page": bounded_page,
            "size": bounded_size,
            "total": total,
            "has_more": (skip + len(items) < total) and bounded_page < _max_page_for_size(bounded_size),
        },
    }, False


def _safe_aggregate(coll, pipeline: list) -> list:
    agg_fn = getattr(coll, "aggregate", None)
    if not callable(agg_fn):
        return []
    try:
        rows = list(agg_fn(pipeline))
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def get_mcp_attack_surface_summary(
    scope_id: str = "",
    task_id: str = "",
    top_n: int = 15,
    scope_ids=None,
    group_id: str = "",
):
    """一跳获取指定资产组（单/多选）、集团或扫描任务的攻击面全维度鸟瞰，供 Agent 先定位高价值切入面再精准下钻。"""
    sid = str(scope_id or "").strip()
    tid = str(task_id or "").strip()
    gid = str(group_id or "").strip()

    try:
        resolved_scope = resolve_asset_scope_filter(
            scope_id=sid,
            scope_ids=scope_ids,
            group_id=gid,
            task_id=tid,
            strict_single_scope_id=True,
            allow_task_id=False,
            db_getter=utils.conn_db,
        )
    except ScopeFilterError as e:
        return {"status": "error", "message": str(e)}, True

    has_scope_filter = resolved_scope["has_scope_filter"]
    if not has_scope_filter and not tid:
        return {"status": "error", "message": "One of scope_id, scope_ids, group_id, or task_id is required"}, True
    if tid and (len(tid) != 24 or not ObjectId.is_valid(tid)):
        return {"status": "error", "message": "Invalid 24-character task_id"}, True

    parsed_top_n, top_err = _parse_optional_int(top_n, "top_n", 1, 50)
    if top_err:
        return {"status": "error", "message": top_err}, True
    effective_top_n = parsed_top_n if parsed_top_n is not None else 15

    filter_kind = resolved_scope["filter_kind"] or "task"
    is_multi_scope = filter_kind in ("scope_ids", "group_id")

    # 短期内存缓存（按底层集合实例 + 目标 ID + top_n 键控，既兼容多测试隔离，又避免并发 Worker 重复聚合）
    cache_ttl = _get_summary_cache_ttl()
    cache_key = None
    if cache_ttl > 0:
        anchor_coll = utils.conn_db("asset_scope" if has_scope_filter else "task")
        if filter_kind == "scope_id":
            key_target = sid
        elif filter_kind == "scope_ids":
            key_target = tuple(sorted(resolved_scope["scope_ids"]))
        elif filter_kind == "group_id":
            key_target = (resolved_scope["group_id"], tuple(sorted(resolved_scope["scope_ids"])))
        else:
            key_target = tid
        cache_key = (id(anchor_coll), filter_kind, key_target, effective_top_n)
        now_mono = time.monotonic()
        with _SUMMARY_CACHE_LOCK:
            cached_entry = _SUMMARY_CACHE.get(cache_key)
            if cached_entry and (now_mono - cached_entry[0]) < cache_ttl:
                return copy.deepcopy(cached_entry[1]), False

    if filter_kind == "scope_id":
        scope_doc = utils.conn_db("asset_scope").find_one({"_id": ObjectId(sid)})
        if not scope_doc:
            return {"status": "not_found", "message": f"Asset group {sid} not found"}, False
        raw_entries = []
        seen_entries = set()
        for field in ("scope_array", "domain_array", "ip_array"):
            vals = scope_doc.get(field)
            if isinstance(vals, list):
                for v in vals:
                    s = str(v).strip()
                    if s and s not in seen_entries:
                        seen_entries.add(s)
                        raw_entries.append(s)
        if not raw_entries and isinstance(scope_doc.get("scope"), str):
            for part in re.split(r"[\s,]+", scope_doc["scope"]):
                s = part.strip()
                if s and s not in seen_entries:
                    seen_entries.add(s)
                    raw_entries.append(s)
        target_info = _clean_empty({
            "mode": "asset_group",
            "scope_id": sid,
            "name": scope_doc.get("name", ""),
            "scope_type": scope_doc.get("scope_type", ""),
            "enterprise_name": scope_doc.get("enterprise_name", ""),
            "scope_count": len(raw_entries),
            "scope_preview": raw_entries[:20],
        })
        match_filter = {"scope_id": sid}
        coll_prefix = "asset_"
    elif filter_kind == "scope_ids":
        target_sids = resolved_scope["scope_ids"]
        scope_docs = list(
            utils.conn_db("asset_scope").find(
                {"_id": {"$in": [ObjectId(s) for s in target_sids]}},
                {"name": 1, "group_id": 1, "group_name": 1},
            )
        )
        if not scope_docs:
            return {"status": "not_found", "message": "None of the specified asset groups were found"}, False
        target_info = _clean_empty({
            "mode": "asset_groups",
            "scope_ids": target_sids,
            "scope_count": len(scope_docs),
            "scope_names": [d.get("name", "") for d in scope_docs[:20] if d.get("name")],
        })
        match_filter = {"scope_id": resolved_scope["mongo_condition"]}
        coll_prefix = "asset_"
    elif filter_kind == "group_id":
        target_gid = resolved_scope["group_id"]
        if target_gid == UNASSIGNED_GROUP_ID:
            group_name = "未分组"
        else:
            group_doc = utils.conn_db("asset_group").find_one({"_id": ObjectId(target_gid)}, {"name": 1})
            if not group_doc:
                return {"status": "not_found", "message": f"Organization group {target_gid} not found"}, False
            group_name = group_doc.get("name", "")
        target_sids = resolved_scope["scope_ids"]
        target_info = _clean_empty({
            "mode": "organization_group",
            "group_id": target_gid,
            "name": group_name,
            "scope_count": len(target_sids),
            "scope_ids": target_sids[:50],
        })
        if resolved_scope["is_empty"]:
            empty_counts = {key: 0 for key, _ in ASSET_GROUP_COUNT_COLLECTIONS}
            return {
                "status": "success",
                "target": target_info,
                "top_n": effective_top_n,
                "asset_counts": empty_counts,
                "top_fingerprints": [],
                "top_non_web_ports": [],
                "top_services": [],
                "wih_breakdown": [],
                "wih_sensitive": [],
                "top_c_segments": [],
                "npoc_service_protocols": [],
                "site_status_breakdown": [],
                "fileleak_status_breakdown": [],
                "vuln_highlights": [],
            }, False
        match_filter = {"scope_id": resolved_scope["mongo_condition"]}
        coll_prefix = "asset_"
    else:
        task_doc = utils.conn_db("task").find_one({"_id": ObjectId(tid)})
        if not task_doc:
            return {"status": "not_found", "message": f"Task {tid} not found"}, False
        raw_status = str(task_doc.get("status") or "").strip()
        target_info = _clean_empty({
            "mode": "task",
            "task_id": tid,
            "name": task_doc.get("name", ""),
            "target": task_doc.get("target", ""),
            "status": raw_status,
            "status_label": _format_task_status_label(raw_status),
            "start_time": str(task_doc.get("start_time", "")) if task_doc.get("start_time") is not None else "",
            "end_time": str(task_doc.get("end_time", "")) if task_doc.get("end_time") is not None else "",
        })
        match_filter = {"task_id": tid}
        coll_prefix = ""

    def _cname(base: str) -> str:
        return f"{coll_prefix}{base}"

    def _count_dim(key: str) -> int:
        coll_obj = utils.conn_db(_cname(key))
        if is_multi_scope and key == "stat_finger":
            agg = _safe_aggregate(coll_obj, [{"$match": match_filter}, {"$group": {"_id": "$name"}}])
            if agg:
                return len(agg)
        return int(_safe_count(coll_obj, match_filter, 0) or 0)

    # 1. 全维度资产精确计数（有界 4 并发执行，收敛 13 次计数串行 RTT）
    asset_counts = {}
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-sum-cnt") as pool:
        count_futures = {
            pool.submit(_count_dim, key): key
            for key, _ in ASSET_GROUP_COUNT_COLLECTIONS
        }
        for fut in as_completed(count_futures):
            k = count_futures[fut]
            try:
                asset_counts[k] = int(fut.result() or 0)
            except Exception:
                asset_counts[k] = 0

    # 2~8. 独立维度聚合并行执行（有界 4 并发，降低万级资产组冷启动延迟）
    def _load_top_fingerprints():
        result = []
        if asset_counts["stat_finger"] > 0:
            sf_coll = utils.conn_db(_cname("stat_finger"))
            if is_multi_scope:
                agg_rows = _safe_aggregate(
                    sf_coll,
                    [
                        {"$match": match_filter},
                        {"$group": {"_id": "$name", "cnt": {"$sum": "$cnt"}}},
                        {"$sort": {"cnt": -1, "_id": 1}},
                        {"$limit": effective_top_n},
                    ],
                )
                for row in agg_rows:
                    name = str(row.get("_id") or "").strip()
                    if name:
                        result.append({"name": name, "count": int(row.get("cnt", 0) or 0)})
            if not result:
                sf_rows = list(
                    sf_coll
                    .find(match_filter, {"name": 1, "cnt": 1})
                    .sort([("cnt", -1), ("_id", 1)])
                    .limit(effective_top_n)
                )
                for doc in sf_rows:
                    name = str(doc.get("name") or "").strip()
                    if name:
                        result.append({"name": name, "count": int(doc.get("cnt", 0) or 0)})
        elif asset_counts["site"] > 0:
            sf_agg = _safe_aggregate(
                utils.conn_db(_cname("site")),
                [
                    {"$match": match_filter},
                    {"$unwind": "$finger"},
                    {"$match": {"finger.name": {"$exists": True, "$nin": ["", None]}}},
                    {"$group": {"_id": "$finger.name", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": effective_top_n},
                ],
            )
            for row in sf_agg:
                result.append({"name": str(row["_id"]), "count": int(row.get("count", 0) or 0)})
        return result

    def _load_ports_and_services():
        ports_res = []
        svcs_res = []
        if asset_counts["service"] > 0:
            svc_coll = utils.conn_db(_cname("service"))
            port_rows = _safe_aggregate(
                svc_coll,
                [
                    {"$match": {**match_filter, "port_id": {"$exists": True, "$nin": [80, 443, None]}}},
                    {"$group": {"_id": "$port_id", "count": {"$sum": 1}, "services": {"$addToSet": "$service_name"}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": effective_top_n},
                ],
            )
            if not port_rows:
                port_rows = _safe_aggregate(
                    svc_coll,
                    [
                        {"$match": match_filter},
                        {"$unwind": "$service_info"},
                        {"$match": {"service_info.port_id": {"$exists": True, "$nin": [80, 443, None]}}},
                        {"$group": {"_id": "$service_info.port_id", "count": {"$sum": 1}, "services": {"$addToSet": "$service_name"}}},
                        {"$sort": {"count": -1, "_id": 1}},
                        {"$limit": effective_top_n},
                    ],
                )
            for row in port_rows:
                svcs = sorted(str(s) for s in (row.get("services") or []) if s)
                ports_res.append({
                    "port": row["_id"],
                    "count": int(row.get("count", 0) or 0),
                    "services": svcs[:5],
                })

            svc_rows = _safe_aggregate(
                svc_coll,
                [
                    {"$match": {**match_filter, "service_name": {"$exists": True, "$nin": ["", None]}}},
                    {"$group": {"_id": "$service_name", "count": {"$sum": 1}, "sample_ports": {"$addToSet": "$port_id"}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": effective_top_n},
                ],
            )
            for row in svc_rows:
                sample_ports = sorted(p for p in (row.get("sample_ports") or []) if isinstance(p, int))
                entry = {"service_name": str(row["_id"]), "count": int(row.get("count", 0) or 0)}
                if sample_ports:
                    entry["sample_ports"] = sample_ports[:8]
                svcs_res.append(entry)

        if (not ports_res or not svcs_res) and asset_counts["ip"] > 0:
            ip_coll = utils.conn_db(_cname("ip"))
            if not ports_res:
                ip_port_rows = _safe_aggregate(
                    ip_coll,
                    [
                        {"$match": match_filter},
                        {"$unwind": "$port_info"},
                        {"$match": {"port_info.port_id": {"$exists": True, "$nin": [80, 443, None]}}},
                        {"$group": {"_id": "$port_info.port_id", "count": {"$sum": 1}, "services": {"$addToSet": "$port_info.service_name"}}},
                        {"$sort": {"count": -1, "_id": 1}},
                        {"$limit": effective_top_n},
                    ],
                )
                for row in ip_port_rows:
                    svcs = sorted(str(s) for s in (row.get("services") or []) if s)
                    ports_res.append({
                        "port": row["_id"],
                        "count": int(row.get("count", 0) or 0),
                        "services": svcs[:5],
                    })
            if not svcs_res:
                ip_svc_rows = _safe_aggregate(
                    ip_coll,
                    [
                        {"$match": match_filter},
                        {"$unwind": "$port_info"},
                        {"$match": {"port_info.service_name": {"$exists": True, "$nin": ["", None]}}},
                        {"$group": {"_id": "$port_info.service_name", "count": {"$sum": 1}, "sample_ports": {"$addToSet": "$port_info.port_id"}}},
                        {"$sort": {"count": -1, "_id": 1}},
                        {"$limit": effective_top_n},
                    ],
                )
                for row in ip_svc_rows:
                    sample_ports = sorted(p for p in (row.get("sample_ports") or []) if isinstance(p, int))
                    entry = {"service_name": str(row["_id"]), "count": int(row.get("count", 0) or 0)}
                    if sample_ports:
                        entry["sample_ports"] = sample_ports[:8]
                    svcs_res.append(entry)
        return ports_res, svcs_res

    def _load_wih_and_misc():
        wih_bd = []
        wih_sens = []
        if asset_counts["wih"] > 0:
            wih_rows = _safe_aggregate(
                utils.conn_db(_cname("wih")),
                [
                    {"$match": {**match_filter, "record_type": {"$exists": True, "$nin": ["", None]}}},
                    {"$group": {"_id": "$record_type", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ],
            )
            all_wih = [{"record_type": str(r["_id"]), "count": int(r.get("count", 0) or 0)} for r in wih_rows]
            wih_bd = all_wih[:max(effective_top_n, 20)]
            wih_sens = [
                item for item in all_wih
                if item["record_type"].lower() not in _WIH_GENERIC_RECORD_TYPES
            ][:effective_top_n]

        c_segs = []
        if asset_counts["cip"] > 0:
            cip_coll = utils.conn_db(_cname("cip"))
            if is_multi_scope:
                cip_agg = _safe_aggregate(
                    cip_coll,
                    [
                        {"$match": match_filter},
                        {
                            "$group": {
                                "_id": "$cidr_ip",
                                "ip_count": {"$sum": {"$ifNull": ["$ip_count", 0]}},
                                "domain_count": {"$sum": {"$ifNull": ["$domain_count", 0]}},
                            }
                        },
                        {"$sort": {"ip_count": -1, "_id": 1}},
                        {"$limit": effective_top_n},
                    ],
                )
                for row in cip_agg:
                    if row.get("_id"):
                        c_segs.append({
                            "cidr_ip": row["_id"],
                            "ip_count": int(row.get("ip_count", 0) or 0),
                            "domain_count": int(row.get("domain_count", 0) or 0),
                        })
            if not c_segs:
                cip_rows = list(
                    cip_coll
                    .find(match_filter, {"cidr_ip": 1, "ip_count": 1, "domain_count": 1})
                    .sort([("ip_count", -1), ("_id", 1)])
                    .limit(effective_top_n)
                )
                for doc in cip_rows:
                    if doc.get("cidr_ip"):
                        c_segs.append({
                            "cidr_ip": doc.get("cidr_ip"),
                            "ip_count": int(doc.get("ip_count", 0) or 0),
                            "domain_count": int(doc.get("domain_count", 0) or 0),
                        })

        npoc_protos = []
        if asset_counts["npoc_service"] > 0:
            npoc_rows = _safe_aggregate(
                utils.conn_db(_cname("npoc_service")),
                [
                    {"$match": {**match_filter, "scheme": {"$exists": True, "$nin": ["", None]}}},
                    {"$group": {"_id": "$scheme", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": effective_top_n},
                ],
            )
            for row in npoc_rows:
                npoc_protos.append({"scheme": str(row["_id"]), "count": int(row.get("count", 0) or 0)})
        return wih_bd, wih_sens, c_segs, npoc_protos

    def _load_statuses_and_vulns():
        site_st = []
        if asset_counts["site"] > 0:
            st_rows = _safe_aggregate(
                utils.conn_db(_cname("site")),
                [
                    {"$match": {**match_filter, "status": {"$exists": True, "$ne": None}}},
                    {"$group": {"_id": "$status", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": 10},
                ],
            )
            for row in st_rows:
                site_st.append({"status_code": row["_id"], "count": int(row.get("count", 0) or 0)})

        fl_st = []
        if asset_counts["fileleak"] > 0:
            fl_rows = _safe_aggregate(
                utils.conn_db(_cname("fileleak")),
                [
                    {"$match": {**match_filter, "status_code": {"$exists": True, "$ne": None}}},
                    {"$group": {"_id": "$status_code", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                    {"$limit": 10},
                ],
            )
            for row in fl_rows:
                fl_st.append({"status_code": row["_id"], "count": int(row.get("count", 0) or 0)})

        v_hl = []
        vuln_cap = min(effective_top_n, 20)
        hl_scoped = not is_multi_scope
        if asset_counts["vuln"] > 0:
            for doc in utils.conn_db(_cname("vuln")).find(match_filter).sort("_id", -1).limit(vuln_cap):
                item = _compact_search_item("vuln", doc, scoped=hl_scoped, source_tag="poc")
                if item:
                    v_hl.append(item)
        if len(v_hl) < vuln_cap and asset_counts["nuclei_result"] > 0:
            rem = vuln_cap - len(v_hl)
            for doc in utils.conn_db(_cname("nuclei_result")).find(match_filter).sort("_id", -1).limit(rem):
                item = _compact_search_item("vuln", doc, scoped=hl_scoped, source_tag="nuclei")
                if item:
                    v_hl.append(item)
        if is_multi_scope and v_hl:
            enrich_items_with_scope_meta(v_hl, db_getter=utils.conn_db)
        return site_st, fl_st, v_hl

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-sum-agg") as pool:
        f_fp = pool.submit(_load_top_fingerprints)
        f_ps = pool.submit(_load_ports_and_services)
        f_wm = pool.submit(_load_wih_and_misc)
        f_sv = pool.submit(_load_statuses_and_vulns)
        top_fingerprints = f_fp.result()
        top_non_web_ports, top_services = f_ps.result()
        wih_breakdown, wih_sensitive, top_c_segments, npoc_service_protocols = f_wm.result()
        site_status_breakdown, fileleak_status_breakdown, vuln_highlights = f_sv.result()

    summary_payload = {
        "status": "success",
        "target": target_info,
        "top_n": effective_top_n,
        "asset_counts": asset_counts,
        "top_fingerprints": top_fingerprints,
        "top_non_web_ports": top_non_web_ports,
        "top_services": top_services,
        "wih_breakdown": wih_breakdown,
        "wih_sensitive": wih_sensitive,
        "top_c_segments": top_c_segments,
        "npoc_service_protocols": npoc_service_protocols,
        "site_status_breakdown": site_status_breakdown,
        "fileleak_status_breakdown": fileleak_status_breakdown,
        "vuln_highlights": vuln_highlights,
    }
    if cache_key is not None and cache_ttl > 0:
        now_mono = time.monotonic()
        with _SUMMARY_CACHE_LOCK:
            if len(_SUMMARY_CACHE) >= _SUMMARY_CACHE_MAX_SIZE:
                expired_keys = [k for k, (ts, _) in _SUMMARY_CACHE.items() if (now_mono - ts) >= cache_ttl]
                for ek in expired_keys:
                    _SUMMARY_CACHE.pop(ek, None)
                while len(_SUMMARY_CACHE) >= _SUMMARY_CACHE_MAX_SIZE:
                    oldest_key = min(_SUMMARY_CACHE, key=lambda k: _SUMMARY_CACHE[k][0])
                    _SUMMARY_CACHE.pop(oldest_key, None)
            _SUMMARY_CACHE[cache_key] = (now_mono, copy.deepcopy(summary_payload))
    return summary_payload, False


def list_mcp_enterprises(keyword: str = "", status: str = "all", page: int = 1, size: int = 20):
    """分页列出 ARL 资产库中的全部企业全景测绘任务（icp_task，包括尚未创建资产组的企业）。"""
    kw = str(keyword or "").strip()
    status_val = str(status or "all").strip().lower()
    allowed_statuses = {"all", "active", "running", "waiting", "done", "stop", "error", "abnormal"}
    if status_val not in allowed_statuses:
        return {
            "status": "error",
            "message": f"Unsupported status '{status_val}'. Allowed: {sorted(allowed_statuses)}",
        }, True

    bounded_page, bounded_size, err = _parse_pagination(page, size, max_size=50, default_size=20)
    if err:
        return {"status": "error", "message": err}, True

    clauses = []
    if kw:
        escaped = re.escape(kw)
        clauses.append({
            "$or": [
                {"company_name": {"$regex": escaped, "$options": "i"}},
                {"name": {"$regex": escaped, "$options": "i"}},
                {"target": {"$regex": escaped, "$options": "i"}},
                {"synced_scope_name": {"$regex": escaped, "$options": "i"}},
            ]
        })

    aggregate_status = {
        "active": {"$nin": ["done", "error", "stop"]},
        "abnormal": {"$in": ["error", "stop"]},
        "running": {"$nin": ["done", "error", "stop", "waiting"]},
    }
    if status_val in aggregate_status:
        clauses.append({"status": aggregate_status[status_val]})
    elif status_val != "all":
        clauses.append({"status": status_val})

    query = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
    coll = utils.conn_db("icp_task")
    total = int(_safe_count(coll, query, fallback=0) or 0)
    skip = (bounded_page - 1) * bounded_size
    proj = {
        "name": 1,
        "company_name": 1,
        "target": 1,
        "task_type": 1,
        "status": 1,
        "synced_scope_id": 1,
        "synced_scope_name": 1,
        "statistic": 1,
        "start_time": 1,
        "end_time": 1,
    }
    rows = [] if skip >= total else list(coll.find(query, proj).sort("_id", -1).skip(skip).limit(bounded_size))

    # 批量校验 synced_scope_id 是否仍存在于 asset_scope，避免已删除资产组的历史引用造成误判
    candidate_scope_oids = []
    seen_oids = set()
    for doc in rows:
        ssid = str(doc.get("synced_scope_id") or "").strip()
        if len(ssid) == 24 and ObjectId.is_valid(ssid) and ssid not in seen_oids:
            seen_oids.add(ssid)
            candidate_scope_oids.append(ObjectId(ssid))
    existing_scope_ids = set()
    if candidate_scope_oids:
        try:
            existing_scope_ids = {
                str(s["_id"])
                for s in utils.conn_db("asset_scope").find({"_id": {"$in": candidate_scope_oids}}, {"_id": 1})
                if s.get("_id") is not None
            }
        except Exception:
            existing_scope_ids = set(seen_oids)

    items = []
    for doc in rows:
        raw_status = str(doc.get("status") or "").strip()
        synced_sid = str(doc.get("synced_scope_id") or "").strip()
        synced_sname = str(doc.get("synced_scope_name") or "").strip()
        scope_exists = bool(synced_sid and synced_sid in existing_scope_ids)
        item = _clean_empty({
            "task_id": str(doc.get("_id")),
            "company_name": doc.get("company_name") or doc.get("name") or "",
            "name": doc.get("name") or "",
            "target": doc.get("target") or "",
            "task_type": doc.get("task_type") or "",
            "status": raw_status,
            "status_label": _format_task_status_label(raw_status),
            "synced_scope_id": synced_sid if scope_exists else "",
            "synced_scope_name": synced_sname if scope_exists else "",
            "has_asset_group": scope_exists,
            "start_time": str(doc.get("start_time", "")) if doc.get("start_time") is not None else "",
            "end_time": str(doc.get("end_time", "")) if doc.get("end_time") is not None else "",
            "statistic": doc.get("statistic") if isinstance(doc.get("statistic"), dict) else None,
        })
        if item:
            items.append(item)

    return {
        "status": "success",
        "items": items,
        "pagination": {
            "page": bounded_page,
            "size": bounded_size,
            "total": total,
            "has_more": (skip + len(items) < total) and bounded_page < _max_page_for_size(bounded_size),
        },
    }, False


def list_mcp_policies(keyword: str = "", page: int = 1, size: int = 20):
    """分页列出扫描策略模板，返回精简能力摘要以避免将原始大配置灌入 Agent 上下文。"""
    kw = str(keyword or "").strip()
    bounded_page, bounded_size, err = _parse_pagination(page, size, max_size=50, default_size=20)
    if err:
        return {"status": "error", "message": err}, True

    query = {}
    if kw:
        escaped = re.escape(kw)
        query = {
            "$or": [
                {"name": {"$regex": escaped, "$options": "i"}},
                {"desc": {"$regex": escaped, "$options": "i"}},
            ]
        }

    coll = utils.conn_db("policy")
    total = int(coll.count_documents(query))
    skip = (bounded_page - 1) * bounded_size
    rows = [] if skip >= total else list(coll.find(query).sort("_id", -1).skip(skip).limit(bounded_size))

    items = []
    for doc in rows:
        policy_obj = doc.get("policy") if isinstance(doc.get("policy"), dict) else {}
        domain_cfg = policy_obj.get("domain_config") if isinstance(policy_obj.get("domain_config"), dict) else {}
        ip_cfg = policy_obj.get("ip_config") if isinstance(policy_obj.get("ip_config"), dict) else {}
        site_cfg = policy_obj.get("site_config") if isinstance(policy_obj.get("site_config"), dict) else {}
        poc_cfg = policy_obj.get("poc_config") if isinstance(policy_obj.get("poc_config"), list) else []
        brute_cfg = policy_obj.get("brute_config") if isinstance(policy_obj.get("brute_config"), list) else []

        poc_enabled = sum(1 for p in poc_cfg if isinstance(p, dict) and p.get("enable", True))
        brute_enabled = sum(1 for b in brute_cfg if isinstance(b, dict) and b.get("enable", True))

        summary = {
            "domain_brute": bool(domain_cfg.get("domain_brute", False)),
            "port_scan": bool(ip_cfg.get("port_scan", False)),
            "port_scan_type": str(ip_cfg.get("port_scan_type") or ""),
            "service_detection": bool(ip_cfg.get("service_detection", False) or policy_obj.get("npoc_service_detection", False)),
            "site_identify": bool(site_cfg.get("site_identify", False)),
            "nuclei_scan": bool(site_cfg.get("nuclei_scan", False)),
            "file_leak": bool(policy_obj.get("file_leak", False) or site_cfg.get("file_leak", False)),
            "web_info_hunter": bool(site_cfg.get("web_info_hunter", False)),
            "poc_count": poc_enabled,
            "brute_count": brute_enabled,
        }
        if not summary["port_scan_type"]:
            summary.pop("port_scan_type", None)

        item = {
            "policy_id": str(doc.get("_id")),
            "name": str(doc.get("name") or ""),
            "is_default": bool(doc.get("is_default", False)),
            "summary": summary,
        }
        desc_val = str(doc.get("desc") or "").strip()
        if desc_val:
            item["desc"] = desc_val
        items.append(item)

    return {
        "status": "success",
        "items": items,
        "pagination": {
            "page": bounded_page,
            "size": bounded_size,
            "total": total,
            "has_more": (skip + len(items) < total) and bounded_page < _max_page_for_size(bounded_size),
        },
    }, False


def get_mcp_task_status(task_id: str):
    """查询指定 24 位扫描任务的状态与统计进度"""
    tid = str(task_id or "").strip()
    if not tid or len(tid) != 24 or not ObjectId.is_valid(tid):
        return {"status": "error", "message": "Invalid 24-character task_id"}, True
    t_doc = utils.conn_db('task').find_one({"_id": ObjectId(tid)})
    if not t_doc:
        return {"status": "not_found", "message": f"Task {tid} not found"}, False
    raw_status = str(t_doc.get("status") or "").strip()
    return _clean_empty({
        "task_id": str(t_doc.get("_id")),
        "name": t_doc.get("name"),
        "status": raw_status,
        "status_label": _format_task_status_label(raw_status),
        "target": t_doc.get("target"),
        "start_time": str(t_doc.get("start_time", "")),
        "end_time": str(t_doc.get("end_time", "")),
        "progress": t_doc.get("statistic", {})
    }), False


def create_mcp_scan_task(
    name: str,
    target: str,
    policy_id: str = "",
    scope_id: str = "",
    force: bool = False,
):
    """通过标准策略、可选资产组边界与 10 分钟同目标幂等去重校验提交扫描任务"""
    task_name = str(name or "").strip()
    target_str = str(target or "").strip()
    pol_id = str(policy_id or "").strip()
    sid = str(scope_id or "").strip()
    if force is None:
        force_flag = False
    elif isinstance(force, bool):
        force_flag = force
    else:
        return {"status": "error", "message": "Invalid boolean parameter: force"}, True

    if not task_name or not target_str:
        return {"status": "error", "message": "Both name and target are required"}, True
    if sid and (len(sid) != 24 or not ObjectId.is_valid(sid)):
        return {"status": "error", "message": "Invalid 24-character scope_id"}, True

    from app.helpers.policy import get_options_by_policy_id
    from app.helpers.task import (
        submit_task_task, get_ip_domain_list, collect_seed_sites, filter_seed_sites, url_to_seed_site,
    )
    from app.modules import TaskTag

    if not pol_id:
        p_doc = utils.conn_db('policy').find_one({"is_default": True}) or utils.conn_db('policy').find_one({})
        if p_doc:
            pol_id = str(p_doc["_id"])
    if not pol_id:
        return {"status": "error", "message": "No scan policy available to submit task"}, True

    options = get_options_by_policy_id(pol_id, TaskTag.TASK)
    if not options:
        return {"status": "error", "message": "Scan policy not found"}, True

    # 可选资产组范围边界校验：防止自主循环发生越权漂移；策略已绑定其他资产组时拒绝覆写
    if sid:
        existing_scope = str(options.get("related_scope_id") or "").strip()
        if existing_scope and existing_scope != sid:
            return {
                "status": "error",
                "message": f"Policy is already bound to scope_id '{existing_scope}', cannot override with '{sid}'",
            }, True
        options["related_scope_id"] = sid

    if options.get("related_scope_id"):
        try:
            from app.helpers.scope import validate_task_scope
            validate_task_scope(target_str, options["related_scope_id"])
        except Exception as exc:
            return {"status": "error", "message": str(exc)}, True

    # 10 分钟时间窗同目标幂等去重（仅在 force=False 时生效），规避多并发 Worker 重复发扫风暴
    effective_target_str = target_str
    skipped_targets = []
    existing_task_ids = []
    skipped_seed_sites = []
    if not force_flag:
        try:
            ip_list, domain_list = get_ip_domain_list(target_str)
            seed_sites = collect_seed_sites(target_str)
            candidate_targets = []
            if ip_list:
                candidate_targets.append((" ".join(ip_list), ip_list))
            for dom in domain_list:
                candidate_targets.append((dom, [dom]))

            cutoff_oid = ObjectId.from_datetime(
                datetime.datetime.now(datetime.timezone.utc)
                - datetime.timedelta(seconds=MCP_DISPATCH_DEDUP_WINDOW_SECONDS)
            )
            task_coll = utils.conn_db("task")
            fresh_pieces = []
            for norm_target, raw_pieces in candidate_targets:
                piece_seeds = filter_seed_sites(seed_sites, raw_pieces)
                dup_doc = task_coll.find_one(
                    {
                        "target": norm_target,
                        "$or": [
                            {"status": {"$nin": ["done", "error", "stop"]}},
                            {"status": "done", "_id": {"$gte": cutoff_oid}},
                        ],
                    },
                    {"_id": 1, "status": 1, "options.seed_sites": 1},
                )
                if dup_doc and dup_doc.get("_id") is not None:
                    skipped_targets.append(norm_target)
                    existing_task_ids.append(str(dup_doc["_id"]))
                    existing_seeds = filter_seed_sites((dup_doc.get("options") or {}).get("seed_sites"), raw_pieces)
                    existing_sites = {url_to_seed_site(source) for source in existing_seeds}
                    skipped_seed_sites.extend(
                        site for site in dict.fromkeys(map(url_to_seed_site, piece_seeds)) if site not in existing_sites
                    )
                else:
                    fresh_pieces.extend(raw_pieces)
                    fresh_pieces.extend(piece_seeds)

            if skipped_targets and not fresh_pieces:
                duplicate = {
                    "status": "duplicate",
                    "deduplicated": True,
                    "task_id": existing_task_ids[0],
                    "task_ids": existing_task_ids,
                    "skipped_targets": skipped_targets,
                    "dedup_window_seconds": MCP_DISPATCH_DEDUP_WINDOW_SECONDS,
                    "message": (
                        f"Skipped duplicate scan dispatch: active or recent (<{MCP_DISPATCH_DEDUP_WINDOW_SECONDS}s) "
                        "task already exists for target(s). Pass force=true to override."
                    ),
                }
                if skipped_seed_sites:
                    duplicate["skipped_seed_sites"] = skipped_seed_sites
                    duplicate["message"] += MCP_SKIPPED_SEED_SITES_HINT
                return duplicate, False
            if skipped_targets and fresh_pieces:
                effective_target_str = "\n".join(fresh_pieces)
        except Exception as exc:
            logger.warning(f"MCP create_scan_task dedup check skipped: {exc}")

    try:
        tasks = submit_task_task(target=effective_target_str, name=task_name, options=options)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}, True
    if not tasks:
        return {"status": "error", "message": "No valid scan targets"}, True
    task_ids = [str(task['task_id']) for task in tasks]
    payload = {
        "status": "success",
        "task_id": task_ids[0],
        "task_ids": task_ids,
        "message": "Tasks submitted to queue",
    }
    if options.get("related_scope_id"):
        payload["scope_id"] = str(options["related_scope_id"])
    if skipped_targets:
        payload["skipped_targets"] = skipped_targets
        payload["existing_task_ids"] = existing_task_ids
    if skipped_seed_sites:
        payload["skipped_seed_sites"] = skipped_seed_sites
        payload["message"] += "." + MCP_SKIPPED_SEED_SITES_HINT
    blocked_seed_sites = dict.fromkeys(url_to_seed_site(source) for task in tasks
                                       for source in task["options"].get("blocked_seed_sites", []))
    if blocked_seed_sites:
        payload["blocked_seed_sites"] = list(blocked_seed_sites)
    return payload, False


def stop_mcp_scan_task(task_id: str):
    """请求停止排队或运行中的扫描任务"""
    tid = str(task_id or "").strip()
    if not tid or len(tid) != 24 or not ObjectId.is_valid(tid):
        return {"status": "error", "message": "Invalid 24-character task_id"}, True
    from app.routes.task import stop_task
    response = stop_task(tid)
    ok = response.get('code') == 200
    return {
        "status": "success" if ok else "error",
        "task_id": tid,
        "message": response.get('message', '')
    }, not ok
