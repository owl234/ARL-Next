import time
from bson import ObjectId
from flask_restx import fields, Namespace
from app.utils import get_logger, auth, github_task
from app import utils
from . import base_query_fields, ARLResource, get_arl_parser
from app.modules import SchedulerStatus, ErrorMsg
from app.services.github_channels import CHANNEL_CODE, normalize_channels
from app.services.github_secret_scanner import VALID_PUSH_MIN_RISKS
from app.services.github_templates import (
    QUERY_MODE_RAW,
    compile_github_queries,
    parse_exclude_keywords,
)

ns = Namespace('github_scheduler', description="Github 监控任务详情")

logger = get_logger()

base_search_fields = {
    'name': fields.String(required=False, description="任务名"),
    'keyword': fields.String(description="关键字"),
    'status': fields.String(description="状态")
}

base_search_fields.update(base_query_fields)


add_github_scheduler_fields = ns.model('AddGithubScheduler', {
    'name': fields.String(required=True, description="任务名"),
    'keyword': fields.String(required=False, description="关键字（raw 模式必填；template 模式自动生成）"),
    'query_mode': fields.String(required=False, default='raw', description="检索模式: raw | template"),
    'target_expr': fields.String(required=False, description="目标表达式（template 模式必填）"),
    'intent_templates': fields.List(fields.String, required=False, description="泄露意图模板 ID 列表"),
    'exclude_keywords': fields.List(fields.String, required=False, description="自定义排除词/路径列表"),
    'channels': fields.List(fields.String, required=False, description="检索通道列表: code | commit | issue | repo | gist"),
    'push_min_risk': fields.String(required=False, default='all', description="告警推送最低风险等级: all | medium | high"),
    'scope_id': fields.String(required=False, description="关联资产组 ID（可选）"),
    "cron": fields.String(required=True, description="Cron 表达式"),
    "use_builtin_rules": fields.Boolean(required=False, default=True, description="是否限定常见代码/配置后缀"),
    "enable_size_sharding": fields.Boolean(required=False, default=False, description="命中超过 300 条时是否按文件大小区间分片下钻"),
})


@ns.route('/')
class ARLGithubScheduler(ARLResource):
    parser = get_arl_parser(base_search_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        Github 监控任务信息查询
        """
        args = self.parser.parse_args()
        data = self.build_data(args=args, collection='github_scheduler')
        items = data.get("items") or []
        if items:
            sids = [str(it.get("_id", "")) for it in items if it.get("_id")]
            cnt_map = {}
            if sids:
                try:
                    pipeline = [
                        {"$match": {"github_scheduler_id": {"$in": sids}}},
                        {"$group": {"_id": "$github_scheduler_id", "count": {"$sum": 1}}},
                    ]
                    for row in utils.conn_db("github_monitor_result").aggregate(pipeline):
                        cnt_map[row["_id"]] = row.get("count", 0)
                except Exception:
                    pass
            for it in items:
                it["result_count"] = cnt_map.get(str(it.get("_id", "")), 0)
                if "use_builtin_rules" not in it:
                    it["use_builtin_rules"] = True
                if "enable_size_sharding" not in it:
                    it["enable_size_sharding"] = False
                if "query_mode" not in it:
                    it["query_mode"] = QUERY_MODE_RAW
                if "target_expr" not in it:
                    it["target_expr"] = ""
                if "intent_templates" not in it:
                    it["intent_templates"] = []
                if "exclude_keywords" not in it:
                    it["exclude_keywords"] = []
                if "channels" not in it:
                    it["channels"] = [CHANNEL_CODE]
                if "push_min_risk" not in it:
                    it["push_min_risk"] = "all"
                if "scope_id" not in it:
                    it["scope_id"] = ""

        return data

    @auth
    @ns.expect(add_github_scheduler_fields)
    def post(self):
        """
        Github 监控任务添加
        """
        args = self.parse_args(add_github_scheduler_fields)
        name = args.pop('name')
        keyword = (args.pop('keyword', None) or '').strip()
        query_mode = (args.pop('query_mode', None) or QUERY_MODE_RAW).strip().lower()
        target_expr = (args.pop('target_expr', None) or '').strip()
        intent_templates = args.pop('intent_templates', None) or []
        exclude_keywords = parse_exclude_keywords(args.pop('exclude_keywords', None))
        channels = normalize_channels(args.pop('channels', None))
        push_min_risk = (args.pop('push_min_risk', None) or 'all').strip().lower()
        scope_id = (args.pop('scope_id', None) or '').strip()
        cron = args.pop('cron')
        raw_builtin = args.pop('use_builtin_rules', None)
        use_builtin_rules = True if raw_builtin is None else bool(raw_builtin)
        raw_sharding = args.pop('enable_size_sharding', None)
        enable_size_sharding = bool(raw_sharding) if raw_sharding is not None else False

        if push_min_risk not in VALID_PUSH_MIN_RISKS:
            return utils.build_ret(ErrorMsg.Error, data={"error": f"不支持的推送风险阈值: {push_min_risk}"})

        if CHANNEL_CODE in channels:
            if query_mode == QUERY_MODE_RAW and not keyword:
                return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})

            _compiled, display_kw, err_msg = compile_github_queries(
                keyword=keyword,
                query_mode=query_mode,
                target_expr=target_expr,
                intent_templates=intent_templates,
            )
            if err_msg:
                return utils.build_ret(ErrorMsg.GithubKeywordInvalid, data={"error": err_msg})
        else:
            display_kw = target_expr if query_mode != QUERY_MODE_RAW else keyword
            if not display_kw:
                return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})

        check_flag, msg = utils.check_cron_interval(cron)
        if not check_flag:
            return msg

        previous, next_sec, _ = utils.check_cron(cron)

        scheduler_data = {
            "name": name,
            "keyword": display_kw,
            "query_mode": query_mode,
            "target_expr": target_expr if query_mode != QUERY_MODE_RAW else "",
            "intent_templates": list(intent_templates) if query_mode != QUERY_MODE_RAW else [],
            "exclude_keywords": exclude_keywords,
            "channels": channels,
            "push_min_risk": push_min_risk,
            "scope_id": scope_id,
            "cron": cron,
            "use_builtin_rules": use_builtin_rules,
            "enable_size_sharding": enable_size_sharding,
            "run_number": 0,
            "last_run_date": "-",
            "last_run_time": 0,
            "next_run_date": utils.time2date(time.time() + next_sec),
            "status": SchedulerStatus.RUNNING
        }

        utils.conn_db('github_scheduler').insert_one(scheduler_data)

        scheduler_data["_id"] = str(scheduler_data["_id"])

        return utils.build_ret(ErrorMsg.Success, data=scheduler_data)


delete_github_scheduler_fields = ns.model('deleteGithubScheduler',  {
    "_id": fields.List(fields.String(description="Github 监控任务ID列表"))
})


# Github 监控任务删除
@ns.route('/delete/')
class DeleteGithubScheduler(ARLResource):

    @auth
    @ns.expect(delete_github_scheduler_fields)
    def post(self):
        """
        删除Github 监控任务
        """
        args = self.parse_args(delete_github_scheduler_fields)
        job_id_list = args.get("_id", [])

        ret_data = {"_id": job_id_list}

        for scheduler_id in job_id_list:
            item = github_task.find_github_scheduler(scheduler_id)
            if not item:
                return utils.build_ret(ErrorMsg.JobNotFound, ret_data)

        for scheduler_id in job_id_list:
            github_task.delete_github_scheduler(scheduler_id)

        return utils.build_ret(ErrorMsg.Success, ret_data)


update_github_scheduler_fields = ns.model('updateGithubScheduler',  {
    "_id": fields.String(required=True, description="Github 监控任务ID"),
    'name': fields.String(required=False, description="任务名"),
    'keyword': fields.String(required=False, description="关键字"),
    'query_mode': fields.String(required=False, description="检索模式: raw | template"),
    'target_expr': fields.String(required=False, description="目标表达式"),
    'intent_templates': fields.List(fields.String, required=False, description="泄露意图模板 ID 列表"),
    'exclude_keywords': fields.List(fields.String, required=False, description="自定义排除词/路径列表"),
    'channels': fields.List(fields.String, required=False, description="检索通道列表: code | commit | issue | repo | gist"),
    'push_min_risk': fields.String(required=False, description="告警推送最低风险等级: all | medium | high"),
    'scope_id': fields.String(required=False, description="关联资产组 ID"),
    "cron": fields.String(required=False, description="Cron 表达式"),
    "use_builtin_rules": fields.Boolean(required=False, description="是否限定常见代码/配置后缀"),
    "enable_size_sharding": fields.Boolean(required=False, description="命中超过 300 条时是否按文件大小区间分片下钻"),
})


# Github 监控任务修改
@ns.route('/update/')
class UpdateGithubScheduler(ARLResource):

    @auth
    @ns.expect(update_github_scheduler_fields)
    def post(self):
        """
        修改 Github 监控任务
        """
        args = self.parse_args(update_github_scheduler_fields)
        scheduler_id = args.get("_id")
        name = args.pop('name')
        keyword = args.pop('keyword')
        raw_mode = args.pop('query_mode', None)
        raw_target = args.pop('target_expr', None)
        raw_intents = args.pop('intent_templates', None)
        raw_excludes = args.pop('exclude_keywords', None)
        raw_channels = args.pop('channels', None)
        raw_push_risk = args.pop('push_min_risk', None)
        raw_scope_id = args.pop('scope_id', None)
        cron = args.pop('cron')
        raw_builtin = args.pop('use_builtin_rules', None)
        raw_sharding = args.pop('enable_size_sharding', None)

        item = github_task.find_github_scheduler(scheduler_id)
        if not item:
            return utils.build_ret(ErrorMsg.JobNotFound, {"_id": scheduler_id})

        if name:
            item["name"] = name

        effective_channels = normalize_channels(raw_channels) if raw_channels is not None else normalize_channels(item.get("channels"))
        if raw_channels is not None:
            item["channels"] = effective_channels

        effective_mode = (raw_mode if raw_mode is not None else item.get("query_mode") or QUERY_MODE_RAW).strip().lower()
        query_changed = any(v is not None for v in (raw_mode, raw_target, raw_intents, keyword, raw_channels))

        if query_changed:
            eff_kw = (keyword if keyword is not None else item.get("keyword") or "").strip()
            eff_target = (raw_target if raw_target is not None else item.get("target_expr") or "").strip()
            eff_intents = list(raw_intents) if raw_intents is not None else list(item.get("intent_templates") or [])
            if CHANNEL_CODE in effective_channels:
                if effective_mode == QUERY_MODE_RAW and not eff_kw:
                    return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})
                _compiled, display_kw, err_msg = compile_github_queries(
                    keyword=eff_kw,
                    query_mode=effective_mode,
                    target_expr=eff_target,
                    intent_templates=eff_intents,
                )
                if err_msg:
                    return utils.build_ret(ErrorMsg.GithubKeywordInvalid, data={"error": err_msg})
            else:
                display_kw = eff_target if effective_mode != QUERY_MODE_RAW else eff_kw
                if not display_kw:
                    return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})
            item["query_mode"] = effective_mode
            item["keyword"] = display_kw
            item["target_expr"] = eff_target if effective_mode != QUERY_MODE_RAW else ""
            item["intent_templates"] = eff_intents if effective_mode != QUERY_MODE_RAW else []

        if raw_excludes is not None:
            item["exclude_keywords"] = parse_exclude_keywords(raw_excludes)

        if raw_push_risk is not None:
            norm_risk = str(raw_push_risk or "all").strip().lower()
            if norm_risk not in VALID_PUSH_MIN_RISKS:
                return utils.build_ret(ErrorMsg.Error, data={"error": f"不支持的推送风险阈值: {norm_risk}"})
            item["push_min_risk"] = norm_risk

        if raw_scope_id is not None:
            item["scope_id"] = str(raw_scope_id or "").strip()

        if raw_builtin is not None:
            item["use_builtin_rules"] = bool(raw_builtin)

        if raw_sharding is not None:
            item["enable_size_sharding"] = bool(raw_sharding)

        if cron:
            check_flag, msg = utils.check_cron_interval(cron)
            if not check_flag:
                return msg

            previous, next_sec, _ = utils.check_cron(cron)

            item["next_run_date"] = utils.time2date(time.time() + next_sec)
            item["cron"] = cron

        query = {
            "_id": ObjectId(scheduler_id)
        }
        utils.conn_db('github_scheduler').find_one_and_replace(query, item)

        item["_id"] = str(item["_id"])

        return utils.build_ret(ErrorMsg.Success, data=item)


recover_github_scheduler_fields = ns.model('recoverGithubScheduler',  {
    "_id": fields.List(fields.String(required=True, description="Github 监控任务ID"))
})


# Github 监控任务恢复
@ns.route('/recover/')
class RecoverGithubScheduler(ARLResource):

    @auth
    @ns.expect(recover_github_scheduler_fields)
    def post(self):
        """
        恢复 Github 监控周期任务
        """
        args = self.parse_args(recover_github_scheduler_fields)
        job_id_list = args.get("_id")

        for scheduler_id in job_id_list:
            item = github_task.find_github_scheduler(scheduler_id)
            if not item:
                return utils.build_ret(ErrorMsg.JobNotFound, {"_id": scheduler_id})

            status = item.get("status", SchedulerStatus.RUNNING)
            if status != SchedulerStatus.STOP:
                return utils.build_ret(ErrorMsg.SchedulerStatusNotStop, {"_id": scheduler_id})

            github_task.recover_task(_id=scheduler_id)

        return utils.build_ret(ErrorMsg.Success, {"job_id_list": job_id_list})


stop_github_scheduler_fields = ns.model('stopGithubScheduler',  {
    "_id": fields.List(fields.String(required=True, description="Github 监控任务ID"))
})


# Github 监控任务停止
@ns.route('/stop/')
class StopGithubScheduler(ARLResource):

    @auth
    @ns.expect(stop_github_scheduler_fields)
    def post(self):
        """
        停止 Github 监控周期任务
        """
        args = self.parse_args(stop_github_scheduler_fields)
        job_id_list = args.get("_id")

        for scheduler_id in job_id_list:
            item = github_task.find_github_scheduler(scheduler_id)
            if not item:
                return utils.build_ret(ErrorMsg.JobNotFound, {"_id": scheduler_id})

            status = item.get("status", SchedulerStatus.RUNNING)
            if status != SchedulerStatus.RUNNING:
                return utils.build_ret(ErrorMsg.SchedulerStatusNotRunning, {"_id": scheduler_id})

            github_task.stop_task(_id=scheduler_id)

        return utils.build_ret(ErrorMsg.Success, {"job_id_list": job_id_list})


run_github_scheduler_fields = ns.model('runGithubScheduler', {
    "_id": fields.List(fields.String(required=True, description="Github 监控任务ID"))
})


@ns.route('/run/')
class RunGithubScheduler(ARLResource):

    @auth
    @ns.expect(run_github_scheduler_fields)
    def post(self):
        """
        立即运行一次 Github 监控周期策略
        """
        args = self.parse_args(run_github_scheduler_fields)
        job_id_list = args.get("_id") or []
        if not job_id_list:
            return utils.build_ret(ErrorMsg.Error, {"error": "请至少选择一个监控策略"})

        items_to_run = []
        for scheduler_id in job_id_list:
            item = github_task.find_github_scheduler(scheduler_id)
            if not item:
                return utils.build_ret(ErrorMsg.JobNotFound, {"_id": scheduler_id})
            items_to_run.append(item)

        task_id_list = []
        for item in items_to_run:
            res = github_task.github_cron_run(item)
            if isinstance(res, str):
                return utils.build_ret(ErrorMsg.Error, {"error": res, "_id": str(item["_id"])})
            if isinstance(res, dict) and res.get("task_id"):
                task_id_list.append(res["task_id"])

        return utils.build_ret(ErrorMsg.Success, {"job_id_list": job_id_list, "task_id_list": task_id_list})
