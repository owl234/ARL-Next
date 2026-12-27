import bson
from app import utils
from app.modules import ScopeValidationError
from app.utils.ip import ip_in_scope
from app.utils.domain import is_in_scopes


def _extract_scope_arrays(scope_data):
    """统一提取资产组的域名与 IP 范围数组（兼容历史 scope_type/scope_array 及 mixed 结构）。"""
    domain_array = scope_data.get("domain_array")
    ip_array = scope_data.get("ip_array")

    st = scope_data.get("scope_type", "domain")
    sa = scope_data.get("scope_array", []) or []
    if domain_array is None and ip_array is None and st not in ("domain", "ip"):
        d_arr, i_arr = [], []
        for x in sa:
            if utils.is_valid_domain(x):
                d_arr.append(x)
            else:
                i_arr.append(x)
        return d_arr, i_arr
    if domain_array is None:
        domain_array = sa if st == "domain" else []
    if ip_array is None:
        ip_array = sa if st == "ip" else []
    return list(domain_array or []), list(ip_array or [])


def check_target_in_scope(target, scope_data):
    from .task import get_ip_domain_list
    ip_list, domain_list = get_ip_domain_list(target)
    domain_array, ip_array = _extract_scope_arrays(scope_data)

    out_of_scope = []
    for ip in sorted(ip_list):
        if not ip_in_scope(ip, ip_array):
            out_of_scope.append(ip)

    for domain in sorted(domain_list):
        in_scope = is_in_scopes(domain, domain_array)
        if not in_scope and "{fuzz}" in domain and hasattr(utils, "extract_fuzz_parent_domain"):
            parent_domain = utils.extract_fuzz_parent_domain(domain)
            in_scope = bool(parent_domain and is_in_scopes(parent_domain, domain_array))
        if not in_scope:
            out_of_scope.append(domain)

    if out_of_scope:
        scope_desc = ",".join(domain_array + ip_array)
        raise ScopeValidationError(
            "{}不在范围{}中".format(", ".join(out_of_scope), scope_desc),
            reason="out_of_scope",
            out_of_scope=out_of_scope,
        )

    return ip_list, domain_list


def _is_ip_range_or_cidr(raw_target):
    """识别不可被 RiskCruising 直接扫描的 CIDR 网段或 IP 区间。"""
    import re
    token = str(raw_target or "").strip()
    if not token or "://" in token:
        return False
    if re.match(r"^\d+\.\d+\.\d+\.\d+/\d+$", token):
        return True
    if re.match(r"^\d+\.\d+\.\d+\.\d+-(?:\d+|\d+\.\d+\.\d+\.\d+)$", token):
        return True
    return False


def _extract_risk_origin_and_host(raw_target):
    """从风险巡航目标提取 Origin 变体集合、主机名以及是否为 IP 主机。"""
    import ipaddress
    from urllib.parse import urlparse

    token = str(raw_target or "").strip()
    if not token:
        return set(), "", False

    has_scheme = "://" in token
    candidate = token if has_scheme else f"http://{token}"
    try:
        parsed = urlparse(candidate)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return set(), "", False

    if not host:
        return set(), "", False

    host = host.strip().lower().rstrip(".")
    if not host:
        return set(), "", False

    try:
        ip_obj = ipaddress.ip_address(host)
        is_ip_host = True
        host_fmt = f"[{host}]" if ip_obj.version == 6 else host
    except ValueError:
        is_ip_host = False
        host_fmt = host

    origins = set()
    schemes = [parsed.scheme.lower()] if has_scheme and parsed.scheme else ["http", "https"]
    for sch in schemes:
        if sch not in ("http", "https"):
            continue
        default_port = 443 if sch == "https" else 80
        if port is None or port == default_port:
            origins.add(f"{sch}://{host_fmt}")
            origins.add(f"{sch}://{host_fmt}:{default_port}")
        else:
            origins.add(f"{sch}://{host_fmt}:{port}")

    return origins, host, is_ip_host


def validate_risk_cruising_targets_format_and_security(targets):
    """风险巡航手工目标格式与安全黑名单前置校验（拦截 CIDR/IP 区间、黑名单 IP 与禁止域名）。"""
    from .task import target2list

    if isinstance(targets, str):
        target_list = target2list(targets)
    elif isinstance(targets, (list, tuple, set)):
        seen = set()
        target_list = []
        for item in targets:
            val = str(item or "").strip()
            if val and val not in seen:
                seen.add(val)
                target_list.append(val)
    else:
        target_list = []

    if not target_list:
        raise ScopeValidationError("任务目标为空", reason="empty")

    range_targets = [item for item in target_list if _is_ip_range_or_cidr(item)]
    if range_targets:
        range_targets = sorted(range_targets)
        raise ScopeValidationError(
            "风险巡航不支持 CIDR 网段或 IP 区间（{}），请先执行资产侦查发现站点，或输入具体站点 URL / 单 IP / 域名".format(
                ", ".join(range_targets)
            ),
            reason="unsupported_target",
            out_of_scope=range_targets,
        )

    for item in target_list:
        _, host, is_ip_host = _extract_risk_origin_and_host(item)
        if not host:
            continue
        if is_ip_host:
            if hasattr(utils, "not_in_black_ips") and not utils.not_in_black_ips(host):
                raise ValueError("{} 在黑名单IP中".format(item))
        else:
            domain_mod = getattr(utils, "domain", None)
            if domain_mod and hasattr(domain_mod, "is_forbidden_domain") and domain_mod.is_forbidden_domain(host):
                raise ValueError("{} 包含在禁止域名内".format(item))
            if hasattr(utils, "check_domain_black") and utils.check_domain_black(host):
                raise ValueError("{} 包含在系统黑名单中".format(item))

    return target_list


def _is_risk_target_in_scope_arrays(raw_target, domain_array, ip_array):
    """按精确主机/单 IP 语义校验单条风险巡航目标是否落在资产组范围内（拒绝 CIDR/区间）。"""
    if _is_ip_range_or_cidr(raw_target):
        return False

    _, host, is_ip_host = _extract_risk_origin_and_host(raw_target)
    if not host:
        return False

    if is_ip_host:
        return bool(ip_in_scope(host, ip_array))

    return bool(is_in_scopes(host, domain_array))


def check_risk_cruising_targets_in_scope(targets, scope_data):
    """校验风险巡航目标列表是否全部归属指定资产组（拒绝 CIDR/区间，按 Origin 兼容 asset_site 及 asset_ip）。"""
    from .task import target2list

    if isinstance(targets, str):
        target_list = target2list(targets)
    elif isinstance(targets, (list, tuple, set)):
        seen = set()
        target_list = []
        for item in targets:
            val = str(item or "").strip()
            if val and val not in seen:
                seen.add(val)
                target_list.append(val)
    else:
        target_list = []

    if not target_list:
        raise ScopeValidationError("任务目标为空", reason="empty")

    range_targets = [item for item in target_list if _is_ip_range_or_cidr(item)]
    if range_targets:
        range_targets = sorted(range_targets)
        raise ScopeValidationError(
            "风险巡航不支持 CIDR 网段或 IP 区间（{}），请先执行资产侦查发现站点，或输入具体站点 URL / 单 IP / 域名".format(
                ", ".join(range_targets)
            ),
            reason="unsupported_target",
            out_of_scope=range_targets,
        )

    domain_array, ip_array = _extract_scope_arrays(scope_data)
    unmatched = []
    for item in target_list:
        if not _is_risk_target_in_scope_arrays(item, domain_array, ip_array):
            unmatched.append(item)

    # 按 Origin 兼容资产组内已沉淀站点（含带路径 URL 如 /admin、/actuator/env）及已沉淀 IP（asset_ip）
    scope_oid = scope_data.get("_id")
    if unmatched and scope_oid is not None:
        scope_id_str = str(scope_oid)
        item_origins_map = {}
        item_ip_map = {}
        site_query_candidates = set()
        ip_query_candidates = set()

        for item in unmatched:
            origins, host, is_ip_host = _extract_risk_origin_and_host(item)
            item_origins_map[item] = origins
            for origin in origins:
                site_query_candidates.add(origin)
                site_query_candidates.add(origin + "/")
            if is_ip_host and host:
                item_ip_map[item] = host
                ip_query_candidates.add(host)

        known_site_origins = set()
        if site_query_candidates:
            variants_list = list(site_query_candidates)
            for i in range(0, len(variants_list), 500):
                chunk = variants_list[i:i + 500]
                for doc in utils.conn_db("asset_site").find(
                    {"scope_id": scope_id_str, "site": {"$in": chunk}},
                    {"site": 1},
                ):
                    site_val = doc.get("site")
                    if site_val:
                        doc_origins, _, _ = _extract_risk_origin_and_host(site_val)
                        known_site_origins.update(doc_origins)

        known_group_ips = set()
        if ip_query_candidates:
            ip_list_cand = list(ip_query_candidates)
            for i in range(0, len(ip_list_cand), 500):
                chunk = ip_list_cand[i:i + 500]
                for doc in utils.conn_db("asset_ip").find(
                    {"scope_id": scope_id_str, "ip": {"$in": chunk}},
                    {"ip": 1},
                ):
                    ip_val = str(doc.get("ip") or "").strip().lower()
                    if ip_val:
                        known_group_ips.add(ip_val)

        if known_site_origins or known_group_ips:
            still_unmatched = []
            for item in unmatched:
                if item_origins_map.get(item, set()) & known_site_origins:
                    continue
                if item_ip_map.get(item) in known_group_ips:
                    continue
                still_unmatched.append(item)
            unmatched = still_unmatched

    if unmatched:
        unmatched = sorted(unmatched)
        scope_desc = ",".join(domain_array + ip_array)
        raise ScopeValidationError(
            "{}不在范围{}中".format(", ".join(unmatched), scope_desc),
            reason="out_of_scope",
            out_of_scope=unmatched,
        )

    return target_list


def validate_risk_cruising_scope(targets, scope_id):
    """校验风险巡航的关联资产组及全部目标。"""
    if not isinstance(scope_id, str) or not bson.ObjectId.is_valid(scope_id):
        raise ScopeValidationError("资产组 ID 格式无效", reason="invalid")
    scope = get_scope_by_scope_id(scope_id)
    if not scope:
        raise ScopeValidationError("所选资产组已不存在，请重新选择", reason="invalid")
    check_risk_cruising_targets_in_scope(targets, scope)
    return scope


def validate_task_scope(target, scope_id):
    """校验普通扫描的关联组及全部目标，不修改任务或资产组。

    失败一律抛出 ScopeValidationError，携带 reason 供上层区分
    「资产组不存在/ID 非法」与「目标越界」，避免与框架级异常混为一谈。
    """
    if not isinstance(scope_id, str) or not bson.ObjectId.is_valid(scope_id):
        raise ScopeValidationError("资产组 ID 格式无效", reason="invalid")
    scope = get_scope_by_scope_id(scope_id)
    if not scope:
        raise ScopeValidationError("所选资产组已不存在，请重新选择", reason="invalid")
    ips, domains = check_target_in_scope(target, scope)
    if not ips and not domains:
        raise ScopeValidationError("任务目标为空", reason="empty")
    return scope


def _collect_risk_task_produced_targets(task_id):
    """采集结果集已被消费删除后的风险巡航任务已产出目标，用于跨组手动同步二次校验。"""
    if not task_id:
        return []
    seen = set()
    targets = []
    sources = (
        ("site", ("site",)),
        ("vuln", ("target", "vuln_url")),
        ("nuclei_result", ("target", "vuln_url")),
        ("fileleak", ("site", "url")),
        ("npoc_service", ("target",)),
    )
    for col_name, field_names in sources:
        proj = {f: 1 for f in field_names}
        try:
            for doc in utils.conn_db(col_name).find({"task_id": str(task_id)}, proj):
                for f in field_names:
                    val = str(doc.get(f) or "").strip()
                    if val and val not in seen:
                        seen.add(val)
                        targets.append(val)
                        break
        except Exception:
            continue
    return targets


def validate_task_doc_scope(task_doc, scope_id):
    """按任务类型统一校验任务文档与目标资产组的归属关系（覆盖 domain / ip / risk_cruising）。"""
    if not isinstance(scope_id, str) or not bson.ObjectId.is_valid(scope_id):
        raise ScopeValidationError("资产组 ID 格式无效", reason="invalid")
    scope = get_scope_by_scope_id(scope_id)
    if not scope:
        raise ScopeValidationError("所选资产组已不存在，请重新选择", reason="invalid")

    norm_scope_id = str(scope["_id"])
    task_type = task_doc.get("type")

    if task_type in ("domain", "ip"):
        return validate_task_scope(task_doc.get("target", ""), norm_scope_id)

    if task_type == "risk_cruising":
        cruising_target = task_doc.get("cruising_target")
        if cruising_target:
            check_risk_cruising_targets_in_scope(cruising_target, scope)
            return scope

        result_set_id = task_doc.get("result_set_id")
        if result_set_id:
            rs_doc = None
            if bson.ObjectId.is_valid(str(result_set_id)):
                rs_doc = utils.conn_db("result_set").find_one(
                    {"_id": bson.ObjectId(str(result_set_id))},
                    {"scope_id": 1, "items": 1},
                )
            if rs_doc:
                rs_scope_id = str(rs_doc.get("scope_id") or "").strip()
                if rs_scope_id and rs_scope_id != norm_scope_id:
                    raise ScopeValidationError("所选结果集不属于目标资产组", reason="out_of_scope")
                if rs_doc.get("items") and not rs_scope_id:
                    check_risk_cruising_targets_in_scope(rs_doc["items"], scope)
                return scope

            # result_set 已在 RiskCruising 执行前被消费删除：
            # 同组同步（result_set_scope_id == 目标资产组）以资产组仍存在与结果集归属为准，
            # 避免因站点 301 跳转第三方或带路径漏洞产出误杀正常同步；跨组手动同步则严校产出目标。
            rs_origin_scope_id = str(task_doc.get("result_set_scope_id") or "").strip()
            if rs_origin_scope_id and rs_origin_scope_id == norm_scope_id:
                return scope

            task_id = str(task_doc.get("_id") or task_doc.get("task_id") or "")
            produced = _collect_risk_task_produced_targets(task_id)
            if produced:
                check_risk_cruising_targets_in_scope(produced, scope)
                return scope

            related_scope_id = str((task_doc.get("options") or {}).get("related_scope_id") or "").strip()
            if related_scope_id and related_scope_id == norm_scope_id:
                return scope

            raise ScopeValidationError("无法确认该结果集风险巡航任务归属所选资产组", reason="out_of_scope")

        raise ScopeValidationError("任务目标为空", reason="empty")

    raise ScopeValidationError("仅支持域名、IP 和风险巡航任务同步", reason="unsupported")


def get_scope_by_scope_id(scope_id):
    query = {
        "_id": bson.ObjectId(scope_id)
    }
    data = utils.conn_db("asset_scope").find_one(query)
    return data


def update_scope_domain_status(scope_id, domain, status, task_id=None):
    """
    更新资产组中指定主域名的探测状态
    status: 'unprobed' | 'scanning' | 'probed' | 'error'
    """
    if not scope_id or not domain:
        return
    try:
        scope = utils.conn_db("asset_scope").find_one({"_id": bson.ObjectId(str(scope_id))})
        if not scope:
            return

        domain_status = scope.get("domain_status", {})
        if not isinstance(domain_status, dict):
            domain_status = {}

        target_info = domain_status.get(domain, {})
        if not isinstance(target_info, dict):
            target_info = {}

        target_info["status"] = status
        target_info["last_probe_time"] = utils.curr_date()
        if task_id:
            target_info["last_task_id"] = str(task_id)

        domain_status[domain] = target_info

        # 清理由于 MongoDB 点号路径误解析可能残留的嵌套脏 key (如 c4games -> com)
        if "." in domain:
            first_part = domain.split(".")[0]
            if first_part in domain_status and isinstance(domain_status[first_part], dict):
                domain_status.pop(first_part, None)

        utils.conn_db("asset_scope").update_one(
            {"_id": bson.ObjectId(str(scope_id))},
            {"$set": {"domain_status": domain_status}}
        )
    except Exception as e:
        utils.get_logger().error(f"update_scope_domain_status error: {e}")


def get_scope_domain_stat(scope_data, auto_persist=True):
    """
    计算并规整资产组的范围项（域名/IP/网段）探测状态和统计覆盖度
    使用批量聚合与持久化回写，规避 N+1 跨表查询与全表正则扫描
    """
    # 优先取 scope_array（覆盖域名、IP、网段全量范围项）
    scope_items = scope_data.get("scope_array")
    if scope_items is None:
        sa = []
        if scope_data.get("domain_array"):
            sa.extend(scope_data["domain_array"])
        if scope_data.get("ip_array"):
            sa.extend(scope_data["ip_array"])
        scope_items = sa or []

    domain_status = scope_data.get("domain_status")
    if not isinstance(domain_status, dict):
        domain_status = {}

    scope_id_str = str(scope_data.get("_id", ""))

    # 1. 实时检索处于运行中（非终态）的任务集合，确保真实执行中的目标标记为 scanning
    active_scanning_set = set()
    try:
        terminal_statuses = ["done", "error", "stop"]
        for doc in utils.conn_db("task").find(
            {
                "status": {"$nin": terminal_statuses},
                "$or": [
                    {"target": {"$in": scope_items}},
                    {"domain": {"$in": scope_items}}
                ]
            },
            {"target": 1, "domain": 1}
        ):
            if doc.get("target"):
                for tok in str(doc["target"]).split():
                    active_scanning_set.add(tok.strip())
            if doc.get("domain"):
                active_scanning_set.add(str(doc["domain"]).strip())
    except Exception as e:
        utils.get_logger().error(f"check active scanning tasks error: {e}")

    # 所有非活跃扫描的目标纳入全量一致性核验（批量 $in 索引查询）
    items_to_check = [d for d in scope_items if d not in active_scanning_set]

    # 如果存在待核验项，进行批量聚合检测（一次性查询，规避 for 循环单条查询与正则 COLLSCAN）
    need_persist = False
    if items_to_check and scope_id_str:
        # 2. 预加载当前 scope_id 关联的所有已完成历史任务中的 target tokens（覆盖空格拼接的多目标与单目标）
        found_in_scope_tasks = set()
        try:
            for tsk in utils.conn_db("task").find(
                {
                    "$or": [
                        {"scope_id": scope_id_str},
                        {"options.scope_id": scope_id_str},
                        {"options.related_scope_id": scope_id_str}
                    ],
                    "status": "done"
                },
                {"target": 1, "domain": 1}
            ):
                tgt = tsk.get("target")
                if tgt and isinstance(tgt, str):
                    for tok in tgt.split():
                        found_in_scope_tasks.add(tok.strip())
                dom = tsk.get("domain")
                if dom and isinstance(dom, str):
                    found_in_scope_tasks.add(dom.strip())
        except Exception as e:
            utils.get_logger().error(f"check scope tasks error: {e}")

        # 分批处理防止超大列表 (e.g. > 500) 导致 $in 超过 BSON 限制
        chunk_size = 500
        for i in range(0, len(items_to_check), chunk_size):
            chunk = items_to_check[i:i + chunk_size]

            # 3. 批量检查 asset_domain 表
            found_domains = set()
            try:
                for doc in utils.conn_db("asset_domain").find(
                    {"scope_id": scope_id_str, "domain": {"$in": chunk}},
                    {"domain": 1}
                ):
                    if doc.get("domain"):
                        found_domains.add(doc["domain"])
            except Exception as e:
                utils.get_logger().error(f"check asset_domain batch error: {e}")

            # 4. 批量检查 asset_ip 表
            found_ips = set()
            try:
                for doc in utils.conn_db("asset_ip").find(
                    {"scope_id": scope_id_str, "ip": {"$in": chunk}},
                    {"ip": 1}
                ):
                    if doc.get("ip"):
                        found_ips.add(doc["ip"])
            except Exception as e:
                utils.get_logger().error(f"check asset_ip batch error: {e}")

            # 5. 对于不在当前 scope 下已有沉淀资产/任务的剩余项，批量检查全局 task 表
            remaining_for_task = [
                x for x in chunk 
                if x not in found_domains and x not in found_ips and x not in found_in_scope_tasks
            ]
            found_tasks = set()
            if remaining_for_task:
                try:
                    for doc in utils.conn_db("task").find(
                        {
                            "$or": [
                                {"target": {"$in": remaining_for_task}},
                                {"domain": {"$in": remaining_for_task}}
                            ],
                            "status": "done"
                        },
                        {"target": 1, "domain": 1}
                    ):
                        if doc.get("target"):
                            for tok in str(doc["target"]).split():
                                found_tasks.add(tok.strip())
                        if doc.get("domain"):
                            found_tasks.add(doc["domain"])
                except Exception as e:
                    utils.get_logger().error(f"check task batch error: {e}")

            # 6. 批量检查 scheduler 表（精准 $in 匹配）
            remaining_for_sch = [
                x for x in remaining_for_task if x not in found_tasks
            ]
            found_sch = set()
            if remaining_for_sch:
                try:
                    for doc in utils.conn_db("scheduler").find(
                        {
                            "scope_id": scope_id_str,
                            "domain": {"$in": remaining_for_sch},
                            "$or": [{"run_number": {"$gt": 0}}, {"last_run_time": {"$gt": 0}}]
                        },
                        {"domain": 1}
                    ):
                        if doc.get("domain"):
                            found_sch.add(doc["domain"])
                except Exception as e:
                    utils.get_logger().error(f"check scheduler batch error: {e}")

            # 统一补齐与纠偏
            for d in chunk:
                is_probed = (
                    d in found_domains 
                    or d in found_ips 
                    or d in found_in_scope_tasks 
                    or d in found_tasks 
                    or d in found_sch
                )
                prev_status = domain_status.get(d, {}).get("status") if isinstance(domain_status.get(d), dict) else None
                new_status = "probed" if is_probed else "unprobed"
                if prev_status != new_status:
                    need_persist = True
                    target_meta = dict(domain_status.get(d, {})) if isinstance(domain_status.get(d), dict) else {}
                    target_meta["status"] = new_status
                    if is_probed and not target_meta.get("last_probe_time"):
                        target_meta["last_probe_time"] = utils.curr_date()
                    domain_status[d] = target_meta

    # 统计各状态计数
    updated_status = {}
    probed_cnt = 0
    unprobed_cnt = 0
    scanning_cnt = 0
    error_cnt = 0

    for d in scope_items:
        if d in active_scanning_set:
            st_obj = dict(domain_status.get(d, {})) if isinstance(domain_status.get(d), dict) else {}
            st_obj["status"] = "scanning"
            scanning_cnt += 1
            if domain_status.get(d, {}).get("status") != "scanning":
                need_persist = True
        else:
            st_obj = domain_status.get(d)
            if not isinstance(st_obj, dict):
                st_obj = {"status": "unprobed"}

            st_val = st_obj.get("status", "unprobed")
            if st_val == "probed":
                probed_cnt += 1
            elif st_val == "scanning":
                scanning_cnt += 1
            elif st_val == "error":
                error_cnt += 1
            else:
                unprobed_cnt += 1

        updated_status[d] = st_obj

    # 自动持久化回写至 MongoDB asset_scope，降低后续查询额外 DB 聚合开销
    if need_persist and auto_persist and scope_id_str:
        try:
            utils.conn_db("asset_scope").update_one(
                {"_id": bson.ObjectId(scope_id_str)},
                {"$set": {"domain_status": updated_status}}
            )
        except Exception as e:
            utils.get_logger().error(f"auto_persist domain_status for scope {scope_id_str} error: {e}")

    return updated_status, {
        "total": len(scope_items),
        "probed": probed_cnt,
        "unprobed": unprobed_cnt,
        "scanning": scanning_cnt,
        "error": error_cnt
    }


def populate_scopes_domain_stat(scope_list, auto_persist=True):
    """
    批量计算并规整多个资产组的范围项探测状态与统计覆盖度。
    将页级 N 次 * 5 张表的跨表查询收敛为页级单次批量聚合查询，规避列表接口 N+1 查询瓶颈。
    """
    if not scope_list:
        return

    all_scope_items_set = set()
    scope_meta_list = []

    for scope_data in scope_list:
        scope_items = scope_data.get("scope_array")
        if scope_items is None:
            sa = []
            if scope_data.get("domain_array"):
                sa.extend(scope_data["domain_array"])
            if scope_data.get("ip_array"):
                sa.extend(scope_data["ip_array"])
            scope_items = sa or []

        domain_status = scope_data.get("domain_status")
        if not isinstance(domain_status, dict):
            domain_status = {}

        scope_id_str = str(scope_data.get("_id", ""))
        all_scope_items_set.update(scope_items)
        scope_meta_list.append((scope_data, scope_id_str, scope_items, domain_status))

    all_scope_items = list(all_scope_items_set)
    active_scanning_set = set()
    if all_scope_items:
        try:
            terminal_statuses = ["done", "error", "stop"]
            for doc in utils.conn_db("task").find(
                {
                    "status": {"$nin": terminal_statuses},
                    "$or": [
                        {"target": {"$in": all_scope_items}},
                        {"domain": {"$in": all_scope_items}}
                    ]
                },
                {"target": 1, "domain": 1}
            ):
                if doc.get("target"):
                    for tok in str(doc["target"]).split():
                        active_scanning_set.add(tok.strip())
                if doc.get("domain"):
                    active_scanning_set.add(str(doc["domain"]).strip())
        except Exception as e:
            utils.get_logger().error(f"batch check active scanning tasks error: {e}")

    valid_scope_ids = [sid for _, sid, items, _ in scope_meta_list if sid and items]
    non_active_items = [d for d in all_scope_items if d not in active_scanning_set]

    found_in_scope_tasks_by_sid = {sid: set() for sid in valid_scope_ids}
    found_domains_by_sid = {sid: set() for sid in valid_scope_ids}
    found_ips_by_sid = {sid: set() for sid in valid_scope_ids}
    found_sch_by_sid = {sid: set() for sid in valid_scope_ids}
    found_global_tasks = set()

    if valid_scope_ids and non_active_items:
        # 1. 批量加载当前页所有 scope_id 关联的已完成历史任务
        try:
            for tsk in utils.conn_db("task").find(
                {
                    "$or": [
                        {"scope_id": {"$in": valid_scope_ids}},
                        {"options.scope_id": {"$in": valid_scope_ids}},
                        {"options.related_scope_id": {"$in": valid_scope_ids}}
                    ],
                    "status": "done"
                },
                {"scope_id": 1, "options.scope_id": 1, "options.related_scope_id": 1, "target": 1, "domain": 1}
            ):
                opts = tsk.get("options") if isinstance(tsk.get("options"), dict) else {}
                matched_sids = set()
                for cand in (tsk.get("scope_id"), opts.get("scope_id"), opts.get("related_scope_id")):
                    if cand and str(cand) in found_in_scope_tasks_by_sid:
                        matched_sids.add(str(cand))
                if not matched_sids:
                    continue
                tokens = set()
                tgt = tsk.get("target")
                if tgt and isinstance(tgt, str):
                    for tok in tgt.split():
                        tokens.add(tok.strip())
                dom = tsk.get("domain")
                if dom and isinstance(dom, str):
                    tokens.add(dom.strip())
                for sid in matched_sids:
                    found_in_scope_tasks_by_sid[sid].update(tokens)
        except Exception as e:
            utils.get_logger().error(f"batch check scope tasks error: {e}")

        # 2. 分批查询 asset_domain / asset_ip / 全局 task / scheduler
        chunk_size = 500
        for i in range(0, len(non_active_items), chunk_size):
            chunk = non_active_items[i:i + chunk_size]
            try:
                for doc in utils.conn_db("asset_domain").find(
                    {"scope_id": {"$in": valid_scope_ids}, "domain": {"$in": chunk}},
                    {"scope_id": 1, "domain": 1}
                ):
                    sid = str(doc.get("scope_id", ""))
                    if sid in found_domains_by_sid and doc.get("domain"):
                        found_domains_by_sid[sid].add(doc["domain"])
            except Exception as e:
                utils.get_logger().error(f"batch check asset_domain error: {e}")

            try:
                for doc in utils.conn_db("asset_ip").find(
                    {"scope_id": {"$in": valid_scope_ids}, "ip": {"$in": chunk}},
                    {"scope_id": 1, "ip": 1}
                ):
                    sid = str(doc.get("scope_id", ""))
                    if sid in found_ips_by_sid and doc.get("ip"):
                        found_ips_by_sid[sid].add(doc["ip"])
            except Exception as e:
                utils.get_logger().error(f"batch check asset_ip error: {e}")

            # 仅对至少在一个资产组中尚未命中的目标查全局 task 与 scheduler
            unresolved_in_chunk = set()
            for _, sid, scope_items, _ in scope_meta_list:
                if not sid:
                    continue
                s_dom = found_domains_by_sid.get(sid, set())
                s_ip = found_ips_by_sid.get(sid, set())
                s_tsk = found_in_scope_tasks_by_sid.get(sid, set())
                for d in scope_items:
                    if d in chunk and d not in s_dom and d not in s_ip and d not in s_tsk:
                        unresolved_in_chunk.add(d)

            if unresolved_in_chunk:
                rem_list = list(unresolved_in_chunk)
                try:
                    for doc in utils.conn_db("task").find(
                        {
                            "$or": [
                                {"target": {"$in": rem_list}},
                                {"domain": {"$in": rem_list}}
                            ],
                            "status": "done"
                        },
                        {"target": 1, "domain": 1}
                    ):
                        if doc.get("target"):
                            for tok in str(doc["target"]).split():
                                found_global_tasks.add(tok.strip())
                        if doc.get("domain"):
                            found_global_tasks.add(doc["domain"])
                except Exception as e:
                    utils.get_logger().error(f"batch check global task error: {e}")

                rem_for_sch = [x for x in rem_list if x not in found_global_tasks]
                if rem_for_sch:
                    try:
                        for doc in utils.conn_db("scheduler").find(
                            {
                                "scope_id": {"$in": valid_scope_ids},
                                "domain": {"$in": rem_for_sch},
                                "$or": [{"run_number": {"$gt": 0}}, {"last_run_time": {"$gt": 0}}]
                            },
                            {"scope_id": 1, "domain": 1}
                        ):
                            sid = str(doc.get("scope_id", ""))
                            if sid in found_sch_by_sid and doc.get("domain"):
                                found_sch_by_sid[sid].add(doc["domain"])
                    except Exception as e:
                        utils.get_logger().error(f"batch check scheduler error: {e}")

    # 3. 汇总写回每个 scope_data
    for scope_data, sid, scope_items, domain_status in scope_meta_list:
        need_persist = False
        s_dom = found_domains_by_sid.get(sid, set())
        s_ip = found_ips_by_sid.get(sid, set())
        s_tsk = found_in_scope_tasks_by_sid.get(sid, set())
        s_sch = found_sch_by_sid.get(sid, set())

        if sid:
            for d in scope_items:
                if d in active_scanning_set:
                    continue
                is_probed = (
                    d in s_dom
                    or d in s_ip
                    or d in s_tsk
                    or d in found_global_tasks
                    or d in s_sch
                )
                prev_status = domain_status.get(d, {}).get("status") if isinstance(domain_status.get(d), dict) else None
                new_status = "probed" if is_probed else "unprobed"
                if prev_status != new_status:
                    need_persist = True
                    target_meta = dict(domain_status.get(d, {})) if isinstance(domain_status.get(d), dict) else {}
                    target_meta["status"] = new_status
                    if is_probed and not target_meta.get("last_probe_time"):
                        target_meta["last_probe_time"] = utils.curr_date()
                    domain_status[d] = target_meta

        updated_status = {}
        probed_cnt = 0
        unprobed_cnt = 0
        scanning_cnt = 0
        error_cnt = 0

        for d in scope_items:
            if d in active_scanning_set:
                st_obj = dict(domain_status.get(d, {})) if isinstance(domain_status.get(d), dict) else {}
                st_obj["status"] = "scanning"
                scanning_cnt += 1
                if domain_status.get(d, {}).get("status") != "scanning":
                    need_persist = True
            else:
                st_obj = domain_status.get(d)
                if not isinstance(st_obj, dict):
                    st_obj = {"status": "unprobed"}

                st_val = st_obj.get("status", "unprobed")
                if st_val == "probed":
                    probed_cnt += 1
                elif st_val == "scanning":
                    scanning_cnt += 1
                elif st_val == "error":
                    error_cnt += 1
                else:
                    unprobed_cnt += 1

            updated_status[d] = st_obj

        if need_persist and auto_persist and sid and bson.ObjectId.is_valid(sid):
            try:
                utils.conn_db("asset_scope").update_one(
                    {"_id": bson.ObjectId(sid)},
                    {"$set": {"domain_status": updated_status}}
                )
            except Exception as e:
                utils.get_logger().error(f"auto_persist domain_status for scope {sid} error: {e}")

        scope_data["domain_status"] = updated_status
        scope_data["domain_stat"] = {
            "total": len(scope_items),
            "probed": probed_cnt,
            "unprobed": unprobed_cnt,
            "scanning": scanning_cnt,
            "error": error_cnt
        }


def trigger_scope_domain_scan(scope_id, domains, policy_id, task_type='oneshot', interval=86400, task_name=""):
    """
    复用监控/扫描任务体系，对资产组中的指定域名下发任务
    """
    from app.modules import TaskTag, CeleryAction, CeleryRoutingKey, AssetScopeType, TaskStatus
    from app.helpers import get_options_by_policy_id
    from app import celerytask, scheduler as app_scheduler

    scope_data = get_scope_by_scope_id(scope_id)
    if not scope_data:
        raise Exception(f"未找到资产组: {scope_id}")

    task_options = get_options_by_policy_id(policy_id, TaskTag.TASK) if policy_id else {}
    if task_options is None:
        task_options = {}

    triggered_count = 0
    for d in domains:
        d = d.strip()
        if not d:
            continue

        curr_name = task_name or f"{'一次性扫描' if task_type == 'oneshot' else '监控'}-{scope_data.get('name', '资产组')}-{d}"
        curr_name = utils.truncate_string(curr_name)

        if task_type == 'periodic':
            # 周期监控任务
            interval_sec = max(3600 * 6, int(interval))
            scheduler_id = app_scheduler.add_scheduler(
                domain=d,
                scope_id=str(scope_id),
                options=task_options,
                interval=interval_sec,
                name=curr_name,
                scope_type=AssetScopeType.DOMAIN
            )
            update_scope_domain_status(scope_id, d, "scanning", scheduler_id)
            triggered_count += 1
        else:
            # 一次性扫描任务：预建 WAITING 工单，保证即刻可见与全生命周期追踪
            merged_options = task_options.copy()
            merged_options.update({"scope_id": str(scope_id)})
            task_record = {
                "name": curr_name,
                "target": d,
                "start_time": "-",
                "status": TaskStatus.WAITING,
                "type": AssetScopeType.DOMAIN,
                "task_tag": TaskTag.MONITOR,
                "end_time": "-",
                "service": [],
                "options": merged_options,
                "scope_id": str(scope_id),
                "celery_id": ""
            }
            insert_res = utils.conn_db('task').insert_one(task_record)
            task_id = str(insert_res.inserted_id)

            task_data = {
                "domain": d,
                "scope_id": str(scope_id),
                "type": AssetScopeType.DOMAIN,
                "monitor_options": task_options,
                "name": curr_name,
                "task_id": task_id
            }
            options = {
                "celery_action": CeleryAction.ONESHOT_DOMAIN_EXEC_TASK,
                "data": task_data
            }
            try:
                celery_id = celerytask.arl_task.apply_async(kwargs={'options': options}, queue=CeleryRoutingKey.ASSET_TASK_HEAVY)
                utils.conn_db('task').update_one({"_id": bson.ObjectId(task_id)}, {"$set": {"celery_id": str(celery_id)}})
                update_scope_domain_status(scope_id, d, "scanning", task_id)
            except Exception:
                utils.conn_db('task').delete_one({"_id": bson.ObjectId(task_id)})
                raise
            triggered_count += 1

    return triggered_count



