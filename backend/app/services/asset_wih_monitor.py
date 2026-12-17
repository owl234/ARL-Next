from app.helpers import asset_site, get_scope_by_scope_id
from app.services import run_wih
from app.utils import get_logger
from app import utils

logger = get_logger()


class AssetWihMonitor(object):
    def __init__(self, scope_id: str, task_id: str = None):
        self.scope_id = scope_id
        self.task_id = task_id
        self.scope_domains = []  # 资产组中的域名范围
        self.scope_name = None  # 资产组名称
        self.sites = []

    def init_scope_data(self):
        scope_data = get_scope_by_scope_id(self.scope_id)
        if not scope_data:
            raise Exception("没有找到资产组 {}".format(self.scope_id))

        self.scope_name = scope_data.get("name", "")
        self.scope_domains = self._scope_domain_array(scope_data)

        self.sites = asset_site.find_site_by_scope_id(self.scope_id)

    @staticmethod
    def _scope_domain_array(scope_data) -> list:
        """
        提取资产组的域名范围，与 asset_cascade_service._normalize_scope_arrays 口径保持一致：
        - domain_array 非 None 时直接使用（空列表代表纯 IP 资产组）；
        - domain_array 缺失或为 None 时，从 scope_array 按 IP/域名分拣回退（兼容历史 domain / ip / mixed 文档）。
        """
        if not scope_data:
            return []
        domain_array = scope_data.get("domain_array")
        if domain_array is not None:
            return list(domain_array)
        scope_type = scope_data.get("scope_type", "")
        scope_array = scope_data.get("scope_array") or []
        domains = []
        for item in scope_array:
            if utils.is_vaild_ip_target(item):
                continue
            if utils.is_valid_domain(item) or scope_type != "ip":
                domains.append(item)
        return domains

    def _need_domain_target_check(self) -> bool:
        """
        判断新增的 WIH 域名记录是否需要按资产组最新范围做目标级校验。
        任务开始时或当前资产组有域名范围时需要校验，任务进行中被移除的根域名因此仍会被拦截；
        两者都为空说明是 IP 类型资产组，WIH 发现的域名作为关联情报保存，与 if self.scope_domains 的原有逻辑一致。
        """
        if self.scope_domains:
            return True
        try:
            scope_data = get_scope_by_scope_id(self.scope_id)
        except Exception as e:
            logger.warning("AssetWihMonitor read scope {} failed: {}".format(self.scope_id, e))
            return True
        if not scope_data:
            # 资产组已被删除，交给存活校验拦截
            return True
        return bool(self._scope_domain_array(scope_data))


    def _batch_save_wih_results(self, wih_results) -> list:
        from app.services.asset_cascade_service import is_scope_target_alive

        results = []
        from pymongo import UpdateOne
        batch_size = 1000

        if not is_scope_target_alive(self.scope_id):
            logger.warning("abort AssetWihMonitor._batch_save_wih_results: scope {} no longer exists".format(self.scope_id))
            return results

        for i in range(0, len(wih_results), batch_size):
            if not is_scope_target_alive(self.scope_id):
                logger.warning("stop AssetWihMonitor batch write: scope {} deleted".format(self.scope_id))
                break

            batch_items = wih_results[i:i + batch_size]
            bulk_operations = []
            # 本批次遇到第一条新增域名记录时再读取资产组范围，每批最多读取一次
            domain_target_check = None

            # 1. 抽取当前批次的查询条件
            or_conditions = []
            for item in batch_items:
                or_conditions.append({"site": item.site, "fnv_hash": item.fnv_hash})

            # 2. 仅针对当前批次查询已存在的记录，构建微型内存映射集合
            existing_set = set()
            if or_conditions:
                cursor = utils.conn_db('asset_wih').find(
                    {"scope_id": self.scope_id, "$or": or_conditions},
                    {"site": 1, "fnv_hash": 1, "_id": 0}
                )
                existing_set = {(doc.get("site", ""), str(doc.get("fnv_hash", ""))) for doc in cursor}

            # 3. 遍历批次构建原子操作
            for item in batch_items:
                if item.site and not is_scope_target_alive(self.scope_id, item.site):
                    continue
                dedup_key = (item.site, str(item.fnv_hash))
                query = {"scope_id": self.scope_id, "site": item.site, "fnv_hash": item.fnv_hash}

                if dedup_key in existing_set:
                    update = {"update_date": utils.curr_date_obj()}
                    api_request = getattr(item, "api_request", None)
                    if item.recordType == "api_endpoint" and isinstance(api_request, dict) and "probe" in api_request:
                        # 原静态候选保持同一标识，刷新本次观测，不作为新增结果重复通知。
                        update["api_request.probe"] = api_request["probe"]
                        update["api_request.verified"] = api_request.get("verified", False)
                    bulk_operations.append(UpdateOne(query, {"$set": update}))
                else:
                    # 预过滤逻辑（黑名单、合规性检查与最新资产组范围存活校验）
                    if item.recordType == "domain":
                        if domain_target_check is None:
                            domain_target_check = self._need_domain_target_check()
                        if domain_target_check and not is_scope_target_alive(self.scope_id, item.content):
                            continue
                        if self.scope_domains:
                            if not domain_in_scope_domain(item.content, self.scope_domains):
                                continue
                        if utils.check_domain_black(item.content) or utils.is_forbidden_domain(item.content):
                            continue
                    
                    # 确定为新增情报
                    record_dict = item.dump_json()
                    curr_date = utils.curr_date_obj()
                    record_dict.update({
                        "scope_id": self.scope_id,
                        "save_date": curr_date,
                        "update_date": curr_date
                    })
                    if self.task_id:
                        record_dict["task_id"] = self.task_id
                    
                    bulk_operations.append(UpdateOne(query, {"$set": record_dict}, upsert=True))
                    results.append(item)
                    # 为了防止批次内自身存在重复项，加入微型集合
                    existing_set.add(dedup_key)
            
            # 4. 执行微批次写入
            if bulk_operations:
                utils.conn_db('asset_wih').bulk_write(bulk_operations, ordered=False)
                
        return results

    def run(self):
        self.init_scope_data()

        logger.info("run AssetWihMonitor, scope_id: {} sites: {}".format(self.scope_id, len(self.sites)))

        if len(self.sites) == 0:
            return []

        wih_results = run_wih(self.sites)
        results = self._batch_save_wih_results(wih_results)

        logger.info("AssetWihMonitor, scope_id: {} results: {}".format(self.scope_id, len(results)))

        return results


def asset_wih_monitor(scope_id: str, task_id: str = None):
    monitor = AssetWihMonitor(scope_id, task_id=task_id)
    results = monitor.run()
    return results


def domain_in_scope_domain(domain: str, scope_domain: list):
    domain_clean = (domain or "").strip().lower()
    if not domain_clean:
        return False
    for scope in scope_domain:
        scope_clean = (scope or "").strip().lower()
        if scope_clean and (domain_clean == scope_clean or domain_clean.endswith("." + scope_clean)):
            return True
    return False
