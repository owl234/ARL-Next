import re
from urllib.parse import urlparse

from flask import Blueprint, request, jsonify
from app import utils
from app.config import Config
from app.modules import ErrorMsg

github_threat_bp = Blueprint('github_threat', __name__)


def _normalize_repo_api_url(raw_url: str) -> str:
    """Normalize GitHub web URL, API URL, or `owner/repo` shorthand into API repo URL."""
    text = (raw_url or '').strip()
    if not text:
        return ""
    text = text.split('#', 1)[0].split('?', 1)[0].strip().rstrip('/')
    if text.endswith('.git'):
        text = text[:-4]

    owner_repo = ""
    if "api.github.com/repos/" in text.lower():
        parsed = urlparse(text)
        parts = [p for p in parsed.path.split('/') if p]
        if len(parts) >= 3 and parts[0].lower() == "repos":
            owner_repo = f"{parts[1]}/{parts[2]}"
    elif "github.com/" in text.lower():
        if not text.lower().startswith(("http://", "https://")):
            text = "https://" + text.lstrip("/")
        parsed = urlparse(text)
        if parsed.netloc.lower().endswith("github.com"):
            parts = [p for p in parsed.path.split('/') if p]
            if len(parts) >= 2:
                owner_repo = f"{parts[0]}/{parts[1]}"
    elif "/" in text and "://" not in text and not text.startswith("/"):
        parts = [p for p in text.split('/') if p]
        if len(parts) == 2:
            owner_repo = f"{parts[0]}/{parts[1]}"

    if not owner_repo:
        return ""
    owner, repo = owner_repo.split('/', 1)
    if not re.match(r'^[A-Za-z0-9._-]+$', owner) or not re.match(r'^[A-Za-z0-9._-]+$', repo):
        return ""
    return f"https://api.github.com/repos/{owner}/{repo}"


def _normalize_github_id(raw_id: str) -> str:
    """Extract a clean GitHub username/org slug from ID, @mention, or profile URL."""
    text = (raw_id or '').strip()
    if not text:
        return ""
    text = text.split('#', 1)[0].split('?', 1)[0].strip().rstrip('/')
    if "github.com/" in text.lower():
        if not text.lower().startswith(("http://", "https://")):
            text = "https://" + text.lstrip("/")
        parsed = urlparse(text)
        parts = [p for p in parsed.path.split('/') if p]
        text = parts[0] if parts else ""
    text = text.lstrip('@').strip()
    if not text or not re.match(r'^[A-Za-z0-9-]+$', text):
        return ""
    return text


@github_threat_bp.before_request
def _require_auth():
    """本 Blueprint 内所有端点(含删除、改配置、触发扫描)均需登录态。

    其余 /api/* 路由均由 @auth 装饰器逐个鉴权，本组通过 register_blueprint 注册，
    缺少统一校验，导致匿名用户可清空监控目标、篡改监控配置并触发外网扫描。
    """
    if request.method == "OPTIONS":
        return
    if Config.AUTH and not utils.user_login_header():
        return jsonify({"message": "not login", "code": 401, "data": {}})


@github_threat_bp.route('/tools_target', methods=['GET'])
def get_tools_target():
    data = list(utils.conn_db("github_tools_target").find({}, {"_id": 0}))
    for item in data:
        item.setdefault("track_mode", "release")
        item.setdefault("include_prerelease", False)
        item.setdefault("release_assets", [])
    return utils.build_ret(ErrorMsg.Success, data)


@github_threat_bp.route('/tools_target', methods=['POST'])
def add_tools_target():
    req_data = request.json or {}
    db = utils.conn_db("github_tools_target")
    include_prerelease = bool(req_data.get('include_prerelease', False))

    # 批量订阅模式
    if isinstance(req_data.get('repo_urls'), list):
        added, skipped, invalid = 0, 0, 0
        for raw in req_data.get('repo_urls') or []:
            repo_url = _normalize_repo_api_url(str(raw))
            if not repo_url:
                invalid += 1
                continue
            if db.find_one({"repo_url": repo_url}):
                skipped += 1
                continue
            db.insert_one({
                "repo_url": repo_url,
                "last_tag": "",
                "last_commit_time": "",
                "release_url": "",
                "release_name": "",
                "release_notes": "",
                "release_assets": [],
                "track_mode": "release",
                "include_prerelease": include_prerelease,
                "insert_time": utils.curr_date()
            })
            added += 1
        return utils.build_ret(ErrorMsg.Success, {
            "added": added,
            "skipped": skipped,
            "invalid": invalid,
            "msg": f"新增 {added} 个，跳过重复 {skipped} 个，无效 {invalid} 个"
        })

    repo_url = _normalize_repo_api_url(req_data.get('repo_url', ''))
    if not repo_url:
        return utils.build_ret(ErrorMsg.Error, {"error": "请输入正确的 Github 地址或 owner/repo，如 https://github.com/chaitin/xray"})

    if db.find_one({"repo_url": repo_url}):
        return utils.build_ret(ErrorMsg.Error, {"error": "该工具已被监控"})

    db.insert_one({
        "repo_url": repo_url,
        "last_tag": "",
        "last_commit_time": "",
        "release_url": "",
        "release_name": "",
        "release_notes": "",
        "release_assets": [],
        "track_mode": "release",
        "include_prerelease": include_prerelease,
        "insert_time": utils.curr_date()
    })
    return utils.build_ret(ErrorMsg.Success, {"msg": "添加成功"})


@github_threat_bp.route('/tools_target/update', methods=['POST'])
def update_tools_target():
    req_data = request.get_json(silent=True)
    if not isinstance(req_data, dict):
        return utils.build_ret(ErrorMsg.Error, {"error": "无效的请求体"})
    repo_url = _extract_valid_str(req_data.get('repo_url'))
    if not repo_url:
        return utils.build_ret(ErrorMsg.Error, {"error": "repo_url 必须为非空字符串"})
    update_fields = {}
    if 'include_prerelease' in req_data:
        update_fields['include_prerelease'] = bool(req_data.get('include_prerelease'))
        # Clear cached ETag so the next check immediately re-evaluates prerelease selection
        update_fields['etag'] = ''
        update_fields['etag_endpoint'] = ''
    if not update_fields:
        return utils.build_ret(ErrorMsg.Error, {"error": "缺少可更新字段"})
    utils.conn_db("github_tools_target").update_one({"repo_url": repo_url}, {"$set": update_fields})
    return utils.build_ret(ErrorMsg.Success, {"msg": "更新成功"})


def _extract_valid_str_list(raw_values):
    """严格提取非空字符串列表，拒绝嵌套对象以防 MongoDB 查询操作符注入。"""
    if not isinstance(raw_values, list):
        return None
    cleaned = []
    for item in raw_values:
        if not isinstance(item, str):
            return None
        val = item.strip()
        if val:
            cleaned.append(val)
    return cleaned


def _extract_valid_str(raw_value):
    if not isinstance(raw_value, str):
        return None
    val = raw_value.strip()
    return val or None


def _parse_radar_config_payload(raw_json):
    if not isinstance(raw_json, dict):
        return None, None, "请求体必须为 JSON 对象"
    enabled = bool(raw_json.get('enabled', False))
    raw_interval = raw_json.get('interval', 6)
    if isinstance(raw_interval, bool):
        return None, None, "interval 必须为有效正数"
    try:
        interval_val = float(raw_interval)
    except (TypeError, ValueError):
        return None, None, "interval 必须为有效正数"
    if not (0.5 <= interval_val <= 720):
        return None, None, "interval 必须在 0.5 到 720 小时之间"
    interval_norm = int(interval_val) if interval_val.is_integer() else round(interval_val, 2)
    return enabled, interval_norm, None


@github_threat_bp.route('/tools_target/delete', methods=['POST'])
def delete_tools_target():
    req_data = request.get_json(silent=True)
    if not isinstance(req_data, dict):
        return utils.build_ret(ErrorMsg.Error, {"error": "无效的请求体"})
    if 'repo_urls' in req_data:
        repo_urls = _extract_valid_str_list(req_data.get('repo_urls'))
        if repo_urls is None:
            return utils.build_ret(ErrorMsg.Error, {"error": "repo_urls 必须为字符串列表"})
        if repo_urls:
            utils.conn_db("github_tools_target").delete_many({"repo_url": {"$in": repo_urls}})
    else:
        repo_url = _extract_valid_str(req_data.get('repo_url'))
        if not repo_url:
            return utils.build_ret(ErrorMsg.Error, {"error": "repo_url 必须为非空字符串"})
        utils.conn_db("github_tools_target").delete_one({"repo_url": repo_url})
    return utils.build_ret(ErrorMsg.Success, {"msg": "删除成功"})


@github_threat_bp.route('/hackers_target', methods=['GET'])
def get_hackers_target():
    data = list(utils.conn_db("github_hackers_target").find({}, {"_id": 0}))
    history_data = list(utils.conn_db("github_hackers_history").find({}, {"_id": 0}))

    for target in data:
        gid = target.get('github_id', '').strip().lower()
        count = 0
        for h in history_data:
            owner_val = str(h.get("owner") or "").strip().lower()
            if owner_val:
                if owner_val == gid:
                    count += 1
            elif str(h.get("full_name") or "").lower().startswith(f"{gid}/"):
                count += 1
        target['found_count'] = count
        # Avoid sending large baseline arrays in list response
        target.pop('baseline_repos', None)
        target.pop('baseline_stars', None)
        target.pop('baseline_gists', None)

    return utils.build_ret(ErrorMsg.Success, data)


@github_threat_bp.route('/hackers_history', methods=['GET'])
def get_hackers_history():
    github_id = (request.args.get('github_id') or '').strip()
    keyword = (request.args.get('q') or '').strip()
    event_type = (request.args.get('event_type') or '').strip().lower()

    and_clauses = []
    if github_id:
        gid_re = {"$regex": f"^{re.escape(github_id)}$", "$options": "i"}
        prefix_re = {"$regex": f"^{re.escape(github_id)}/", "$options": "i"}
        and_clauses.append({
            "$or": [
                {"owner": gid_re},
                {"owner": {"$exists": False}, "full_name": prefix_re},
                {"owner": "", "full_name": prefix_re},
            ]
        })
    if event_type in ("repo", "star", "gist"):
        if event_type == "repo":
            and_clauses.append({"$or": [{"event_type": "repo"}, {"event_type": {"$exists": False}}]})
        else:
            and_clauses.append({"event_type": event_type})
    if keyword:
        kw_re = {"$regex": re.escape(keyword), "$options": "i"}
        and_clauses.append({"$or": [{"full_name": kw_re}, {"description": kw_re}, {"language": kw_re}]})

    query = {}
    if len(and_clauses) == 1:
        query = and_clauses[0]
    elif len(and_clauses) > 1:
        query = {"$and": and_clauses}

    data = list(utils.conn_db("github_hackers_history").find(query, {"_id": 0}).sort("insert_time", -1))
    for item in data:
        item.setdefault("event_type", "repo")
    return utils.build_ret(ErrorMsg.Success, data)


@github_threat_bp.route('/hackers_target', methods=['POST'])
def add_hackers_target():
    req_data = request.json or {}
    db = utils.conn_db("github_hackers_target")

    if isinstance(req_data.get('github_ids'), list):
        added, skipped, invalid = 0, 0, 0
        for raw in req_data.get('github_ids') or []:
            gid = _normalize_github_id(str(raw))
            if not gid:
                invalid += 1
                continue
            if db.find_one({"github_id": {"$regex": f"^{re.escape(gid)}$", "$options": "i"}}):
                skipped += 1
                continue
            db.insert_one({
                "github_id": gid,
                "insert_time": utils.curr_date()
            })
            added += 1
        return utils.build_ret(ErrorMsg.Success, {
            "added": added,
            "skipped": skipped,
            "invalid": invalid,
            "msg": f"新增 {added} 个，跳过重复 {skipped} 个，无效 {invalid} 个"
        })

    github_id = _normalize_github_id(req_data.get('github_id', ''))
    if not github_id:
        return utils.build_ret(ErrorMsg.Error, {"error": "请输入有效的 Github ID 或主页地址"})

    if db.find_one({"github_id": {"$regex": f"^{re.escape(github_id)}$", "$options": "i"}}):
        return utils.build_ret(ErrorMsg.Error, {"error": "该研究员已被监控"})

    db.insert_one({
        "github_id": github_id,
        "insert_time": utils.curr_date()
    })
    return utils.build_ret(ErrorMsg.Success, {"msg": "添加成功"})


@github_threat_bp.route('/hackers_target/delete', methods=['POST'])
def delete_hackers_target():
    req_data = request.get_json(silent=True)
    if not isinstance(req_data, dict):
        return utils.build_ret(ErrorMsg.Error, {"error": "无效的请求体"})
    if 'github_ids' in req_data:
        github_ids = _extract_valid_str_list(req_data.get('github_ids'))
        if github_ids is None:
            return utils.build_ret(ErrorMsg.Error, {"error": "github_ids 必须为字符串列表"})
        if github_ids:
            utils.conn_db("github_hackers_target").delete_many({"github_id": {"$in": github_ids}})
    else:
        github_id = _extract_valid_str(req_data.get('github_id'))
        if not github_id:
            return utils.build_ret(ErrorMsg.Error, {"error": "github_id 必须为非空字符串"})
        utils.conn_db("github_hackers_target").delete_one({"github_id": github_id})
    return utils.build_ret(ErrorMsg.Success, {"msg": "删除成功"})


@github_threat_bp.route('/cve_history', methods=['GET'])
def get_cve_history():
    raw_size = (request.args.get('size') or '').strip()
    if raw_size:
        try:
            size = max(1, min(500, int(raw_size)))
        except (TypeError, ValueError):
            size = 20
    else:
        try:
            size = max(1, min(500, int(request.args.get('limit', 100))))
        except (TypeError, ValueError):
            size = 100

    try:
        page = max(1, int(request.args.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    skip = (page - 1) * size

    sort_map = {
        'active': [('last_pushed_at', -1), ('pushed_at', -1), ('insert_time', -1)],
        'insert_time': [('insert_time', -1)],
        'poc_count': [('poc_count', -1), ('last_pushed_at', -1), ('insert_time', -1)],
    }
    sort_by = (request.args.get('sort_by') or 'active').strip().lower()
    if sort_by not in sort_map:
        sort_by = 'active'

    severity = (request.args.get('severity') or '').strip().lower()
    nuclei_matched = (request.args.get('nuclei_matched') or '').strip().lower()
    asset_matched = (request.args.get('asset_matched') or '').strip().lower()
    today_only = (request.args.get('today_only') or '').strip().lower()
    cve_name = (request.args.get('cve_name') or '').strip()
    desc_kw = (request.args.get('desc') or '').strip()
    keyword = (request.args.get('q') or '').strip()

    and_clauses = []
    if severity in ('critical', 'high', 'medium', 'low', 'unknown'):
        if severity == 'unknown':
            and_clauses.append({"$or": [{"severity": "unknown"}, {"severity": {"$exists": False}}]})
        else:
            and_clauses.append({"severity": severity})
    if nuclei_matched in ('true', '1'):
        and_clauses.append({"nuclei_matched": True})
    elif nuclei_matched in ('false', '0'):
        and_clauses.append({"nuclei_matched": {"$ne": True}})
    if asset_matched in ('true', '1'):
        and_clauses.append({"asset_matched_tags": {"$exists": True, "$ne": []}})
    if today_only in ('true', '1'):
        today_prefix = str(utils.curr_date() or '')[:10]
        if today_prefix:
            today_re = {"$regex": f"^{re.escape(today_prefix)}"}
            and_clauses.append({
                "$or": [
                    {"insert_time": today_re},
                    {"last_pushed_at": today_re},
                    {"pushed_at": today_re},
                ]
            })
    if cve_name:
        and_clauses.append({"cve_name": {"$regex": re.escape(cve_name), "$options": "i"}})
    if desc_kw:
        desc_re = {"$regex": re.escape(desc_kw), "$options": "i"}
        and_clauses.append({"$or": [{"desc": desc_re}, {"affected_products": desc_re}]})
    if keyword:
        kw_re = {"$regex": re.escape(keyword), "$options": "i"}
        and_clauses.append({"$or": [{"cve_name": kw_re}, {"desc": kw_re}, {"affected_products": kw_re}]})

    query = {}
    if len(and_clauses) == 1:
        query = and_clauses[0]
    elif len(and_clauses) > 1:
        query = {"$and": and_clauses}

    col = utils.conn_db("github_cve_history")
    total = col.count_documents(query)
    all_total = total if not query else col.count_documents({})
    cursor = col.find(query, {"_id": 0, "seen_poc_keys": 0}).sort(sort_map[sort_by])
    if skip > 0:
        cursor = cursor.skip(skip)
    data = list(cursor.limit(size))
    for item in data:
        item.setdefault("severity", "unknown")
        item.setdefault("poc_repos", [])
        item.setdefault("poc_count", len(item["poc_repos"]) or (1 if item.get("cve_url") else 0))
        if not item.get("last_pushed_at"):
            item["last_pushed_at"] = item.get("pushed_at") or item.get("insert_time") or ""
        item.setdefault("nuclei_matched", False)
        item.setdefault("asset_matched_tags", [])
        item.setdefault("affected_products", [])
        item.setdefault("cwes", [])
        item.setdefault("risk_flags", [])

    # 保持 data 为数组以兼容存量调用方，分页总数与全库总数挂在顶层字段
    ret = utils.build_ret(ErrorMsg.Success, data)
    ret.update({
        "total": total,
        "all_total": all_total,
        "page": page,
        "size": size,
        "sort_by": sort_by,
    })
    return ret


@github_threat_bp.route('/cve_history/delete', methods=['POST'])
def delete_cve_history():
    req_data = request.get_json(silent=True)
    if not isinstance(req_data, dict):
        return utils.build_ret(ErrorMsg.Error, {"error": "无效的请求体"})
    if 'cve_names' in req_data:
        cve_names = _extract_valid_str_list(req_data.get('cve_names'))
        if cve_names is None:
            return utils.build_ret(ErrorMsg.Error, {"error": "cve_names 必须为字符串列表"})
        if cve_names:
            utils.conn_db("github_cve_history").delete_many({"cve_name": {"$in": cve_names}})
    else:
        cve_name = _extract_valid_str(req_data.get('cve_name'))
        if not cve_name:
            return utils.build_ret(ErrorMsg.Error, {"error": "cve_name 必须为非空字符串"})
        utils.conn_db("github_cve_history").delete_one({"cve_name": cve_name})
    return utils.build_ret(ErrorMsg.Success, {"msg": "删除成功"})


@github_threat_bp.route('/cve_config', methods=['GET'])
def get_cve_config():
    db = utils.conn_db("system_config")
    conf = db.find_one({"_id": "cve_radar_config"})
    if not conf:
        conf = {
            "enabled": False,
            "interval": 6,
            "is_running": False,
            "min_severity": "all",
            "watch_keywords": [],
            "only_asset_matched": False,
        }
        db.insert_one({"_id": "cve_radar_config", **conf})

    return utils.build_ret(ErrorMsg.Success, {
        "enabled": conf.get("enabled", False),
        "interval": conf.get("interval", 6),
        "is_running": conf.get("is_running", False),
        "min_severity": conf.get("min_severity", "all"),
        "watch_keywords": conf.get("watch_keywords", []) if isinstance(conf.get("watch_keywords"), list) else [],
        "only_asset_matched": bool(conf.get("only_asset_matched", False)),
    })


@github_threat_bp.route('/cve_config', methods=['POST'])
def set_cve_config():
    raw_json = request.get_json(silent=True)
    enabled, interval, err = _parse_radar_config_payload(raw_json)
    if err:
        return utils.build_ret(ErrorMsg.Error, {"error": err})
    update_doc = {"enabled": enabled, "interval": interval}
    if 'min_severity' in raw_json:
        min_sev = str(raw_json.get('min_severity') or 'all').strip().lower()
        if min_sev not in ('all', 'medium', 'high', 'critical'):
            return utils.build_ret(ErrorMsg.Error, {"error": "min_severity 必须为 all/medium/high/critical"})
        update_doc['min_severity'] = min_sev
    if 'watch_keywords' in raw_json:
        raw_kws = raw_json.get('watch_keywords')
        if isinstance(raw_kws, str):
            kws = [p.strip() for p in re.split(r"[\r\n,;]+", raw_kws) if p.strip()]
        else:
            kws = _extract_valid_str_list(raw_kws)
            if kws is None:
                return utils.build_ret(ErrorMsg.Error, {"error": "watch_keywords 必须为字符串列表"})
        update_doc['watch_keywords'] = list(dict.fromkeys(kws))[:50]
    if 'only_asset_matched' in raw_json:
        update_doc['only_asset_matched'] = bool(raw_json.get('only_asset_matched'))

    utils.conn_db("system_config").update_one(
        {"_id": "cve_radar_config"},
        {"$set": update_doc},
        upsert=True
    )
    return utils.build_ret(ErrorMsg.Success, {"msg": "保存成功"})


@github_threat_bp.route('/cve_run_once', methods=['POST'])
def run_cve_once():
    from app.tasks.github_threat_monitor import dispatch_threat_task
    try:
        success, msg = dispatch_threat_task("cve", force=True)
        if success:
            return utils.build_ret(ErrorMsg.Success, {"msg": msg, "is_running": True})
        else:
            return utils.build_ret(ErrorMsg.Error, {"msg": msg, "is_running": False})
    except Exception as e:
        utils.get_logger().error(f"Manual CVE dispatch error: {e}")
        return utils.build_ret(ErrorMsg.Error, {"msg": f"下发失败: {str(e)}"})


@github_threat_bp.route('/tools_config', methods=['GET'])
def get_tools_config():
    db = utils.conn_db("system_config")
    conf = db.find_one({"_id": "tools_radar_config"})
    if not conf:
        conf = {"enabled": False, "interval": 6, "is_running": False}
        db.insert_one({"_id": "tools_radar_config", **conf})

    return utils.build_ret(ErrorMsg.Success, {
        "enabled": conf.get("enabled", False),
        "interval": conf.get("interval", 6),
        "is_running": conf.get("is_running", False)
    })


@github_threat_bp.route('/tools_config', methods=['POST'])
def set_tools_config():
    enabled, interval, err = _parse_radar_config_payload(request.get_json(silent=True))
    if err:
        return utils.build_ret(ErrorMsg.Error, {"error": err})
    utils.conn_db("system_config").update_one(
        {"_id": "tools_radar_config"},
        {"$set": {"enabled": enabled, "interval": interval}},
        upsert=True
    )
    return utils.build_ret(ErrorMsg.Success, {"msg": "保存成功"})


@github_threat_bp.route('/tools_run_once', methods=['POST'])
def run_tools_once():
    from app.tasks.github_threat_monitor import dispatch_threat_task
    try:
        success, msg = dispatch_threat_task("tools", force=True)
        if success:
            return utils.build_ret(ErrorMsg.Success, {"msg": msg, "is_running": True})
        else:
            return utils.build_ret(ErrorMsg.Error, {"msg": msg, "is_running": False})
    except Exception as e:
        utils.get_logger().error(f"Manual Tools dispatch error: {e}")
        return utils.build_ret(ErrorMsg.Error, {"msg": f"下发失败: {str(e)}"})


@github_threat_bp.route('/hackers_config', methods=['GET'])
def get_hackers_config():
    db = utils.conn_db("system_config")
    conf = db.find_one({"_id": "hackers_radar_config"})
    if not conf:
        conf = {
            "enabled": False,
            "interval": 6,
            "is_running": False,
            "track_repos": True,
            "track_stars": False,
            "track_gists": False,
        }
        db.insert_one({"_id": "hackers_radar_config", **conf})

    return utils.build_ret(ErrorMsg.Success, {
        "enabled": conf.get("enabled", False),
        "interval": conf.get("interval", 6),
        "is_running": conf.get("is_running", False),
        "track_repos": conf.get("track_repos", True),
        "track_stars": bool(conf.get("track_stars", False)),
        "track_gists": bool(conf.get("track_gists", False)),
    })


@github_threat_bp.route('/hackers_config', methods=['POST'])
def set_hackers_config():
    raw_json = request.get_json(silent=True)
    enabled, interval, err = _parse_radar_config_payload(raw_json)
    if err:
        return utils.build_ret(ErrorMsg.Error, {"error": err})
    update_doc = {"enabled": enabled, "interval": interval}
    if 'track_repos' in raw_json:
        update_doc['track_repos'] = bool(raw_json.get('track_repos'))
    if 'track_stars' in raw_json:
        update_doc['track_stars'] = bool(raw_json.get('track_stars'))
    if 'track_gists' in raw_json:
        update_doc['track_gists'] = bool(raw_json.get('track_gists'))
    utils.conn_db("system_config").update_one(
        {"_id": "hackers_radar_config"},
        {"$set": update_doc},
        upsert=True
    )
    return utils.build_ret(ErrorMsg.Success, {"msg": "保存成功"})


@github_threat_bp.route('/hackers_run_once', methods=['POST'])
def run_hackers_once():
    from app.tasks.github_threat_monitor import dispatch_threat_task
    try:
        success, msg = dispatch_threat_task("hackers", force=True)
        if success:
            return utils.build_ret(ErrorMsg.Success, {"msg": msg, "is_running": True})
        else:
            return utils.build_ret(ErrorMsg.Error, {"msg": msg, "is_running": False})
    except Exception as e:
        utils.get_logger().error(f"Manual Hackers dispatch error: {e}")
        return utils.build_ret(ErrorMsg.Error, {"msg": f"下发失败: {str(e)}"})


def _parse_and_mask_github_tokens(raw_value: str):
    try:
        from app.services.github_client import mask_github_token, parse_github_tokens
        tokens = parse_github_tokens(raw_value)
        return [(tok, mask_github_token(tok)) for tok in tokens]
    except Exception:
        tokens = [ln.strip() for ln in re.split(r"[\r\n,;]+", str(raw_value or "")) if ln.strip()]
        deduped = list(dict.fromkeys(tokens))
        return [(tok, (f"{tok[:4]}****{tok[-4:]}" if len(tok) >= 10 else "****")) for tok in deduped]


@github_threat_bp.route('/token_status', methods=['GET'])
def get_token_status():
    raw_token = getattr(Config, 'GITHUB_TOKEN', '')
    token_entries = _parse_and_mask_github_tokens(raw_token)
    if not token_entries:
        return utils.build_ret(ErrorMsg.Success, {
            "status": "missing",
            "msg": "未配置 Token",
            "pool_size": 0,
            "healthy_count": 0,
            "tokens": [],
        })

    per_token_results = []
    agg_core = {"remaining": 0, "limit": 0, "reset": 0}
    agg_search = {"remaining": 0, "limit": 0, "reset": 0}
    agg_code_search = {"remaining": 0, "limit": 0, "reset": 0}
    valid_count = 0
    rate_limited_count = 0
    invalid_count = 0

    def _merge_reset(current_reset: int, candidate: int) -> int:
        cand = int(candidate or 0)
        if cand <= 0:
            return current_reset
        if current_reset <= 0:
            return cand
        return min(current_reset, cand)

    for tok, mask in token_entries:
        try:
            headers = {
                "Authorization": f"Bearer {tok}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            res = utils.http_req(
                "https://api.github.com/rate_limit",
                headers=headers,
                timeout=(5, 5),
                proxy_domain="intel",
            )
            if not res:
                per_token_results.append({"mask": mask, "status": "error", "msg": "网络请求失败"})
                continue

            if res.status_code == 200:
                resources = (res.json() or {}).get("resources", {})
                core = resources.get("core") or {}
                search = resources.get("search") or {}
                code_search = resources.get("code_search") or {}

                core_rem = int(core.get("remaining", 0) or 0)
                core_lim = int(core.get("limit", 0) or 0)
                core_rst = int(core.get("reset", 0) or 0)

                search_rem = int(search.get("remaining", 0) or 0)
                search_lim = int(search.get("limit", 0) or 0)
                search_rst = int(search.get("reset", 0) or 0)

                cs_rem = int(code_search.get("remaining", 0) or 0)
                cs_lim = int(code_search.get("limit", 0) or 0)
                cs_rst = int(code_search.get("reset", 0) or 0)

                agg_core["remaining"] += core_rem
                agg_core["limit"] += core_lim
                agg_core["reset"] = _merge_reset(agg_core["reset"], core_rst)

                agg_search["remaining"] += search_rem
                agg_search["limit"] += search_lim
                agg_search["reset"] = _merge_reset(agg_search["reset"], search_rst)

                agg_code_search["remaining"] += cs_rem
                agg_code_search["limit"] += cs_lim
                agg_code_search["reset"] = _merge_reset(agg_code_search["reset"], cs_rst)

                is_limited = (
                    core_rem <= 0
                    or (search_lim > 0 and search_rem <= 0)
                    or (cs_lim > 0 and cs_rem <= 0)
                )
                tok_status = "rate_limited" if is_limited else "valid"
                if is_limited:
                    rate_limited_count += 1
                else:
                    valid_count += 1

                per_token_results.append({
                    "mask": mask,
                    "status": tok_status,
                    "core": {"remaining": core_rem, "limit": core_lim, "reset": core_rst},
                    "search": {"remaining": search_rem, "limit": search_lim, "reset": search_rst},
                    "code_search": {"remaining": cs_rem, "limit": cs_lim, "reset": cs_rst},
                })
            elif res.status_code in (401, 403):
                invalid_count += 1
                per_token_results.append({"mask": mask, "status": "invalid", "msg": "Token 无效或已过期"})
            else:
                per_token_results.append({"mask": mask, "status": "error", "msg": f"API 响应异常 ({res.status_code})"})
        except Exception:
            per_token_results.append({"mask": mask, "status": "error", "msg": "网络请求失败"})

    pool_size = len(token_entries)
    base_payload = {
        "pool_size": pool_size,
        "healthy_count": valid_count,
        "core": agg_core,
        "search": agg_search,
        "code_search": agg_code_search,
        "tokens": per_token_results,
    }

    quota_parts = []
    if agg_code_search["limit"] > 0:
        quota_parts.append(f"Code: {agg_code_search['remaining']}/{agg_code_search['limit']}")
    quota_parts.append(f"Search: {agg_search['remaining']}/{agg_search['limit']}")
    quota_parts.append(f"Core: {agg_core['remaining']}")
    quota_summary = ", ".join(quota_parts)
    pool_prefix = f"{valid_count}/{pool_size}可用 · " if pool_size > 1 else ""

    if valid_count > 0:
        return utils.build_ret(ErrorMsg.Success, {
            "status": "valid",
            "msg": f"生效中 ({pool_prefix}{quota_summary})",
            **base_payload,
        })
    if rate_limited_count > 0:
        return utils.build_ret(ErrorMsg.Success, {
            "status": "rate_limited",
            "msg": f"限流中 ({quota_summary})",
            **base_payload,
        })
    if invalid_count > 0:
        return utils.build_ret(ErrorMsg.Success, {
            "status": "invalid",
            "msg": "Token 无效或已过期",
            **base_payload,
        })
    return utils.build_ret(ErrorMsg.Success, {
        "status": "error",
        "msg": per_token_results[0].get("msg", "网络请求失败") if per_token_results else "网络请求失败",
        **base_payload,
    })
