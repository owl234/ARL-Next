import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app import config as config_mod
from app.config import Config

# 测试环境无本地 MongoDB，导入期临时屏蔽远程配置拉取以避免超时
with patch.object(config_mod, "get_system_config_value", side_effect=lambda key, default: default):
    from app import services, utils
    from app.helpers.task import get_ip_domain_list
    from app.services.altDNS import AltDNS
    from app.services.massdns import mass_dns
    from app.tasks.domain import DomainBrute, DomainTask
    from app.utils import blacklist as bl
    from app.utils import domain as domain_mod


class DomainAndFuzzValidatorBoundaryTests(unittest.TestCase):
    def test_is_valid_domain_rejects_fuzz_urls_trailing_dots_and_invalid_chars(self):
        valid_cases = [
            "example.com",
            "www.example.com",
            "a.b.example.co.uk",
            "api-v1.sub-02.example.org",
            "123.example.com",
            "xn--80aqc2a.xn--p1ai",
        ]
        for dom in valid_cases:
            with self.subTest(valid=dom):
                self.assertTrue(domain_mod.is_valid_domain(dom))
                self.assertFalse(domain_mod.is_valid_fuzz_domain(dom))

        invalid_cases = [
            "",
            "localhost",
            "com.cn",
            "gov.cn",
            "edu.cn",
            "www.example.com.",
            "gov.cn.",
            "www.gov.cn.",
            ".example.com",
            "a..example.com",
            "a.gov.cn/",
            "www.example.com/path",
            "www.example.com?x=1",
            "www.example.com#frag",
            "http://www.example.com",
            "www.example.com:80",
            "_dmarc.example.com",
            "-bad.example.com",
            "bad-.example.com",
            "{fuzz}.example.com",
            "a-{fuzz}.example.com",
            "{fuzz}.com",
            "{fuzz}.co.uk",
            "www.example.com ",
            "192.0.2.1",
        ]
        for dom in invalid_cases:
            with self.subTest(invalid=dom):
                self.assertFalse(domain_mod.is_valid_domain(dom))

    def test_is_valid_fuzz_domain_and_parent_extraction(self):
        valid_fuzz = [
            ("{fuzz}.example.com", "example.com"),
            ("a-{fuzz}.example.com", "example.com"),
            ("{fuzz}-api.example.com", "example.com"),
            ("sub.{fuzz}.example.com", "example.com"),
            ("{fuzz}.sub.example.com", "sub.example.com"),
            ("{fuzz}.{fuzz}.sub.example.com", "sub.example.com"),
        ]
        for dom, expected_parent in valid_fuzz:
            with self.subTest(fuzz=dom):
                self.assertFalse(domain_mod.is_valid_domain(dom))
                self.assertTrue(domain_mod.is_valid_fuzz_domain(dom))
                self.assertEqual(domain_mod.extract_fuzz_parent_domain(dom), expected_parent)

        invalid_fuzz = [
            "example.com",
            "{fuzz}.com",
            "a-{fuzz}.com",
            "{fuzz}.co.uk",
            "{fuzz}.gov.cn",
            "_{fuzz}.example.com",
            "a_{fuzz}.example.com",
            "http://{fuzz}.example.com",
            "{fuzz}.example.com/path",
            "{fuzz}.example.com.",
            "-{fuzz}.example.com",
            "{fuzz}-.example.com",
            "{fuzz}{other}.example.com",
            "{fuzz}..example.com",
            "a!{fuzz}.example.com",
        ]
        for dom in invalid_fuzz:
            with self.subTest(invalid_fuzz=dom):
                self.assertFalse(domain_mod.is_valid_fuzz_domain(dom))

    def test_is_forbidden_domain_normalizes_trailing_dot_case_and_url_parts(self):
        with patch("app.utils.security_policy.get_security_policy", return_value=([], ["gov.cn", "Forbidden.Example.Com."])):
            for blocked in (
                "gov.cn",
                "gov.cn.",
                "www.gov.cn",
                "www.gov.cn.",
                "WWW.GOV.CN...",
                "a.gov.cn/",
                "http://a.gov.cn:8080/path",
                "{fuzz}.sub.gov.cn.",
                "forbidden.example.com",
                "api.forbidden.example.com.",
            ):
                with self.subTest(blocked=blocked):
                    self.assertTrue(domain_mod.is_forbidden_domain(blocked))

            for allowed in ("mygov.cn", "gov.cn.example.com", "allowed.example.com"):
                with self.subTest(allowed=allowed):
                    self.assertFalse(domain_mod.is_forbidden_domain(allowed))


class TaskCreationBlacklistAndForbiddenTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.domain_file = os.path.join(self.tmpdir.name, "blackdomain.txt")
        self.hexie_file = os.path.join(self.tmpdir.name, "blackhexie.txt")

        with open(self.domain_file, "w", encoding="utf-8") as f:
            f.write(
                "\n".join([
                    "# 域名黑名单规则",
                    "blocked.example.com",
                    "*.wild.example.com",
                    "test-*.pat.example.com",
                    "x-?.single.example.com",
                    "only.partial.example.com",
                ]) + "\n"
            )
        with open(self.hexie_file, "w", encoding="utf-8") as f:
            f.write("vpn\nfuzz\nk7\n")

        self.orig_domain_path = Config.black_domain_path
        self.orig_hexie_path = Config.black_hexie_path
        Config.black_domain_path = self.domain_file
        Config.black_hexie_path = self.hexie_file
        domain_mod.blackdomain_list = None
        domain_mod.blackhexie_list = None
        bl.clear_blacklist_cache()
        self.addCleanup(self._restore)

        self.policy_patch = patch(
            "app.utils.security_policy.get_security_policy",
            return_value=([], ["gov.cn", "forbidden.example.com"]),
        )
        self.policy_patch.start()
        self.addCleanup(self.policy_patch.stop)

    def _restore(self):
        Config.black_domain_path = self.orig_domain_path
        Config.black_hexie_path = self.orig_hexie_path
        domain_mod.blackdomain_list = None
        domain_mod.blackhexie_list = None
        bl.clear_blacklist_cache()

    def test_blacklisted_normal_and_fuzz_targets_rejected(self):
        rejected_blacklist = [
            "blocked.example.com",
            "www.blocked.example.com",
            "{fuzz}.blocked.example.com",
            "a-{fuzz}.blocked.example.com",
            "sub.{fuzz}.blocked.example.com",
            "{fuzz}.sub.blocked.example.com",
            # 通配子域规则 *.wild.example.com：所有 fuzz 展开结果均命中，创建即拒
            "a.wild.example.com",
            "{fuzz}.wild.example.com",
            "a-{fuzz}.wild.example.com",
            "sub.{fuzz}.wild.example.com",
            "{fuzz}.sub.wild.example.com",
            # 前缀通配规则 test-*.pat.example.com：固定 test- 前缀的 fuzz 必然全命中
            "test-{fuzz}.pat.example.com",
            # blackhexie.txt 固定子域位敏感词
            "vpn.{fuzz}.allowed.example.com",
            "{fuzz}.vpn.allowed.example.com",
            # 精确子域父级 fuzz
            "{fuzz}.only.partial.example.com",
        ]
        for target in rejected_blacklist:
            with self.subTest(target=target):
                with self.assertRaises(Exception) as ctx:
                    get_ip_domain_list(target)
                self.assertIn("系统黑名单", str(ctx.exception))

    def test_forbidden_and_malformed_targets_rejected(self):
        rejected_forbidden = [
            "gov.cn",
            "gov.cn.",
            "www.gov.cn",
            "www.gov.cn.",
            "a.gov.cn/",
            "{fuzz}.gov.cn",
            "{fuzz}.sub.gov.cn",
            "{fuzz}.sub.gov.cn.",
            "forbidden.example.com",
            "forbidden.example.com.",
            "{fuzz}.forbidden.example.com",
        ]
        for target in rejected_forbidden:
            with self.subTest(forbidden=target):
                with self.assertRaises(Exception) as ctx:
                    get_ip_domain_list(target)
                self.assertIn("禁止域名", str(ctx.exception))

        rejected_invalid = [
            "_{fuzz}.blocked.example.com",
            "a_{fuzz}.blocked.example.com",
            "http://{fuzz}.blocked.example.com",
            "{fuzz}.com",
            "a-{fuzz}.com",
            "{fuzz}.co.uk",
            "{fuzz}.allowed.example.com.",
            "www.allowed.example.com.",
            "www.allowed.example.com/path",
        ]
        for target in rejected_invalid:
            with self.subTest(invalid=target):
                with self.assertRaises(Exception) as ctx:
                    get_ip_domain_list(target)
                self.assertIn("无效的目标", str(ctx.exception))

    def test_allowed_and_partial_rule_targets_accepted_without_false_positive(self):
        # 即使 blackhexie.txt 同时包含 "fuzz" 和探针 A 的片段 "k7"，双互不相交探针也不误杀正常 fuzz 目标
        allowed_targets = [
            "allowed.example.com",
            "sub.allowed.example.com",
            "{fuzz}.allowed.example.com",
            "api-{fuzz}.allowed.example.com",
            "sub.{fuzz}.allowed.example.com",
            "wild.example.com",          # *.wild.example.com 不含裸域
            "{fuzz}.pat.example.com",    # test-*.pat.example.com 仅部分命中，发包前逐条过滤
            "prod-{fuzz}.pat.example.com",
            "x-{fuzz}.single.example.com",  # x-? 仅命中单字符，放行创建由发包前过滤
            "{fuzz}.partial.example.com",   # only.partial.example.com 仅命中单个子域
        ]
        for target in allowed_targets:
            with self.subTest(allowed=target):
                ips, domains = get_ip_domain_list(target)
                self.assertEqual(ips, set())
                self.assertEqual(domains, {target})

    def test_hot_reload_blackdomain_blocks_fuzz_immediately(self):
        _, domains = get_ip_domain_list("{fuzz}.dynamic.example.com")
        self.assertEqual(domains, {"{fuzz}.dynamic.example.com"})

        tmp_file = self.domain_file + ".new"
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write("dynamic.example.com\n")
        os.replace(tmp_file, self.domain_file)

        with self.assertRaises(Exception) as ctx:
            get_ip_domain_list("{fuzz}.dynamic.example.com")
        self.assertIn("系统黑名单", str(ctx.exception))


class PreMassDNSAndDomainTaskFilteringTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.domain_file = os.path.join(self.tmpdir.name, "blackdomain.txt")
        self.hexie_file = os.path.join(self.tmpdir.name, "blackhexie.txt")

        with open(self.domain_file, "w", encoding="utf-8") as f:
            f.write(
                "\n".join([
                    "blocked.example.com",
                    "*.wild.example.com",
                    "test-*.pat.example.com",
                    "secret.allowed.example.com",
                ]) + "\n"
            )
        with open(self.hexie_file, "w", encoding="utf-8") as f:
            f.write("vpn\n")

        self.orig_domain_path = Config.black_domain_path
        self.orig_hexie_path = Config.black_hexie_path
        self.orig_tmp_path = Config.TMP_PATH
        Config.black_domain_path = self.domain_file
        Config.black_hexie_path = self.hexie_file
        Config.TMP_PATH = self.tmpdir.name
        domain_mod.blackdomain_list = None
        domain_mod.blackhexie_list = None
        bl.clear_blacklist_cache()
        self.addCleanup(self._restore)

        self.cfg_patch = patch.object(
            config_mod,
            "get_system_config_value",
            side_effect=lambda key, default: default,
        )
        self.cfg_patch.start()
        self.addCleanup(self.cfg_patch.stop)

        self.policy_patch = patch(
            "app.utils.security_policy.get_security_policy",
            return_value=([], ["gov.cn"]),
        )
        self.policy_patch.start()
        self.addCleanup(self.policy_patch.stop)

    def _restore(self):
        Config.black_domain_path = self.orig_domain_path
        Config.black_hexie_path = self.orig_hexie_path
        Config.TMP_PATH = self.orig_tmp_path
        domain_mod.blackdomain_list = None
        domain_mod.blackhexie_list = None
        bl.clear_blacklist_cache()

    def test_mass_dns_filters_blacklisted_and_hexie_candidates_before_running_binary(self):
        written_lines = []

        def fake_exec_system(command, timeout=None):
            gen_path = command[-2]
            out_arg = [arg for arg in command if arg.startswith("-w ")][0]
            out_path = out_arg[3:]
            with open(gen_path, "r", encoding="utf-8") as f:
                written_lines.extend(line.strip() for line in f if line.strip())
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("api.pat.example.com. A 192.0.2.10\n")
            return MagicMock(returncode=0)

        with patch("app.services.massdns.acquire_packet_slot"), \
             patch.object(utils, "exec_system", side_effect=fake_exec_system) as mock_exec:
            result = mass_dns(
                "{fuzz}.pat.example.com",
                ["test-1", "test-2", "vpn", "api", "app"],
            )

        self.assertEqual(mock_exec.call_count, 1)
        self.assertEqual(written_lines, ["api.pat.example.com", "app.pat.example.com"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["domain"], "api.pat.example.com")

    def test_mass_dns_skips_wildcard_blacklisted_subdomains_but_keeps_allowed_apex(self):
        written_lines = []

        def fake_exec_system(command, timeout=None):
            gen_path = command[-2]
            out_arg = [arg for arg in command if arg.startswith("-w ")][0]
            out_path = out_arg[3:]
            with open(gen_path, "r", encoding="utf-8") as f:
                written_lines.extend(line.strip() for line in f if line.strip())
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("wild.example.com. A 192.0.2.20\n")
            return MagicMock(returncode=0)

        with patch("app.services.massdns.acquire_packet_slot"), \
             patch.object(utils, "exec_system", side_effect=fake_exec_system) as mock_exec:
            result = mass_dns("wild.example.com", ["www", "api", "admin"])

        self.assertEqual(mock_exec.call_count, 1)
        self.assertEqual(written_lines, ["wild.example.com"])
        self.assertEqual(result[0]["domain"], "wild.example.com")

    def test_mass_dns_skips_binary_when_all_candidates_blacklisted_or_forbidden(self):
        for target in ("{fuzz}.blocked.example.com", "{fuzz}.sub.gov.cn"):
            with self.subTest(target=target):
                with patch("app.services.massdns.acquire_packet_slot") as mock_slot, \
                     patch.object(utils, "exec_system") as mock_exec:
                    result = mass_dns(target, ["www", "api", "admin"])
                self.assertEqual(result, [])
                mock_exec.assert_not_called()
                mock_slot.assert_not_called()

    def test_alt_dns_filters_blacklisted_permutations_before_massdns(self):
        written_lines = []

        def fake_exec_system(command, timeout=None):
            gen_path = command[-2]
            out_arg = [arg for arg in command if arg.startswith("-w ")][0]
            out_path = out_arg[3:]
            with open(gen_path, "r", encoding="utf-8") as f:
                written_lines.extend(line.strip() for line in f if line.strip())
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("")
            return MagicMock(returncode=0)

        with patch("app.services.massdns.acquire_packet_slot"), \
             patch.object(utils, "exec_system", side_effect=fake_exec_system):
            alt = AltDNS(["api.pat.example.com"], "pat.example.com", words=["test", "vpn", "dev"])
            alt.run()

        self.assertTrue(written_lines)
        self.assertFalse(any(d.startswith("test-") and d.endswith(".pat.example.com") for d in written_lines))
        self.assertFalse(any("vpn" in d for d in written_lines))

    def test_not_found_domain_ips_substitutes_fuzz_and_skips_blacklisted_probes(self):
        task_allowed = DomainTask(base_domain="{fuzz}.allowed.example.com", task_id="t1", options={})
        with patch.object(utils, "get_ip", return_value=[]) as mock_get_ip:
            ips = task_allowed.not_found_domain_ips
        self.assertEqual(ips, [])
        self.assertEqual(mock_get_ip.call_count, 2)
        for call in mock_get_ip.call_args_list:
            probed = call.args[0]
            self.assertNotIn("{fuzz}", probed)
            self.assertTrue(probed.endswith(".allowed.example.com"))

        for blocked_base in ("wild.example.com", "{fuzz}.blocked.example.com", "sub.gov.cn"):
            with self.subTest(base_domain=blocked_base):
                task_blocked = DomainTask(base_domain=blocked_base, task_id="t2", options={})
                with patch.object(utils, "get_ip") as mock_get_ip:
                    self.assertEqual(task_blocked.not_found_domain_ips, [])
                mock_get_ip.assert_not_called()

    def test_domain_fetch_without_brute_skips_fuzz_and_blacklisted_single_lookup(self):
        for target in ("{fuzz}.allowed.example.com", "blocked.example.com", "www.gov.cn"):
            with self.subTest(target=target):
                task = DomainTask(base_domain=target, task_id="t3", options={"domain_brute": False})
                with patch.object(task, "build_single_domain_info") as mock_single:
                    task.domain_fetch()
                mock_single.assert_not_called()

    def test_domain_brute_resolver_filters_both_blacklisted_and_forbidden_domains(self):
        brute = DomainBrute("allowed.example.com")
        brute.brute_out = [
            {"domain": "secret.allowed.example.com", "type": "A", "record": "192.0.2.1"},
            {"domain": "a.gov.cn", "type": "A", "record": "192.0.2.2"},
            {"domain": "cname-to-forbid.allowed.example.com", "type": "CNAME", "record": "x.gov.cn"},
            {"domain": "ok.allowed.example.com", "type": "A", "record": "192.0.2.3"},
        ]
        captured = []

        def fake_resolver(domains, pre_resolved=None):
            captured.extend(domains)
            return {d: ["192.0.2.3"] for d in domains}

        with patch.object(services, "resolver_domain", side_effect=fake_resolver):
            brute._resolver()

        self.assertNotIn("secret.allowed.example.com", captured)
        self.assertNotIn("a.gov.cn", captured)
        self.assertNotIn("x.gov.cn", captured)
        self.assertIn("ok.allowed.example.com", captured)


if __name__ == "__main__":
    unittest.main()
