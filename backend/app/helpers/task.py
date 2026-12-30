import bson
import re
import string
from urllib.parse import unquote, urlsplit
from urllib3.util.url import parse_url
from app import utils
from app.modules import TaskStatus, TaskTag, TaskType, CeleryAction, SchedulerStatus, TaskSyncStatus

# 初始化日志记录器
logger = utils.get_logger()


def target2list(target):
    """
    目标清晰函数:把用户乱七八糟的输入,变成干净、无重复的列表.
    :param target:
    :return:
    """
    # 1. 掐头去尾去空格，并全部转换为小写字母（统一标准）
    target = target.strip().lower()

    # 2. 使用正则表达式 (re) 进行切割。r",|\s" 意思是：只要遇到“逗号”或者“任何空白符(包括空格、换行等)”，就切一刀。
    # 这样用户无论是用逗号隔开，还是分行输入，都能被正确切成一个个独立的目标。
    target_lists = re.split(r",|\s", target)

    # 3. 清除空白符：利用 filter 函数把切割过程中可能产生的“空字符串”过滤掉
    target_lists = list(filter(None, target_lists))

    # 4. 去重：把列表转换成集合(set，集合天生没有重复元素)，再转回列表
    target_lists = list(set(target_lists))

    return target_lists


URL_TARGET_SCHEMES = ("http", "https")


def url_target_to_host(item):
    """
    把粘贴的 URL 目标还原为主机名，其他目标原样返回。

    URL 形如 scheme://[用户信息@]主机[:端口][/路径][?查询][#片段]，只接受 http 和 https；
    用户信息、端口、路径、查询参数和片段都会去掉，IPv6 去掉方括号。
    端口非空时仅接受 1-65535（拒绝 :0、超范围及非数字端口，保留 RFC 3986 空端口写法）。
    返回的主机名照常进入 IP、禁止域名和系统黑名单检查。
    前端 frontend/src/utils/targetParse.js 按同一规则预告任务数量，修改时需两边同步。
    这里只用线性的字符串切分，避免正则在超长输入上回溯。
    """
    scheme, sep, rest = item.partition("://")
    if not sep:
        return item

    if scheme.lower() not in URL_TARGET_SCHEMES:
        raise Exception("{} 无效的目标，URL 仅支持 http 和 https".format(item))

    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    host_port = authority.rpartition("@")[2]
    if host_port.startswith("["):
        host, bracket, port = host_port[1:].partition("]")
        if not bracket or (port and not port.startswith(":")):
            raise Exception("{} 无效的目标".format(item))
        port = port[1:]
    else:
        host, _, port = host_port.partition(":")
        if "[" in host or "]" in host:
            raise Exception("{} 无效的目标".format(item))

    if port:
        port_digits = port.lstrip("0")
        if not (port.isascii() and port.isdigit() and port_digits and len(port_digits) <= 5 and int(port_digits) <= 65535):
            raise Exception("{} 无效的目标".format(item))

    host = host.lower()
    if not host:
        raise Exception("{} 无效的目标".format(item))

    return host


URL_DEFAULT_PORTS = {"http": "80", "https": "443"}
URL_UNRESERVED_CHARS = string.ascii_letters + string.digits + "-._~"
MAX_SEED_SITES = 500
MAX_SEED_SITE_LENGTH = 200
MAX_SEED_SOURCE_LENGTH = 2000


def url_to_seed_site(item):
    """
    把 URL 目标转换为站点种子的探测地址 scheme://主机[:端口][/路径]，不产生种子时返回空字符串。

    主机与 url_target_to_host 的结果相同，且只能是单个 IPv4 或标准域名。探测地址不带用户信息、查询参数和片段。
    缺省端口和根路径不写出，与端口扫描发现的站点写法一致；缺省端口加根路径不产生种子。
    路径归一化为实际请求的形式（还原不必要的百分号编码，消去 . 和 ..）。
    站点字段最多保存 200 个字符，超长的地址不产生种子，只按主机名处理。
    前端 frontend/src/utils/scopeTargetCheck.js 的 urlTargetToSeedSite 按同一规则预告，修改时需两边同步。
    """
    if "://" not in item:
        return ""

    host = url_target_to_host(item)
    is_single_ip = utils.is_vaild_ip_target(host) and "-" not in host and "/" not in host
    if not is_single_ip and not utils.is_valid_domain(host):
        return ""

    scheme, _, rest = item.partition("://")
    scheme = scheme.lower()
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    port = authority.rpartition("@")[2].partition(":")[2].lstrip("0")
    path = re.split(r"[?#]", rest[len(authority):], maxsplit=1)[0]

    path = parse_url("http://host" + path).path or ""
    path = re.sub(r"%[0-9A-F]{2}",
                  lambda m: unquote(m.group()) if unquote(m.group()) in URL_UNRESERVED_CHARS else m.group(), path)
    path = parse_url("http://host" + path).path or ""
    if path == "/":
        path = ""

    port = "" if port in ("", URL_DEFAULT_PORTS[scheme]) else ":" + port
    if not port and not path:
        return ""

    site = "{}://{}{}{}".format(scheme, host, port, path)
    return site if len(site) <= MAX_SEED_SITE_LENGTH else ""


def url_to_seed_source(item):
    """
    返回站点种子保存在任务参数里的写法，不产生种子时返回空字符串。

    站点黑名单按规则原文匹配，路径归一化之后可能对不上，所以保留用户输入的路径和查询参数用于核对，
    只去掉用户信息和片段。探测时使用 url_to_seed_site 的结果，不带查询参数。
    """
    if not url_to_seed_site(item):
        return ""

    scheme, _, rest = item.partition("#")[0].partition("://")
    authority = re.split(r"[/?]", rest, maxsplit=1)[0]
    host_port = authority.rpartition("@")[2]
    source = "{}://{}{}".format(scheme.lower(), host_port.lower(), rest[len(authority):])
    return source if len(source) <= MAX_SEED_SOURCE_LENGTH else ""


def collect_seed_sites(target):
    """
    从原始目标文本提取站点种子，返回 url_to_seed_source 的写法，按输入顺序去掉重复的。

    探测地址相同、查询参数等写法不同的都保留，由 split_seed_sites 一起核对。
    路径区分大小写，因此按 target2list 的分隔规则切分，但不转小写。
    超过 MAX_SEED_SITES 条时报错，不做截断，避免用户误以为全部地址都会探测。
    """
    seed_sites = dict.fromkeys(url_to_seed_source(item) for item in re.split(r",|\s", target or ""))
    seed_sites.pop("", None)
    if len(seed_sites) > MAX_SEED_SITES:
        raise Exception("带端口或路径的 URL 共 {} 条，超过单次上限 {} 条，请分批提交".format(len(seed_sites), MAX_SEED_SITES))
    return list(seed_sites)


def seed_display_site(source):
    """返回站点种子显示给用户的写法，即探测地址，不带查询参数。策略里写入的无效内容只去掉查询参数和片段。"""
    try:
        site = url_to_seed_site(source)
    except Exception:
        site = ""
    return site or re.split(r"[?#]", str(source), maxsplit=1)[0]


def hide_seed_query(task_data):
    """
    返回用于接口和 Webhook 的任务数据，站点种子只显示探测地址。

    查询参数里可能有令牌，只留在数据库和队列消息里供核对站点黑名单。原来的 task_data 不改动，没有种子时原样返回。
    """
    options = task_data.get("options")
    if not isinstance(options, dict):
        return task_data

    shown = {name: list(dict.fromkeys(seed_display_site(source) for source in options[name]))
             for name in ("seed_sites", "blocked_seed_sites") if isinstance(options.get(name), list)}
    return {**task_data, "options": {**options, **shown}} if shown else task_data


def hide_target_query(target):
    """返回用于接口和日志的计划任务目标，其中的站点种子只显示探测地址。"""
    if not isinstance(target, str) or "://" not in target:
        return target
    return " ".join(dict.fromkeys(seed_display_site(item) if "://" in item else item for item in target.split()))


def filter_seed_sites(seed_sites, hosts):
    """
    只留下主机属于 hosts 的站点种子。

    种子可能来自数据库中的旧任务、策略或队列消息，因此重新解析一遍，不能产生种子的直接丢弃。
    """
    if not isinstance(seed_sites, (list, tuple)):
        return []

    result = []
    for item in seed_sites:
        try:
            source = url_to_seed_source(item) if url_target_to_host(item) in hosts else ""
            if source:
                result.append(source)
        except Exception:
            logger.warning("skip invalid seed site {}".format(seed_display_site(item)))
    return result


def is_black_seed_site(source):
    """
    核对站点种子是否命中站点黑名单，有一种写法命中就算命中。

    添加站点入口会把地址转成小写并去掉末尾的斜杠再核对，这里按同样的写法核对，保证那个入口会拦的地址种子也会拦；
    用户输入的原写法和实际探测的归一化地址也一并核对。核对出错时按命中处理；站点黑名单不核对含空白字符的地址，
    这样的种子只可能由策略写入，同样按命中处理。
    """
    if re.search(r"\s", source):
        return True

    lower = source.lower()
    try:
        return any(utils.is_black_asset_site(site)
                   for site in {source, lower, lower.strip("/"), url_to_seed_site(source)})
    except Exception as e:
        logger.warning("check seed site {} error: {}".format(seed_display_site(source), e))
        return True


def split_seed_sites(seed_sites, hosts, exclude_ports=None):
    """
    核对站点种子，返回 (可以探测的, 不能探测的)，主机不属于 hosts 的直接丢弃。

    端口在策略的排除端口中，或者命中站点黑名单的不能探测。排除端口与是否开启端口扫描无关。
    探测地址相同的几条种子一起核对，有一条命中就都不能探测，结果与先后顺序无关。探测地址最多取 MAX_SEED_SITES 个。
    """
    intervals = []
    if exclude_ports:
        from app.services.portScan import _parse_port_intervals
        intervals = _parse_port_intervals(exclude_ports)

    sources_by_site = {}
    for source in filter_seed_sites(seed_sites, hosts):
        sources_by_site.setdefault(url_to_seed_site(source), []).append(source)

    allowed, blocked = [], []
    for site in list(sources_by_site)[:MAX_SEED_SITES]:
        parsed = urlsplit(site)
        port = parsed.port or int(URL_DEFAULT_PORTS[parsed.scheme])
        sources = sources_by_site[site]
        is_blocked = any(start <= port <= end for start, end in intervals) or any(map(is_black_seed_site, sources))
        (blocked if is_blocked else allowed).extend(sources)
    return allowed, blocked


def bind_seed_sites(options, seed_sites, hosts):
    """
    把属于 hosts 的站点种子写入任务参数：可以探测的写入 seed_sites，不能探测的写入 blocked_seed_sites 供用户查看。

    没有对应的种子时，任务参数里不出现对应字段。options 里原有的这两个字段一律先清掉，不接受调用方或策略传入。
    """
    allowed, blocked = split_seed_sites(seed_sites, hosts, options.get("exclude_ports"))
    for name, value in (("seed_sites", allowed), ("blocked_seed_sites", blocked)):
        options.pop(name, None)
        if value:
            options[name] = value


def get_ip_domain_list(target):
    """
    目标分流与安检函数:将干净的列表分类为IP集合和域名集合,并拦截黑名单.
    :param target:
    :return:
    """
    # 1. 调用上面的清洗函数，拿到干净的目标列表
    target_lists = target2list(target)

    # 2. 准备两个“筐”（空集合 set() ），一个装 IP，一个装域名
    ip_list = set()
    domain_list = set()

    # 3. 开始遍历每一个清洗后的目标
    for item in target_lists:
        # 如果是空的，直接跳过（防守型编程）
        if not item:
            continue

        is_url = "://" in item
        item = url_target_to_host(item)

        # 【安检通道 A：IP 地址 / CIDR / IPv4 区间】
        # 判断是不是合法的 IP 目标（原作者这里拼写错了：vaild -> valid，保持兼容）
        # URL 来源的主机仅允许单 IPv4，拒绝 IPv4 区间穿透
        if utils.is_vaild_ip_target(item) and (not is_url or ("-" not in item and "/" not in item)):
            # 查黑名单：如果在黑名单里，立刻拉响警报（抛出异常，中断任务）
            if not utils.not_in_black_ips(item):
                raise Exception("{} 在黑名单IP中".format(item))
            # 统一规整为标准格式（如 192.168.0.1-15 -> 192.168.0.1-192.168.0.15），与资产组口径一致
            norm_fn = getattr(utils, "normalize_ip_target", None)
            if callable(norm_fn):
                norm_item = norm_fn(item)
                if norm_item:
                    item = norm_item
            # 没问题，扔进 IP 筐
            ip_list.add(item)

        # 【安检通道 B：禁止的特殊域名】
        # 比如 .gov.cn 等国家级域名，绝对不能瞎扫描，直接报警中断！
        elif utils.domain.is_forbidden_domain(item):
            raise Exception("{} 包含在禁止域名内".format(item))

        # 【安检通道 C：普通域名】
        # 判断是不是合法的域名
        elif utils.is_valid_domain(item):
            # 查系统黑名单
            if utils.check_domain_black(item):
                raise Exception("{} 包含在系统黑名单中".format(item))
            # 没问题，扔进域名筐
            domain_list.add(item)

        # 【安检通道 D：模糊匹配域名】
        # 如 {fuzz}.example.com、a-{fuzz}.example.com 等带 {fuzz} 占位符的域名模板；URL 来源的主机不走此通道
        elif not is_url and utils.is_valid_fuzz_domain(item):
            parent_domain = utils.extract_fuzz_parent_domain(item)
            probe_a = item.replace("{fuzz}", "k7v9x2q4")
            probe_b = item.replace("{fuzz}", "m3p8w5z1n6")
            if ((parent_domain and utils.domain.is_forbidden_domain(parent_domain))
                    or utils.domain.is_forbidden_domain(probe_a)):
                raise Exception("{} 包含在禁止域名内".format(item))
            if ((parent_domain and utils.check_domain_black(parent_domain))
                    or (utils.check_domain_black(probe_a) and utils.check_domain_black(probe_b))):
                raise Exception("{} 包含在系统黑名单中".format(item))
            domain_list.add(item)

        # 【全都不符合】
        else:
            # 既不是IP也不是域名，直接报错退回
            raise Exception("{} 无效的目标".format(item))

    # 4. 安检全部通过，返回装满合格目标的两个筐
    return ip_list, domain_list


def build_task_data(task_name, task_target, task_type, task_tag, options):
    """
    构建任务数据函数:把散装的参数打包成一个标准的字典,也就是准备存入MongoDB的数据格式
    :param task_name:
    :param task_target:
    :param task_type:
    :param task_tag:
    :param options:
    :return:
    """
    # 1. 检查任务类型 (task_type) 是否合法
    # 只能是 IP扫描、域名扫描 或 风险巡航
    avail_task_type = [TaskType.IP, TaskType.DOMAIN, TaskType.RISK_CRUISING]
    if task_type not in avail_task_type:
        raise Exception("{} 无效的 task_type".format(task_type))

    # 2. 检查任务标签 (task_tag) 是否合法
    # 只能是 风险巡航、监控 或 普通任务
    avail_task_tag = [TaskTag.RISK_CRUISING, TaskTag.MONITOR, TaskTag.TASK]
    if task_tag not in avail_task_tag:
        raise Exception("{} 无效的 task_tag".format(task_tag))

    # 3. 检查配置选项 (options) 必须是字典格式（包含各种扫描开关和策略）
    if not isinstance(options, dict):
        raise Exception("{} 不是 dict".format(options))

    # 4. 复制一份选项，防止修改原始数据
    options_cp = options.copy()

    # 5. 自动纠偏逻辑：如果是纯 IP 扫描任务，强行关闭域名相关的扫描插件
    if task_type == TaskType.IP:
        disable_options = {
            "domain_brute": False,     # 关闭域名爆破
            "alt_dns": False,          # 关闭 DNS 变异字典
            "dns_query_plugin": False, # 关闭 DNS 查询插件
            "arl_search": False        # 关闭 ARL 历史库搜索
        }
        # 更新并覆盖到我们复制的选项字典中
        options_cp.update(disable_options)

    # 6. 打包核心：构建标准的“任务档案袋” (这个结构最后会存进 MongoDB)
    task_data = {
        'name': task_name,                # 任务名称
        'target': task_target,            # 扫描目标
        'start_time': '-',                # 刚创建还没开始，所以是 '-'
        'status': TaskStatus.WAITING,     # 状态标记为“等待中(waiting)”
        'type': task_type,                # 任务类型
        "task_tag": task_tag,             # 任务标签
        'options': options_cp,            # 刚刚处理好的配置选项
        "end_time": "-",                  # 结束时间为空
        "service": [],                    # 预留空列表给后续的服务识别结果
        "celery_id": ""                   # 预留空位给稍后 Celery 分配的进程 ID
    }

    # 7. 特殊任务定制：单独对“风险巡航”任务进行界面展示优化
    if task_tag == TaskTag.RISK_CRUISING:
        poc_config = options.get("poc_config", [])  ## 获取要跑的 PoC (漏洞验证脚本) 列表

        # 如果是从历史结果集(result_set_id)发起的巡航
        if options.get("result_set_id"):
            # pop 提取并删除原字典中的这两个 key
            result_set_id = options.pop("result_set_id")
            result_set_len = options.pop("result_set_len")
            result_set_scope_id = options.pop("result_set_scope_id", "")
            # 重新拼凑一句话给前端展示
            target_field = "目标：{}， PoC：{}".format(result_set_len, len(poc_config))
            task_data["result_set_id"] = result_set_id
            if result_set_scope_id:
                task_data["result_set_scope_id"] = str(result_set_scope_id)
        else:
            # 如果是直接输入目标发起的巡航
            target_field = "目标：{}， PoC：{}".format(len(task_target), len(poc_config))
            # 风险巡航有自己单独的字段存目标
            task_data["cruising_target"] = task_target

        # 偷梁换柱：把给普通扫描用的 target 字段，替换成上面拼凑的汉字描述，方便前端直接显示
        task_data["target"] = target_field

    return task_data


def submit_task(task_data):
    """
    底层发车函数:把准备好的“任务共担”存入数据库,并按铃叫 Celery 工人来干活
    :param task_data:
    :return:
    """

    # 局部导入 celerytask（为了防止 Python 中的“循环导入”报错，这在大型项目里很常见）
    from app import celerytask

    target = task_data["target"]
    options = task_data.get("options", {})
    related_scope_id = options.get("related_scope_id")
    if related_scope_id:
        if (task_data.get("task_tag") == TaskTag.TASK
                and task_data.get("type") in (TaskType.DOMAIN, TaskType.IP)):
            from app.helpers.scope import validate_task_scope
            scope = validate_task_scope(target, related_scope_id)
            options["related_scope_id"] = str(scope["_id"])
            task_data["related_scope_name"] = scope.get("name", "")
            task_data["sync_status"] = TaskSyncStatus.DEFAULT
        elif (task_data.get("task_tag") == TaskTag.RISK_CRUISING
                and task_data.get("type") == TaskType.RISK_CRUISING):
            from app.helpers.scope import get_scope_by_scope_id, validate_risk_cruising_scope
            from app.modules import ScopeValidationError
            if task_data.get("cruising_target"):
                scope = validate_risk_cruising_scope(task_data["cruising_target"], related_scope_id)
            else:
                if not isinstance(related_scope_id, str) or not bson.ObjectId.is_valid(related_scope_id):
                    raise ScopeValidationError("资产组 ID 格式无效", reason="invalid")
                scope = get_scope_by_scope_id(related_scope_id)
                if not scope:
                    raise ScopeValidationError("所选资产组已不存在，请重新选择", reason="invalid")
            options["related_scope_id"] = str(scope["_id"])
            task_data["related_scope_name"] = scope.get("name", "")
            task_data["sync_status"] = TaskSyncStatus.DEFAULT

    # 1. 存档：把刚建好的任务工单先存进 MongoDB 的 'task' 表里
    utils.conn_db('task').insert_one(task_data)

    # 2. 拿流水号：MongoDB 会自动生成一个自带的专属 ID（_id）。
    # 使用 pop 把它拿出来并从字典里删掉，然后转成普通字符串，存为我们自己定义的 task_id。
    task_id = str(task_data.pop("_id"))
    task_data["task_id"] = task_id

    # 3. 翻译动作指令：把系统的“任务类型”翻译成 Celery 工人能听懂的“动作指令”
    celery_action = ""
    type_map_action = {
        TaskType.DOMAIN: CeleryAction.DOMAIN_TASK,           # 域名任务
        TaskType.IP: CeleryAction.IP_TASK,                   # IP任务
        TaskType.RISK_CRUISING: CeleryAction.RUN_RISK_CRUISING, # 风险巡航
        TaskType.ASSET_SITE_UPDATE: CeleryAction.ASSET_SITE_UPDATE,
        TaskType.FOFA: CeleryAction.FOFA_TASK,
        TaskType.ASSET_SITE_ADD: CeleryAction.ADD_ASSET_SITE_TASK,
        TaskType.ASSET_WIH_UPDATE: CeleryAction.ASSET_WIH_UPDATE,
    }

    task_type = task_data["type"]
    if task_type in type_map_action:
        celery_action = type_map_action[task_type]

    # 断言：确保一定拿到了动作指令，拿不到就直接报错崩溃（防御式编程）
    assert celery_action

    # 4. 再次打包：把指令和工单包在一起，准备发给工人
    task_options = {
        "celery_action": celery_action,
        "data": task_data
    }

    try:
        # 5. 【真正的灵魂所在】：动态分配轻重队列！
        from app.modules import CeleryRoutingKey
        light_actions = [
            CeleryAction.FOFA_TASK,
            CeleryAction.ASSET_SITE_UPDATE,
            CeleryAction.ADD_ASSET_SITE_TASK,
            CeleryAction.ASSET_WIH_UPDATE,
        ]
        target_queue = CeleryRoutingKey.ASSET_TASK_LIGHT if celery_action in light_actions else CeleryRoutingKey.ASSET_TASK_HEAVY
        
        celery_id = celerytask.arl_task.apply_async(kwargs={'options': task_options}, queue=target_queue)

        # 记录日志
        logger.info("target:{} task_id:{} celery_id:{}".format(target, task_id, celery_id))

        # 6. 回写快递单号：把 Celery 分配的进程 ID (celery_id) 更新回 MongoDB 数据库里
        values = {"$set": {"celery_id": str(celery_id)}}
        task_data["celery_id"] = str(celery_id)
        utils.conn_db('task').update_one({"_id": bson.ObjectId(task_id)}, values)

    except Exception as e:
        # 7. 异常擦屁股：如果下发给工人失败了（比如消息队列挂了），
        # 赶紧把刚才存在数据库里状态还是“WAITING”的垃圾数据删掉，防止数据库里堆满永远不会执行的死任务。
        utils.conn_db('task').delete_one({"_id": bson.ObjectId(task_id), "status": TaskStatus.WAITING})
        logger.info("下发失败 {}".format(target))
        raise e # 继续往上抛出错误给前端

    return task_data


# 直接根据目标下发任务
def submit_task_task(target, name, options):
    """
    业务大管家:接收前端传来的散装目标,分门别类,调用上面的发车函数.
    :param target:
    :param name:
    :param options:
    :return:
    """
    task_data_list = []

    # 1. 唤醒第一道安检门：把目标分流成 IP 筐和 域名筐
    ip_list, domain_list = get_ip_domain_list(target)
    seed_sites = collect_seed_sites(target)
    if options.get("related_scope_id"):
        from app.helpers.scope import validate_task_scope
        # 批量目标在任何任务创建、消息派发之前统一校验。
        validate_task_scope(target, options["related_scope_id"])

    # 2. 处理 IP 筐：把所有 IP 缝合在一起，当成【一个大任务】下发！
    if ip_list:
        ip_target = " ".join(ip_list)# 用空格把所有 IP 拼成一个长字符串

        # 唤醒打单机：生成标准工单
        task_data = build_task_data(task_name=name, task_target=ip_target,
                                    task_type=TaskType.IP, task_tag=TaskTag.TASK,
                                    options=options)
        bind_seed_sites(task_data["options"], seed_sites, ip_list)

        # 派给底层发车函数
        task_data = submit_task(task_data)
        task_data_list.append(task_data)

    # 3. 处理域名筐：把每一个域名拆开，【一个域名建一个独立任务】下发！
    if domain_list:
        for domain_target in domain_list:
            task_data = build_task_data(task_name=name, task_target=domain_target,
                                        task_type=TaskType.DOMAIN, task_tag=TaskTag.TASK,
                                        options=options)
            bind_seed_sites(task_data["options"], seed_sites, [domain_target])
            task_data = submit_task(task_data)
            task_data_list.append(task_data)

    # 4. 把生成的所有任务详情返回给 API 层（前端展示用）
    return task_data_list


# 风险巡航任务下发
def submit_risk_cruising(target, name, options):
    target_lists = target2list(target or "")
    task_data_list = []
    task_data = build_task_data(task_name=name, task_target=target_lists,
                                task_type=TaskType.RISK_CRUISING, task_tag=TaskTag.RISK_CRUISING,
                                options=options)

    task_data = submit_task(task_data)
    task_data_list.append(task_data)

    return task_data_list


def submit_add_asset_site_task(task_name: str, target: list, options: dict) -> dict:
    task_data = {
        'name': task_name,
        'target': "站点：{}".format(len(target)),
        'start_time': '-',
        'status': TaskStatus.WAITING,
        'type': TaskType.ASSET_SITE_ADD,
        "task_tag": TaskTag.RISK_CRUISING,
        'options': options,
        "end_time": "-",
        "service": [],
        "cruising_target": target,
        "celery_id": ""
    }
    task_data = submit_task(task_data)
    return task_data


def get_task_data(task_id):
    task_data = utils.conn_db('task').find_one({'_id': bson.ObjectId(task_id)})
    return task_data


def _is_running_periodic_task(task_data):
    """
    判定监控任务是否绑定真实调度记录（周期任务由定时引擎驱动）
    依据：options 中携带 scheduler_id，且该调度记录存在且处于运行态
    """
    options = task_data.get("options", {})
    if not isinstance(options, dict):
        return False
    scheduler_id = options.get("scheduler_id")
    if not scheduler_id:
        return False
    scheduler_id = str(scheduler_id)
    if scheduler_id == "oneshot":
        return False
    try:
        scheduler_obj_id = bson.ObjectId(scheduler_id)
    except Exception:
        return False
    scheduler_item = utils.conn_db('scheduler').find_one({"_id": scheduler_obj_id})
    return bool(scheduler_item and scheduler_item.get("status") == SchedulerStatus.RUNNING)


def restart_task(task_id):
    name_pre = "重新运行-"
    task_data = get_task_data(task_id)
    if not task_data:
        raise Exception("没有找到 task_id : {}".format(task_id))

    # 把一些基础字段初始化
    task_data.pop("_id", None)
    task_data["start_time"] = "-"
    task_data["status"] = TaskStatus.WAITING
    task_data["end_time"] = "-"
    task_data["service"] = []
    task_data["celery_id"] = ""
    task_data.pop("statistic", None)
    task_data.pop("error_msg", None)
    task_data.pop("phase_errors", None)
    task_data.pop("end_reason", None)
    task_data.pop("sync_status", None)
    task_data.pop("sync_summary", None)
    for field in ("sync_error", "sync_scope_id", "sync_scope_name", "synced_scope_id", "synced_scope_name"):
        task_data.pop(field, None)
    task_data.pop("task_id", None)

    name = task_data.get("name") or ""
    if name_pre not in name:
        task_data["name"] = name_pre + name

    task_type = task_data.get("type")
    task_tag = task_data.get("task_tag", "")
    options = task_data.get("options", {})
    if not isinstance(options, dict):
        options = {}
        task_data["options"] = options
    scope_id = options.get("scope_id")

    # 特殊情况单独判断: 风险巡航
    if task_type == TaskType.RISK_CRUISING and task_tag == TaskTag.RISK_CRUISING:
        if task_data.get("result_set_id"):
            raise Exception("task_id : {}, 不支持该任务重新运行".format(task_id))

    # 判断是否属于资产监控/分组体系
    is_scope_task = bool(scope_id or task_tag == TaskTag.MONITOR)

    if is_scope_task:
        return _restart_scope_task(task_data, task_type, task_tag, options, scope_id)

    # 常规资产侦查任务重启前复核目标合法性与当前黑名单/禁止域策略（防止热更新黑名单后经历史任务重启绕过）
    if task_type in (TaskType.DOMAIN, TaskType.IP):
        ip_list, domain_list = get_ip_domain_list(task_data.get("target", ""))
        if not ip_list and not domain_list:
            raise Exception("任务目标为空，无法重新下发")
        seed_sites = [site for name in ("seed_sites", "blocked_seed_sites")
                      if isinstance(options.get(name), list) for site in options[name]]
        bind_seed_sites(options, seed_sites, ip_list | domain_list)

    # 常规资产侦查任务，走标准发车逻辑
    submit_task(task_data)

    return task_data


def _restart_scope_task(task_data, task_type, task_tag, options, scope_id):
    """
    资产监控/分组体系任务重启：
    - 周期监控任务（绑定运行中的调度记录）由定时引擎驱动，禁止手动重启
    - 一次性扫描任务：预建新任务记录并派发 ONESHOT，保证重启可追踪、派发失败可回滚
    """
    from app.modules import CeleryRoutingKey
    from app import celerytask
    from app.helpers.scope import update_scope_domain_status

    # 1. 严格区分周期监控任务与一次性扫描任务
    if _is_running_periodic_task(task_data):
        raise Exception("该任务为周期监控任务，由定时引擎自动调度，不支持在此手动重启")

    # 2. 一次性扫描任务：严格防御校验关联资产组是否存在
    if not scope_id:
        raise Exception("一次性扫描任务缺失关联的资产组 ID，无法重新下发")

    if task_type not in (TaskType.DOMAIN, TaskType.IP):
        raise Exception("不支持的监控任务类型: {}".format(task_type))

    try:
        scope_obj_id = bson.ObjectId(str(scope_id))
    except Exception:
        raise Exception("资产组 ID 格式非法: {}".format(scope_id))

    scope_data = utils.conn_db('asset_scope').find_one({"_id": scope_obj_id})
    if not scope_data:
        raise Exception("关联的资产组 (ID: {}) 已不存在，无法重启该监控任务".format(scope_id))

    # 3. 目标完整性校验
    target = task_data.get("target", "")
    if not target or not str(target).strip():
        raise Exception("任务目标为空，无法重新下发")

    # 4. 预建任务记录：立即落库，保证重启动作可追踪，派发失败可回滚
    monitor_options = options.copy()
    monitor_options.pop("scheduler_id", None)  # 一次性重扫不绑定调度器

    new_task_data = {
        "name": utils.truncate_string(task_data["name"]),
        "target": target,
        "start_time": "-",
        "status": TaskStatus.WAITING,
        "type": task_type,
        "task_tag": task_tag or TaskTag.MONITOR,
        "end_time": "-",
        "service": [],
        "options": monitor_options,
        "celery_id": ""
    }
    insert_result = utils.conn_db('task').insert_one(new_task_data)
    new_task_id = str(insert_result.inserted_id)
    new_task_data["task_id"] = new_task_id

    # 5. 路由调度：克隆新建并派发至 Celery（worker 收养预建记录，不重复落库）
    celery_task_data = {
        "domain": target,
        "scope_id": str(scope_id),
        "type": task_type,
        "monitor_options": monitor_options,
        "name": new_task_data["name"],
        "task_id": new_task_id
    }
    celery_action = (CeleryAction.ONESHOT_DOMAIN_EXEC_TASK
                     if task_type == TaskType.DOMAIN
                     else CeleryAction.ONESHOT_IP_EXEC_TASK)
    celery_options = {
        "celery_action": celery_action,
        "data": celery_task_data
    }
    try:
        celery_id = celerytask.arl_task.apply_async(
            kwargs={'options': celery_options}, queue=CeleryRoutingKey.ASSET_TASK_HEAVY)
    except Exception:
        # 派发失败：删除预建工单，避免残留永远无法执行的死任务
        utils.conn_db('task').delete_one({"_id": bson.ObjectId(new_task_id)})
        raise

    # 6. 回写快递单号
    values = {"$set": {"celery_id": str(celery_id)}}
    new_task_data["celery_id"] = str(celery_id)
    utils.conn_db('task').update_one({"_id": bson.ObjectId(new_task_id)}, values)

    # 7. 标记资产组探测状态
    if task_type == TaskType.IP:
        for ip in str(target).split():
            update_scope_domain_status(str(scope_id), ip, "scanning", new_task_id)
    else:
        update_scope_domain_status(str(scope_id), str(target), "scanning", new_task_id)

    return new_task_data
