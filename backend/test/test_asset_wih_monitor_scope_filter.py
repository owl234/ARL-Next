"""资产组 WIH 监控入库时的资产组范围校验。

使用 mongomock 和真实的 is_scope_target_alive，离线运行：
- IP 类型资产组（domain_array 为空）保存 WIH 发现的域名记录，黑名单过滤仍然生效；
- 资产组已删除、根域名在任务进行中被移除时，仍然拦截写入。
"""
import os
import sys
import unittest
from unittest import mock

import mongomock
from bson import ObjectId

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import app.config  # noqa: E402
app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999

import app.utils as app_utils  # noqa: E402
from app.modules import WihRecord  # noqa: E402
from app.services.asset_wih_monitor import AssetWihMonitor  # noqa: E402
from app.tasks import asset_wih as asset_wih_task  # noqa: E402

IP_SITE = "http://192.0.2.10:8080"


def domain_record(content, site=IP_SITE):
    return WihRecord("domain", content, "app.js", site, "domain-" + content)


def ip_record(content, site=IP_SITE):
    return WihRecord("ip", content, "app.js", site, "ip-" + content)


class _AssetWihCollection:
    """包装 asset_wih 集合，每次批量写入后执行回调，用于模拟任务进行中资产组被删除。"""

    def __init__(self, collection, after_bulk_write):
        self._collection = collection
        self._after_bulk_write = after_bulk_write

    def find(self, *args, **kwargs):
        return self._collection.find(*args, **kwargs)

    def bulk_write(self, operations, **kwargs):
        result = self._collection.bulk_write(operations, **kwargs)
        self._after_bulk_write()
        return result


class AssetWihMonitorScopeFilterTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient()["arl_test_wih_scope_filter"]
        self.blocked_domains = set()
        self.collection_override = {}
        patchers = [
            mock.patch.object(app_utils, "conn_db", side_effect=self._conn),
            mock.patch.object(app_utils, "check_domain_black", side_effect=lambda d: d in self.blocked_domains),
            mock.patch.object(app_utils, "is_forbidden_domain", side_effect=lambda d: False),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _conn(self, name, *args, **kwargs):
        if name in self.collection_override:
            return self.collection_override[name]
        return self.db[name]

    def _insert_scope(self, **fields):
        scope_id = ObjectId()
        self.db.asset_scope.insert_one(dict({"_id": scope_id, "name": "scope"}, **fields))
        return scope_id

    def _insert_ip_scope(self):
        return self._insert_scope(scope_type="mixed", scope_array=["192.0.2.0/24"],
                                  ip_array=["192.0.2.0/24"], domain_array=[])

    def _monitor(self, scope_id):
        monitor = AssetWihMonitor(str(scope_id), task_id="task-a")
        monitor.init_scope_data()
        return monitor

    def _update_scope(self, scope_id, **fields):
        self.db.asset_scope.update_one({"_id": scope_id}, {"$set": fields})

    def _saved(self, scope_id):
        docs = self.db.asset_wih.find({"scope_id": str(scope_id)})
        return sorted((doc["record_type"], doc["content"]) for doc in docs)

    @staticmethod
    def _returned(records):
        return sorted((r.recordType, r.content) for r in records)

    # IP 类型资产组：没有域名范围，WIH 发现的域名作为关联情报保存

    def test_ip_scope_keeps_domain_records_found_by_wih(self):
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)

        results = monitor._batch_save_wih_results([domain_record("api.example.net"), ip_record("192.0.2.20")])

        expected = [("domain", "api.example.net"), ("ip", "192.0.2.20")]
        self.assertEqual(self._returned(results), expected)
        self.assertEqual(self._saved(scope_id), expected)
        self.assertEqual(self.db.asset_wih.find_one({"content": "api.example.net"})["task_id"], "task-a")

    def test_legacy_ip_scope_without_domain_array_keeps_domain_records(self):
        scope_id = self._insert_scope(scope_type="ip", scope_array=["192.0.2.0/24"])
        monitor = self._monitor(scope_id)

        monitor._batch_save_wih_results([domain_record("api.example.net"), ip_record("192.0.2.20")])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.net"), ("ip", "192.0.2.20")])

    def test_ip_scope_still_skips_blacklisted_domains(self):
        self.blocked_domains.add("cdn.example.net")
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)

        monitor._batch_save_wih_results([domain_record("cdn.example.net"), domain_record("api.example.net")])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.net")])

    def test_ip_scope_that_gains_domain_root_during_task_filters_by_latest_range(self):
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)
        self._update_scope(scope_id, scope_array=["192.0.2.0/24", "example.net"], domain_array=["example.net"])

        monitor._batch_save_wih_results([domain_record("api.example.net"), domain_record("other.example.com")])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.net")])

    # 资产组已删除：不产生任何写入

    def test_deleted_scope_writes_nothing(self):
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)
        self.db.asset_scope.delete_one({"_id": scope_id})

        results = monitor._batch_save_wih_results([domain_record("api.example.net"), ip_record("192.0.2.20")])

        self.assertEqual(results, [])
        self.assertEqual(self.db.asset_wih.count_documents({}), 0)

    def test_scope_deleted_between_batches_stops_writing(self):
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)
        self.collection_override["asset_wih"] = _AssetWihCollection(
            self.db.asset_wih, lambda: self.db.asset_scope.delete_one({"_id": scope_id}))
        records = [ip_record("10.0.{}.{}".format(n // 256, n % 256)) for n in range(1000)]
        records.append(domain_record("api.example.net"))

        results = monitor._batch_save_wih_results(records)

        # 每批 1000 条：第一批写入后资产组被删除，第二批的域名记录不再写入
        self.assertEqual(len(results), 1000)
        self.assertEqual(self.db.asset_wih.count_documents({}), 1000)
        self.assertIsNone(self.db.asset_wih.find_one({"content": "api.example.net"}))

    # 根域名在任务进行中被移除：其下域名不再写入

    def test_domain_scope_drops_domains_of_root_removed_during_task(self):
        scope_id = self._insert_scope(scope_type="domain", scope_array=["example.com", "example.org"],
                                      domain_array=["example.com", "example.org"], ip_array=[])
        monitor = self._monitor(scope_id)
        self._update_scope(scope_id, scope_array=["example.org"], domain_array=["example.org"])

        monitor._batch_save_wih_results([
            domain_record("api.example.com", site="https://www.example.org"),
            domain_record("api.example.org", site="https://www.example.org"),
        ])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.org")])

    def test_last_domain_root_removed_during_task_still_blocks_its_domains(self):
        # 资产组只剩 IP 范围时，任务开始时读到的根域名已被移除，其下域名仍不能写入
        scope_id = self._insert_scope(scope_type="mixed", scope_array=["example.com", "192.0.2.0/24"],
                                      domain_array=["example.com"], ip_array=["192.0.2.0/24"])
        monitor = self._monitor(scope_id)
        self._update_scope(scope_id, scope_array=["192.0.2.0/24"], domain_array=[])

        monitor._batch_save_wih_results([domain_record("api.example.com"), ip_record("192.0.2.20")])

        self.assertEqual(self._saved(scope_id), [("ip", "192.0.2.20")])

    # 历史 / domain_array=None 资产组回退分拣

    def test_legacy_mixed_scope_without_domain_array_filters_out_of_scope_domains(self):
        scope_id = self._insert_scope(scope_type="mixed", scope_array=["example.com", "192.0.2.0/24"])
        monitor = self._monitor(scope_id)

        monitor._batch_save_wih_results([
            domain_record("api.example.com"),
            domain_record("other.example.net"),
            ip_record("192.0.2.20"),
        ])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.com"), ("ip", "192.0.2.20")])

    def test_scope_with_explicit_none_domain_array_falls_back_to_scope_array(self):
        scope_id = self._insert_scope(
            scope_type="domain",
            scope_array=["example.com"],
            domain_array=None,
        )
        monitor = self._monitor(scope_id)

        monitor._batch_save_wih_results([
            domain_record("api.example.com", site="https://www.example.com"),
            domain_record("other.example.net", site="https://www.example.com"),
        ])

        self.assertEqual(self._saved(scope_id), [("domain", "api.example.com")])

    # 跨阶段竞态：run_wih_domain_update 按最新范围二次核验

    def test_run_wih_domain_update_blocks_out_of_scope_domains_when_root_added_after_monitor(self):
        scope_id = self._insert_ip_scope()
        monitor = self._monitor(scope_id)
        wih_results = monitor._batch_save_wih_results([
            domain_record("thirdparty.example.net"),
            domain_record("api.corp.example.com"),
        ])
        # 监控刚结束、子域名入库前，资产组新增了根域名 corp.example.com
        self._update_scope(
            scope_id,
            scope_array=["192.0.2.0/24", "corp.example.com"],
            domain_array=["corp.example.com"],
        )

        task = asset_wih_task.AssetWihUpdateTask(task_id=str(ObjectId()), scope_id=str(scope_id))
        task.wih_results = wih_results
        with mock.patch.object(asset_wih_task, "domain_site_update") as mock_update, \
             mock.patch.object(asset_wih_task, "sync_asset") as mock_sync:
            task.run_wih_domain_update()

        mock_update.assert_called_once_with(task.task_id, ["api.corp.example.com"], "wih")
        mock_sync.assert_called_once_with(task_id=task.task_id, scope_id=str(scope_id))

    def test_run_wih_domain_update_blocks_removed_root_and_deduplicates_domains(self):
        scope_id = self._insert_scope(
            scope_type="domain",
            scope_array=["example.com", "example.org"],
            domain_array=["example.com", "example.org"],
            ip_array=[],
        )
        # 监控完成后、子域名入库前移除 example.com
        self._update_scope(scope_id, scope_array=["example.org"], domain_array=["example.org"])

        task = asset_wih_task.AssetWihUpdateTask(task_id=str(ObjectId()), scope_id=str(scope_id))
        task.wih_results = [
            domain_record("api.example.com", site="https://www.example.org"),
            domain_record("api.example.org", site="https://www.example.org"),
            domain_record("api.example.org", site="https://portal.example.org"),
        ]
        with mock.patch.object(asset_wih_task, "domain_site_update") as mock_update, \
             mock.patch.object(asset_wih_task, "sync_asset") as mock_sync:
            task.run_wih_domain_update()

        mock_update.assert_called_once_with(task.task_id, ["api.example.org"], "wih")
        mock_sync.assert_called_once_with(task_id=task.task_id, scope_id=str(scope_id))


if __name__ == "__main__":
    unittest.main()
