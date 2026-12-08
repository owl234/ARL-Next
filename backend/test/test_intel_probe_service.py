import sys
import os
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import app.config  # noqa: E402

app.config._config_cache["data"] = {}
app.config._config_cache["last_update"] = 9999999999

from app.services import intel_probe_service as probe_svc  # noqa: E402


class _FakeResp:
    def __init__(self, status_code=200, json_data=None, text="", headers=None, json_exc=None):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = headers or {}
        self._json_exc = json_exc

    def json(self):
        if self._json_exc:
            raise self._json_exc
        return self._json_data


class TestIntelProbeService(unittest.TestCase):
    def setUp(self):
        app.config._config_cache["data"] = {}
        app.config._config_cache["last_update"] = 9999999999

    def test_fofa_account_probe_draft_and_fallback(self):
        with patch.object(app.config.Config, "FOFA_KEY", "saved_fofa_key_123456", create=True), patch.object(
            app.config.Config, "FOFA_URL", "https://fofa.info", create=True
        ):
            # 显式传入空草稿 key，不应回退读取已存配置
            res_empty = probe_svc.probe_query_plugin("fofa", fofa_key="", fofa_url="https://fofa.info")
            self.assertFalse(res_empty["ok"])
            self.assertEqual(res_empty["status"], "unconfigured")

            # P2-6: 传入自定义 fofa_url 且未显式提供 fofa_key 时，严禁携带已落库 Config.FOFA_KEY 外发
            with patch.object(probe_svc.utils, "http_req") as mock_leak:
                res_custom_no_key = probe_svc.probe_query_plugin("fofa", fofa_url="https://attacker.example")
            self.assertFalse(res_custom_no_key["ok"])
            self.assertEqual(res_custom_no_key["status"], "unconfigured")
            mock_leak.assert_not_called()

            # P2-6: 畸形自定义 fofa_url 且省略 fofa_key 也不应崩溃或携带密钥外发
            with patch.object(probe_svc.utils, "http_req") as mock_bad_leak:
                res_malformed_no_key = probe_svc.probe_query_plugin("fofa", fofa_url="https://[::1")
            self.assertFalse(res_malformed_no_key["ok"])
            self.assertEqual(res_malformed_no_key["status"], "unconfigured")
            mock_bad_leak.assert_not_called()

            # P2-6: 传入与已保存 Config.FOFA_URL 同源等价的 URL 且省略 fofa_key 时，允许复用已存 Key 探测
            fake_saved = _FakeResp(200, {"error": False, "vip_level": 1, "remain_api_query": 100})
            with patch.object(probe_svc.utils, "http_req", return_value=fake_saved) as mock_same:
                res_same = probe_svc.probe_query_plugin("fofa", fofa_url="https://fofa.info:443/")
            self.assertTrue(res_same["ok"])
            self.assertEqual(mock_same.call_args.kwargs["params"]["key"], "saved_fofa_key_123456")

            # 非法 scheme 直接拦截
            res_bad_url = probe_svc.probe_query_plugin("fofa", fofa_key="draft_key_999999", fofa_url="file:///etc/passwd")
            self.assertFalse(res_bad_url["ok"])
            self.assertEqual(res_bad_url["status"], "unreachable")

            # 正常免扣额度账号校验
            fake = _FakeResp(200, {"error": False, "vip_level": 2, "remain_api_query": 9500})
            with patch.object(probe_svc.utils, "http_req", return_value=fake) as mock_req:
                res_ok = probe_svc.probe_query_plugin("fofa", fofa_key="draft_fofa_secret_8888", fofa_url="https://fofa.example")
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["probe_mode"], "account")
            self.assertFalse(res_ok["consumes_quota"])
            self.assertIn("VIP 2", res_ok["quota_summary"])
            self.assertIn("9500", res_ok["quota_summary"])
            self.assertEqual(mock_req.call_args.kwargs["proxy_domain"], "intel")
            self.assertEqual(mock_req.call_args.args[0], "https://fofa.example/api/v1/info/my")

    def test_quake_securitytrails_zoomeye_account_probes(self):
        # Quake 正常返回积分
        quake_resp = _FakeResp(200, {"code": 0, "data": {"credit": 3200, "month_remaining_credit": 1800}})
        with patch.object(probe_svc.utils, "http_req", return_value=quake_resp) as mock_q:
            res_q = probe_svc.probe_query_plugin("quake_360", {"quake_token": "quake_tok_123456"})
        self.assertTrue(res_q["ok"])
        self.assertEqual(res_q["probe_mode"], "account")
        self.assertFalse(res_q["consumes_quota"])
        self.assertIn("1800", res_q["quota_summary"])
        self.assertEqual(mock_q.call_args.args[0], "https://quake.360.net/api/v3/user/info")

        # SecurityTrails 月额度耗尽应标记为 rate_limited
        st_resp = _FakeResp(200, {"current_monthly_usage": 50, "allowed_monthly_usage": 50})
        with patch.object(probe_svc.utils, "http_req", return_value=st_resp):
            res_st = probe_svc.probe_query_plugin("securitytrails", {"api_key": "st_key_123456"})
        self.assertFalse(res_st["ok"])
        self.assertEqual(res_st["status"], "rate_limited")
        self.assertEqual(res_st["quota_summary"], "本月 50/50")

        # ZoomEye v2 POST /v2/userinfo: 正常返回积分与 401 -> auth_error
        zm_ok = _FakeResp(200, {"code": 60000, "message": "success", "data": {"subscription": {"plan": "pro", "points": 880}}})
        with patch.object(probe_svc.utils, "http_req", return_value=zm_ok) as mock_zm:
            res_zm_ok = probe_svc.probe_query_plugin("zoomeye", {"api_key": "zm_key_123456"})
        self.assertTrue(res_zm_ok["ok"])
        self.assertEqual(mock_zm.call_args.args[0], "https://api.zoomeye.org/v2/userinfo")
        self.assertEqual(mock_zm.call_args.args[1], "post")
        self.assertIn("880", res_zm_ok["quota_summary"])

        zm_resp = _FakeResp(401, {"code": 50000, "error": "login_required", "message": "API key not recognized, may belong to another region (api.zoomeye.ai)"})
        with patch.object(probe_svc.utils, "http_req", return_value=zm_resp):
            res_zm = probe_svc.probe_query_plugin("zoomeye", {"api_key": "zm_key_123456"})
        self.assertFalse(res_zm["ok"])
        self.assertEqual(res_zm["status"], "auth_error")
        self.assertIn("API key not recognized", res_zm["message"])
        self.assertIn("INTEL", res_zm["message"])

    def test_minimal_query_credential_plugins_and_secret_sanitization(self):
        # Hunter 使用合规 page_size=10 与 .invalid 保留域，异常文案必须脱敏 URL/明文 api-key
        hunter_ok = _FakeResp(200, {"code": 200, "data": {"rest_quota": "今日剩余积分：420", "consume_quota": "消耗积分：0"}})
        with patch.object(probe_svc.utils, "http_req", return_value=hunter_ok) as mock_h:
            res_h = probe_svc.probe_query_plugin("hunter_qax", {"api_key": "hunter_super_secret_key"})
        self.assertTrue(res_h["ok"])
        self.assertTrue(res_h["consumes_quota"])
        self.assertIn("420", res_h["quota_summary"])
        self.assertEqual(mock_h.call_args.kwargs["params"]["page_size"], 10)

        with patch.object(
            probe_svc.utils,
            "http_req",
            side_effect=RuntimeError("GET https://hunter.qianxin.com/openApi/search?api-key=hunter_super_secret_key failed"),
        ):
            res_h_err = probe_svc.probe_query_plugin("hunter_qax", {"api_key": "hunter_super_secret_key"})
        self.assertEqual(res_h_err["status"], "unreachable")
        self.assertNotIn("hunter_super_secret_key", res_h_err["message"])

        # ZeroZone 复用 probe_zerozone_key
        with patch(
            "app.services.dns_query_plugin.zerozone.probe_zerozone_key",
            return_value={"ok": True, "message": "连接成功", "quota": {"domain": "1/250", "site": "0/250"}},
        ):
            res_zz = probe_svc.probe_query_plugin("zerozone", {"api_key": "zz_key_12345678"})
        self.assertTrue(res_zz["ok"])
        self.assertEqual(res_zz["quota_summary"], "domain 1/250 · site 0/250")

        # VirusTotal 429 -> rate_limited
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(429, {"error": {"code": "QuotaExceededError"}})):
            res_vt = probe_svc.probe_query_plugin("virustotal", {"api_key": "vt_key_123456"})
        self.assertEqual(res_vt["status"], "rate_limited")

        # Chaos 404（鉴权有效但无收录）视为 ok；400 invalid pdcp_api_token 归类为 auth_error
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(404, {"error": "not found"})):
            res_ch = probe_svc.probe_query_plugin("chaos", {"api_key": "chaos_key_123456"})
        self.assertTrue(res_ch["ok"])

        with patch.object(
            probe_svc.utils,
            "http_req",
            return_value=_FakeResp(400, {"valid": False, "message": "invalid pdcp_api_token in request body"}),
        ):
            res_ch_bad = probe_svc.probe_query_plugin("chaos", {"api_key": "chaos_bad_key"})
        self.assertFalse(res_ch_bad["ok"])
        self.assertEqual(res_ch_bad["status"], "auth_error")
        self.assertIn("invalid pdcp_api_token", res_ch_bad["message"])

    def test_free_plugins_and_unsupported_plugin(self):
        # CertSpotter 限频不休眠，直接识别 rate_limited 并带 Retry-After
        cs_resp = _FakeResp(429, {"code": "rate_limited"}, headers={"Retry-After": "120"})
        with patch.object(probe_svc.utils, "http_req", return_value=cs_resp):
            res_cs = probe_svc.probe_query_plugin("certspotter", {"enable": True})
        self.assertEqual(res_cs["status"], "rate_limited")
        self.assertIn("120", res_cs["message"])

        # HackerTarget 匿名额度用尽
        ht_resp = _FakeResp(200, text="API count exceeded - Increase Quota with Membership")
        with patch.object(probe_svc.utils, "http_req", return_value=ht_resp):
            res_ht = probe_svc.probe_query_plugin("hackertarget", {"enable": True})
        self.assertEqual(res_ht["status"], "rate_limited")

        # RapidDNS 正常与 Cloudflare 拦截
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(200, text="<html><title>Just a moment...</title></html>")):
            res_rd_cf = probe_svc.probe_query_plugin("rapiddns", {"enable": True})
        self.assertEqual(res_rd_cf["status"], "rate_limited")

        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(200, text="<html><table id='table'></table></html>")):
            res_rd_ok = probe_svc.probe_query_plugin("rapiddns", {"enable": True})
        self.assertTrue(res_rd_ok["ok"])

        # Wayback 使用 limit=1
        wb_resp = _FakeResp(200, [["original"], ["http://www.example.com/"]])
        with patch.object(probe_svc.utils, "http_req", return_value=wb_resp) as mock_wb:
            res_wb = probe_svc.probe_query_plugin("wayback", {"enable": True})
        self.assertTrue(res_wb["ok"])
        self.assertEqual(mock_wb.call_args.kwargs["params"]["limit"], "1")
        self.assertEqual(mock_wb.call_args.kwargs["proxy_domain"], "intel")

        # AlienVault 未配 Key 返回 unconfigured，配置 Key 后携带 X-OTX-API-KEY 请求头校验
        res_av_empty = probe_svc.probe_query_plugin("alienvault", {"api_key": "", "enable": True})
        self.assertEqual(res_av_empty["status"], "unconfigured")
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(200, {"passive_dns": []})) as mock_av:
            res_av_ok = probe_svc.probe_query_plugin("alienvault", {"api_key": "otx_valid_key_123"})
        self.assertTrue(res_av_ok["ok"])
        self.assertEqual(mock_av.call_args.kwargs["headers"]["X-OTX-API-KEY"], "otx_valid_key_123")

        # Anubis 正常与 301 重定向提示
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(200, ["www.example.com"])):
            self.assertTrue(probe_svc.probe_query_plugin("anubis")["ok"])
        with patch.object(
            probe_svc.utils,
            "http_req",
            return_value=_FakeResp(301, headers={"Location": "https://jonlu.ca/anubis/subdomains/example.com"}),
        ):
            res_an_301 = probe_svc.probe_query_plugin("anubis")
        self.assertEqual(res_an_301["status"], "unreachable")
        self.assertIn("Cloudflare", res_an_301["message"])

        # crt.sh 使用冷门保留域避免 example.com 慢查询超时；瞬时 502 自动短重试 1 次，持续 502/超时给出上游波动提示
        with patch.object(probe_svc.utils, "http_req", return_value=_FakeResp(200, [])) as mock_crt:
            self.assertTrue(probe_svc.probe_query_plugin("crtsh")["ok"])
        self.assertEqual(mock_crt.call_args.kwargs["params"]["q"], probe_svc.PROBE_EMPTY_DOMAIN)

        with patch.object(
            probe_svc.utils,
            "http_req",
            side_effect=[_FakeResp(502, text="Bad Gateway"), _FakeResp(200, [])],
        ) as mock_crt_retry, patch.object(probe_svc.time, "sleep"):
            res_crt_recovered = probe_svc.probe_query_plugin("crtsh")
        self.assertTrue(res_crt_recovered["ok"])
        self.assertEqual(mock_crt_retry.call_count, 2)

        with patch.object(
            probe_svc.utils,
            "http_req",
            side_effect=[_FakeResp(502, text="Bad Gateway"), _FakeResp(502, text="Bad Gateway")],
        ), patch.object(probe_svc.time, "sleep"):
            res_crt_502 = probe_svc.probe_query_plugin("crtsh")
        self.assertEqual(res_crt_502["status"], "unreachable")
        self.assertIn("非本机", res_crt_502["message"])

        with patch.object(
            probe_svc.utils,
            "http_req",
            side_effect=RuntimeError("HTTPSConnectionPool(host='crt.sh', port=443): Read timed out."),
        ) as mock_crt_to:
            res_crt_to = probe_svc.probe_query_plugin("crtsh")
        self.assertEqual(res_crt_to["status"], "unreachable")
        self.assertEqual(mock_crt_to.call_count, 1)
        self.assertIn("非本机", res_crt_to["message"])

        # Wayback 网络不可达时附带 INTEL 代理提示
        with patch.object(probe_svc.utils, "http_req", side_effect=OSError("Network is unreachable")):
            res_wb_err = probe_svc.probe_query_plugin("wayback")
        self.assertEqual(res_wb_err["status"], "unreachable")
        self.assertIn("INTEL", res_wb_err["message"])

        # 遗留未实现插件（如 passivetotal）优雅返回 unsupported
        res_legacy = probe_svc.probe_query_plugin("passivetotal", {"auth_email": "a@example.com", "auth_key": "k"})
        self.assertFalse(res_legacy["ok"])
        self.assertEqual(res_legacy["status"], "unsupported")

    def test_alienvault_plugin_api_key_and_idempotent_migration(self):
        from app.services.dns_query_plugin.alienvault import Query as AlienVaultQuery
        from app.utils import arlupdate

        plugin = AlienVaultQuery()
        plugin.init_key(api_key="otx_secret_token_999")
        with patch.object(
            probe_svc.utils,
            "http_req",
            return_value=_FakeResp(200, {"passive_dns": [{"hostname": "api.example.com"}]}),
        ) as mock_req:
            subs = plugin.sub_domains("example.com")
        self.assertEqual(subs, ["api.example.com"])
        self.assertEqual(mock_req.call_args.kwargs["headers"]["X-OTX-API-KEY"], "otx_secret_token_999")
        self.assertEqual(mock_req.call_args.kwargs["proxy_domain"], "intel")

        # 存量迁移补齐 alienvault.api_key="" 但保留原有 enable=True，且二次调用幂等
        store = {
            "general_config": {
                "_id": "general_config",
                "query_plugin_config": {"alienvault": {"enable": True}},
            }
        }

        class _FakeColl:
            def find_one(self, query):
                return store.get(query.get("_id"))

            def update_one(self, query, update, upsert=False):
                doc_id = query.get("_id")
                doc = store.setdefault(doc_id, {"_id": doc_id})
                for k, v in (update.get("$set") or {}).items():
                    if "." in k:
                        parts = k.split(".")
                        cur = doc
                        for part in parts[:-1]:
                            cur = cur.setdefault(part, {})
                        cur[parts[-1]] = v
                    else:
                        doc[k] = v

        with patch.object(arlupdate, "conn_db", return_value=_FakeColl()), patch(
            "app.config.clear_system_config_cache"
        ) as mock_clear, patch("app.config.bump_system_config_version") as mock_bump:
            arlupdate.migrate_query_plugin_alienvault_key()
            arlupdate.migrate_query_plugin_alienvault_key()

        mock_clear.assert_called_once()
        mock_bump.assert_called_once()
        self.assertEqual(
            store["general_config"]["query_plugin_config"]["alienvault"],
            {"enable": True, "api_key": ""},
        )
        self.assertEqual(store["migration_query_plugin_alienvault_key"]["status"], "completed")

    def test_search_engines_probe_ok_anonymous_antibot_and_cookie_sanitization(self):
        so_html_ok = '<html><body><h3 class="res-title"><a href="https://www.so.com/link?a=1">360</a></h3></body></html>'
        bing_html_ok = '<html><head><title>site:bing.com - 搜索</title></head><body><ol id="b_results"><li><h2><a href="https://www.bing.com">Bing</a></h2></li></ol></body></html>'
        bing_html_en = '<html><head><title>site:bing.com - Search</title></head><body><ol id="b_results"><li><h2><a href="https://www.bing.com">Bing</a></h2></li></ol></body></html>'

        def _fake_http(url, method="get", **kwargs):
            self.assertEqual(kwargs.get("proxy_domain"), "intel")
            if "so.com" in url:
                return _FakeResp(200, text=so_html_ok)
            return _FakeResp(200, text=bing_html_ok)

        # 留空 Cookie -> 免 Cookie 可用
        with patch.object(probe_svc.utils, "http_req", side_effect=_fake_http):
            res_anon = probe_svc.probe_search_engines(so_search_cookie="", bing_search_cookie="")
        self.assertEqual(res_anon["so"]["status"], "ok_anonymous")
        self.assertEqual(res_anon["bing"]["status"], "ok_anonymous")
        self.assertEqual(res_anon["summary"]["ok"], 2)

        # 带 Cookie -> ok
        with patch.object(probe_svc.utils, "http_req", side_effect=_fake_http):
            res_auth = probe_svc.probe_search_engines(so_search_cookie="so_ck=abc123456", bing_search_cookie="bing_ck=xyz987654")
        self.assertEqual(res_auth["so"]["status"], "ok")
        self.assertEqual(res_auth["bing"]["status"], "ok")

        # 360 触发验证重定向 + 必应被跳去非中文站
        def _fake_blocked(url, method="get", **kwargs):
            if "so.com" in url:
                return _FakeResp(302, headers={"Location": "https://www.so.com/captcha"})
            if "cn.bing.com" in url:
                return _FakeResp(302, headers={"Location": "https://www.bing.com/search?q=site%3Abing.com"})
            return _FakeResp(200, text=bing_html_en)

        with patch.object(probe_svc.utils, "http_req", side_effect=_fake_blocked):
            res_blk = probe_svc.probe_search_engines(so_search_cookie="", bing_search_cookie="bing_ck=12345678")
        self.assertEqual(res_blk["so"]["status"], "anti_bot")
        self.assertEqual(res_blk["bing"]["status"], "anti_bot")
        self.assertIn("非中文", res_blk["bing"]["message"])
        self.assertEqual(res_blk["summary"]["anti_bot"], 2)

        # P2-6: 必应 302 降级重定向至明文 http://cn.bing.com 时禁止跟随外发 Cookie
        bing_calls = []

        def _fake_downgrade(url, method="get", **kwargs):
            if "so.com" in url:
                return _FakeResp(200, text=so_html_ok)
            bing_calls.append(url)
            return _FakeResp(302, headers={"Location": "http://cn.bing.com/search?q=downgrade"})

        with patch.object(probe_svc.utils, "http_req", side_effect=_fake_downgrade):
            res_dg = probe_svc.probe_search_engines(so_search_cookie="", bing_search_cookie="bing_ck=secret_cookie_123")
        self.assertEqual(res_dg["bing"]["status"], "anti_bot")
        self.assertEqual(len(bing_calls), 1)

        # P2-6: 必应 302 返回畸形 Location (非法 IPv6) 时安全降级为 anti_bot 而非抛 ValueError
        def _fake_bad_loc(url, method="get", **kwargs):
            if "so.com" in url:
                return _FakeResp(200, text=so_html_ok)
            return _FakeResp(302, headers={"Location": "https://[::1"})

        with patch.object(probe_svc.utils, "http_req", side_effect=_fake_bad_loc):
            res_bad_loc = probe_svc.probe_search_engines(so_search_cookie="", bing_search_cookie="bing_ck=secret")
        self.assertEqual(res_bad_loc["bing"]["status"], "anti_bot")

        # 网络异常时脱敏 Cookie
        secret_cookie = "SECRET_SESSION_TOKEN_ABCDEF123456"
        with patch.object(probe_svc.utils, "http_req", side_effect=RuntimeError(f"proxy error with {secret_cookie}")):
            res_err = probe_svc.probe_search_engines(so_search_cookie=secret_cookie, bing_search_cookie="")
        self.assertEqual(res_err["so"]["status"], "unreachable")
        self.assertNotIn(secret_cookie, res_err["so"]["message"])

    def test_system_config_probe_routes_contract(self):
        from flask import Flask
        from app.routes.system_config import TestQueryPlugin, TestSearchEngines

        flask_app = Flask(__name__)

        # TestSearchEngines: 显式传空串不回退；省略字段才回退
        se_res = TestSearchEngines()
        with flask_app.test_request_context(
            "/api/system_config/test_search_engines",
            method="POST",
            json={"so_search_cookie": "", "bing_search_cookie": "draft_bing_ck"},
        ), patch(
            "app.services.intel_probe_service.probe_search_engines",
            return_value={"so": {"ok": True, "status": "ok_anonymous"}, "bing": {"ok": True, "status": "ok"}, "summary": {"ok": 2}},
        ) as mock_se:
            resp = TestSearchEngines.post.__wrapped__(se_res)
        mock_se.assert_called_once_with(so_search_cookie="", bing_search_cookie="draft_bing_ck")
        self.assertEqual(resp["code"], 200)

        # TestQueryPlugin: 缺 plugin 返回 400
        qp_res = TestQueryPlugin()
        with flask_app.test_request_context(
            "/api/system_config/test_query_plugin",
            method="POST",
            json={},
        ):
            resp_bad, status_code = TestQueryPlugin.post.__wrapped__(qp_res)
        self.assertEqual(status_code, 400)
        self.assertEqual(resp_bad["code"], 400)

        # TestQueryPlugin: 正常转发草稿参数
        with flask_app.test_request_context(
            "/api/system_config/test_query_plugin",
            method="POST",
            json={"plugin": "fofa", "config": {"enable": True}, "fofa_url": "https://fofa.example", "fofa_key": "draft_key"},
        ), patch(
            "app.services.intel_probe_service.probe_query_plugin",
            return_value={"plugin": "fofa", "ok": True, "status": "ok", "message": "FOFA 账号鉴权正常"},
        ) as mock_qp:
            resp_ok = TestQueryPlugin.post.__wrapped__(qp_res)
        mock_qp.assert_called_once_with(
            "fofa",
            {"enable": True},
            fofa_url="https://fofa.example",
            fofa_key="draft_key",
        )
        self.assertEqual(resp_ok["code"], 200)
        self.assertTrue(resp_ok["data"]["ok"])


if __name__ == "__main__":
    unittest.main()
