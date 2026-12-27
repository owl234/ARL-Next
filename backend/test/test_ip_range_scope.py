import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from bson import ObjectId

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
npoc_dir = os.path.join(backend_dir, 'ARL-NPoC')
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
if npoc_dir not in sys.path:
    sys.path.insert(0, npoc_dir)

import mongomock
import pymongo

_orig_mongo_client = pymongo.MongoClient
pymongo.MongoClient = MagicMock()

import app.config
app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999
app.config.get_system_config_value = lambda k, d: d
app.config.Config.AUTH = False

from app import utils
from app.utils.ip import (
    parse_ip_interval,
    normalize_ip_target,
    is_vaild_ip_target,
    transfer_ip_scope,
    ip_in_scope,
    expand_ip_target_for_nmap,
    expand_targets_for_nmap,
)
from app.helpers.asset_site import check_asset_site_in_scope, find_asset_site_not_in_scope
from app.helpers.task import get_ip_domain_list
from app.services.portScan import PortScan, port_scan


class TestIpRangeKernel(unittest.TestCase):
    def test_parse_and_normalize_ip_targets(self):
        self.assertEqual(normalize_ip_target("192.0.2.1"), "192.0.2.1")
        self.assertEqual(normalize_ip_target("192.0.2.1/32"), "192.0.2.1")
        self.assertEqual(normalize_ip_target("192.0.2.1/28"), "192.0.2.0/28")
        self.assertEqual(normalize_ip_target("192.0.2.1-192.0.2.15"), "192.0.2.1-192.0.2.15")
        self.assertEqual(normalize_ip_target("192.0.2.1-15"), "192.0.2.1-192.0.2.15")
        # 恰好对齐 CIDR 边界的区间仍保持区间原貌
        self.assertEqual(normalize_ip_target("192.0.2.0-192.0.2.15"), "192.0.2.0-192.0.2.15")
        # 跨 C 段 IPv4 区间
        self.assertEqual(normalize_ip_target("192.0.2.250-192.0.3.5"), "192.0.2.250-192.0.3.5")
        # 起止相同收敛为单 IP
        self.assertEqual(normalize_ip_target("192.0.2.5-192.0.2.5"), "192.0.2.5")
        self.assertEqual(normalize_ip_target("192.0.2.5-5"), "192.0.2.5")
        # IPv6 单地址与 CIDR 保持兼容
        self.assertEqual(normalize_ip_target("2001:db8::1"), "2001:db8::1")
        self.assertEqual(normalize_ip_target("2001:db8::1/64"), "2001:db8::/64")

        for bad in (
            "192.0.2.15-192.0.2.1",
            "192.0.2.15-1",
            "192.0.2.1-256",
            "192.0.2.1-05",
            "192.0.2.01-15",
            "192.0.2.1-5-10",
            "192.0.2.1/33",
            "192.0.2.1/08",
            "2001:db8::1-2001:db8::f",
            "not-an-ip",
            "",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(normalize_ip_target(bad))
                self.assertIsNone(parse_ip_interval(bad))
                self.assertFalse(is_vaild_ip_target(bad))

        for good in (
            "192.0.2.1",
            "192.0.2.0/28",
            "192.0.2.1-15",
            "192.0.2.1-192.0.2.15",
            "192.0.2.250-192.0.3.5",
        ):
            with self.subTest(good=good):
                self.assertTrue(is_vaild_ip_target(good))
                self.assertIsNotNone(transfer_ip_scope(good))

    def test_ip_in_scope_closed_interval_union(self):
        # 单区间子集与边界
        single_range = ["192.0.2.1-192.0.2.15"]
        self.assertTrue(ip_in_scope("192.0.2.1", single_range))
        self.assertTrue(ip_in_scope("192.0.2.15", single_range))
        self.assertTrue(ip_in_scope("192.0.2.5-10", single_range))
        self.assertTrue(ip_in_scope("192.0.2.8/29", single_range))
        self.assertFalse(ip_in_scope("192.0.2.0", single_range))
        self.assertFalse(ip_in_scope("192.0.2.16", single_range))
        self.assertFalse(ip_in_scope("192.0.2.0/28", single_range))

        # 相邻与重叠条目合并后的并集覆盖
        adjacent = ["192.0.2.1-192.0.2.10", "192.0.2.11-192.0.2.15"]
        self.assertTrue(ip_in_scope("192.0.2.1-192.0.2.15", adjacent))
        self.assertTrue(ip_in_scope("192.0.2.1-15", adjacent))
        self.assertTrue(ip_in_scope("192.0.2.8/29", adjacent))
        self.assertFalse(ip_in_scope("192.0.2.1-192.0.2.16", adjacent))

        # 存在空洞时不放行跨空洞目标
        gapped = ["192.0.2.1-192.0.2.10", "192.0.2.12-192.0.2.15"]
        self.assertFalse(ip_in_scope("192.0.2.1-192.0.2.15", gapped))
        self.assertFalse(ip_in_scope("192.0.2.11", gapped))
        self.assertTrue(ip_in_scope("192.0.2.10", gapped))
        self.assertTrue(ip_in_scope("192.0.2.12", gapped))

        # 跨 C 段区间
        cross_c = ["192.0.2.250-192.0.3.5"]
        self.assertTrue(ip_in_scope("192.0.2.255", cross_c))
        self.assertTrue(ip_in_scope("192.0.3.0", cross_c))
        self.assertTrue(ip_in_scope("192.0.2.252/30", cross_c))
        self.assertFalse(ip_in_scope("192.0.2.249", cross_c))
        self.assertFalse(ip_in_scope("192.0.3.6", cross_c))

    def test_expand_targets_for_nmap_and_port_scan(self):
        self.assertEqual(
            expand_ip_target_for_nmap("192.0.2.1-192.0.2.15"),
            ["192.0.2.1", "192.0.2.2/31", "192.0.2.4/30", "192.0.2.8/29"],
        )
        self.assertEqual(
            expand_ip_target_for_nmap("192.0.2.1-15"),
            ["192.0.2.1", "192.0.2.2/31", "192.0.2.4/30", "192.0.2.8/29"],
        )
        self.assertEqual(
            expand_ip_target_for_nmap("192.0.2.250-192.0.3.5"),
            ["192.0.2.250/31", "192.0.2.252/30", "192.0.3.0/30", "192.0.3.4/31"],
        )
        self.assertEqual(
            expand_targets_for_nmap(["192.0.2.1-192.0.2.15", "192.0.2.8/29", "198.51.100.1"]),
            ["192.0.2.1", "192.0.2.2/31", "192.0.2.4/30", "192.0.2.8/29", "198.51.100.1"],
        )

        ps = PortScan(targets=["192.0.2.1-192.0.2.15"], ports="80,443")
        self.assertEqual(ps.targets, "192.0.2.1 192.0.2.2/31 192.0.2.4/30 192.0.2.8/29")
        self.assertEqual(ps.target_ip_count, 15)

        # port_scan 入口应在展开前拦截触及黑名单的 IP 区间
        with patch("app.utils.security_policy.get_security_policy", return_value=(["192.0.2.10/32"], [])), \
             patch("app.services.portScan.PortScan.run", return_value=[]) as mock_run:
            port_scan(["192.0.2.1-192.0.2.15", "198.51.100.1"], ports="80")
            mock_run.assert_called_once()


class TestIpRangeEndToEnd(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.db = self.client["arl_test_ip_range"]

    def _conn_db(self, name):
        return self.db[name]

    def test_asset_scope_crud_and_cascade_with_ip_ranges(self):
        from app.routes.assetScope import (
            ARLAssetScope,
            AddARLAssetScope,
            UpdateARLAssetScope,
            DeleteARLAssetScope,
        )

        with patch.object(utils, "conn_db", side_effect=self._conn_db), \
             patch("app.services.asset_cascade_service._db", side_effect=self._conn_db), \
             patch("app.services.asset_cascade_service.bump_asset_cache_versions"), \
             patch("app.services.asset_cascade_service._cleanup_unreferenced_screenshots"), \
             patch("app.services.asset_cascade_service._refresh_scopes_domain_status"):
            # 1. 新建资产组：支持内网全写/简写/跨段并自动规整去重
            creator = ARLAssetScope()
            with patch.object(creator, "parse_args", return_value={
                "name": "内网区间组",
                "scope": "192.168.0.1-192.168.0.15, 192.168.0.1-15\n192.168.0.10-192.168.0.20\n192.168.0.5-5",
                "scope_type": "mixed",
                "group_id": "",
            }):
                res = creator.post()
            self.assertEqual(res["code"], 200)
            scope_id = res["data"]["scope_id"]
            self.assertEqual(
                res["data"]["scope_array"],
                ["192.168.0.1-192.168.0.15", "192.168.0.10-192.168.0.20", "192.168.0.5"],
            )
            self.assertEqual(res["data"]["ip_array"], res["data"]["scope_array"])

            # 2. 追加等价简写应命中已存在；同批传入尚未存在的等价简写+全写应自动去重成功
            adder = AddARLAssetScope()
            with patch.object(adder, "parse_args", return_value={
                "scope_id": scope_id,
                "scope": "192.168.0.1-15",
            }):
                dup_res = adder.post()
            self.assertNotEqual(dup_res["code"], 200)

            with patch.object(adder, "parse_args", return_value={
                "scope_id": scope_id,
                "scope": "192.168.2.1-15, 192.168.2.1-192.168.2.15",
            }):
                batch_dedup_res = adder.post()
            self.assertEqual(batch_dedup_res["code"], 200)
            doc_after_add = self.db["asset_scope"].find_one({"_id": ObjectId(scope_id)})
            self.assertIn("192.168.2.1-192.168.2.15", doc_after_add["scope_array"])
            self.assertEqual(doc_after_add["scope_array"].count("192.168.2.1-192.168.2.15"), 1)

            # 3. 编辑更新：用简写替代全写不应误触发移除；移除 .1-.15 与 .5 时应保护被 .10-.20 覆盖的 .12
            self.db["asset_ip"].insert_many([
                {"scope_id": scope_id, "ip": "192.168.0.3"},
                {"scope_id": scope_id, "ip": "192.168.0.12"},
            ])
            updater = UpdateARLAssetScope()
            with patch.object(updater, "parse_args", return_value={
                "_id": scope_id,
                "name": "内网区间组",
                "scope": "192.168.0.10-20",
            }):
                up_res = updater.post()
            self.assertEqual(up_res["code"], 200)
            self.assertEqual(up_res["data"]["scope_array"], ["192.168.0.10-192.168.0.20"])
            remaining_ips = sorted(d["ip"] for d in self.db["asset_ip"].find({"scope_id": scope_id}))
            self.assertEqual(remaining_ips, ["192.168.0.12"])

            # 4. 局部删除兼容简写入参
            with patch.object(updater, "parse_args", return_value={
                "_id": scope_id,
                "name": "内网区间组",
                "scope": "192.168.0.10-20, 192.168.1.1-5",
            }):
                updater.post()
            deleter = DeleteARLAssetScope()
            with patch.object(deleter.parser, "parse_args", return_value={
                "scope_id": scope_id,
                "scope": "192.168.1.1-5",
            }):
                del_res = deleter.get()
            self.assertEqual(del_res["code"], 200)
            doc = self.db["asset_scope"].find_one({"_id": ObjectId(scope_id)})
            self.assertEqual(doc["scope_array"], ["192.168.0.10-192.168.0.20"])

    def test_asset_site_scope_check_with_ip_range_and_cidr(self):
        scope_array = ["192.0.2.1-192.0.2.15", "198.51.100.0/28", "example.com"]
        self.assertTrue(check_asset_site_in_scope("http://192.0.2.5:8080/admin", scope_array))
        self.assertTrue(check_asset_site_in_scope("http://[::ffff:192.0.2.5]:8080/admin", scope_array))
        self.assertTrue(check_asset_site_in_scope("https://198.51.100.14", scope_array))
        self.assertTrue(check_asset_site_in_scope("https://api.example.com:8443/v1", scope_array))
        self.assertFalse(check_asset_site_in_scope("http://192.0.2.0:8080", scope_array))
        self.assertFalse(check_asset_site_in_scope("http://192.0.2.16", scope_array))
        self.assertFalse(check_asset_site_in_scope("https://evil-example.com", scope_array))

        # 兼容缺少 scope_array 仅含 domain_array/ip_array 的资产组文档
        scope_id = str(self.db["asset_scope"].insert_one({
            "name": "s",
            "domain_array": ["example.com"],
            "ip_array": ["192.0.2.1-192.0.2.15", "198.51.100.0/28"],
        }).inserted_id)
        with patch.object(utils, "conn_db", side_effect=self._conn_db):
            bad = find_asset_site_not_in_scope(
                ["http://192.0.2.5:8080", "http://[::ffff:192.0.2.8]:8080", "http://192.0.2.20:8080", "https://sub.example.com"],
                scope_id,
            )
            self.assertEqual(bad, ["http://192.0.2.20:8080"])

    def test_scheduler_routes_dedup_and_validate_scope_membership(self):
        from app.routes.scheduler import AddARLScheduler, OneTimeScanScheduler
        from app.modules import ErrorMsg

        scope_id = str(self.db["asset_scope"].insert_one({
            "name": "sched-group",
            "scope_array": ["192.0.2.1-192.0.2.15", "example.com"],
            "domain_array": ["example.com"],
            "ip_array": ["192.0.2.1-192.0.2.15"],
        }).inserted_id)
        policy_id = str(ObjectId())

        with patch.object(utils, "conn_db", side_effect=self._conn_db), \
             patch("app.utils.arl.scope_data_by_id", return_value=self.db["asset_scope"].find_one({"_id": ObjectId(scope_id)})), \
             patch("app.utils.arl.get_monitor_domain_by_id", return_value=[]), \
             patch("app.routes.scheduler.get_options_by_policy_id", return_value={"port_scan": True}), \
             patch("app.scheduler.add_scheduler", return_value=str(ObjectId())) as mock_add_sch, \
             patch("app.helpers.scope.update_scope_domain_status"):
            # 周期监控：同批等价简写+全写自动去重，仅下发单条规范化目标
            add_sch = AddARLScheduler()
            with patch.object(add_sch, "parse_args", return_value={
                "scope_id": scope_id,
                "domain": "192.0.2.1-15,192.0.2.1-192.0.2.15",
                "interval": 3600 * 6,
                "name": "",
                "policy_id": policy_id,
            }):
                res_sch = add_sch.post()
            self.assertEqual(res_sch["code"], 200)
            mock_add_sch.assert_called_once()
            self.assertEqual(mock_add_sch.call_args.kwargs["domain"], "192.0.2.1-192.0.2.15")

            # 一次性扫描：越界目标入口直接返回 DomainNotFoundViaScope
            oneshot = OneTimeScanScheduler()
            with patch.object(oneshot, "parse_args", return_value={
                "scope_id": scope_id,
                "domain": "192.0.3.1-15",
                "policy_id": policy_id,
                "name": "",
            }):
                res_oos = oneshot.post()
            self.assertEqual(res_oos["code"], ErrorMsg.DomainNotFoundViaScope["code"])

            # 一次性扫描：同批等价简写+全写自动去重后下发单条规范化目标
            mock_async = MagicMock(return_value="celery-id-1")
            with patch("app.celerytask.arl_task.apply_async", mock_async), \
                 patch.object(oneshot, "parse_args", return_value={
                     "scope_id": scope_id,
                     "domain": "192.0.2.1-15,192.0.2.1-192.0.2.15",
                     "policy_id": policy_id,
                     "name": "",
                 }):
                res_ok = oneshot.post()
            self.assertEqual(res_ok["code"], 200)
            self.assertEqual(res_ok["data"][0]["domain"], "192.0.2.1-192.0.2.15")

    def test_task_get_ip_domain_list_canonicalizes_ranges_and_checks_blacklist(self):
        with patch("app.utils.security_policy.get_security_policy", return_value=(["198.51.100.0/24"], ["gov.cn"])):
            ip_set, domain_set = get_ip_domain_list("192.0.2.1-15, 192.0.2.1-192.0.2.15, 192.0.2.250-192.0.3.5")
            self.assertEqual(ip_set, {"192.0.2.1-192.0.2.15", "192.0.2.250-192.0.3.5"})
            self.assertEqual(domain_set, set())

            with self.assertRaises(Exception) as ctx:
                get_ip_domain_list("198.51.100.1-198.51.100.15")
            self.assertIn("黑名单IP", str(ctx.exception))

            with self.assertRaises(Exception):
                get_ip_domain_list("192.0.2.15-192.0.2.1")

    def test_ip_executor_merges_historical_ips_within_range(self):
        from app.tasks.scheduler import IPExecutor

        executor = IPExecutor(
            target="192.0.2.1-192.0.2.15",
            scope_id=str(ObjectId()),
            task_name="monitor",
            scheduler_id=str(ObjectId()),
            options={},
        )
        executor.set_asset_ip = MagicMock()
        executor.asset_ip_info_map = {
            "192.0.2.5": {},
            "192.0.2.20": {},
        }
        with patch("app.tasks.ip.IPTask.port_scan") as mock_super_scan:
            executor.port_scan()
            mock_super_scan.assert_called_once()
        merged_tokens = set(executor.ip_target.split())
        self.assertIn("192.0.2.1-192.0.2.15", merged_tokens)
        self.assertIn("192.0.2.5", merged_tokens)
        self.assertNotIn("192.0.2.20", merged_tokens)


if __name__ == "__main__":
    unittest.main()
