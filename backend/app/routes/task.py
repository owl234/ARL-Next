import re
from flask_restx import fields, Namespace
from bson import ObjectId
from app import celerytask
from app.utils import get_logger, auth
from . import base_query_fields, ARLResource, get_arl_parser, conn
from app import utils
from app.modules import TaskStatus, ErrorMsg, TaskSyncStatus, CeleryAction, TaskTag, CeleryRoutingKey
from app.helpers import get_options_by_policy_id, normalize_site_capture, normalize_nuclei_config, submit_task_task,\
    submit_risk_cruising, get_scope_by_scope_id, check_target_in_scope, check_risk_cruising_targets_in_scope,\
    validate_risk_cruising_targets_format_and_security, target2list
from app.helpers.task import get_task_data, hide_seed_query, restart_task
from app.services.portScan import normalize_host_discovery_mode
from app.utils.task_statistics import get_task_statistics, attach_task_statistics, flush_task_statistic_safely


# 1. 成立“任务部门”：在 API 中划分出一个独立的命名空间 (Namespace)，
# 以后所有 /api/task/ 开头的接口都归这个部门管。
ns = Namespace('task', description="资产发现任务信息")


# 获取日志记录器，用于在控制台或文件里打印运行日志（比如报错信息）
logger = get_logger()


# ==========================================
# 场景 A：前端想要“搜索/查询”任务时，允许传的参数清单
# ==========================================
base_search_task_fields = {
    'name': fields.String(required=False, description="任务名"),
    'target': fields.String(description="任务目标"),
    'status': fields.String(description="任务状态"),
    'include_statistics': fields.Integer(description="设为 1 时附带全局任务状态统计"),
    '_id': fields.String(description="任务ID"),
    'task_tag': fields.String(description="监控任务和侦查任务tag"),
    'sync_status': fields.String(description="资产组同步状态 (waiting/running/default/error)"),

    # 下面是一大堆开关选项，支持按“是否开启了某个功能”来搜索任务
    'options.domain_brute': fields.Boolean(description="是否开启域名爆破"),
    'options.domain_brute_type': fields.String(description="域名爆破类型"),
    'options.port_scan_type': fields.Boolean(description="端口扫描类型"),
    'options.port_scan': fields.Boolean(description="是否的端口扫描"),
    'options.host_discovery_mode': fields.String(description="主机存活探测策略(skip|probe)"),
    'options.service_detection': fields.Boolean(description="是否开启服务识别"),
    'options.service_brute': fields.Boolean(description="是否开启服务弱口令爆破"),
    'options.os_detection': fields.Boolean(description="是否开启操作系统识别"),
    'options.site_identify': fields.Boolean(description="是否开启站点识别"),
    'options.file_leak': fields.Boolean(description="是否开启文件泄露扫描"),
    'options.alt_dns': fields.Boolean(description="是否开启DNS字典智能生成"),
    'options.search_engines': fields.Boolean(description="是否开启搜索引擎调用"),
    'options.site_spider': fields.Boolean(description="是否开启站点爬虫"),
    'options.arl_search': fields.Boolean(description="是否开启 ARL 历史查询"),
    'options.dns_query_plugin': fields.Boolean(description="是否开启域名插件查询"),
    'options.skip_scan_cdn_ip': fields.Boolean(description="是否跳过CDN IP端口扫描"),
    'options.nuclei_scan': fields.Boolean(description="是否开启nuclei 扫描"),
    'options.findvhost': fields.Boolean(description="是否开启Host碰撞检测"),
    'options.web_info_hunter': fields.Boolean(description="是否开启 webInfoHunter"),
    'options.npoc_service_detection': fields.Boolean(description="是否开启服务(python)识别"),
    'options.alt_dns_dict': fields.String(description="智能子域爆破字典选择"),
    'options.file_leak_dict': fields.String(description="文件泄露字典选择"),

    # 翻译官(build_db_query)”,这里的后缀就是给它看的！
    'statistic.site_cnt': fields.Integer(description="站点数量等于"),
    'statistic.site_cnt__gt': fields.Integer(description="站点数量大于"),
    'statistic.site_cnt__lt': fields.Integer(description="站点数量小于"),
    'statistic.domain_cnt': fields.Integer(description="域名数量等于"),
    'statistic.domain_cnt__gt': fields.Integer(description="域名数量大于"),
    'statistic.domain_cnt__lt': fields.Integer(description="域名数量小于"),
    'statistic.ip_cnt': fields.Integer(description="IP 数量等于"),
    'statistic.ip_cnt__gt': fields.Integer(description="IP 数量大于"),
    'statistic.ip_cnt__lt': fields.Integer(description="IP 数量小于"),
    'statistic.wih_cnt': fields.Integer(description="WIH 数量等于"),
    'statistic.wih_cnt__gt': fields.Integer(description="WIH 数量大于"),
    'statistic.wih_cnt__lt': fields.Integer(description="WIH 数量小于"),
    'statistic.vuln_cnt': fields.Integer(description="风险数量等于"),
    'statistic.vuln_cnt__gt': fields.Integer(description="风险数量大于"),
    'statistic.vuln_cnt__lt': fields.Integer(description="风险数量小于"),
    'statistic.nuclei_result_cnt': fields.Integer(description="Nuclei 漏洞数量等于"),
    'statistic.nuclei_result_cnt__gt': fields.Integer(description="Nuclei 漏洞数量大于"),
    'statistic.nuclei_result_cnt__lt': fields.Integer(description="Nuclei 漏洞数量小于"),
    'asset_yield': fields.String(description="资产产出筛选 (has_asset=核心6维任一>0, no_asset=已结束任务核心6维全为0)"),
    'asset_types': fields.String(description="按资产维度筛选，逗号分隔白名单 (site,domain,ip,wih,vuln,nuclei)，多选按 OR 匹配"),
}


# 基础分页排序参数 (page, size, order)
# 直接合并（覆盖式合并）到搜索清单里！这样前端既能按名字搜，也能顺便分页了。
base_search_task_fields.update(base_query_fields) # 覆盖式合并

# 将普通的 Python 字典，正式注册为 Flask-RESTX 的“模型(Model)”，命名为 'SearchTask'。
# 注册后，系统会自动帮你生成漂亮的 Swagger 接口文档！
search_task_fields = ns.model('SearchTask', base_search_task_fields) #创建searchtask命名空间



# ==========================================
# 场景 B：前端想要“新建(下发)”任务时，必须传的参数清单
# ==========================================
add_task_fields = ns.model('AddTask', { # 创建添加任务命名空间。
    # 新建任务时，名字和目标是必须填写的 (required=True)
    'name': fields.String(required=True, example="task name", description="任务名"),
    'target': fields.String(required=True, example="www.freebuf.com", description="目标"),
    "related_scope_id": fields.String(description="可选资产组 ID，扫描完成后自动同步"),

    # 下面全是各种扫描策略的开关选项，example 代表在接口文档里显示的默认测试值
    "domain_brute": fields.Boolean(example=True),
    'domain_brute_type': fields.String(example="test"),
    "port_scan_type": fields.String(example="top100", description="端口扫描类型"),
    "port_scan": fields.Boolean(example=True),
    "host_discovery_mode": fields.String(example="skip", default="skip", description="主机存活探测策略(skip|probe)"),
    "service_detection": fields.Boolean(example=False),
    "service_brute": fields.Boolean(example=False),
    "os_detection": fields.Boolean(example=False),
    "site_identify": fields.Boolean(example=False),
    "site_capture": fields.Boolean(example=True, default=True, description="站点截图"),
    "file_leak": fields.Boolean(example=False),
    "search_engines": fields.Boolean(example=False),
    "site_spider": fields.Boolean(example=False),
    "arl_search": fields.Boolean(example=False),
    "alt_dns": fields.Boolean(example=False),
    "ssl_cert": fields.Boolean(example=False),
    "dns_query_plugin": fields.Boolean(example=False, default=False),
    "skip_scan_cdn_ip": fields.Boolean(example=False, default=False),
    "nuclei_scan": fields.Boolean(description="nuclei 扫描", example=False, default=False),
    "nuclei_config": fields.Raw(description="nuclei 细粒度配置", example={}),
    "findvhost": fields.Boolean(example=False, default=False),
    "web_info_hunter": fields.Boolean(example=False, default=False, description="WEB JS 中的信息收集"),
    "npoc_service_detection": fields.Boolean(example=False, default=False, description="服务(python)识别"),
    "alt_dns_dict": fields.String(example="", description="智能子域爆破字典选择"),
    "file_leak_dict": fields.String(example="", description="文件泄露字典选择"),
})


# 将这个类绑定到 /api/task/ 根路径上
@ns.route('/')
class ARLTask(ARLResource): # 继承我们在阶段一拆解过的“大基类” ARLResource

    # 提前准备好 GET 请求用的“查询参数解析器”
    parser = get_arl_parser(search_task_fields, location='args')

    # 核心 6 维可见资产口径映射（站点 / 域名 / IP / WIH / 风险 / Nuclei）
    ASSET_YIELD_FIELD_MAP = {
        "site": "statistic.site_cnt",
        "domain": "statistic.domain_cnt",
        "ip": "statistic.ip_cnt",
        "wih": "statistic.wih_cnt",
        "vuln": "statistic.vuln_cnt",
        "nuclei": "statistic.nuclei_result_cnt",
    }
    ASSET_YIELD_ALIAS_MAP = {
        "nuclei_result": "nuclei",
    }
    TERMINAL_STATUSES = ["done", "stop", "error"]

    def build_db_query(self, args):
        args_copy = dict(args)
        tag_val = args_copy.pop("task_tag", None)
        status_val = args_copy.pop("status", None)
        asset_yield_raw = args_copy.pop("asset_yield", None)
        asset_types_raw = args_copy.pop("asset_types", None)

        # 兼容资产组同步状态别名 (syncing -> running, done/synced -> default)
        sync_status_val = args_copy.get("sync_status")
        if sync_status_val:
            if sync_status_val == "syncing":
                args_copy["sync_status"] = "running"
            elif sync_status_val in ("done", "synced"):
                args_copy["sync_status"] = "default"

        q = super().build_db_query(args_copy)

        # 向下兼容历史任务标签：使用 $in 既兼容历史标签又兼容现代标签
        if tag_val in ("site_update", "asset_site_update"):
            q["task_tag"] = {"$in": ["asset_site_update", "site_update"]}
        elif tag_val in ("wih", "asset_wih_update"):
            q["task_tag"] = {"$in": ["asset_wih_update", "wih"]}
        elif tag_val:
            q["task_tag"] = tag_val

        # 聚合态筛选：与统计口径保持一致（active = running + waiting，abnormal = error + stop），
        # 避免指标卡展示数量与点击筛选后的结果集数量不一致。
        aggregate_status = {
            "active": {"$nin": ["done", "error", "stop"]},
            "abnormal": {"$in": ["error", "stop"]},
            "running": {"$nin": ["done", "error", "stop", "waiting"]},
        }
        if status_val in aggregate_status:
            q["status"] = aggregate_status[status_val]
        elif status_val:
            q["status"] = status_val

        # 资产产出筛选（与状态、数值高级筛选正交组合，通过 $and 安全合入避免覆盖已有条件）
        yield_mode = str(asset_yield_raw or "").strip().lower()
        asset_types_str = str(asset_types_raw or "").strip()
        selected_dims = []
        if asset_types_str:
            for token in asset_types_str.split(","):
                norm = token.strip().lower()
                if not norm:
                    continue
                norm = self.ASSET_YIELD_ALIAS_MAP.get(norm, norm)
                if norm in self.ASSET_YIELD_FIELD_MAP and norm not in selected_dims:
                    selected_dims.append(norm)

        and_clauses = []
        if yield_mode and yield_mode not in ("has_asset", "no_asset"):
            # 非法产出模式 fail-closed，返回空集
            and_clauses.append({"_id": None})
        elif yield_mode == "no_asset":
            # “无产出”默认仅统计已结束任务（done/stop/error），避免排队/运行中任务混入空任务列表
            and_clauses.append({"status": {"$in": list(self.TERMINAL_STATUSES)}})
            target_dims = selected_dims if selected_dims else list(self.ASSET_YIELD_FIELD_MAP.keys())
            for dim in target_dims:
                and_clauses.append({self.ASSET_YIELD_FIELD_MAP[dim]: {"$not": {"$gt": 0}}})
        elif selected_dims:
            # 多选具体资产维度按 OR（满足任一即命中）
            if len(selected_dims) == 1:
                and_clauses.append({self.ASSET_YIELD_FIELD_MAP[selected_dims[0]]: {"$gt": 0}})
            else:
                and_clauses.append({
                    "$or": [{self.ASSET_YIELD_FIELD_MAP[dim]: {"$gt": 0}} for dim in selected_dims]
                })
        elif asset_types_str:
            # 显式传入了 asset_types 但无任何合法白名单维度，fail-closed 返回空集
            and_clauses.append({"_id": None})
        elif yield_mode == "has_asset":
            and_clauses.append({
                "$or": [{field: {"$gt": 0}} for field in self.ASSET_YIELD_FIELD_MAP.values()]
            })

        if and_clauses:
            existing_and = q.get("$and")
            if isinstance(existing_and, list):
                existing_and.extend(and_clauses)
            else:
                q["$and"] = and_clauses

        return q

    # ==========================================
    # GET 接口：负责分页查询和展示任务列表
    # ==========================================
    @auth  # 安全校验：必须带有正确的 Token 才能访问这个接口
    @ns.expect(parser)  # 告诉 Swagger 文档：调用这个接口需要带上 parser 里定义的那些参数
    def get(self):
        """
        任务信息查询
        """
        # 1. 提取参数：获取前端传来的页码、过滤条件（比如任务状态、任务名字）
        args = self.parser.parse_args()
        include_statistics = args.pop('include_statistics', 0) == 1

        # 2. 一键查库：调用基类强大的 build_data 方法，
        # 自动完成“翻译Mongo语句、分页、查 task 表、包装”一条龙服务！
        data = self.build_data(args=args, collection='task')
        data["items"] = [hide_seed_query(item) for item in data.get("items", [])]

        # 3. 自愈补全：如果任务缺失统计数据（例如异常退出的任务），则实时计算并自动写回数据库
        from bson import ObjectId
        for item in data.get("items", []):
            stat = item.get("statistic")
            task_status = item.get("status")
            if not stat or not isinstance(stat, dict) or "site_cnt" not in stat or task_status not in ["done", "error", "stop"]:
                task_id = item.get("_id")
                if task_id:
                    try:
                        computed_stat = utils.arl.task_statistic(task_id)
                        item["statistic"] = computed_stat
                        # 自动修复/实时写回数据库
                        utils.conn_db('task').update_one({"_id": ObjectId(task_id)}, {"$set": {"statistic": computed_stat}})
                    except Exception as e:
                        logger.error(f"Failed to compute or auto-heal task statistic for {task_id}: {e}")

        # 4. 可选附带全局状态统计
        if include_statistics:
            attach_task_statistics(data, utils.conn_db('task'), logger, include_stage_statuses=True)

        # 5. 直接把查到的标准格式数据返回给前端
        return data


    # ==========================================
    # POST 接口：负责接收参数并下发新的侦察任务
    # ==========================================
    @auth
    @ns.expect(add_task_fields) # 告诉前端：发 POST 请求必须按 add_task_fields 的格式传 JSON
    def post(self):
        """
        任务提交
        """

        # 1. 解析前端传来的 JSON 表单数据
        args = self.parse_args(add_task_fields)

        try:
            args["host_discovery_mode"] = normalize_host_discovery_mode(
                args.get("host_discovery_mode"), strict=True
            )
        except ValueError as e:
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        # 站点截图缺省值向下兼容默认开启（显式传 false 时跳过截图）
        args["site_capture"] = normalize_site_capture(args.get("site_capture"))

        # 强白名单归一化 nuclei_config，防止任意 CLI 参数经 severity 等字段注入
        if args.get("nuclei_config") is not None or args.get("nuclei_scan"):
            norm_nc, nc_err = normalize_nuclei_config(
                args.get("nuclei_config"),
                nuclei_scan_enabled=bool(args.get("nuclei_scan", False)),
                strict_severity=True,
            )
            if nc_err:
                return utils.build_ret(ErrorMsg.Error, {"error": nc_err})
            args["nuclei_config"] = norm_nc

        # 2. 分离核心参数：用 pop 把任务名和目标单独拿出来，
        #    这样 args 字典里剩下的就全是纯粹的“扫描选项(options)”了（比如 port_scan: True）
        name = args.pop('name')
        target = args.pop('target')

        try:
            # 3. 核心业务逻辑：调用助手函数 submit_task_task
            #    (这个函数内部会把任务存进数据库，并交给 Celery 异步执行)
            task_data_list = submit_task_task(target=target, name=name, options=args)
        except Exception as e:
            # 【安全防御】：如果下发任务时内部报错了，记录日志，并友好地告诉前端“出错了”
            logger.exception(e)
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        # 4. 如果目标解析出来是空的（比如传了个无效的域名），拦截并报错
        if not task_data_list:
            return utils.build_ret(ErrorMsg.TaskTargetIsEmpty, {"target": target})

        # 5. 组装成功的回复包裹
        ret = {
            "code": 200,
            "message": "success",
            "items": [hide_seed_query(item) for item in task_data_list]
        }

        # 把新建成功的任务信息返回给前端
        return ret

        # return utils.build_ret(ErrorMsg.Success, {"items": task_data_list})

# 1. 印制表格：批量停止任务时，必须传一个包含多个任务ID的列表
batch_stop_fields = ns.model('BatchStop',  {
    "task_id": fields.List(fields.String(description="任务 ID"), required=True),
})


# ==========================================
# 接口 A：批量停止任务 (POST /batch_stop/)
# ==========================================
@ns.route('/batch_stop/')
class BatchStopTask(ARLResource):

    @auth
    @ns.expect(batch_stop_fields)
    def post(self):
        """
        任务批量停止
        """
        args = self.parse_args(batch_stop_fields)
        task_id_list = args.pop("task_id", [])  # 拿到所有需要停止的任务 ID

        stopped_ids = []
        skipped_ids = []
        failed_ids = []
        done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]

        # 遍历每一个任务 ID，逐个隔离调用底层的 stop_task 函数
        for task_id in task_id_list:
            if not task_id or not isinstance(task_id, str) or not ObjectId.is_valid(task_id):
                failed_ids.append(str(task_id) if task_id is not None else "")
                continue
            try:
                task_data = utils.conn_db('task').find_one({'_id': ObjectId(task_id)})
                if not task_data:
                    failed_ids.append(task_id)
                    continue

                # 智能柔性跳过已结束任务，不进行冗余的 Celery 广播
                if task_data.get("status") in done_status:
                    skipped_ids.append(task_id)
                    continue

                ret = stop_task(task_id)
                if ret.get("code") == 200:
                    stopped_ids.append(task_id)
                elif ret.get("code") == 105:  # TaskIsDone
                    skipped_ids.append(task_id)
                else:
                    failed_ids.append(task_id)
            except Exception as e:
                logger.error(f"Batch stop task {task_id} error: {e}")
                failed_ids.append(task_id)

        return utils.build_ret(ErrorMsg.Success, {
            "total": len(task_id_list),
            "stopped_count": len(stopped_ids),
            "skipped_count": len(skipped_ids),
            "failed_count": len(failed_ids),
            "stopped_ids": stopped_ids,
            "skipped_ids": skipped_ids,
            "failed_ids": failed_ids
        })


# ==========================================
# 接口 B：单个停止任务 (GET /stop/<task_id>)
# ==========================================
@ns.route('/stop/<string:task_id>')     # 注意这里的写法，直接把变量写在了 URL 路径里
class StopTask(ARLResource):
    @auth
    def get(self, task_id=None):
        """
        任务停止
        """
        return stop_task(task_id=task_id)


# ==========================================
# 核心底层逻辑：真正去中止任务的函数
# ==========================================
def stop_task(task_id):
    """任务停止"""
    if not task_id or not isinstance(task_id, str) or not ObjectId.is_valid(task_id):
        return utils.build_ret(ErrorMsg.NotFoundTask, {"task_id": str(task_id)})

    # 1. 定义哪些状态属于“已经结束”（完成、已停止、报错）
    done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]

    # 2. 去数据库查一下这个任务当前的真实情况
    task_data = utils.conn_db('task').find_one({'_id': ObjectId(task_id)})
    if not task_data:
        return utils.build_ret(ErrorMsg.NotFoundTask, {"task_id": task_id})

    # 3. 如果任务本来就已经结束了，就不需要再去杀进程了，直接返回
    if task_data.get("status") in done_status:
        return utils.build_ret(ErrorMsg.TaskIsDone, {"task_id": task_id})

    # 4. 获取后台真正干活的工人的编号 (celery_id)
    celery_id = task_data.get("celery_id")
    if not celery_id:
        # 僵尸任务柔性退出：直接标记为已停止
        update_data = {"$set": {"status": TaskStatus.STOP, "end_time": utils.curr_date()}}
        utils.conn_db('task').update_one({'_id': ObjectId(task_id)}, update_data)
        flush_task_statistic_safely(task_id, logger)
        return utils.build_ret(ErrorMsg.Success, {"task_id": task_id})

    # 5. 【核心杀手锏】：连接到 Celery 的控制台并向指定工人发送 SIGTERM 信号
    try:
        control = celerytask.celery.control
        # 向指定的工人发送 SIGTERM (强制终止) 信号，要求他立刻放下手头的工作！
        control.revoke(celery_id, signal='SIGTERM', terminate=True)
    except Exception as e:
        logger.error(f"Failed to revoke celery task {celery_id} for task {task_id}: {e}")
        return utils.build_ret(ErrorMsg.Error, {"task_id": task_id, "error": "任务终止指令发送失败，请重试"})

    # 6. 终止指令成功发送后，记录已停止状态和结束时间。
    # $set 是 MongoDB 专属语法，代表只更新这两个指定的字段，不影响其他字段
    update_data = {"$set": {"status": TaskStatus.STOP, "end_time": utils.curr_date()}}
    utils.conn_db('task').update_one({'_id': ObjectId(task_id)}, update_data)
    flush_task_statistic_safely(task_id, logger)

    return utils.build_ret(ErrorMsg.Success, {"task_id": task_id})


# (附赠的一张表格) 印制删除任务的表格，询问是否连带删除扫出来的资产数据
delete_task_fields = ns.model('DeleteTask',  {
    'del_task_data': fields.Boolean(required=False, default=False, description="是否删除任务数据"),
    'del_synced_asset': fields.Boolean(required=False, default=False, description="是否同时清理已同步至资产组的独占资产（默认关闭）"),
    'task_id': fields.List(fields.String(required=True, description="任务ID"))
})


# ==========================================
# 接口 A：任务删除 (POST /delete/)
# ==========================================
@ns.route('/delete/')
class DeleteTask(ARLResource):
    @auth
    @ns.expect(delete_task_fields)  # 使用上一段发的那个表格进行参数校验
    def post(self):
        """
        任务删除
        """
        args = self.parse_args(delete_task_fields)
        task_id_list = args.pop('task_id') or []
        del_task_data_flag = bool(args.pop('del_task_data', False))
        del_synced_asset_flag = bool(args.pop('del_synced_asset', False))

        from app.services.asset_cascade_service import cascade_delete_tasks
        res = cascade_delete_tasks(
            task_id_list,
            del_task_data=del_task_data_flag,
            del_synced_asset=del_synced_asset_flag,
        )
        if not res.get("ok"):
            return utils.build_ret(res.get("error", ErrorMsg.Error), res.get("data", {}))

        return utils.build_ret(ErrorMsg.Success, {"task_id": task_id_list})


# ==========================================
# 印制表格：同步任务结果时，必须指定“哪个任务”同步到“哪个资产组”
# ==========================================
sync_task_fields = ns.model('SyncTask',  {
    'task_id': fields.String(required=True, description="任务ID"),
    'scope_id': fields.String(required=True, description="资产范围ID"),
})


# ==========================================
# 接口 B：将任务结果同步到资产组 (POST /sync/)
# ==========================================
@ns.route('/sync/')
class SyncTask(ARLResource):
    @auth
    @ns.expect(sync_task_fields)
    def post(self):
        """
        将任务结果同步到资产组
        """
        done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]
        args = self.parse_args(sync_task_fields)
        task_id = args.pop('task_id')
        scope_id = args.pop('scope_id')

        if not ObjectId.is_valid(task_id):
            return utils.build_ret(ErrorMsg.NotFoundTask, {"error": "任务 ID 格式无效"})
        query = {'_id': ObjectId(task_id)}
        task_data = utils.conn_db('task').find_one(query)

        # 1. 疯狂的安全与逻辑校验（极其严谨）
        if not task_data:
            return utils.build_ret(ErrorMsg.NotFoundTask, {"task_id": task_id})

        from app.helpers.scope import validate_task_doc_scope
        from app.modules import ScopeValidationError
        if task_data.get("type") not in ("domain", "ip", "risk_cruising"):
            return utils.build_ret("仅支持域名、IP 和风险巡航任务同步", {})
        try:
            asset_scope_data = validate_task_doc_scope(task_data, scope_id)
            scope_id = str(asset_scope_data["_id"])
        except ScopeValidationError as e:
            err_payload = {"error": str(e)}
            if getattr(e, "out_of_scope", None):
                err_payload["out_of_scope"] = e.out_of_scope
            # 按失败原因返回既有语义的错误码，避免一律退化为 500「系统异常」。
            if e.reason == "invalid":
                return utils.build_ret(ErrorMsg.NotFoundScopeID, err_payload)
            if e.reason == "unsupported":
                return utils.build_ret(str(e), {})
            return utils.build_ret(ErrorMsg.TaskTargetNotInScope, err_payload)
        except Exception as e:
            logger.exception(e)
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        if task_data["status"] not in done_status:
            return utils.build_ret(ErrorMsg.TaskIsRunning, {"task_id": task_id})

        # 在派发前原子认领，避免快速 Worker 的完成状态被请求线程覆盖。
        claim_query = dict(query, status={"$in": done_status},
                           sync_status={"$in": [None, TaskSyncStatus.DEFAULT, TaskSyncStatus.ERROR]})
        claimed = conn('task').find_one_and_update(claim_query, {"$set": {
            "sync_status": TaskSyncStatus.WAITING,
            "sync_scope_id": scope_id,
            "sync_scope_name": asset_scope_data.get("name", "")
        }, "$unset": {"sync_error": "", "sync_summary": ""}})
        if not claimed:
            return utils.build_ret(ErrorMsg.TaskSyncDealing, {"task_id": task_id})

        options = {
            "celery_action": CeleryAction.DOMAIN_TASK_SYNC_TASK,
            "data": {"task_id": task_id, "scope_id": scope_id}
        }
        try:
            celerytask.arl_task.apply_async(kwargs={'options': options}, queue=CeleryRoutingKey.ASSET_TASK_LIGHT)
        except Exception as e:
            conn('task').update_one(dict(query, sync_status=TaskSyncStatus.WAITING), {"$set": {
                "sync_status": TaskSyncStatus.ERROR, "sync_error": str(e)
            }})
            logger.exception(e)
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        # 6. 立刻给前端返回成功，不用等工人干完
        return utils.build_ret(ErrorMsg.Success, {"task_id": task_id})


# ==========================================
# 接口 A：反查目标属于哪个资产组 (GET /sync_scope/)
# ==========================================
sync_scope_fields = ns.model('SyncScope',  {
    'target': fields.String(required=True, description="需要同步的目标"),
})


# ******* 根据目标找到要同步的资产组ID *********
@ns.route('/sync_scope/')
class Target2Scope(ARLResource):
    parser = get_arl_parser(sync_scope_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        从目标反查资产组
        """
        args = self.parser.parse_args()
        target = args.pop("target")

        from app.utils.ip import ip_in_scope
        
        is_domain = utils.is_valid_domain(target)
        is_ip = utils.is_vaild_ip_target(target)

        # 1. 格式校验：传进来的必须是个合法的域名或IP
        if not is_domain and not is_ip:
            return utils.build_ret(ErrorMsg.DomainInvalid, {"target": target})

        # 2. 提取主域名或设置过滤条件
        if is_domain:
            args["scope_array"] = utils.get_fld(target)
            
        args["size"] = 100
        args["order"] = "_id"

        # 3. 粗筛：去数据库里把资产组全捞出来
        data = self.build_data(args=args, collection='asset_scope')
        ret = []

        # 4. 精筛：遍历粗筛出来的资产组，进行严格的匹配
        for item in data["items"]:
            domain_array = item.get("domain_array")
            ip_array = item.get("ip_array")

            if domain_array is None or ip_array is None:
                st = item.get("scope_type", "domain")
                sa = item.get("scope_array", [])
                domain_array = sa if st == "domain" else []
                ip_array = sa if st == "ip" else []

            if is_domain:
                if utils.is_in_scopes(target, domain_array):
                    ret.append(item)    # 如果完全匹配，放入最终返回的列表中
            else:
                if ip_in_scope(target, ip_array):
                    ret.append(item)

        data["items"] = ret
        data["total"] = len(ret)
        return data


# ==========================================
# 接口 B：通过策略(模板)下发任务 (POST /policy/)
# ==========================================
task_by_policy_fields = ns.model('TaskByPolicy', {
    "name": fields.String(description="任务名称", default=True, required=True),
    "task_tag": fields.String(description="任务类型标签", enum=["task", "risk_cruising"], required=True), # task=侦察打野, risk_cruising=风险巡航
    "target": fields.String(description="任务目标", example="", required=False),
    "policy_id": fields.String(description="策略 ID", example="603c65316591e73dd717d176", required=True), # 核心：策略模板的ID
    "result_set_id": fields.String(description="结果集 ID", example="603c65316591e73dd717d176", required=False),
    "related_scope_id": fields.String(description="可选资产组 ID，任务或风险巡航完成后自动同步结果", example="", required=False),
    "use_scope_sites": fields.Boolean(description="风险巡航直接使用关联资产组全部已沉淀站点（单请求原子打包结果集）", default=False, required=False)
})


# ******* 通过指定策略ID 下发任务 *********
@ns.route('/policy/')
class TaskByPolicy(ARLResource):
    @auth
    @ns.expect(task_by_policy_fields)
    def post(self):
        """
        任务通过策略下发
        """
        args = self.parse_args(task_by_policy_fields)
        name = args.pop("name")
        policy_id = args.pop("policy_id")
        target = args.pop("target") or ""
        task_tag = args.pop("task_tag")
        result_set_id = str(args.pop("result_set_id") or "").strip()
        req_related_scope_id = str(args.pop("related_scope_id", "") or "").strip()
        use_scope_sites = bool(args.pop("use_scope_sites", False))
        task_tag_enum = task_by_policy_fields["task_tag"].enum

        # 安全防御：限制任务类型只能是表单里规定的那两种
        if task_tag not in task_tag_enum:
            return utils.build_ret("task_tag 只能取 {}".format(",".join(task_tag_enum)), {})

        # 1. 【核心魔法】：根据 policy_id，去数据库里把预设好的一大堆扫描选项(options)拿出来！
        options = get_options_by_policy_id(policy_id, task_tag)

        if not options:
            return utils.build_ret(ErrorMsg.PolicyIDNotFound, {"policy_id": policy_id})

        bound_scope_data = None
        if req_related_scope_id:
            if not ObjectId.is_valid(req_related_scope_id):
                return utils.build_ret(ErrorMsg.NotFoundScopeID, {"scope_id": req_related_scope_id})
            bound_scope_data = get_scope_by_scope_id(scope_id=req_related_scope_id)
            if not bound_scope_data:
                return utils.build_ret(ErrorMsg.NotFoundScopeID, {"scope_id": req_related_scope_id})
            options["related_scope_id"] = str(bound_scope_data["_id"])

        from app.modules import ScopeValidationError

        task_data_list = []
        try:
            # 场景一：普通的资产发现任务
            if task_tag == TaskTag.TASK:
                # 【越权防御】：如果绑定了资产组，强校验用户输入的目标是否全部落在范围内
                related_scope_id = options.get("related_scope_id", "")
                if related_scope_id:
                    scope_data = bound_scope_data or get_scope_by_scope_id(scope_id=related_scope_id)
                    if not scope_data:
                        return utils.build_ret(ErrorMsg.NotFoundScopeID, {"scope_id": related_scope_id})

                    check_target_in_scope(target=target, scope_data=scope_data)

                # 校验全过，把目标和“套用模板取出来的options”派发给 Celery
                task_data_list = submit_task_task(target=target, name=name, options=options)
                if not task_data_list:
                    return utils.build_ret(ErrorMsg.TaskTargetIsEmpty, {"target": target})

            # 场景二：高级的风险巡航任务（专门用来打特定漏洞的）
            if task_tag == TaskTag.RISK_CRUISING:
                related_scope_id = options.get("related_scope_id", "")
                scope_data = None
                if related_scope_id:
                    scope_data = bound_scope_data or get_scope_by_scope_id(scope_id=related_scope_id)
                    if not scope_data:
                        return utils.build_ret(ErrorMsg.NotFoundScopeID, {"scope_id": related_scope_id})

                # 方式 A：单请求原子打包关联资产组全部已沉淀站点（校验完策略与资产组后才写库，失败自动回滚不留孤儿）
                if use_scope_sites:
                    if scope_data is None:
                        return utils.build_ret(ErrorMsg.NotFoundScopeID, {"error": "使用资产组站点巡航时必须指定有效的资产组"})

                    norm_scope_id = str(scope_data["_id"])
                    raw_sites = utils.conn_db('asset_site').distinct("site", {"scope_id": norm_scope_id})
                    cleaned_sites = list(dict.fromkeys(
                        utils.url.cut_filename(x) for x in raw_sites if x and str(x).strip()
                    ))
                    if not cleaned_sites:
                        return utils.build_ret(ErrorMsg.ResultSetIsEmpty, {
                            "scope_id": norm_scope_id,
                            "error": "所选资产组暂无已沉淀站点",
                        })

                    rs_doc = {
                        "items": cleaned_sites,
                        "type": "asset_site",
                        "total": len(cleaned_sites),
                        "scope_id": norm_scope_id,
                    }
                    rs_res = utils.conn_db('result_set').insert_one(rs_doc)
                    auto_rs_id = rs_res.inserted_id
                    options["result_set_id"] = str(auto_rs_id)
                    options["result_set_len"] = len(cleaned_sites)
                    options["result_set_scope_id"] = norm_scope_id
                    try:
                        task_data_list = submit_risk_cruising(target="", name=name, options=options)
                        if not task_data_list:
                            utils.conn_db('result_set').delete_one({"_id": auto_rs_id})
                            return utils.build_ret(ErrorMsg.Error, {"scope_id": norm_scope_id})
                    except Exception:
                        utils.conn_db('result_set').delete_one({"_id": auto_rs_id})
                        raise

                # 方式 B：巡航直接打外部已生成的结果集(result_set_id)
                elif result_set_id:
                    if not ObjectId.is_valid(result_set_id):
                        return utils.build_ret(ErrorMsg.ResultSetIDNotFound, {"result_set_id": result_set_id})
                    query = {"_id": ObjectId(result_set_id)}
                    item = utils.conn_db('result_set').find_one(query, {"total": 1, "scope_id": 1, "items": 1})
                    if not item:
                        return utils.build_ret(ErrorMsg.ResultSetIDNotFound, {"result_set_id": result_set_id})

                    target_len = item["total"]

                    if target_len == 0:
                        return utils.build_ret(ErrorMsg.ResultSetIsEmpty, {"result_set_id": result_set_id})

                    if scope_data is not None:
                        norm_scope_id = str(scope_data["_id"])
                        rs_scope_id = str(item.get("scope_id") or "").strip()
                        if rs_scope_id and rs_scope_id != norm_scope_id:
                            raise ScopeValidationError("所选结果集不属于目标资产组", reason="out_of_scope")
                        if not rs_scope_id and item.get("items"):
                            check_risk_cruising_targets_in_scope(item["items"], scope_data)
                        options["result_set_scope_id"] = norm_scope_id

                    options["result_set_id"] = result_set_id
                    options["result_set_len"] = target_len

                    task_data_list = submit_risk_cruising(target=target, name=name, options=options)
                    if not task_data_list:
                        return utils.build_ret(ErrorMsg.Error, {"result_set_id": result_set_id})

                else:
                    target_list = target2list(target)
                    if not target_list:
                        return utils.build_ret(ErrorMsg.TaskTargetIsEmpty, {"target": target})
                    # 统一拦截 CIDR/IP 区间与黑名单 IP / 禁止域名
                    validate_risk_cruising_targets_format_and_security(target_list)
                    if scope_data is not None:
                        check_risk_cruising_targets_in_scope(target_list, scope_data)

                    # 也可以直接打普通的 target
                    task_data_list = submit_risk_cruising(target=target, name=name, options=options)
                    if not task_data_list:
                        return utils.build_ret(ErrorMsg.TaskTargetIsEmpty, {"target": target})
        except ScopeValidationError as e:
            err_payload = {"error": str(e)}
            if getattr(e, "out_of_scope", None):
                err_payload["out_of_scope"] = e.out_of_scope
            if e.reason == "invalid":
                return utils.build_ret(ErrorMsg.NotFoundScopeID, err_payload)
            if e.reason == "empty":
                return utils.build_ret(ErrorMsg.TaskTargetIsEmpty, err_payload)
            if e.reason == "unsupported_target":
                err_payload["invalid_targets"] = list(getattr(e, "out_of_scope", []) or [])
                return utils.build_ret({"code": 400, "message": str(e)}, err_payload)
            return utils.build_ret(ErrorMsg.TaskTargetNotInScope, err_payload)
        except ValueError as e:
            return utils.build_ret({"code": 400, "message": str(e)}, {"error": str(e)})
        except Exception as e:
            logger.exception(e)
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        return utils.build_ret(ErrorMsg.Success, {"items": [hide_seed_query(item) for item in task_data_list]})


# ==========================================
# 接口 C：重启任务 (POST /restart/)
# ==========================================
# 【注意】：原作者复制粘贴忘了改名字，这里 model 名字已修正为 'RestartTask'
restart_task_fields = ns.model('RestartTask',  {
    'task_id': fields.List(fields.String(required=True, description="任务ID"))
})


# ******* 重新下发任务功能 *********
@ns.route('/restart/')
class TaskRestart(ARLResource):
    @auth
    @ns.expect(restart_task_fields)
    def post(self):
        """
        任务重启
        """
        done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]
        args = self.parse_args(restart_task_fields)
        task_id_list = args.pop('task_id')

        new_task_id_list = []

        try:
            for task_id in task_id_list:
                task_data = get_task_data(task_id)
                if not task_data:
                    return utils.build_ret(ErrorMsg.NotFoundTask, {"task_id": task_id})

                # 防御逻辑：只有已经结束的任务才能重启，还在跑的不能重启
                if task_data["status"] not in done_status:
                    return utils.build_ret(ErrorMsg.TaskIsRunning, {"task_id": task_id})

                # 调用底层重启逻辑（生成一个新任务丢给 Celery），并回传新任务标识便于前端追踪
                new_task_data = restart_task(task_id)
                new_task_id = (new_task_data or {}).get("task_id", task_id)
                new_task_id_list.append(new_task_id)

        except Exception as e:
            return utils.build_ret(ErrorMsg.Error, {"error": str(e)})

        return utils.build_ret(ErrorMsg.Success, {
            "task_id": task_id_list,
            "new_task_id": new_task_id_list
        })


# ==========================================
# 接口 D：任务全局 4 维指标统计 (GET /statistics 或 /overview_count)
# ==========================================
@ns.route('/statistics')
@ns.route('/statistics/')
@ns.route('/overview_count')
@ns.route('/overview_count/')
class TaskStatistics(ARLResource):
    @auth
    def get(self):
        """仅返回全局状态数量，运行中包含扫描阶段状态。"""
        try:
            return utils.build_ret(ErrorMsg.Success, get_task_statistics(utils.conn_db('task'), include_stage_statuses=True))
        except Exception:
            logger.exception('Failed to aggregate task status statistics')
            return utils.build_ret(ErrorMsg.Error, {'error': '获取任务统计失败'})


# 向下兼容别名引用
TaskOverviewCount = TaskStatistics




