from .ipInfo import PortInfo, IPInfo
from .baseInfo import BaseInfo
from .domainInfo import DomainInfo
from .wihRecord import WihRecord
from app.config import Config

import os

class ScanPortType:
    """
    [枚举：端口扫描策略]
    仅作为类型的字面量定义，实际端口数据通过 get_scan_ports 动态读取。
    """
    TOP100 = "top100"
    TOP1000 = "top1000"
    ALL = "all"
    CUSTOM = "custom"
    ALIVE = "alive"


def sanitize_ports(port_lines):
    """
    [端口清洗器 Port Sanitizer]
    过滤注释、非法字符，校验 1-65535 端口与端口范围，生成 Nmap 100% 兼容的端口参数。
    """
    import re
    valid_tokens = []
    seen = set()

    for line in port_lines:
        if not line:
            continue
        line_str = str(line).strip()
        if not line_str:
            continue
        # 剥离行内注释 (# 或 // 及后续内容)
        line_str = re.split(r'#|//', line_str, maxsplit=1)[0].strip()
        if not line_str:
            continue
        
        # 允许一行中包含逗号或空格分隔的多个端口
        tokens = re.split(r'[,，\s]+', line_str)
        for tok in tokens:
            tok = tok.strip()
            if not tok:
                continue
            
            # 支持单个端口 (如 80, 443)
            if tok.isdigit():
                port_num = int(tok)
                if 1 <= port_num <= 65535 and port_num not in seen:
                    seen.add(port_num)
                    valid_tokens.append(str(port_num))
            # 支持端口范围 (如 8000-8080)
            elif re.match(r'^\d+-\d+$', tok):
                parts = tok.split('-')
                start, end = int(parts[0]), int(parts[1])
                if 1 <= start <= end <= 65535:
                    range_key = f"{start}-{end}"
                    if range_key not in seen:
                        seen.add(range_key)
                        valid_tokens.append(range_key)
            # 支持协议后缀 (如 80/tcp -> 80)
            elif re.match(r'^\d+/tcp$', tok, re.I):
                port_num = int(tok.split('/')[0])
                if 1 <= port_num <= 65535 and port_num not in seen:
                    seen.add(port_num)
                    valid_tokens.append(str(port_num))

    return ",".join(valid_tokens)


DEFAULT_ALIVE_PORTS = (
    "21,22,25,80,443,1433,1521,2222,2375,3306,3389,"
    "5000-5004,5432,6379,6443,7001,8000,8001,8007-8011,"
    "8080-8091,8093,8099,8443,8888,9000,9090,9200,27017"
)


def get_alive_ports(max_ports: int = 60) -> str:
    """
    [动态读取存活探测端口配置]
    读取 app/dicts/port_alive.txt，调用 sanitize_ports() 进行清洗规范化。
    若文件不存在或内容清洗后为空，平滑回退到 DEFAULT_ALIVE_PORTS。
    若逗号分割后的端口数超过 max_ports，进行安全截断截取前 max_ports 个并记录 warning 日志。
    """
    from app.utils import get_logger
    logger = get_logger()

    from app.config import Config
    basedir = getattr(Config, 'basedir', None) or os.path.dirname(os.path.dirname(__file__))
    dicts_dir = os.path.join(basedir, 'dicts')
    path = os.path.join(dicts_dir, 'port_alive.txt')

    ports_str = ""
    if os.path.exists(path):
        try:
            raw_lines = []
            with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    raw_lines.append(line)
            ports_str = sanitize_ports(raw_lines)
            if not ports_str:
                logger.warning(f"Port dictionary '{path}' has no valid ports after sanitization, falling back to DEFAULT_ALIVE_PORTS.")
        except Exception as e:
            logger.error(f"Error reading alive port dict '{path}': {e}")
            ports_str = ""
    else:
        logger.warning(f"Alive port dictionary file not found at '{path}', falling back to DEFAULT_ALIVE_PORTS.")

    if not ports_str:
        ports_str = DEFAULT_ALIVE_PORTS

    tokens = [p for p in ports_str.split(',') if p]
    if max_ports and len(tokens) > max_ports:
        logger.warning(f"Alive probe ports count ({len(tokens)}) exceeds limit of {max_ports}, truncating to first {max_ports} ports.")
        tokens = tokens[:max_ports]
        return ",".join(tokens)

    return ports_str


def get_scan_ports(port_type):
    """
    [动态读取端口配置]
    根据 port_type 读取 app/dicts/ 下对应的 port_xxx.txt 文件，并将其转为清洗后的逗号分隔字符串。
    支持 ScanPortType 枚举、简写('top1000')、标准文件名('port_top1000.txt')或自定义上传字典。
    如果没有找到对应字典或字典内容为空，平滑回退到兜底配置。
    """
    from app.utils import get_safe_dict_path, get_logger
    from app.config import Config
    logger = get_logger()
    
    basedir = getattr(Config, 'basedir', None) or os.path.dirname(os.path.dirname(__file__))
    dicts_dir = os.path.join(basedir, 'dicts')
    
    alias_map = {
        "top100": "port_top100.txt",
        "port_top100": "port_top100.txt",
        "port_top100.txt": "port_top100.txt",
        "top1000": "port_top1000.txt",
        "port_top1000": "port_top1000.txt",
        "port_top1000.txt": "port_top1000.txt",
        "all": "port_all.txt",
        "port_all": "port_all.txt",
        "port_all.txt": "port_all.txt",
        "custom": "port_custom.txt",
        "port_custom": "port_custom.txt",
        "port_custom.txt": "port_custom.txt",
        "alive": "port_alive.txt",
        "port_alive": "port_alive.txt",
        "port_alive.txt": "port_alive.txt",
        "test": "port_top100.txt",  # 历史别名，兼容存量任务/策略与外部 API 调用
    }
    
    path = None
    if isinstance(port_type, str):
        cleaned_type = port_type.strip().lower()
        if cleaned_type in alias_map:
            target_filename = alias_map[cleaned_type]
            direct_path = os.path.join(dicts_dir, target_filename)
            if os.path.exists(direct_path):
                path = direct_path
        else:
            try:
                path = get_safe_dict_path(port_type)
            except Exception as e:
                logger.warning(f"Failed to locate custom port dict '{port_type}': {e}")
                path = None

    if not path or not os.path.exists(path):
        if isinstance(port_type, str) and port_type in alias_map:
            path = os.path.join(dicts_dir, alias_map[port_type])

    default_ports = {
        ScanPortType.TOP100: "80,443,8080",
        "port_top100.txt": "80,443,8080",
        ScanPortType.TOP1000: "80,443,8080,8443",
        "port_top1000.txt": "80,443,8080,8443",
        ScanPortType.ALL: "1-65535",
        "port_all.txt": "1-65535",
        ScanPortType.CUSTOM: "80,443",
        "port_custom.txt": "80,443",
        ScanPortType.ALIVE: DEFAULT_ALIVE_PORTS,
        "port_alive.txt": DEFAULT_ALIVE_PORTS,
    }

    if not path or not os.path.exists(path):
        logger.warning(f"Port dictionary file not found for '{port_type}', falling back to default Top 100 ports.")
        return default_ports.get(port_type, "80,443,8080")
        
    try:
        raw_lines = []
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                raw_lines.append(line)
                
        sanitized = sanitize_ports(raw_lines)
        if sanitized:
            return sanitized
        else:
            logger.warning(f"Port dictionary '{path}' has no valid ports after sanitization, falling back.")
    except Exception as e:
        logger.error(f"Error reading port dict '{path}': {e}")

    return default_ports.get(port_type, "80,443,8080")


class DomainDictType:
    """[枚举：字典类型] 域名爆破使用的字典规模"""
    BIG = Config.DOMAIN_DICT_2W


class CollectSource:
    """
    [第一性原理：数据溯源]
    记录资产数据是通过什么渠道收集到的。这不仅用于界面展示“发现来源”，
    更在权重判断、置信度分析时起关键作用（比如爆破发现的置信度可能高于某个老旧第三方API）。
    """
    DOMAIN_BRUTE = "domain_brute" # 子域名爆破获取
    TARGET = "target"             # 任务输入目标本身（未开启域名爆破时仅做 DNS 解析入库）
    BAIDU = "baidu"               # 百度搜索爬取
    ALTDNS = "alt_dns"            # 组合变种词爆破
    ARL = "arl"                   # 系统内部历史数据碰撞
    SITESPIDER = "site_spider"    # 爬虫在网页中发现的链接
    SEARCHENGINE = "search_engine"# 空间测绘引擎(FOFA, Quake等)
    MONITOR = "monitor"           # 计划监控任务自动发现


class TaskStatus:
    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    STOP = "stop"


class TaskScheduleStatus:
    DONE = "done"
    SCHEDULED = "scheduled"
    STOP = "stop"
    ERROR = "error"


class TaskTag:
    """任务标签"""

    """带资产发现的任务"""
    TASK = "task"

    """域名监控任务"""
    MONITOR = "monitor"

    """风险巡航任务"""
    RISK_CRUISING = "risk_cruising"


class TaskType:
    """
    [第一性原理：业务类型隔离]
    定义了后端引擎究竟在跑什么类型的任务。
    它决定了 Celery worker 拿到任务后，到底该走哪一条流水线 (Pipeline)。
    """
    IP = "ip"                           # IP任务流水线
    DOMAIN = "domain"                   # 域名任务流水线
    RISK_CRUISING = "risk_cruising"     # 站点风险巡航(PoC漏扫等)
    ASSET_SITE_UPDATE = "asset_site_update" # 更新资产库站点信息
    FOFA = "fofa"                       # 空间测绘查询任务
    ASSET_SITE_ADD = "asset_site_add"   # 手动录入资产站点
    ASSET_WIH_UPDATE = "asset_wih_update" # 更新资产Web信息搜集


class SiteAutoTag:
    ENTRY = "入口"
    INVALID = "无效"


class TaskSyncStatus:
    WAITING = "waiting"
    RUNNING = "running"
    ERROR = "error"
    DEFAULT = "default"


class ScopeValidationError(Exception):
    """范围校验类失败（资产组不存在 / 目标越界 / 目标为空）。

    与框架级异常（超时、WorkerLost、软超时）显式区分，供同步链路单独捕获并
    如实上报，避免把可控的校验失败误报为执行异常。
    """

    def __init__(self, message, reason="invalid", out_of_scope=None):
        super().__init__(message)
        # reason: invalid(资产组不存在或 ID 非法) / out_of_scope(目标越界) / empty(目标为空) / unsupported(任务类型不支持)
        self.reason = reason
        self.out_of_scope = list(out_of_scope) if out_of_scope else []


class SchedulerStatus:
    RUNNING = "running"
    STOP = "stop"


class AssetScopeType:
    DOMAIN = "domain"
    IP = "ip"


class PoCCategory:
    POC = "漏洞PoC"
    SNIFFER = "协议识别"
    SYSTEM_BRUTE = "服务弱口令"
    WEBB_RUTE = "应用弱口令"


class WebSiteFetchOption:
    # 针对WEB站点，可选功能选项
    SITE_CAPTURE = "site_capture"
    SEARCH_ENGINES = "search_engines"
    SITE_SPIDER = "site_spider"
    FILE_LEAK = "file_leak"
    POC_RUN = "poc_config"
    SITE_IDENTIFY = "site_identify"
    NUCLEI_SCAN = "nuclei_scan"  # nuclei 扫描
    Info_Hunter = "web_info_hunter"  # 对 JS 调用WebInfoHunter


class WebSiteFetchStatus:
    # 针对WEB站点任务可能的状态
    FETCH_SITE = "fetch_site"
    SITE_CAPTURE = "site_capture"
    SEARCH_ENGINES = "search_engines"
    SITE_SPIDER = "site_spider"
    FILE_LEAK = "file_leak"
    SITE_IDENTIFY = "site_identify"
    POC_RUN = "poc_run"
    NUCLEI_SCAN = "nuclei_scan"
    Info_Hunter = "web_info_hunter"  # 对 JS 调用WebInfoHunter


class CeleryRoutingKey:
    ASSET_TASK = "arltask"
    ASSET_TASK_HEAVY = "arltask_heavy"
    ASSET_TASK_LIGHT = "arltask_light"
    GITHUB_TASK = "arlgithub"


class CeleryAction:
    """
    [第一性原理：命令分发路由表 (Command Pattern)]
    这是连接 `helpers/task.py` (下发者) 和 `celerytask.py` (执行者) 的通信暗号。
    下发任务时，将特定的 Action 塞进消息队列；Worker 收到后，根据这个暗号
    去 action_map 里找对应的处理函数。
    如果你想给系统新增一种全新的任务类别，首先就得在这里注册它的“接头暗号”！
    """
    IP_TASK = "ip_task"                         # 暗号：跑常规IP任务
    DOMAIN_TASK = "domain_task"                 # 暗号：跑常规域名任务
    DOMAIN_EXEC_TASK = "domain_exec_task"       # 暗号：跑域名监测任务
    IP_EXEC_TASK = "ip_exec_task"               # 暗号：跑IP监测任务
    DOMAIN_TASK_SYNC_TASK = "domain_task_sync_task" # 暗号：同步已有任务资产
    RUN_RISK_CRUISING = "run_risk_cruising"     # 暗号：运行漏洞/风险巡航
    FOFA_TASK = "fofa_task"                     # 暗号：运行Fofa查询
    GITHUB_TASK_TASK = "github_task_task"       # 暗号：跑Github信息泄露搜索
    GITHUB_TASK_MONITOR = "github_task_monitor" # 暗号：跑Github监控
    ASSET_SITE_UPDATE = "asset_site_update"     # 暗号：执行资产站点更新
    ADD_ASSET_SITE_TASK = "add_asset_site_task" # 暗号：执行资产站点添加
    ASSET_WIH_UPDATE = "asset_wih_update"       # 暗号：执行资产WIH更新
    ONESHOT_DOMAIN_EXEC_TASK = "oneshot_domain_exec_task" # 暗号：一次性监控同步任务 (域名)
    ONESHOT_IP_EXEC_TASK = "oneshot_ip_exec_task" # 暗号：一次性监控同步任务 (IP)
    GITHUB_THREAT_CVE = "github_threat_cve"         # 暗号：跑GitHub CVE威胁情报雷达
    GITHUB_THREAT_TOOLS = "github_threat_tools"     # 暗号：跑GitHub安全工具更新雷达
    GITHUB_THREAT_HACKERS = "github_threat_hackers" # 暗号：跑GitHub黑客大牛动态雷达


error_map = {
    'CeleryIdNotFound': {
        "message": "没有找到Celery id",
        "code": 102,
    },
    'NotFoundTask': {
        "message": "没有找到任务",
        "code": 103,
    },
    "TaskIsRunning": {
        "message": "任务运行中",
        "code": 104,
    },
    "TaskIsDone": {
        "message": "任务已经完成",
        "code": 105,
    },
    "Success": {
        "message": "success",
        "code": 200,
    },
    "NotLogin": {
        "message": "未登录",
        "code": 401,
    },
    "NotFoundScopeID": {
        "message": "没有找到资产范围ID",
        "code": 601,
    },
    "NotFoundScope": {
        "message": "没有找到对应的资产范围",
        "code": 602,
    },
    "ExistScope": {
        "message": "已存在对应的资产范围",
        "code": 603,
    },
    "IntervalLessThan3600": {
        "message": "监控任务时间间隔不能小于6小时（21600s）",
        "code": 700,
    },
    "DomainNotFoundViaScope": {
        "message": "域名不在给定的资产范围中",
        "code": 701,
    },
    "DomainViaJob": {
        "message": "给定资产范围中的域名已经存在监控任务",
        "code": 699,
    },
    "DomainNotViaJob": {
        "message": "给定资产范围中的域名不存在监控任务",
        "code": 698,
    },
    "JobNotFound": {
        "message": "监控任务未找到",
        "code": 702,
    },
    "DomainInvalid": {
        "message": "域名无效",
        "code": 703,
    },
    "TargetInvalid": {
        "message": "任务目标无效",
        "code": 704,
    },
    "IPInBlackIps": {
        "message": "目标IP不允许下发",
        "code": 705,
    },
    "TaskTargetIsEmpty": {
        "message": "任务目标为空",
        "code": 706,
    },
    "TaskSyncDealing": {
        "message": "任务资产同步处理中",
        "code": 801,
    },
    "TaskTypeIsNotDomain": {
        "message": "不是域名发现任务",
        "code": 802,
    },
    "TaskTargetNotInScope": {
        "message": "任务目标不在资产组中",
        "code": 802,
    },
    "DomainInScope": {
        "message": "域名已经存在指定资产组中",
        "code": 803,
    },
    "URLInvalid": {
        "message": "URL无效",
        "code": 804,
    },
    "SiteURLNotDomain": {
        "message": "非域名类型URL",
        "code": 805,
    },
    "SiteInScope": {
        "message": "站点已在指定资产中",
        "code": 806,
    },
    "DomainNotFoundNotInScope": {
            "message": "没有发现可以添加的域名",
            "code": 807,
    },
    "SchedulerStatusNotRunning": {
        "message": "监控任务非运行状态",
        "code": 901,
    },
    "SchedulerStatusNotStop": {
        "message": "监控任务非停止状态",
        "code": 902,
    },
    "ResultSetIDNotFound": {
        "message": "结果集 ID 没有找到",
        "code": 1001,
    },
    "ResultSetIsEmpty": {
        "message": "结果集中目标为空",
        "code": 1002,
    },
    "PoCTargetIsEmpty": {
        "message": "PoC 任务目标为空",
        "code": 1003,
    },
    "QueryResultIsEmpty": {
        "message": "查询结果为空",
        "code": 1004,
    },
    "PolicyIDNotFound": {
        "message": "策略不存在",
        "code": 1100,
    },
    "RiskCruisingPoCConfigIsEmpty": {
        "message": "风险巡航任务选择的策略PoC配置字段不能为空",
        "code": 1101,
    },
    "BruteTaskBruteConfigIsEmpty": {
        "message": "弱口令任务选择的策略爆破配置字段不能为空",
        "code": 1102,
    },
    "PolicyDataIsEmpty": {
        "message": "策略数据为空",
        "code": 1103,
    },
    "FofaConnectError": {
        "message": "连接Fofa API异常",
        "code": 1201,
    },
    "FofaKeyError": {
        "message": "Fofa 认证信息错误",
        "code": 1202,
    },
    "FofaResultEmpty": {
        "message": "Fofa 查询结果为空",
        "code": 1203,
    },
    "SiteIdNotFound": {
        "message": "站点没有找到",
        "code": 1300,
    },
    "SiteTagIsExist": {
        "message": "站点标签已经存在",
        "code": 1301,
    },
    "SiteTagNotExist": {
        "message": "站点标签没有找到",
        "code": 1302,
    },
    "ScopeTypeIsNotIP": {
        "message": "资产组IP范围无效",
        "code": 1303,
    },
    "IsForbiddenDomain": {
        "message": "包含在禁止域名内",
        "code": 1401,
    },
    "RuleInvalid": {
        "message": "规则无效",
        "code": 1402,
    },
    "GithubKeywordEmpty": {
        "message": "关键字为空",
        "code": 1501,
    },
    "GithubKeywordInvalid": {
        "message": "关键字语法无效",
        "code": 1502,
    },
    "Error": {
        "message": "系统异常",
        "code": 500,
    },
    "CronError": {
        "message": "Cron 表达式错误",
        "code": 1502,
    },
    "IPInvalid": {
        "message": "IP 无效",
        "code": 1503,
    },
    "IPNotFoundViaScope": {
        "message": "不在给定的资产范围中",
        "code": 1504,
    },
    "PortCustomInvalid": {
        "message": "自定义端口信息错误",
        "code": 1506,
    },
    "TaskScheduleTypeInvalid": {
        "message": "计划任务类型错误",
        "code": 1601,
    },
    "DateInvalid": {
        "message": "时间错误",
        "code": 1602,
    },
    "TaskTagInvalid": {
        "message": "任务类型错误",
        "code": 1603,
    },
    "FutureDateInvalid": {
        "message": "时间已经过去了",
        "code": 1604,
    },
    "TaskScheduleNotFound": {
        "message": "计划任务没有找到",
        "code": 1605,
    },
    "DomainSiteViaJob": {
        "message": "资产站点更新任务已存在",
        "code": 1607,
    },
    "AddAssetSiteNotSupportIP": {
        "message": "不支持对IP资产组添加站点",
        "code": 1608,
    },
    "RuleAlreadyExists": {
        "message": "规则已存在",
        "code": 1609,
    },
    "ExcludePortsInvalid": {
        "message": "nmap 排除端口错误",
        "code": 1610,
    },
}


class ErrorMsg:
    CeleryIdNotFound = error_map["CeleryIdNotFound"]
    NotFoundTask = error_map["NotFoundTask"]
    TaskIsRunning = error_map["TaskIsRunning"]
    TaskIsDone = error_map["TaskIsDone"]
    Success = error_map["Success"]
    NotLogin = error_map["NotLogin"]
    NotFoundScopeID = error_map["NotFoundScopeID"]
    NotFoundScope = error_map["NotFoundScope"]
    ExistScope = error_map["ExistScope"]
    IntervalLessThan3600 = error_map["IntervalLessThan3600"]
    DomainNotFoundViaScope = error_map["DomainNotFoundViaScope"]
    DomainViaJob = error_map["DomainViaJob"]
    DomainNotViaJob = error_map["DomainNotViaJob"]
    JobNotFound = error_map["JobNotFound"]
    DomainInvalid = error_map["DomainInvalid"]
    TargetInvalid = error_map["TargetInvalid"]
    IPInBlackIps = error_map["IPInBlackIps"]
    TaskSyncDealing = error_map["TaskSyncDealing"]
    TaskTypeIsNotDomain = error_map["TaskTypeIsNotDomain"]
    TaskTargetNotInScope = error_map["TaskTargetNotInScope"]
    DomainInScope = error_map["DomainInScope"]
    SiteInScope = error_map["SiteInScope"]
    URLInvalid = error_map["URLInvalid"]
    SiteURLNotDomain = error_map["SiteURLNotDomain"]
    SchedulerStatusNotRunning = error_map["SchedulerStatusNotRunning"]
    SchedulerStatusNotStop = error_map["SchedulerStatusNotStop"]
    DomainNotFoundNotInScope = error_map["DomainNotFoundNotInScope"]
    ResultSetIDNotFound = error_map["ResultSetIDNotFound"]
    ResultSetIsEmpty = error_map["ResultSetIsEmpty"]
    PoCTargetIsEmpty = error_map["PoCTargetIsEmpty"]
    QueryResultIsEmpty = error_map["QueryResultIsEmpty"]
    TaskTargetIsEmpty = error_map["TaskTargetIsEmpty"]
    PolicyIDNotFound = error_map["PolicyIDNotFound"]
    PolicyDataIsEmpty = error_map["PolicyDataIsEmpty"]
    RiskCruisingPoCConfigIsEmpty = error_map["RiskCruisingPoCConfigIsEmpty"]
    BruteTaskBruteConfigIsEmpty = error_map["BruteTaskBruteConfigIsEmpty"]
    FofaConnectError = error_map["FofaConnectError"]
    FofaKeyError = error_map["FofaKeyError"]
    FofaResultEmpty = error_map["FofaResultEmpty"]
    SiteIdNotFound = error_map["SiteIdNotFound"]
    SiteTagIsExist = error_map["SiteTagIsExist"]
    SiteTagNotExist = error_map["SiteTagNotExist"]
    ScopeTypeIsNotIP = error_map["ScopeTypeIsNotIP"]
    IsForbiddenDomain = error_map["IsForbiddenDomain"]
    RuleInvalid = error_map["RuleInvalid"]
    GithubKeywordEmpty = error_map["GithubKeywordEmpty"]
    GithubKeywordInvalid = error_map["GithubKeywordInvalid"]
    Error = error_map["Error"]
    CronError = error_map["CronError"]
    IPInvalid = error_map["IPInvalid"]
    IPNotFoundViaScope = error_map["IPNotFoundViaScope"]
    PortCustomInvalid = error_map["PortCustomInvalid"]
    TaskScheduleTypeInvalid = error_map["TaskScheduleTypeInvalid"]
    DateInvalid = error_map["DateInvalid"]
    TaskTagInvalid = error_map["TaskTagInvalid"]
    FutureDateInvalid = error_map["FutureDateInvalid"]
    TaskScheduleNotFound = error_map["TaskScheduleNotFound"]
    DomainSiteViaJob = error_map["DomainSiteViaJob"]
    AddAssetSiteNotSupportIP = error_map["AddAssetSiteNotSupportIP"]
    RuleAlreadyExists = error_map["RuleAlreadyExists"]
    ExcludePortsInvalid = error_map["ExcludePortsInvalid"]

