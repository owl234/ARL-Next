import re
import json
from flask_restx import Resource, reqparse, fields
from bson.objectid import ObjectId
from datetime import datetime
from urllib.parse import quote
from flask import make_response
import time

from app.utils import conn_db as conn
from app.utils.wih_export import format_wih_export
from app.helpers.asset_scope_filter import (
    ASSET_SCOPE_EXTRA_SEARCH_FIELDS,
    ScopeFilterError,
    enrich_items_with_scope_meta,
    resolve_asset_scope_filter,
)

# 定义通用的api契约
base_query_fields = {
    'page': fields.Integer(description="当前页数", example=1),
    'size': fields.Integer(description="页面大小", example=10),
    'order': fields.String(description="排序字段", example='_id'),
}

# 只能用等号进行mongo查询的字段
EQUAL_FIELDS = [
    "task_id", "task_tag", "ip_type", "scope_id", "group_id", "type", "query_type",
    "status", "schedule_status", "schedule_type", "source", "sources", "template_source",
    "plg_type", "plugin_type", "vuln_severity", "port_scan_type",
    "record_type", "sync_status", "change_status"
]


class ARLResource(Resource):
    # 资产组 13 张 asset_* 路由开启后，自动支持 scope_ids / group_id 解析与 scope_name 批量补齐
    asset_scope_filter_enabled = False

    # 字段查询映射配置，子类可覆盖以实现特定字段的转换
    query_field_map = {
        "finger": "finger.name",
        "vul_category": "plg_type"
    }

    @staticmethod
    def _parse_date_boundary(raw_value, is_end=False):
        """解析时间范围过滤参数，支持 YYYY-MM-DD HH:MM:SS、YYYY-MM-DD 与 ISO 8601 字符串。"""
        if isinstance(raw_value, datetime):
            dt = raw_value.astimezone().replace(tzinfo=None) if raw_value.tzinfo is not None else raw_value
            return dt.replace(microsecond=0)
        raw = str(raw_value or "").strip()
        if not raw:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
            try:
                return datetime.strptime(raw, fmt).replace(microsecond=0)
            except ValueError:
                continue
        try:
            dt = datetime.strptime(raw, "%Y-%m-%d")
            return dt.replace(hour=23, minute=59, second=59) if is_end else dt.replace(hour=0, minute=0, second=0)
        except ValueError:
            pass
        try:
            iso_raw = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            dt = datetime.fromisoformat(iso_raw)
            if dt.tzinfo is not None:
                dt = dt.astimezone().replace(tzinfo=None)
            return dt.replace(microsecond=0)
        except ValueError:
            return None

    @staticmethod
    def _aggregate(collection_obj, pipeline):
        """执行 MongoDB 聚合查询并默认启用 allowDiskUse=True（兼容无 kwargs 的测试 mock）。"""
        try:
            return collection_obj.aggregate(pipeline, allowDiskUse=True)
        except TypeError:
            return collection_obj.aggregate(pipeline)

    @staticmethod
    def _format_datetime_value(value):
        if isinstance(value, datetime):
            dt = value.astimezone().replace(tzinfo=None) if value.tzinfo is not None else value
            return dt.replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
        return str(value)

    def get_parser(self, model, location='json'):
        """
        根据传入的模型（model）自动生成一个请求参数解析器（pareser）。

        :param model: 字段的要求清单（字典格式），比如包含了具体要求：name是必填的，age是整数等。
        :param location: 告诉解析器去哪里找和数据。默认是‘json’（从HTTP请求的JSON请求体中找），有时候也会传‘args’（从URL的问号后面的参数中找，如？page=1）
        :return: 配置好的解析器对象
        """

        # 1. 实例化一个解析器对象
        # bundle_errors=True 的意思是：如果前端传错了好几个参数，不要报错一次就停下，
        # 而是把所有的错误打包在一起，一次性返回给前端，告诉他们“这几个地方全错了”。
        parser = reqparse.RequestParser(bundle_errors=True)

        # 2.遍历清单(model)中的每一个字段
        for name in model:
            # 拿到当前字段的具体要求配置
            curr_field = model[name]

            # 3. 把这个字段的要求,添加到解析器的规则本里
            parser.add_argument(name,                               # 字段的名称(比如‘username’)
                                required=curr_field.required,       # 是否必填?( True 或 False)
                                type=curr_field.format,             # 数据的类型?(比如 字符串、整数)
                                help=curr_field.description,        # 如果前端填错了,返回什么提示信息?(比如“用户名不能为空”)
                                location=location)                  # 去哪里找到这个字段的数据?  (json 或 args)
        # 4. 把配置好所有规则的解析器返回,交给后面的业务逻辑去真正执行校验.
        return parser

    def parse_args(self, model, location='json'):
        """
        根据传入的模型(model),自动提取并校验前端传来的参数.

        :param model: 字段的要求清单(比如哪些必填,是什么类型)
        :param location: 去哪里找参数,默认在 HTTP请求的JSON里找
        :return: 校验成功后,返回一个干净、合规的参数字典(args)
        """

        # 1.制造校验员:调用我们刚才讲过的get_parser方法, 根据清单(model)为你量身定制一个“参数解析器”.
        parser = self.get_parser(model, location)

        # 2. 正式开始查验:让解析器去检查前端发来的真实数据.
        #   - 如果符合 model 的要求,它会把数据打包好赋值给args.
        #   - 如果数据不合规(比如漏了必填项),它在这里会直接拦截,自动给前端返回报错信息,代码不会再往下执行.
        args = parser.parse_args()

        # 3. 交接工作:把查验合格的参数返回,交给后续真正的业务代码去使用.
        return args

    def build_db_query(self, args):
        """
        动态构造数据库查询语句:将前端传来的参数转化为 MongoDB 认识的格式.

        :param args: 前端传来的参数字典,比如{'name':'test','age__gt':'18'}
        :return: 转化后的 MongoDB 查询字典,比如{'name':{'#regex':'test'},'age':{'$gt':18}}
        """
        query_args = {} # 准备一个空字典,用来装翻译后的结果

        use_asset_scope_filter = bool(getattr(self, "asset_scope_filter_enabled", False))
        if use_asset_scope_filter:
            resolved_scope = resolve_asset_scope_filter(
                scope_id=args.get("scope_id"),
                scope_ids=args.get("scope_ids"),
                group_id=args.get("group_id"),
                db_getter=conn,
            )
            if resolved_scope["has_scope_filter"]:
                query_args["scope_id"] = resolved_scope["mongo_condition"]

        for key in args: # 遍历前端传来的每一个参数名
            # 1.忽略基础分页字段(page,size,order 不需要放进数据库查询条件里)
            if key in base_query_fields:
                continue

            if use_asset_scope_filter and key in ("scope_id", "scope_ids", "group_id"):
                continue

            # 2. 特殊处理 MongoDB 的主键 _id:必须把字符串转换成专属的 ObjectID 类型
            if key == '_id':
                if args[key] and len(args[key]) == 24:
                    try:
                        query_args[key] = ObjectId(args[key])
                    except Exception:
                        pass
                # 强制要求24位精确查询，丢弃非24位的不合法查询（禁止低效模糊匹配引发COLLSCAN）
                continue


            # 3. 忽略空值（前端传了字段但没给值的，或者空字符串，不管它）
            if args[key] is None or args[key] == '':
                continue

            # 4. 核心魔法：识别后缀并翻译成 MongoDB 指令
            # __gte 代表 greater than or equal (大于等于)
            if key.endswith("__gte"):
                real_key = key.split('__gte')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = query_args.get(actual_key, {})
                if not isinstance(raw_value, dict):
                    raw_value = {}
                raw_value.update({"$gte": args[key]})
                query_args[actual_key] = raw_value

            # __lte 代表 less than or equal (小于等于)
            elif key.endswith("__lte"):
                real_key = key.split('__lte')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = query_args.get(actual_key, {})
                if not isinstance(raw_value, dict):
                    raw_value = {}
                raw_value.update({"$lte": args[key]})
                query_args[actual_key] = raw_value

            # __dgt 代表 datetime greater than or equal (时间大于等于)
            elif key.endswith("__dgt"):
                real_key = key.split('__dgt')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = query_args.get(actual_key, {})
                if not isinstance(raw_value, dict):
                    raw_value = {}
                if real_key in ["start_time", "end_time"]:
                    raw_value.update({"$gte": args[key]})
                else:
                    parsed_dt = self._parse_date_boundary(args[key], is_end=False)
                    if parsed_dt is None:
                        continue
                    raw_value.update({"$gte": parsed_dt})
                query_args[actual_key] = raw_value

            # __dlt 代表 datetime less than or equal (时间小于等于)
            elif key.endswith("__dlt"):
                real_key = key.split('__dlt')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = query_args.get(actual_key, {})
                if not isinstance(raw_value, dict):
                    raw_value = {}
                if real_key in ["start_time", "end_time"]:
                    raw_value.update({"$lte": args[key]})
                else:
                    parsed_dt = self._parse_date_boundary(args[key], is_end=True)
                    if parsed_dt is None:
                        continue
                    raw_value.update({"$lte": parsed_dt})
                query_args[actual_key] = raw_value

            # __ngt 代表 numeric greater than (数字大于)
            elif key.endswith("__ngt"):
                real_key = key.split('__ngt')[0]
                raw_value = query_args.get(real_key, {})
                raw_value.update({"$gt": float(args[key])})
                query_args[real_key] = raw_value

            # __nlt 代表 numeric less than (数字小于)
            elif key.endswith("__nlt"):
                real_key = key.split('__nlt')[0]
                raw_value = query_args.get(real_key, {})
                raw_value.update({"$lt": float(args[key])})
                query_args[real_key] = raw_value

            # __neq 代表 not equal (不等于)
            elif key.endswith("__neq"):
                real_key = key.split('__neq')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = {
                    "$ne": args[key]
                }
                query_args[actual_key] = raw_value

            # __eq 代表 completely equal (完全等于/精确匹配)
            elif key.endswith("__eq"):
                real_key = key.split('__eq')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                query_args[actual_key] = args[key]

            # __not 代表正则不匹配
            elif key.endswith("__not"):
                real_key = key.split('__not')[0]
                actual_key = getattr(self, "query_field_map", {}).get(real_key, real_key)
                raw_value = {
                    "$not": re.compile(re.escape(args[key]))
                }
                query_args[actual_key] = raw_value

            # __gt 代表数字大于 (greater than)
            elif key.endswith("__gt") and isinstance(args[key], int):
                real_key = key.split('__gt')[0]
                raw_value = query_args.get(real_key)
                if not isinstance(raw_value, dict):
                    raw_value = {}
                raw_value["$gt"] = args[key]
                query_args[real_key] = raw_value

            # __lt 代表数字小于 (less than)
            elif key.endswith("__lt") and isinstance(args[key], int):
                real_key = key.split('__lt')[0]
                raw_value = query_args.get(real_key)
                if not isinstance(raw_value, dict):
                    raw_value = {}
                raw_value["$lt"] = args[key]
                query_args[real_key] = raw_value

            # 5. 特殊语义识别：CDN 状态与厂商智能映射
            elif key == "cdn_name":
                val = str(args[key]).strip()
                val_lower = val.lower()
                if val_lower in ("独立", "独立源站", "源站", "非cdn", "非 cdn", "false", "0", "否"):
                    query_args["is_cdn"] = {"$ne": True}
                    query_args["cdn_name"] = {"$in": ["", None]}
                elif val_lower in ("cdn节点", "cdn 节点"):
                    or_cond = [
                        {"is_cdn": True},
                        {"cdn_name": {"$nin": ["", None]}}
                    ]
                    if "$or" not in query_args:
                        query_args["$or"] = or_cond
                    else:
                        if "$and" not in query_args:
                            query_args["$and"] = []
                        query_args["$and"].append({"$or": query_args.pop("$or")})
                        query_args["$and"].append({"$or": or_cond})
                else:
                    query_args["cdn_name"] = {
                        "$regex": re.escape(val),
                        '$options': "i"
                    }

            # 6. 特殊语义识别：is_cdn 布尔查询
            elif key == "is_cdn":
                val_str = str(args[key]).strip().lower()
                if val_str in ("false", "0", "否"):
                    query_args["is_cdn"] = {"$ne": True}
                    query_args["cdn_name"] = {"$in": ["", None]}
                elif val_str in ("true", "1", "是"):
                    or_cond = [
                        {"is_cdn": True},
                        {"cdn_name": {"$nin": ["", None]}}
                    ]
                    if "$or" not in query_args:
                        query_args["$or"] = or_cond
                    else:
                        if "$and" not in query_args:
                            query_args["$and"] = []
                        query_args["$and"].append({"$or": query_args.pop("$or")})
                        query_args["$and"].append({"$or": or_cond})

            # 7. 普通字符串处理（如果没有上面那些花里胡哨的后缀）
            elif isinstance(args[key], str):
                actual_key = getattr(self, "query_field_map", {}).get(key, key)
                
                # 如果是设定好的必须绝对相等的字段（比如 task_id），直接赋值
                if key in EQUAL_FIELDS:
                    query_args[actual_key] = args[key]
                else:
                    # 否则，一律默认变成“模糊搜索”（使用正则表达式 $regex，且忽略大小写 $options: "i"）
                    query_args[actual_key] = {
                        "$regex": re.escape(args[key]),
                        '$options': "i"
                    }

            # 8. 其他类型（比如布尔值 True/False，或者普通的整数等），直接照搬
            else:
                query_args[key] = args[key]

        # 返回翻译好的指令书，交给 MongoDB 数据库去执行
        return query_args

    def build_return_items(self, data):
        """
        格式化即将返回给前端的数据列表.
        主要是把 MongoDB 专属的特殊数据类型转化为普通的字符串.

        :param data: 从数据库中查询出来的原始数据列表, 比如[{'_id': ObjectId('...'), 'name': 'test'}]
        :return: 处理好、可以直接转化为 JSON 发给前端的列表
        """
        items = [] # 准备一个空列表，用来装“包装合格”的数据

        # 定义一张“特殊重点关照名单”
        # _id 是 MongoDB 专属的 ObjectId 类型
        # save_date, update_date, create_time 可能是 Python 的 datetime 时间对象
        special_keys = ["_id", "save_date", "update_date", "create_time"]

        # 第一层循环：遍历查出来的每一条数据（每一行记录）
        for item in data:
            if "plg_type" in item and "vul_category" not in item:
                item["vul_category"] = item["plg_type"]
            # 第二层循环：遍历这一条数据里的每一个字段名（比如 name, _id, status）
            for key in item:
                # 核心操作：把它的值强制转换成标准字符串 (string)
                if key in special_keys and item[key] is not None:
                    item[key] = self._format_datetime_value(item[key])

            # 把这行处理干净的数据，放进我们准备好的合格列表里
            items.append(item)

        if getattr(self, "asset_scope_filter_enabled", False):
            enrich_items_with_scope_meta(items, db_getter=conn)

        # 把所有合格的数据一次性发走
        return items

    def build_data(self, args=None, collection=None):

        """
        通用数据查询核心方法:负责翻译条件、去数据库拿数据、分页、包装并返回.

        :param args: 前端传来的请求参数字典
        :param collection:  要查询的 MongoDB 集合（表）名，比如 'task' 或 'site'
        :return: 包含分页信息、总数、数据列表的标准 JSON 字典格式
        """
        # 1. 提取基础控制参数（会自动把 page, size, order 从 args 里拿出来并删掉）
        default_field = self.get_default_field(args)
        page = default_field.get("page", 1)         # 当前第几页（默认第1页）
        size = default_field.get("size", 10)        # 每页多少条数据（默认10条）
        orderby_list = default_field.get('order', [("_id", -1)])    # 按什么排序（默认按 _id 倒序，即最新的排前面）

        # 2. 让“翻译官”把剩下的 args 翻译成 MongoDB 查询语句
        try:
            query = self.build_db_query(args)
        except ScopeFilterError as e:
            return {"code": 400, "message": str(e)}, 400

        # 强制拦截过滤: 如果是监控子任务，默认只显示增量 (new/update)
        if collection and collection.startswith("asset_") and "task_id" in query:
            task_id = query["task_id"]
            if isinstance(task_id, str) and len(task_id) == 24:
                from app.utils.monitor_diff import _get_task_scope_id
                if _get_task_scope_id(task_id):
                    query["change_status"] = {"$in": ["new", "update"]}

        # 3. 核心数据库操作（连招）：
        # 加入 projection 剔除特别大的无用字段 (如 favicon.data 和 body)
        projection = None
        if collection in ["site", "asset_site"]:
            projection = {"favicon.data": 0, "body": 0}
            
        if projection:
            result = conn(collection).find(query, projection).sort(orderby_list).skip(size * (page - 1)).limit(size)
        else:
            result = conn(collection).find(query).sort(orderby_list).skip(size * (page - 1)).limit(size)

        # 4. 计算一共有多少条符合条件的数据（前端要做分页条，必须知道总数）
        if not query:
            count = conn(collection).estimated_document_count()
        else:
            count = conn(collection).count_documents(query)

        # 5. 让“打包流水线”把查出来的数据里的特殊字符（活鱼）包装成普通文本
        items = self.build_return_items(result)

        # 6. 【扫尾工作】：把查询条件 query 里的特殊对象也变成普通字符串
        # 为什么要搞这一步？因为 ARL 习惯把查询条件原封不动地返回给前端，方便调试或展示
        special_keys = ["_id", "save_date", "update_date", "create_time"]
        for key in query:
            if key in special_keys:
                query[key] = str(query[key])

            raw_value = query[key]
            if isinstance(raw_value, dict):
                if "$not" in raw_value:
                    # 把编译好的正则表达式对象，还原成普通字符串
                    if isinstance(raw_value["$not"], type(re.compile(""))):
                        raw_value["$not"] = raw_value["$not"].pattern

        # 7. 组装“最终包裹”，按照统一标准发给前端
        data = {
            "page": page,   # 当前页码
            "size": size,   # 每页大小
            "total": count, # 数据总数
            "items": items, # 真正的核心数据列表
            "query": query, # 刚刚执行的查询条件（原样返回）
            "code": 200     # HTTP 状态码，200代表成功
        }
        return data

    '''
    取默认字段的值，并且删除
    '''

    def get_default_field(self, args):
        """
        提取并清洗分页和排序参数.
        注意:提取后会把这些字段从原始 args 中删除(pop),防止它们被误当成数据库查询条件.

        :param args: 前端传来的原始参数字典，比如 {'name': 'test', 'page': 2, 'size': -5}
        :return: 清洗后的控制参数字典
        """

        # 1. 制定“保底规则”（如果前端啥也没传，就按这个来）
        default_field_map = {
            "page": 1,
            "size": 10,
            "order": "-_id"
        }

        # 复制一份保底规则，准备往里面填入真实数据
        ret = default_field_map.copy()

        # 2. 挨个检查前端有没有传这三个控制参数
        for x in default_field_map:
            if x in args and args[x]:
                # 【核心操作】：pop 会把这个参数从 args 里“拿走”并赋值给 ret
                # 这样 args 里剩下的就全是纯粹的搜索条件了（比如 name='test'）
                ret[x] = args.pop(x)

                # 3. 安全校验：防止前端瞎传数据把数据库撑爆
                if x == "size":
                    if ret[x] <= 0:
                        ret[x] = 10        # 每页条数不能是负数或0，强制变回10
                    if ret[x] >= 100000:
                        ret[x] = 100000     # 每页最多只能查 10万 条，防止内存溢出

                if x == "page":
                    if ret[x] <= 0:
                        ret[x] = 1  # 页码不能是负数或0，强制变回第1页

        # 4. 翻译排序规则
        orderby_list = []
        # 获取排序字符串，如果没有就用默认的 "-_id"
        orderby_field = ret.get("order", "-_id")

        # 支持多个字段组合排序，比如 "-age,+name,status" (年龄倒序，名字正序，状态正序)
        for field in orderby_field.split(","):
            field = field.strip()

            # 以减号 - 开头，代表降序 (MongoDB 里的 -1)
            if field.startswith("-"):
                orderby_list.append((field.split("-")[1], -1))

            # 以加号 + 开头，代表升序 (MongoDB 里的 1)
            elif field.startswith("+"):
                orderby_list.append((field.split("+")[1], 1))

            # 什么都不带，默认就是升序 (MongoDB 里的 1)
            else:
                orderby_list.append((field, 1))

        # 把翻译好的排序列表放回字典
        ret['order'] = orderby_list
        return ret

    def _build_export_query(self, args, collection):
        """
        提取并清洗导出控制参数，构造 MongoDB 查询条件（含监控子任务增量过滤）。
        """
        self.get_default_field(args)
        query = self.build_db_query(args)
        if collection and collection.startswith("asset_") and "task_id" in query:
            task_id = query["task_id"]
            if isinstance(task_id, str) and len(task_id) == 24:
                from app.utils.monitor_diff import _get_task_scope_id
                if _get_task_scope_id(task_id):
                    query["change_status"] = {"$in": ["new", "update"]}
        return query

    def send_export_cert_json(self, args, _type):
        """
        SSL证书专有导出逻辑: 导出标准结构化 JSON 格式，保留完整证书画像元数据。
        突破原有分页 10 条的截断限制，支持最多 50,000 条安全上限。
        """
        try:
            query = self._build_export_query(args, _type)
        except ScopeFilterError as e:
            return {"code": 400, "message": str(e)}, 400

        # 游标查询，排除 Mongo 内部 _id，避免分页截断与内存暴涨
        cursor = conn(_type).find(query, {"_id": 0}).sort([("_id", -1)]).limit(50000)

        items = []
        for doc in cursor:
            item = {
                "ip": doc.get("ip", ""),
                "port": doc.get("port") or 443,
            }
            if "task_id" in doc:
                item["task_id"] = str(doc["task_id"])
            if "scope_id" in doc:
                item["scope_id"] = str(doc["scope_id"])
            if "cert" in doc and isinstance(doc["cert"], dict):
                item["cert"] = doc["cert"]
            if doc.get("save_date") is not None:
                item["save_date"] = self._format_datetime_value(doc["save_date"])
            if doc.get("update_date") is not None:
                item["update_date"] = self._format_datetime_value(doc["update_date"])
            items.append(item)

        json_content = json.dumps(items, ensure_ascii=False, default=str)
        filename = "{}_{}_{}.json".format(_type, len(items), int(time.time()))
        response = make_response(json_content)
        response.headers['Content-Type'] = 'application/json; charset=utf-8'
        response.headers["Access-Control-Expose-Headers"] = "Content-Disposition"
        response.headers["Content-Disposition"] = "attachment; filename={}".format(quote(filename))
        return response

    def send_export_file(self, args, _type):
        """
        通用数据导出核心逻辑:根据不同的数据类型,提取出关键字段,并打包成文件发给前端.

        :param args: 前端传来的过滤条件(比如只要存活的站点)
        :param _type: 导出的表名/类型，比如 "site"（站点）, "domain"（域名）, "ip"（IP地址）
        :return: 调用发送文件的方法，返回给前端一个文件流
        """
        if _type in ("cert", "asset_cert"):
            return self.send_export_cert_json(args, _type)

        _type_map_field_name = {
            "site": "site",
            "domain": "domain",
            "ip": "ip",
            "asset_site": "site",
            "asset_domain": "domain",
            "asset_ip": "ip",
            "asset_wih": "content",
            "url": "url",
            "asset_url": "url",
            "asset_fileleak": "url",
            "cip": "cidr_ip",
            "wih": "content",
            "service": "target",
            "asset_service": "target",
            "npoc_service": "target",
            "asset_npoc_service": "target",
        }

        try:
            query = self._build_export_query(args, _type)
        except ScopeFilterError as e:
            return {"code": 400, "message": str(e)}, 400
        items_set = set()
        filed_name = _type_map_field_name.get(_type, "")
        self._extract_items_to_set(_type, query, filed_name, items_set, export_mode="single")
        return self.send_file(items_set, _type)

    # 表示从 给定集合中 导出相应的字段来
    def send_export_file_attr(self, args, collection, field):
        """
        通用字段导出逻辑:从任意表里提取指定字段,去重后打包成文件.

        :param args: 前端传来的搜索和过滤条件
        :param collection: 要查询的集合（表）名，比如 "user", "task"
        :param field: 要导出的具体字段名，比如 "email", "domain"
        :return: 返回一个可下载的文件流
        """
        try:
            query = self._build_export_query(args, collection)
        except ScopeFilterError as e:
            return {"code": 400, "message": str(e)}, 400
        items_set = set()
        if field:
            cursor = conn(collection).find(query, {field: 1, "_id": 0})
            for item in cursor:
                if field in item and item[field] is not None:
                    value = item[field]
                    if isinstance(value, list):
                        items_set |= {str(v) for v in value if v is not None and str(v) != ""}
                    elif str(value) != "":
                        items_set.add(str(value))

        return self.send_file(items_set, f"{collection}_{field}")

    def _extract_items_to_set(self, _type, query, filed_name, items_set, export_mode="batch"):
        """
        统一的数据抽取引擎 (使用精确投影或 distinct 降低内存开销)
        """
        if not filed_name:
            return

        # 1. 复杂类型：需要业务上下文，使用 find + 精确投影(Projection) 降低内存占用
        if _type in ("ip", "asset_ip"):
            cursor = conn(_type).find(query, {"ip": 1, "port_info.port_id": 1, "_id": 0})
            for item in cursor:
                curr_ip = item.get("ip")
                if not curr_ip:
                    continue
                port_infos = item.get("port_info", [])
                if port_infos:
                    for port_info in port_infos:
                        items_set.add("{}:{}".format(curr_ip, port_info.get("port_id", "")))
                elif export_mode == "batch":
                    items_set.add(curr_ip)

        elif _type in ("wih", "asset_wih"):
            projection = {"site": 1, "record_type": 1, "recordType": 1, filed_name: 1,
                          "source": 1, "api_request.verified": 1, "_id": 0}
            cursor = conn(_type).find(query, projection)
            for item in cursor:
                if not item.get(filed_name):
                    continue
                items_set.add(format_wih_export(item, filed_name))

        elif _type in ("service", "asset_service"):
            projection = {"ip": 1, "port_id": 1, "service_name": 1, "target": 1, "service_info": 1, "_id": 0}
            cursor = conn(_type).find(query, projection)
            for item in cursor:
                if item.get("target"):
                    items_set.add(str(item["target"]))
                elif item.get("ip") and item.get("port_id") is not None:
                    svc = item.get("service_name") or "tcp"
                    items_set.add(f"{svc}://{item['ip']}:{item['port_id']}")
                elif isinstance(item.get("service_info"), list):
                    svc = item.get("service_name") or "tcp"
                    for info in item["service_info"]:
                        if isinstance(info, dict) and info.get("ip") and info.get("port_id") is not None:
                            items_set.add(f"{svc}://{info['ip']}:{info['port_id']}")

        # 2. 简单类型：无业务上下文，直接使用数据库级别的 distinct 去重
        else:
            items = conn(_type).distinct(filed_name, query)
            items_set |= {x for x in items if x is not None and x != ""}

    def send_batch_export_file(self, task_id_list, _type):
        """
        批量导出核心逻辑:根据传入的多个任务ID,把它们的数据合并去重后,打包成文件发给前端.

        :param task_id_list: 前端传来的任务 ID 列表，比如 ["id_1", "id_2", "id_3"]
        :param _type: 导出的表名/类型，比如 "domain"（域名）
        :return: 调用发送文件的方法，返回给前端一个文件流
        """
        _type_map_field_name = {
            "site": "site",
            "domain": "domain",
            "ip": "ip",
            "url": "url",
            "cip": "cidr_ip",
            "wih": "content",
        }
        items_set = set()
        filed_name = _type_map_field_name.get(_type, "")
        valid_ids = [tid for tid in (task_id_list or []) if tid]
        if filed_name and valid_ids:
            query = {"task_id": {"$in": valid_ids}} if len(valid_ids) > 1 else {"task_id": valid_ids[0]}
            self._extract_items_to_set(_type, query, filed_name, items_set, export_mode="batch")

        return self.send_file(items_set, _type)

    def send_scope_batch_export_file(self, scope_id_list, _type):
        """
        资产组批量导出逻辑:根据传入的多个资产组(scope)ID,提取合并指定类型的数据,并打包下载.

        :param scope_id_list: 前端传来的资产组 ID 列表，比如 ["scope_1", "scope_2"]
        :param _type: 导出的资产表名，比如 "asset_domain"（已确认的资产域名表）
        :return: 调用发送文件的方法，返回下载文件流
        """
        _type_map_field_name = {
            "asset_site": "site",
            "asset_domain": "domain",
            "asset_ip": "ip",
            "asset_wih": "content"
        }
        items_set = set()
        filed_name = _type_map_field_name.get(_type, "")
        valid_ids = [sid for sid in (scope_id_list or []) if sid]
        if filed_name and valid_ids:
            query = {"scope_id": {"$in": valid_ids}} if len(valid_ids) > 1 else {"scope_id": valid_ids[0]}
            self._extract_items_to_set(_type, query, filed_name, items_set, export_mode="batch")

        return self.send_file(items_set, _type)

    def send_file(self, items_set, _type):
        response = make_response("\r\n".join(items_set))
        filename = "{}_{}_{}.txt".format(_type, len(items_set), int(time.time()))
        response.headers['Content-Type'] = 'application/octet-stream'
        response.headers["Access-Control-Expose-Headers"] = "Content-Disposition"
        response.headers["Content-Disposition"] = "attachment; filename={}".format(quote(filename))
        return response


def get_arl_parser(model, location='args'):
    """
    这是一个全局的快捷函数.
    其他文件想要校验参数时,不需要每次都繁琐地实例化 ARLResource类,
    直接调用这个函数,它会在内部帮你实例化并返回一个解析器.

    :param model: 字段要求清单
    :param location:  去哪里找参数,这里默认改成了'args'(URL问号后面的参数)
    :return: 返回一个解析器
    """

    r = ARLResource()                   # 实例化刚才我们讲了半天的大基类
    return r.get_parser(model, location) # 调用它的 get_parser 方法并返回

# ==========================================
# 下面是一大排“模块导入与重命名 (Alias)”
# ==========================================
# 从当前目录(.)的 task.py 文件中，导入名为 ns 的变量，并把它重命名为 task_ns
from .task import ns as task_ns
from .domain import ns as domain_ns
from .site import ns as site_ns
from .ip import ns as ip_ns
from .url import ns as url_ns
from .user import ns as user_ns
from .image import ns as image_ns
from .cert import ns as cert_ns
from .service import ns as service_ns
from .fileleak import ns as fileleak_ns
from .export import ns as export_ns
from .assetGroup import ns as asset_group_ns
from .assetScope import ns as asset_scope_ns
from .assetDomain import ns as asset_domain_ns
from .assetIP import ns as asset_ip_ns
from .assetSite import ns as asset_site_ns
from .scheduler import ns as scheduler_ns
from .poc import ns as poc_ns
from .vuln import ns as vuln_ns
from .batchExport import ns as batch_export_ns
from .policy import ns as policy_ns
from .npoc_service import ns as npoc_service_ns
from .taskFofa import ns as task_fofa_ns
from .console import ns as console_ns
from .cip import ns as cip_ns
from .fingerprint import ns as fingerprint_ns
from .stat_finger import ns as stat_finger_ns
from .github_task import ns as github_task_ns
from .github_result import ns as github_result_ns
from .github_monitor_result import ns as github_monitor_result_ns
from .github_scheduler import ns as github_scheduler_ns
from .task_schedule import ns as task_schedule_ns
from .nuclei_result import ns as nuclei_result_ns
from .wih import ns as wih_ns
from .assetWih import ns as asset_wih_ns
from .dashboard import ns as dashboard_ns
from .syslog import ns as syslog_ns
from .dictionary import ns as dictionary_ns
from .cdn_dict import ns as cdn_dict_ns
from .system_config import ns as system_config_ns
from .icp import ns as icp_ns
from .brute_dict import ns as brute_dict_ns


from .assetCert import ns as asset_cert_ns
from .assetService import ns as asset_service_ns
from .assetFileleak import ns as asset_fileleak_ns
from .assetUrl import ns as asset_url_ns
from .assetVuln import ns as asset_vuln_ns
from .assetNpocService import ns as asset_npoc_service_ns
from .assetCip import ns as asset_cip_ns
from .assetNucleiResult import ns as asset_nuclei_result_ns
from .assetStatFinger import ns as asset_stat_finger_ns
from .assetOverview import ns as asset_overview_ns
from .mcp import ns as mcp_ns
from .nuclei import ns as nuclei_ns
from .backup import ns as backup_ns
from .site_note import ns as site_note_ns


