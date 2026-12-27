import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask
from flask_restx import Api

from app import config as config_mod
from app.config import Config

# 测试环境无本地 MongoDB，导入期临时屏蔽远程配置拉取以避免 15s 超时（导入后自动恢复，不污染全局状态）
with patch.object(config_mod, "get_system_config_value", side_effect=lambda key, default: default):
    from app import utils
    from app.helpers.asset_site_monitor import is_black_asset_site
    from app.routes.dictionary import ns as dict_ns
    from app.services.asset_site_monitor import AssetSiteMonitor, Domain2SiteMonitor
    from app.services.checkHTTP import CheckHTTP
    from app.services.fetchSite import FetchSite
    from app.services.probeHTTP import ProbeHTTP
    from app.utils import blacklist as bl
    from app.utils import domain as domain_mod


class BlacklistRuleParsingAndMatchingTests(unittest.TestCase):
    def setUp(self):
        bl.clear_blacklist_cache()

    def test_site_wildcard_subdomain_excludes_apex_and_evil_suffix(self):
        rules = ["*.baidu.com"]
        self.assertEqual(bl.match_black_asset_site("http://a.baidu.com", rules_override=rules), "*.baidu.com")
        self.assertEqual(bl.match_black_asset_site("https://a.baidu.com:8443/login", rules_override=rules), "*.baidu.com")
        self.assertEqual(bl.match_black_asset_site("https://a.b.c.baidu.com/", rules_override=rules), "*.baidu.com")
        self.assertEqual(bl.match_black_asset_site("HTTPS://A.BAIDU.COM./test", rules_override=rules), "*.baidu.com")

        # *.baidu.com 不匹配裸域与伪造后缀
        self.assertIsNone(bl.match_black_asset_site("https://baidu.com", rules_override=rules))
        self.assertIsNone(bl.match_black_asset_site("http://baidu.com:80/index", rules_override=rules))
        self.assertIsNone(bl.match_black_asset_site("https://evilbaidu.com", rules_override=rules))

    def test_site_exact_host_does_not_match_subdomains(self):
        rules = ["baidu.com", "192.0.2.10:8080"]
        self.assertEqual(bl.match_black_asset_site("http://baidu.com", rules_override=rules), "baidu.com")
        self.assertEqual(bl.match_black_asset_site("https://baidu.com:8443/app", rules_override=rules), "baidu.com")
        self.assertIsNone(bl.match_black_asset_site("https://sub.baidu.com", rules_override=rules))

        self.assertEqual(bl.match_black_asset_site("http://192.0.2.10:8080/ui", rules_override=rules), "192.0.2.10:8080")
        self.assertIsNone(bl.match_black_asset_site("http://192.0.2.10/ui", rules_override=rules))

    def test_site_scheme_port_path_ip_ipv6_and_query(self):
        rules = [
            "# 注释行应被忽略",
            "",
            "test-*.example.com:8443",
            "https://*.example.com/admin/*",
            "http://legacy.example.com/portal",
            "http://192.0.2.1:80",
            "192.0.2.*",
            "https://[2001:db8::1]:9443/console",
            "https://query.example.com/index.php?id=1",
        ]
        # 端口 + 通用通配
        self.assertEqual(
            bl.match_black_asset_site("https://test-01.example.com:8443/api", rules_override=rules),
            "test-*.example.com:8443",
        )
        self.assertIsNone(bl.match_black_asset_site("https://test-01.example.com/api", rules_override=rules))

        # 协议 + 通配子域 + 通配路径
        self.assertEqual(
            bl.match_black_asset_site("https://a.example.com/admin/login", rules_override=rules),
            "https://*.example.com/admin/*",
        )
        self.assertIsNone(bl.match_black_asset_site("http://a.example.com/admin/login", rules_override=rules))
        self.assertIsNone(bl.match_black_asset_site("https://a.example.com/public", rules_override=rules))

        # 路径边界匹配（避免 /portal 误杀 /portal2）
        self.assertEqual(
            bl.match_black_asset_site("http://legacy.example.com/portal", rules_override=rules),
            "http://legacy.example.com/portal",
        )
        self.assertEqual(
            bl.match_black_asset_site("http://legacy.example.com:80/portal/home", rules_override=rules),
            "http://legacy.example.com/portal",
        )
        self.assertIsNone(bl.match_black_asset_site("http://legacy.example.com/portal2", rules_override=rules))
        self.assertIsNone(bl.match_black_asset_site("https://legacy.example.com/portal", rules_override=rules))

        # 默认端口归一化
        self.assertEqual(bl.match_black_asset_site("http://192.0.2.1", rules_override=rules), "http://192.0.2.1:80")
        self.assertEqual(bl.match_black_asset_site("https://192.0.2.99:9000", rules_override=rules), "192.0.2.*")

        # IPv6
        self.assertEqual(
            bl.match_black_asset_site("https://[2001:db8::1]:9443/console/v1", rules_override=rules),
            "https://[2001:db8::1]:9443/console",
        )

        # Query 中的 ? 按字面量处理，不被误当作单字符通配符
        self.assertEqual(
            bl.match_black_asset_site("https://query.example.com/index.php?id=1", rules_override=rules),
            "https://query.example.com/index.php?id=1",
        )
        self.assertIsNone(
            bl.match_black_asset_site("https://query.example.com/index.phpXid=1", rules_override=rules)
        )

    def test_too_broad_and_invalid_rules_rejected(self):
        bad_site_rules = "\n".join([
            "*",
            "**",
            "*.*",
            "*.*.*.*",
            "*.",
            "http://*",
            "https://*/*",
            "http://*:8080",
            "ftp://a.example.com",
            "a*",
            "bad host.example.com",
            "a.example.com:99999",
        ])
        errors = bl.validate_blacklist_entries("black_asset_site.txt", bad_site_rules)
        self.assertEqual(len(errors), 12)

        # 即使绕过接口直接写入文件，解析器也自动忽略危险过宽规则
        self.assertIsNone(
            bl.match_black_asset_site("https://safe.example.com", rules_override=bad_site_rules.splitlines())
        )

        bad_domain_rules = "\n".join([
            "*",
            "*.*",
            "a*",
            "https://a.example.com",
            "a.example.com/path",
        ])
        dom_errors = bl.validate_blacklist_entries("blackdomain.txt", bad_domain_rules)
        self.assertEqual(len(dom_errors), 5)

    def test_domain_and_hexie_rules(self):
        domain_rules = ["# comment", "legacy.example.com", "*.wildcard.example.com", "test-*.multi.example.com"]
        # 纯域名向下兼容：匹配自身与子域
        self.assertEqual(bl.match_black_domain("legacy.example.com", rules_override=domain_rules), "legacy.example.com")
        self.assertEqual(bl.match_black_domain("a.legacy.example.com", rules_override=domain_rules), "legacy.example.com")
        # 通配符仅匹配子域不含裸域
        self.assertEqual(bl.match_black_domain("a.wildcard.example.com", rules_override=domain_rules), "*.wildcard.example.com")
        self.assertEqual(bl.match_black_domain("a.b.wildcard.example.com", rules_override=domain_rules), "*.wildcard.example.com")
        self.assertIsNone(bl.match_black_domain("wildcard.example.com", rules_override=domain_rules))
        # 通用通配
        self.assertEqual(bl.match_black_domain("test-1.multi.example.com", rules_override=domain_rules), "test-*.multi.example.com")
        self.assertIsNone(bl.match_black_domain("prod-1.multi.example.com", rules_override=domain_rules))

        # 敏感词过滤
        hexie_rules = ["# comment", "openvpn", "_udp"]
        self.assertEqual(bl.match_black_hexie("my-OpenVPN.example.com", rules_override=hexie_rules), "openvpn")
        self.assertIsNone(bl.match_black_hexie("www.example.com", rules_override=hexie_rules))


class BlacklistHotReloadTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.site_file = os.path.join(self.tmpdir.name, "black_asset_site.txt")
        self.domain_file = os.path.join(self.tmpdir.name, "blackdomain.txt")
        self.hexie_file = os.path.join(self.tmpdir.name, "blackhexie.txt")
        for p in (self.site_file, self.domain_file, self.hexie_file):
            with open(p, "w", encoding="utf-8") as f:
                f.write("")

        bl.clear_blacklist_cache()
        self.orig_site = Config.black_asset_site
        self.orig_domain = Config.black_domain_path
        self.orig_hexie = Config.black_hexie_path
        Config.black_asset_site = self.site_file
        Config.black_domain_path = self.domain_file
        Config.black_hexie_path = self.hexie_file
        domain_mod.blackdomain_list = None
        domain_mod.blackhexie_list = None
        self.addCleanup(self._restore)

    def _restore(self):
        Config.black_asset_site = self.orig_site
        Config.black_domain_path = self.orig_domain
        Config.black_hexie_path = self.orig_hexie
        bl.clear_blacklist_cache()

    def test_hot_reload_on_atomic_replace_and_append(self):
        self.assertFalse(is_black_asset_site("https://a.baidu.com"))
        self.assertFalse(domain_mod.check_domain_black("a.blocked.example.com"))

        # 1. 写入新规则并原子替换（模拟 dict_utils 写盘）
        tmp_site = self.site_file + ".new"
        with open(tmp_site, "w", encoding="utf-8") as f:
            f.write("*.baidu.com\n")
        os.replace(tmp_site, self.site_file)

        tmp_dom = self.domain_file + ".new"
        with open(tmp_dom, "w", encoding="utf-8") as f:
            f.write("*.blocked.example.com\n")
        os.replace(tmp_dom, self.domain_file)

        tmp_hex = self.hexie_file + ".new"
        with open(tmp_hex, "w", encoding="utf-8") as f:
            f.write("secretproxy\n")
        os.replace(tmp_hex, self.hexie_file)

        # 无需重启或手动清缓存即刻生效
        self.assertTrue(is_black_asset_site("https://a.baidu.com"))
        self.assertFalse(is_black_asset_site("https://baidu.com"))
        self.assertTrue(domain_mod.check_domain_black("a.blocked.example.com"))
        self.assertFalse(domain_mod.check_domain_black("blocked.example.com"))
        self.assertTrue(domain_mod.check_domain_black("secretproxy-01.example.com"))

        # 2. 清空规则后原子替换，旧规则立即失效
        tmp_site2 = self.site_file + ".new2"
        with open(tmp_site2, "w", encoding="utf-8") as f:
            f.write("# cleared\n")
        os.replace(tmp_site2, self.site_file)

        self.assertFalse(is_black_asset_site("https://a.baidu.com"))


class SitePipelineBlacklistEnforcementTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.site_file = os.path.join(self.tmpdir.name, "black_asset_site.txt")
        with open(self.site_file, "w", encoding="utf-8") as f:
            f.write("*.blocked.example.com\nhttps://redirect.example.com/trap/*\n")
        bl.clear_blacklist_cache()
        self.orig_site = Config.black_asset_site
        Config.black_asset_site = self.site_file
        self.addCleanup(self._restore)

    def _restore(self):
        Config.black_asset_site = self.orig_site
        bl.clear_blacklist_cache()

    def test_check_http_and_probe_http_skip_blacklisted_before_request(self):
        with patch.object(utils, "http_req") as mock_req:
            mock_resp = MagicMock(status_code=200, headers={"Content-Type": "text/html"}, content=b"<html>ok</html>")
            mock_req.return_value = mock_resp

            checker = CheckHTTP(["https://a.blocked.example.com", "https://allowed.example.com"], concurrency=1)
            result = checker.run()
            self.assertNotIn("https://a.blocked.example.com", result)
            self.assertIn("https://allowed.example.com", result)
            called_urls = [c.args[0] for c in mock_req.call_args_list]
            self.assertEqual(called_urls, ["https://allowed.example.com"])

        with patch.object(utils, "http_req") as mock_req:
            mock_resp = MagicMock(status_code=200)
            mock_req.return_value = mock_resp
            prober = ProbeHTTP(["a.blocked.example.com", "allowed.example.com"], concurrency=1)
            alive = prober.run()
            self.assertEqual(alive, ["https://allowed.example.com"])
            called_urls = [c.args[0] for c in mock_req.call_args_list]
            self.assertTrue(all("blocked.example.com" not in u for u in called_urls))

    def test_fetch_site_skips_initial_and_redirect_blacklisted_targets(self):
        def fake_http_req(url, **kwargs):
            if url == "https://redirect.example.com":
                resp = MagicMock(
                    status_code=302,
                    headers={"Location": "/trap/honey", "Server": "nginx"},
                    content=b"",
                    text="",
                )
                return resp
            raise AssertionError(f"Unexpected HTTP request to blacklisted URL: {url}")

        with patch.object(utils, "http_req", side_effect=fake_http_req) as mock_req, \
             patch("app.services.fetchSite.fetch_favicon", return_value={}), \
             patch("app.services.fetchSite.finger_identify", return_value=[]), \
             patch("app.services.fetchSite.auto_tag"), \
             patch.object(utils, "get_ip", return_value=["192.0.2.5"]):
            fetcher = FetchSite(["https://a.blocked.example.com", "https://redirect.example.com"], concurrency=1)
            sites = fetcher.run()
            called_urls = [c.args[0] for c in mock_req.call_args_list]
            self.assertEqual(called_urls, ["https://redirect.example.com"])
            self.assertTrue(all("blocked.example.com" not in s["site"] for s in sites))
            self.assertTrue(all("/trap/honey" not in s["site"] for s in sites))

    def test_asset_site_monitor_skips_existing_blacklisted_sites_without_deleting(self):
        with patch("app.services.asset_site_monitor.get_scope_by_scope_id", return_value={"name": "test-scope"}), \
             patch("app.services.asset_site_monitor.fetch_site", return_value=[]) as mock_fetch:
            monitor = AssetSiteMonitor("scope-1")
            batch_docs = [
                {"_id": "1", "site": "https://a.blocked.example.com", "status": 200, "title": "old"},
                {"_id": "2", "site": "https://keep.example.com", "status": 200, "title": "old"},
            ]
            monitor._process_site_batch(batch_docs, curr_date="2026-12-20")
            mock_fetch.assert_called_once_with(["https://keep.example.com"])

    def test_domain2site_monitor_filters_blacklisted_candidates(self):
        with patch("app.services.asset_site_monitor.asset_site.find_site_by_scope_id", return_value=[]), \
             patch("app.services.asset_site_monitor.asset_domain.find_domain_by_scope_id",
                   return_value=["a.blocked.example.com", "good.example.com"]):
            mon = Domain2SiteMonitor("scope-1")
            candidates = mon.find_not_domain_site()
            self.assertEqual(sorted(candidates), ["http://good.example.com", "https://good.example.com"])


class DictionaryRouteBlacklistTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        for name in ("black_asset_site.txt", "blackdomain.txt", "blackhexie.txt", "domain_top300.txt"):
            with open(os.path.join(self.tmpdir.name, name), "w", encoding="utf-8") as f:
                f.write("")

        bl.clear_blacklist_cache()
        self.orig_site = Config.black_asset_site
        self.orig_domain = Config.black_domain_path
        self.orig_hexie = Config.black_hexie_path
        Config.black_asset_site = os.path.join(self.tmpdir.name, "black_asset_site.txt")
        Config.black_domain_path = os.path.join(self.tmpdir.name, "blackdomain.txt")
        Config.black_hexie_path = os.path.join(self.tmpdir.name, "blackhexie.txt")

        self.dict_dir_patch = patch("app.routes.dictionary.DICT_DIR", self.tmpdir.name)
        self.dict_dir_patch.start()
        self.addCleanup(self.dict_dir_patch.stop)
        self.addCleanup(self._restore)

        app = Flask(__name__)
        api = Api(app)
        api.add_namespace(dict_ns, path="/api/dictionary")
        self.client = app.test_client()

    def _restore(self):
        Config.black_asset_site = self.orig_site
        Config.black_domain_path = self.orig_domain
        Config.black_hexie_path = self.orig_hexie
        bl.clear_blacklist_cache()

    def test_append_validation_and_test_match_endpoint(self):
        with patch("app.config.get_system_config_value", side_effect=lambda key, default: default), \
             patch("app.utils.user.user_login_header", return_value=True):
            headers = {"Token": "test-token"}

            # 1. 过宽规则被 /append 拦截
            res_bad = self.client.post(
                "/api/dictionary/append",
                json={"name": "black_asset_site.txt", "content": "*.baidu.com\nhttp://*\n"},
                headers=headers,
            )
            data_bad = res_bad.get_json()
            self.assertEqual(data_bad["code"], 400)
            self.assertEqual(data_bad["data"]["invalid_count"], 1)

            # 2. 合法通配与注释成功写入
            res_ok = self.client.post(
                "/api/dictionary/append",
                json={"name": "black_asset_site.txt", "content": "# test\n*.baidu.com\n"},
                headers=headers,
            )
            data_ok = res_ok.get_json()
            self.assertEqual(data_ok["code"], 200)
            self.assertEqual(data_ok["data"]["added"], 2)

            # 3. /test_match 立即热加载命中 *.baidu.com
            res_hit = self.client.post(
                "/api/dictionary/test_match",
                json={"name": "black_asset_site.txt", "target": "https://a.baidu.com:8443/login"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_hit["code"], 200)
            self.assertTrue(res_hit["data"]["valid_target"])
            self.assertTrue(res_hit["data"]["matched"])
            self.assertEqual(res_hit["data"]["matched_rule"], "*.baidu.com")

            # 4. 裸域不命中
            res_miss = self.client.post(
                "/api/dictionary/test_match",
                json={"name": "black_asset_site.txt", "target": "https://baidu.com"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_miss["code"], 200)
            self.assertTrue(res_miss["data"]["valid_target"])
            self.assertFalse(res_miss["data"]["matched"])
            self.assertIsNone(res_miss["data"]["matched_rule"])

            # 5. blackdomain.txt 支持 *.example.com 追加与热加载匹配，拒绝带协议的 URL
            res_dom_bad = self.client.post(
                "/api/dictionary/append",
                json={"name": "blackdomain.txt", "content": "https://a.example.com\n"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_dom_bad["code"], 400)

            res_dom_ok = self.client.post(
                "/api/dictionary/append",
                json={"name": "blackdomain.txt", "content": "# wildcard\n*.cdn.example.com\n"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_dom_ok["code"], 200)

            res_dom_hit = self.client.post(
                "/api/dictionary/test_match",
                json={"name": "blackdomain.txt", "target": "edge.cdn.example.com"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_dom_hit["code"], 200)
            self.assertTrue(res_dom_hit["data"]["matched"])
            self.assertEqual(res_dom_hit["data"]["matched_rule"], "*.cdn.example.com")

            # 6. blackhexie.txt 追加与热加载匹配
            res_hex_ok = self.client.post(
                "/api/dictionary/append",
                json={"name": "blackhexie.txt", "content": "openvpn\n"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_hex_ok["code"], 200)

            res_hex_hit = self.client.post(
                "/api/dictionary/test_match",
                json={"name": "blackhexie.txt", "target": "gw-openvpn.example.com"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_hex_hit["code"], 200)
            self.assertTrue(res_hex_hit["data"]["matched"])
            self.assertEqual(res_hex_hit["data"]["matched_rule"], "openvpn")

            # 7. 非黑名单字典被 /test_match 拒绝
            res_non_bl = self.client.post(
                "/api/dictionary/test_match",
                json={"name": "domain_top300.txt", "target": "a.baidu.com"},
                headers=headers,
            ).get_json()
            self.assertEqual(res_non_bl["code"], 400)


if __name__ == "__main__":
    unittest.main()
