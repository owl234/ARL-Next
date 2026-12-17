import time
from bson import ObjectId
from app import utils
from app.modules import TaskStatus
from app.utils import get_logger
from app.services.commonTask import CommonTask, TaskHeartbeat
from app.services import BaseUpdateTask, domain_site_update, sync_asset
from app.services.asset_wih_monitor import (
    AssetWihMonitor,
    asset_wih_monitor,
    domain_in_scope_domain,
)
from app.helpers.asset_domain import find_domain_by_scope_id
from app.helpers.scope import get_scope_by_scope_id

logger = get_logger()


class AssetWihUpdateTask(CommonTask):
    def __init__(self, task_id: str, scope_id: str):
        super().__init__(task_id=task_id)

        self.task_id = task_id
        self.scope_id = scope_id
        self.base_update_task = BaseUpdateTask(self.task_id)
        self.wih_results = []

        self._scope_sub_domains = None

    def run(self):
        with TaskHeartbeat(self.task_id, interval=60):
            logger.info("run AssetWihUpdateTask, task_id:{} scope_id: {}".format(self.task_id, self.scope_id))
            self.run_wih_monitor()

            self.wih_results_save()

            if self.wih_results:
                self.run_wih_domain_update()
                self.notify_push()

            # 插入统计信息
            self.insert_stat()

            logger.info("end AssetWihUpdateTask, task_id:{} results: {}".format(self.task_id, len(self.wih_results)))

    def notify_push(self):
        try:
            scope_data = get_scope_by_scope_id(self.scope_id)
            scope_name = scope_data.get("name", "未知分组") if scope_data else "未知分组"
            html_title = f"[WIH监控-{scope_name}] 灯塔消息推送"
            
            # 构造 Markdown 报告
            markdown_report = f"### 新发现 WIH 信息 {len(self.wih_results)} 条\n\n"
            markdown_report += "| 站点 | 类型 | 内容 | 来源 |\n"
            markdown_report += "| --- | --- | --- | --- |\n"
            
            # 限制最多推送 20 条，防止消息过长
            for record in self.wih_results[:20]:
                item = record.dump_json() if hasattr(record, 'dump_json') else record
                site = item.get("site", "-")
                record_type = item.get("record_type") or item.get("recordType", "-")
                content = item.get("content", "-")
                source = item.get("source", "-")
                markdown_report += f"| {site} | {record_type} | {content} | {source} |\n"
                
            if len(self.wih_results) > 20:
                markdown_report += f"\n*...等共 {len(self.wih_results)} 条记录，请登录控制台查看详细信息。*\n"

            from app.utils.push import unified_push
            unified_push("asset_site", html_title, markdown_report)
        except Exception as e:
            logger.error(f"WIH push notify error: {e}")


    def insert_stat(self):
        self.insert_finger_stat()
        self.insert_cip_stat()
        self.insert_task_stat()
        try:
            from app.services.asset_cascade_service import (
                bump_asset_cache_versions,
                is_scope_target_alive,
                rebuild_scope_derived_collections,
            )
            if is_scope_target_alive(self.scope_id):
                rebuild_scope_derived_collections([self.scope_id])
            bump_asset_cache_versions()
        except Exception as e:
            logger.warning(f"AssetWihUpdateTask derived rebuild error: {e}")

    def wih_results_save(self):
        from pymongo import UpdateOne
        now_dt = utils.curr_date_obj()
        bulk_operations = []
        for record in self.wih_results:
            item = record.dump_json()
            item["task_id"] = self.task_id
            save_dt = utils.to_datetime_obj(item.pop("save_date", None)) or now_dt
            
            # 使用 UpdateOne 构建 Upsert 操作
            query = {"task_id": self.task_id, "site": item["site"], "fnv_hash": item["fnv_hash"]}
            bulk_operations.append(UpdateOne(query, {"$set": item, "$setOnInsert": {"save_date": save_dt}}, upsert=True))
            
            # 分批写入防止内存爆炸
            if len(bulk_operations) >= 1000:
                utils.conn_db('wih').bulk_write(bulk_operations, ordered=False)
                bulk_operations.clear()
                
        # 写入残余批次
        if bulk_operations:
            utils.conn_db('wih').bulk_write(bulk_operations, ordered=False)

    def run_wih_monitor(self):
        service_name = "wih_monitor"
        self.base_update_task.update_task_field("status", service_name)
        start_time = time.time()

        self.wih_results = asset_wih_monitor(self.scope_id, task_id=self.task_id)

        elapsed = time.time() - start_time

        self.base_update_task.update_services(service_name, elapsed)

    @property
    def scope_sub_domains(self):
        if self._scope_sub_domains is None:
            self._scope_sub_domains = set(find_domain_by_scope_id(self.scope_id))
        return self._scope_sub_domains

    def run_wih_domain_update(self):
        scope_data = get_scope_by_scope_id(self.scope_id)
        if not scope_data:
            return

        domain_array = AssetWihMonitor._scope_domain_array(scope_data)
        if not domain_array:
            return

        domains = []
        seen_domains = set()
        for item in self.wih_results:
            if item.recordType == "domain":
                # 按资产组最新域名范围二次核验，收口监控结束与子域名入库之间范围变更的竞态窗口
                if not domain_in_scope_domain(item.content, domain_array):
                    continue
                if utils.check_domain_black(item.content) or utils.is_forbidden_domain(item.content):
                    continue
                if item.content in self.scope_sub_domains or item.content in seen_domains:
                    continue

                seen_domains.add(item.content)
                domains.append(item.content)

        if domains:
            domain_site_update(self.task_id, domains, "wih")

            sync_asset(task_id=self.task_id, scope_id=self.scope_id)


# 资产WIH更新监控任务
def asset_wih_update_task(task_id, scope_id, scheduler_id):
    from app.scheduler import update_scheduler_run

    if ObjectId.is_valid(str(task_id or "")):
        task_data = utils.conn_db('task').find_one({"_id": ObjectId(str(task_id))})
        if isinstance(task_data, dict) and task_data.get("status") in (TaskStatus.DONE, TaskStatus.STOP, TaskStatus.ERROR):
            logger.info(f"asset_wih_update_task {task_id} already in terminal status ({task_data.get('status')}), skip")
            return

    task = AssetWihUpdateTask(task_id=task_id, scope_id=scope_id)
    task.base_update_task.update_task_field("start_time", utils.curr_date())

    try:
        update_scheduler_run(scheduler_id=scheduler_id)
        task.run()
        task.base_update_task.update_task_field("status", TaskStatus.DONE)
    except Exception as e:
        logger.exception(e)

        task.base_update_task.update_task_field("status", TaskStatus.ERROR)
        from app.utils.task_statistics import flush_task_statistic_safely
        flush_task_statistic_safely(task_id, logger)

    task.base_update_task.update_task_field("end_time", utils.curr_date())
