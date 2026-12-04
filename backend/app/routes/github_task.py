from bson import ObjectId
from flask_restx import fields, Namespace
from app.utils import get_logger, auth
from app import utils
from . import base_query_fields, ARLResource, get_arl_parser
from app.modules import TaskStatus, ErrorMsg
from app.services.github_channels import CHANNEL_CODE, normalize_channels
from app.services.github_templates import (
    QUERY_MODE_RAW,
    compile_github_queries,
    parse_exclude_keywords,
)
from app.utils.github_task import submit_github_task
from app.celerytask import CeleryAction
from app import celerytask

ns = Namespace('github_task', description="Github 任务详情")

logger = get_logger()

base_search_fields = {
    'name': fields.String(required=False, description="任务名"),
    'keyword': fields.String(description="关键字"),
    'status': fields.String(description="任务状态"),
    '_id': fields.String(description="任务ID"),
    'source_type': fields.String(description="任务来源: task | scheduler")
}

base_search_fields.update(base_query_fields)


add_github_task_fields = ns.model('AddGithubTask', {
    'name': fields.String(required=True, description="任务名"),
    'keyword': fields.String(required=False, description="关键字（raw 模式必填；template 模式自动生成）"),
    'query_mode': fields.String(required=False, default='raw', description="检索模式: raw | template"),
    'target_expr': fields.String(required=False, description="目标表达式（template 模式必填，如 corp.example 或 org:acme）"),
    'intent_templates': fields.List(fields.String, required=False, description="泄露意图模板 ID 列表"),
    'exclude_keywords': fields.List(fields.String, required=False, description="自定义排除词/路径列表"),
    'channels': fields.List(fields.String, required=False, description="检索通道列表: code | commit | issue | repo | gist"),
    'scope_id': fields.String(required=False, description="关联资产组 ID（可选）"),
    'use_builtin_rules': fields.Boolean(required=False, default=True, description="是否限定常见代码/配置后缀"),
    'enable_size_sharding': fields.Boolean(required=False, default=False, description="命中超过 300 条时是否按文件大小区间分片下钻"),
    'skip_syntax_check': fields.Boolean(required=False, default=False, description="兼容存量历史任务重跑时跳过新建语法校验"),
})


@ns.route('/')
class ARLGithubTask(ARLResource):
    parser = get_arl_parser(base_search_fields, location='args')

    @auth
    @ns.expect(parser)
    def get(self):
        """
        Github 任务信息查询
        """
        args = self.parser.parse_args()
        source_type = (args.pop('source_type', None) or '').strip().lower()
        if source_type in ('task', 'scheduler'):
            default_field = self.get_default_field(args)
            page = default_field.get("page", 1)
            size = default_field.get("size", 10)
            orderby_list = default_field.get("order", [("_id", -1)])
            query = self.build_db_query(args)
            if source_type == 'task':
                source_cond = {"$or": [
                    {"github_scheduler_id": {"$exists": False}},
                    {"github_scheduler_id": ""},
                    {"github_scheduler_id": None},
                ]}
                query = {"$and": [query, source_cond]} if query else source_cond
            else:
                query["github_scheduler_id"] = {"$exists": True, "$nin": ["", None]}

            col = utils.conn_db('github_task')
            items = self.build_return_items(
                col.find(query).sort(orderby_list).skip(size * (page - 1)).limit(size)
            )
            count = col.count_documents(query)
            data = {"page": page, "size": size, "total": count, "items": items, "query": {}, "code": 200}
        else:
            data = self.build_data(args=args, collection='github_task')

        for item in data.get("items") or []:
            item["source_type"] = "scheduler" if item.get("github_scheduler_id") else "task"
            if "use_builtin_rules" not in item:
                item["use_builtin_rules"] = True
            if "enable_size_sharding" not in item:
                item["enable_size_sharding"] = False
            if "query_mode" not in item:
                item["query_mode"] = QUERY_MODE_RAW
            if "target_expr" not in item:
                item["target_expr"] = ""
            if "intent_templates" not in item:
                item["intent_templates"] = []
            if "exclude_keywords" not in item:
                item["exclude_keywords"] = []
            if "channels" not in item:
                item["channels"] = [CHANNEL_CODE]
            if "scope_id" not in item:
                item["scope_id"] = ""
            if "api_total_count" not in item:
                item["api_total_count"] = 0
            if "truncated" not in item:
                item["truncated"] = False

        return data

    @auth
    @ns.expect(add_github_task_fields)
    def post(self):
        """
        Github 任务添加
        """
        args = self.parse_args(add_github_task_fields)
        name = args.pop('name')
        keyword = (args.pop('keyword', None) or '').strip()
        query_mode = (args.pop('query_mode', None) or QUERY_MODE_RAW).strip().lower()
        target_expr = (args.pop('target_expr', None) or '').strip()
        intent_templates = args.pop('intent_templates', None) or []
        exclude_keywords = parse_exclude_keywords(args.pop('exclude_keywords', None))
        channels = normalize_channels(args.pop('channels', None))
        scope_id = (args.pop('scope_id', None) or '').strip()
        raw_builtin = args.pop('use_builtin_rules', None)
        use_builtin_rules = True if raw_builtin is None else bool(raw_builtin)
        raw_sharding = args.pop('enable_size_sharding', None)
        enable_size_sharding = bool(raw_sharding) if raw_sharding is not None else False
        raw_skip = args.pop('skip_syntax_check', None)
        skip_syntax_check = bool(raw_skip) if raw_skip is not None else False

        has_code_channel = CHANNEL_CODE in channels
        if has_code_channel:
            if query_mode == QUERY_MODE_RAW and not keyword:
                return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})
            _compiled, display_kw, err_msg = compile_github_queries(
                keyword=keyword,
                query_mode=query_mode,
                target_expr=target_expr,
                intent_templates=intent_templates,
                skip_syntax_check=skip_syntax_check,
            )
            if err_msg:
                return utils.build_ret(ErrorMsg.GithubKeywordInvalid, data={"error": err_msg})
        else:
            display_kw = target_expr if query_mode != QUERY_MODE_RAW else keyword
            if not display_kw:
                return utils.build_ret(ErrorMsg.GithubKeywordEmpty, data={})

        task_data = {
            "name": name,
            "keyword": display_kw,
            "query_mode": query_mode,
            "target_expr": target_expr if query_mode != QUERY_MODE_RAW else "",
            "intent_templates": list(intent_templates) if query_mode != QUERY_MODE_RAW else [],
            "exclude_keywords": exclude_keywords,
            "channels": channels,
            "scope_id": scope_id,
            "use_builtin_rules": use_builtin_rules,
            "enable_size_sharding": enable_size_sharding,
            "start_time": "-",
            "end_time": "-",
            "status": TaskStatus.WAITING,
        }

        task_data = submit_github_task(task_data=task_data,
                           action=CeleryAction.GITHUB_TASK_TASK, delay_flag=True)

        if isinstance(task_data, str):
            return utils.build_ret(ErrorMsg.Error, data={"error": task_data})

        return utils.build_ret(ErrorMsg.Success, data=task_data)


delete_github_task_fields = ns.model('DeleteGithubTask',  {
    '_id': fields.List(fields.String(required=True, description="Github 任务ID"))
})


@ns.route('/delete/')
class DeleteARLGithubTask(ARLResource):
    @auth
    @ns.expect(delete_github_task_fields)
    def post(self):
        """
        Github 任务删除
        """
        done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]
        args = self.parse_args(delete_github_task_fields)
        task_id_list = args.pop('_id')

        for task_id in task_id_list:
            task_data = utils.conn_db('github_task').find_one({'_id': ObjectId(task_id)})
            if not task_data:
                return utils.build_ret(ErrorMsg.NotFoundTask, {"_id": task_id})

            if task_data["status"] not in done_status:
                return utils.build_ret(ErrorMsg.TaskIsRunning, {"_id": task_id})

        for task_id in task_id_list:
            utils.conn_db('github_task').delete_one({'_id': ObjectId(task_id)})
            utils.conn_db('github_result').delete_many({'github_task_id': task_id})

        return utils.build_ret(ErrorMsg.Success, {"_id": task_id_list})


stop_github_task_fields = ns.model('StopGithubTask',  {
    '_id': fields.List(fields.String(required=True, description="Github 任务ID"))
})


@ns.route('/stop/')
class StopARLGithubTask(ARLResource):
    @auth
    @ns.expect(stop_github_task_fields)
    def post(self):
        """
        Github 任务停止
        """
        done_status = [TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR]
        args = self.parse_args(stop_github_task_fields)
        task_id_list = args.pop('_id')

        for task_id in task_id_list:
            task_data = utils.conn_db('github_task').find_one({'_id': ObjectId(task_id)})
            if not task_data:
                return utils.build_ret(ErrorMsg.NotFoundTask, {"_id": task_id})

            if task_data["status"] in done_status:
                return utils.build_ret(ErrorMsg.TaskIsDone, {"_id": task_id})

            celery_id = task_data.get("celery_id")
            if not celery_id:
                # 僵尸任务柔性退出：直接标记为已停止
                update_data = {"$set": {"status": TaskStatus.STOP, "end_time": utils.curr_date()}}
                utils.conn_db('github_task').update_one({'_id': ObjectId(task_id)}, update_data)
                continue

            control = celerytask.celery.control

            control.revoke(celery_id, signal='SIGTERM', terminate=True)

            update_data = {"$set": {"status": TaskStatus.STOP, "end_time": utils.curr_date()}}
            utils.conn_db('github_task').update_one({'_id': ObjectId(task_id)}, update_data)

        return utils.build_ret(ErrorMsg.Success, {"_id": task_id_list})
