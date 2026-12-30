from app import services
from app.modules import ScanPortType, get_scan_ports, TaskStatus
from app.services import fetchCert, run_risk_cruising, run_sniffer
from app.services.portScan import normalize_host_discovery_mode
from app import utils
from app.services.commonTask import CommonTask, BaseUpdateTask, WebSiteFetch, TaskHeartbeat


logger = utils.get_logger()


def ssl_cert(ip_info_list):
    try:
        targets = []
        for ip_info in ip_info_list:
            for port_info in ip_info["port_info"]:
                if port_info["port_id"] == 80:
                    continue
                targets.append("{}:{}".format(ip_info["ip"], port_info["port_id"]))

        f = fetchCert.SSLCert(targets)
        return f.run()
    except Exception as e:
        logger.exception(e)

    return {}


class IPTask(CommonTask):
    def __init__(self, ip_target=None, task_id=None, options=None):
        super().__init__(task_id=task_id)

        self.ip_target = ip_target
        self.task_id = task_id
        self.options = options
        self.ip_info_list = []
        self.ip_set = set()
        self.site_list = []
        self.cert_map = {}
        self.service_info_list = []
        self.npoc_service_target_set = set()
        # 用来区分是正常任务还是监控任务
        self.task_tag = "task"

        self.scope_id = None
        self.task_name = None
        self.asset_ip_port_set = set()
        self.asset_ip_info_map = dict()
        self.base_update_task = BaseUpdateTask(self.task_id)

    def set_asset_ip(self):
        """
        用来获取Asset_IP 中的信息，仅仅在监控阶段使用
        """
        raise NotImplementedError()

    def async_ip_info(self):
        """
        用来同步发现的 ip 中的信息（包括新添加端口），仅仅在IP 任务 监控阶段使用
        """
        raise NotImplementedError()

    def port_scan(self):
        option_scan_port_type = self.options.get("port_scan_type", "top100")
        
        if option_scan_port_type == "custom" and self.options.get("port_custom"):
            actual_ports = self.options.get("port_custom")
        else:
            actual_ports = get_scan_ports(option_scan_port_type)

        scan_port_option = {
            "ports": actual_ports,
            "service_detect": self.options.get("service_detection", False),
            "os_detect": self.options.get("os_detection", False),
            "port_parallelism": self.options.get("port_parallelism", 32),  # 探测报文并行度
            "port_min_rate": self.options.get("port_min_rate", 64),  # 最少发包速率
            "custom_host_timeout": None,  # 主机超时时间(s)
            "exclude_ports": self.options.get("exclude_ports", None), # 排除端口
            "host_discovery_mode": normalize_host_discovery_mode(
                self.options.get("host_discovery_mode"), strict=False
            ),
        }
        # 只有当设置为自定义时才会去设置超时时间
        if self.options.get("host_timeout_type") == "custom":
            scan_port_option["custom_host_timeout"] = self.options.get("host_timeout", 60 * 15)

        targets = self.ip_target.split()
        ip_port_result = services.port_scan(targets, **scan_port_option)
        self.ip_info_list.extend(ip_port_result)

        if self.task_tag == 'monitor':
            self.set_asset_ip()

        for ip_info in ip_port_result:
            curr_ip = ip_info["ip"]
            self.ip_set.add(curr_ip)
            if not utils.not_in_black_ips(curr_ip):
                continue

            ip_info["task_id"] = self.task_id
            ip_info["ip_type"] = utils.get_ip_type(curr_ip)
            ip_info["geo_asn"] = {}
            ip_info["geo_city"] = {}

            if ip_info["ip_type"] == "PUBLIC":
                ip_info["geo_asn"] = utils.get_ip_asn(curr_ip)
                ip_info["geo_city"] = utils.get_ip_city(curr_ip)

            cdn_name = utils.get_cdn_name_by_ip(curr_ip)
            ip_info["cdn_name"] = cdn_name
            ip_info["is_cdn"] = bool(cdn_name)
            ip_info["asn_info"] = ip_info["geo_asn"]
            ip_info["as_organization"] = ip_info["geo_asn"].get("organization", "") if isinstance(ip_info["geo_asn"], dict) else ""
            ip_info["asn"] = ip_info["geo_asn"].get("number", "") if isinstance(ip_info["geo_asn"], dict) else ""
            ip_info["c_segment"] = ".".join(curr_ip.split(".")[:3]) + ".0/24" if "." in curr_ip else ""

            # 仅仅资产发现任务将IP全部存储起来
            if self.task_tag == 'task':
                utils.safe_insert_asset('ip', ['task_id', 'ip'], ip_info)

        # 监控任务同步IP信息
        if self.task_tag == 'monitor':
            self.async_ip_info()

    def find_site(self):
        url_temp_list = []
        for ip_info in self.ip_info_list:
            for port_info in ip_info["port_info"]:
                curr_ip = ip_info.get("ip") if isinstance(ip_info, dict) else getattr(ip_info, "ip", None)
                if not curr_ip:
                    continue

                raw_ip = str(curr_ip).strip("[] \t\r\n")
                if not raw_ip:
                    continue

                port_id = port_info.get("port_id") if isinstance(port_info, dict) else getattr(port_info, "port_id", None)
                if port_id is None:
                    continue

                try:
                    port_int = int(port_id)
                except (ValueError, TypeError):
                    port_int = None

                is_80 = (port_int == 80) or (str(port_id) == "80")
                is_443 = (port_int == 443) or (str(port_id) == "443")

                ip_host = f"[{raw_ip}]" if ":" in raw_ip else raw_ip

                if is_80:
                    url_temp = "http://{}".format(ip_host)
                    url_temp_list.append(url_temp)
                    continue

                if is_443:
                    url_temp = "https://{}".format(ip_host)
                    url_temp_list.append(url_temp)
                    continue

                url_temp1 = "http://{}:{}".format(ip_host, port_id)
                url_temp2 = "https://{}:{}".format(ip_host, port_id)
                url_temp_list.append(url_temp1)
                url_temp_list.append(url_temp2)

        check_map = services.check_http(url_temp_list)

        # 去除https和http相同的
        alive_site = []
        for x in check_map:
            if x.startswith("https://"):
                alive_site.append(x)

            elif x.startswith("http://"):
                x_temp = "https://" + x[7:]
                if x_temp not in check_map:
                    alive_site.append(x)

        self.site_list.extend(alive_site)

    def ssl_cert(self):
        if self.options.get("port_scan"):
            self.cert_map = ssl_cert(self.ip_info_list)
        else:
            self.cert_map = ssl_cert(self.ip_set)

        all_certs = []
        for target in self.cert_map:
            if ":" not in target:
                continue
            ip = target.split(":")[0]
            port = int(target.split(":")[1])
            cert_data = self.cert_map[target]
            item = {
                "ip": ip,
                "port": port,
                "cert": cert_data,
                "task_id": self.task_id,
            }
            item["cert"]["md5"] = cert_data.get("fingerprint", {}).get("md5")
            all_certs.append(item)
        if all_certs:
            utils.safe_insert_asset_many('cert', ['task_id', 'ip', 'port'], all_certs)

    def save_service_info(self):
        from app.services.service_fusion import build_service_endpoint_doc
        self.service_info_list = []
        seen_endpoints = set()
        now_dt = utils.curr_date_obj()
        for _data in self.ip_info_list:
            ip_val = _data.get("ip")
            port_info_list = _data.get("port_info") or []
            if not ip_val:
                continue
            for _info in port_info_list:
                if _info.get("service_name") and _info.get("port_id") is not None:
                    ep_doc = build_service_endpoint_doc(
                        owner_field="task_id",
                        owner_id=self.task_id,
                        ip=ip_val,
                        port_id=_info.get("port_id"),
                        service_name=_info.get("service_name"),
                        product=_info.get("product") or "",
                        version=_info.get("version") or "",
                        sources=["nmap"],
                        save_date=now_dt,
                    )
                    ep_key = (ep_doc["ip"], ep_doc["port_id"])
                    if ep_key in seen_endpoints:
                        continue
                    seen_endpoints.add(ep_key)
                    self.service_info_list.append(ep_doc)
        if self.service_info_list:
            utils.safe_insert_asset_many('service', ['task_id', 'ip', 'port_id'], self.service_info_list)

    def npoc_service_detection(self):
        from app.services.service_fusion import sync_npoc_items_to_service_and_ip
        targets = []
        for ip_info in self.ip_info_list:
            for port_info in ip_info["port_info"]:
                skip_port_list = [80, 443, 843]
                if port_info["port_id"] in skip_port_list:
                    continue

                targets.append("{}:{}".format(ip_info["ip"], port_info["port_id"]))

        result = run_sniffer(targets)
        now_dt = utils.curr_date_obj()
        for item in result:
            self.npoc_service_target_set.add(item["target"])
            item["task_id"] = self.task_id
            item["save_date"] = now_dt
        if result:
            utils.safe_insert_asset_many('npoc_service', ['task_id', 'target'], result)
            sync_npoc_items_to_service_and_ip(self.task_id, result)

    def brute_config(self):
        plugins = []
        brute_config = self.options.get("brute_config")
        for x in brute_config:
            if not x.get("enable"):
                continue
            plugins.append(x["plugin_name"])

        if not plugins:
            return
        targets = self.site_list.copy()
        targets += list(self.npoc_service_target_set)
        result = run_risk_cruising(targets=targets, plugins=plugins)
        if result:
            now_dt = utils.curr_date_obj()
            for item in result:
                item["task_id"] = self.task_id
                item["save_date"] = now_dt
            utils.safe_insert_asset_many('vuln', ['task_id', 'target', 'plugin_name'], result)

    def run(self):
        with TaskHeartbeat(self.task_id, interval=60):
            self._run_phases()

    def _run_phases(self):
        base_update = self.base_update_task
        base_update.update_task_field("start_time", utils.curr_date())
        
        '''***端口扫描开始***'''
        if self.options.get("port_scan"):
            with self.safe_phase("port_scan", base_update, critical=True):
                self.port_scan()

        # 存储服务信息
        if self.options.get("service_detection"):
            with self.safe_phase("service_detection", base_update):
                self.save_service_info()

        '''***证书获取开始***'''
        if self.options.get("ssl_cert"):
            with self.safe_phase("ssl_cert", base_update):
                self.ssl_cert()

        with self.safe_phase("find_site", base_update, critical=True):
            self.find_site()
            self.merge_seed_sites(self.ip_target.split())

        # 站点基础信息获取 (已剔除高危漏扫，纯净 Recon)
        web_site_fetch = WebSiteFetch(task_id=self.task_id,
                                      sites=self.site_list,
                                      options=self.options)
        with self.safe_phase("web_site_fetch", base_update):
            web_site_fetch.run()

        """服务识别（python）实现"""
        if self.options.get("npoc_service_detection"):
            with self.safe_phase("npoc_service_detection", base_update):
                self.npoc_service_detection()

        """ *** npoc 调用 """
        if self.options.get("poc_config"):
            with self.safe_phase("poc_run", base_update):
                web_site_fetch.risk_cruising(self.npoc_service_target_set)

        """ *** 对站点进行文件目录爆破 """
        if self.options.get("file_leak"):
            with self.safe_phase("file_leak", base_update):
                web_site_fetch.run_func("file_leak", web_site_fetch.file_leak)

        """弱口令爆破服务"""
        if self.options.get("brute_config"):
            with self.safe_phase("weak_brute", base_update):
                self.brute_config()

        # nuclei_scan 放在最后执行，防止高并发扫描把目标打挂或者触发IP封禁
        if self.options.get("nuclei_scan"):
            ip_network_targets = []
            for ip_info in self.ip_info_list:
                raw_ip = str((ip_info.get("ip") if isinstance(ip_info, dict) else getattr(ip_info, "ip", "")) or "").strip("[] ")
                if not raw_ip:
                    continue
                ip_host = f"[{raw_ip}]" if ":" in raw_ip else raw_ip
                port_list = (ip_info.get("port_info") if isinstance(ip_info, dict) else getattr(ip_info, "port_info_list", [])) or []
                for port_info in port_list:
                    port_id = port_info.get("port_id") if isinstance(port_info, dict) else getattr(port_info, "port_id", None)
                    if port_id is not None and str(port_id).strip():
                        ip_network_targets.append(f"{ip_host}:{port_id}")
            with self.safe_phase("nuclei_scan", base_update):
                web_site_fetch.run_func(
                    "nuclei_scan",
                    lambda: web_site_fetch.nuclei_scan(extra_targets={"network": ip_network_targets}),
                )

        # 执行统计和同步操作
        with self.safe_phase("task_stats", base_update):
            self.insert_finger_stat()
            self.insert_cip_stat()
            self.insert_task_stat()

            # 如果有关联的资产组就进行同步
            if self.task_tag == "task":
                self.sync_asset(push_flag=False)

        base_update.update_task_field("status", TaskStatus.DONE)
        base_update.update_task_field("end_time", utils.curr_date())
        if self.task_tag == "task":
            self.dispatch_completion_notifications()


def ip_task(ip_target, task_id, options):
    d = IPTask(ip_target=ip_target, task_id=task_id, options=options)
    try:
        d.run()
    except Exception as e:
        logger.exception(e)
        d.base_update_task.update_task_field("error_msg", str(e))
        d.base_update_task.update_task_field("end_reason", f"核心阶段异常中断: {str(e)[:120]}")
        d.base_update_task.update_task_field("status", TaskStatus.ERROR)
        d.base_update_task.update_task_field("end_time", utils.curr_date())
        from app.utils.task_statistics import flush_task_statistic_safely
        flush_task_statistic_safely(task_id, logger)
