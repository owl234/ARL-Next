---
name: arl-next-mcp
description: 通过 ARL-Next MCP 查询网络资产测绘数据、攻击面全局鸟瞰、企业全景测绘任务与生态画像、10 类资产分页条件检索（站点/域名/IP/漏洞/网络服务/目录泄露/WIH情报/URL/证书/NPoC弱口令服务）、扫描任务、资产组与扫描策略，并在授权前提下提交或终止扫描任务。当用户提到 ARL、ARL-Next、资产组、子域名/站点/端口/指纹/服务/WIH/文件泄露/漏洞资产库检索、企业备案与组织架构排查，或需要借助 ARL 开展攻击面发现与 ARTEX 资产库同步时使用。
mcps: arl-next
---

# ARL-Next MCP 实战协同指南（ARTEX 适配）

本技能用于指导 ARTEX Agent 高效调用已接入的 `arl-next` MCP 服务（工具名前缀 `mcp__arl-next__*`），在控制上下文 Token 开销与并发配额的前提下完成攻击面鸟瞰、结构化筛选下钻、单点画像、ARTEX 资产图谱同步与受控任务调度。

---

## 1. 接入前置确认

在 ARTEX **系统 → MCP** 中添加名称为 `arl-next` 的 MCP 服务（与本技能 frontmatter 中 `mcps: arl-next` 保持同名，以便按需自动解锁工具）：

- **推荐方式（Streamable HTTP）**：传输方式选 `http`，远程 URL 填 `https://<ARL_HOST>:5173/mcp`，请求头填 `Authorization=Bearer <ARL_MCP_KEY>`（或 `Token=<ARL_MCP_KEY>` / `X-API-Key=<ARL_MCP_KEY>`）；自签证书环境勾选「跳过 TLS 证书校验」。
- **兼容方式（Legacy SSE）**：传输方式选 `sse`，远程 URL 填 `https://<ARL_HOST>:5173/mcp/sse`，请求头与证书选项同上。
- **本地方式（Stdio）**：从 ARL-Next「MCP 中心」导出 `arl_mcp.py`，传输方式选 `stdio`，命令 `python3`，参数填脚本**绝对路径**（例如 `/path/to/arl_mcp.py`），环境变量按需设置 `ARL_CA_BUNDLE` 或 `ARL_TLS_VERIFY=false`。

---

## 2. 十一项工具分层职责

### 只读发现、鸟瞰与检索层（权限域 `asset:read`，默认开放）

| 工具名 | 职责 | 关键参数 |
| :--- | :--- | :--- |
| `list_asset_groups` | 分页枚举资产组、纳管范围预览与 13 维精确资产计数（`site`/`domain`/`ip`/`service`/`vuln`/`nuclei_result`/`fileleak`/`wih`/`url`/`stat_finger`/`cert`/`cip`/`npoc_service`），获取 `scope_id` | `keyword`、`scope_type`（`all`/`domain`/`ip`/`mixed`）、`page`、`size` |
| `get_attack_surface_summary` | **一跳鸟瞰**指定资产组或扫描任务的攻击面全貌：13 维精确计数、Top Web 指纹（`stat_finger`）、Top 非标端口与网络服务、WIH 敏感情报类别分布（含高危凭据拆分）、Top C 段（`cip`）、NPoC 协议分布、HTTP 状态码分布及漏洞摘要 | `scope_id` 或 `task_id`（二选一且互斥）、`top_n`（1–50，默认 15） |
| `search_assets` | 跨 **10 类资产**分页条件检索：`site`、`domain`、`ip`、`vuln`（同时检索 PoC 漏洞与 Nuclei 结果）、`service`、`fileleak`、`wih`、`url`、`cert`、`npoc_service`；返回精简条目、`total`/`returned`（本页条数）、`total_matched`（精确匹配总数）及 `has_more` | `asset_type`、`scope_id`/`task_id`（互斥）、`query`、`finger`、`status_code`、`port`、`service_name`、`record_type`、`page`、`limit` |
| `get_asset_profile` | 跨集合聚合单目标（域名/IP/URL）五维画像：解析 IP、开放端口服务、Web 指纹、SSL 证书（含 `asset_cert` 兜底）、漏洞与敏感泄露；按域名查询时自动隔离同 IP 共享 CDN/WAF 的其他宿主到 `same_ip_sites` | `target`（必填）、`scope_id`（可选，已知资产组时强烈推荐传入以命中索引切片）、`task_id`（可选，与 `scope_id` 互斥） |
| `list_enterprises` | 分页枚举 ARL 资产库中**全部**企业全景测绘任务（`icp_task`，含尚未建资产组的企业），返回真实有效的 `synced_scope_id` 与 `has_asset_group` | `keyword`、`status`、`page`、`size` |
| `get_enterprise_profile` | 获取指定企业全景生态画像（备案网站、APP、小程序、公众号、微博、快应用、投资关系及关联资产组态势），支持按分类分页下钻 | `target`（必填）、`category`（`all`/`web`/`app`/`mapp`/`wechat`/`weibo`/`kapp`/`invest`）、`page`、`size`、`task_id` |
| `list_tasks` | 分页枚举常规扫描任务与产出统计，获取 `task_id` | `keyword`、`status`（`all`/`active`/`running`/`waiting`/`done`/`stop`/`error`/`abnormal`）、`page`、`size` |
| `get_task_status` | 查询单个 24 位 `task_id` 的实时状态、起止时间与资产统计 | `task_id`（必填） |
| `list_policies` | 分页枚举扫描策略模板与核心能力摘要，获取 `policy_id` | `keyword`、`page`、`size` |

### 受控调度层（权限域 `task:dispatch`，需全局开关与 Key 双重授权）

| 工具名 | 职责 | 关键参数 |
| :--- | :--- | :--- |
| `create_scan_task` | 向 ARL 调度队列提交常规资产扫描任务（内置 10 分钟同目标幂等去重；传 `scope_id` 可强制校验目标处于该资产组范围内） | `name`（必填）、`target`（必填）、`policy_id`（可选）、`scope_id`（可选，推荐传入以约束授权边界）、`force`（可选，默认 `false`） |
| `stop_scan_task` | 请求终止排队中或进行中的扫描任务 | `task_id`（必填） |

---

## 3. 黄金四步原则（避免上下文浪费、重复拉取与假阴性）

1. **先查上下文、缺鸟瞰再一跳鸟瞰（防重复调用）**：
   - 若上游任务指令、Planner 意图或已有 `facts` 中**尚未提供**目标 `scope_id` 的 13 维鸟瞰汇总，则第一步调用 `get_attack_surface_summary` 一次性拿到全维度计数、Top 指纹、Top 非标端口/服务、高危 WIH 类别、Top C 段与漏洞摘要。
   - 若上游意图或已有探索 `facts` **已经给出** `scope_id` 与鸟瞰统计结果，**禁止重复调用 `get_attack_surface_summary` 或 `list_asset_groups`**，直接进入结构化下钻，减少多 Worker 并发重复查询与配额消耗。
2. **用结构化参数直达目标（10 类精确检索，避免盲翻页）**：
   - 查特定 Web 指纹：`search_assets(scope_id=..., asset_type="site", finger="apollo-adminservice", limit=20)`，可叠加 `status_code=200`。
   - 查非标端口或网络服务：`search_assets(scope_id=..., asset_type="service", port=5601)` 或 `service_name="ssh"`；查 IP 端口：`asset_type="ip", port=22`。
   - 查敏感目录/备份文件：`search_assets(scope_id=..., asset_type="fileleak", status_code=200)`。
   - 查前端 JS 硬编码凭据/AK/JWT：`search_assets(scope_id=..., asset_type="wih", record_type="password")`（支持 `secret_key`、`GCP_AK_ID`、`jwt_token` 等）。
   - 查爬虫 URL/API 端点：`search_assets(scope_id=..., asset_type="url", query="/api")` 或 `status_code=200`。
   - 查 SSL 证书与 SAN：`search_assets(scope_id=..., asset_type="cert", query="...")` 或 `port=443`。
   - 查弱口令/敏感协议服务：`search_assets(scope_id=..., asset_type="npoc_service", service_name="mysql")`。
   - 查漏洞（同时覆盖 PoC 与 Nuclei）：`search_assets(scope_id=..., asset_type="vuln")`。
   - 翻页使用 `page=2, limit=20`，通过 `total_matched` 与 `has_more` 判定全量规模，严禁将本页 `total` 误报为全库总数。
3. **收敛单点画像扇出，注意 CDN 同 IP 隔离**：
   - 优先使用 `search_assets` 批量筛选目标，**仅对 Top 3–8 个最高价值入口调用 `get_asset_profile`**，严禁在单条 Worker 意图中对几十个主机逐台循环调用 `get_asset_profile` 导致超时或触发每分钟配额。
   - **已知目标资产组时，务必一并传入 `scope_id`**（如 `get_asset_profile(target="<domain_or_url>", scope_id="<scope_id>")`），直接限定在对应资产组 `asset_*` 集合的索引切片内检索，显著降低响应延迟。
   - 调用 `get_asset_profile(target="<domain_or_url>", scope_id="<scope_id>")` 时，`web` 仅包含当前主机自身站点；同 IP 共享 CDN/WAF 的其他宿主已隔离至 `same_ip_sites`（及 `_meta_same_ip_sites_total`），切勿把同 CDN IP 的旁站误判为当前目标的 Web 服务。
4. **查企业全貌先调 `list_enterprises`**：部分已完成企业测绘的实体尚未建立资产组（或资产组已删除），`list_asset_groups` 无法看到它们；排查库内企业列表时应先调用 `list_enterprises`，再对目标企业调用 `get_enterprise_profile`。

---

## 4. ARTEX `insert_assets` 精确写入映射规范（必读，防静默误分类）

从 ARL-Next 同步资产写入本地 ARTEX 资产库时，**严格使用 ARTEX `insert_assets` 实际支持的 6 种枚举类型**（`root_domain` / `subdomain` / `ip` / `app` / `service` / `endpoint`），**严禁编造 `domain`、`web_service`、`other_service` 等无效类型名**：

| ARL-Next 来源 (`asset_type`) | ARTEX `insert_assets` `type` | 必填/推荐字段 | 关键防呆约束 |
| :--- | :--- | :--- | :--- |
| 根域名 / ICP 备案主域 | `root_domain` | `domain` | 仅填主域名（如 `example.com`） |
| `domain`（子域名） | `subdomain` | `domain`（可选 `ip`） | 仅填 FQDN（如 `api.example.com`） |
| `ip` | `ip` | `ip` | 仅填 IPv4/IPv6 地址 |
| `site`（HTTP/HTTPS Web 站点） | `service` | `url`（必须以 `http://` 或 `https://` 开头）、`page_title`（映射自 `title`）、`status_code`（映射自 `status`）、`technologies`（映射自 `fingerprints`）、`ip` | 传 `http(s)://` `url` 时 ARTEX 自动归类为 `service:http` |
| `service` / `npoc_service`（非 HTTP 网络服务：SSH/MySQL/Redis/etcd/rsync/RDP/SMTP 等） | `service` | `ip`（或 `host`）、`port`（整数，映射自 `port_id`）、`service_name`（映射自 `service_name`/`scheme`，如 `ssh`/`mysql`/`etcd`）、`banner`（可含 `product`+`version`） | **严禁传入 `url` 字段！** ARTEX 只要检测到 `url` 非空就会将其强制归类为 `service:http`（例如传 `ssh://x:22` 会把 SSH 误写成 HTTP 服务） |
| `fileleak` / `url`（敏感路径与 API 端点） | `endpoint` | `url`（完整路径 URL）、`method`（默认 `"GET"`）、`status_code` | `method` 为必填项，未识别时默认填 `"GET"` |
| 企业生态 APP / 小程序 | `app` | `name`、`platform` | 需先存在对应企业归属 |

---

## 5. 五条典型实战编排链路

### 链路 A：按资产组快速定位高危暴露面（推荐默认链路）
1. 若上下文已有 `scope_id` 与鸟瞰结果则跳过本步；否则调用 `list_asset_groups(keyword="<目标名>")` 定位 `scope_id`，再调用 `get_attack_surface_summary(scope_id="<scope_id>", top_n=20)` 一跳获取 Top 指纹、Top 非标端口/服务、高危 WIH 类别、Top C 段、NPoC 协议与漏洞摘要。
2. 针对高危切入面精准下钻：
   - 高危组件：`search_assets(scope_id="<scope_id>", asset_type="site", finger="<指纹名>", limit=20)`
   - 非标端口/管理服务：`search_assets(scope_id="<scope_id>", asset_type="service", port=<端口号>, limit=20)`
   - 敏感泄露与凭据：`search_assets(scope_id="<scope_id>", asset_type="fileleak", limit=20)`、`search_assets(scope_id="<scope_id>", asset_type="wih", record_type="password", limit=20)`
   - 已知漏洞：`search_assets(scope_id="<scope_id>", asset_type="vuln", limit=20)`
3. 仅对筛选出的 Top 3–8 个高价值目标调用 `get_asset_profile(target="<url_or_domain>", scope_id="<scope_id>")` 完成单点深挖，再交由 ARTEX 后续验证。

### 链路 B：按既有扫描任务复盘产出
1. 调用 `list_tasks(status="done", page=1, size=20)` 找到目标扫描任务及其 `task_id`（状态文案统一为「进行中」「排队中」「已完成」「已停止」「异常失败」；处于阶段任务时标注为「进行中 · <阶段名>」）。
2. 调用 `get_attack_surface_summary(task_id="<task_id>")` 快速掌握本次任务产出的攻击面结构。
3. 按需使用 `search_assets(task_id="<task_id>", asset_type=...)` 与 `get_asset_profile(target="<target>", task_id="<task_id>")` 精准下钻。

### 链路 C：企业资产全量盘点与外围突破
1. 调用 `list_enterprises(keyword="<关键词或留空>")` 列出全部企业测绘任务（含未同步或已删资产组的企业）。
2. 调用 `get_enterprise_profile(target="<企业名或根域名>", category="all")` 获取各生态维度计数、核心样本及 `bound_scope`。
3. 按需分页下钻 `category="web"`（备案域名）与 `category="invest"`（控股子公司）；若存在有效 `synced_scope_id`，衔接链路 A 开展暴露面排查。

### 链路 D：ARL 资产全维度同步入库 ARTEX
1. 先获取（或复用已有）`get_attack_surface_summary(scope_id="<scope_id>")` 了解各维度资产规模。
2. 分别调用 `search_assets` 拉取 `site`、`service`（非标端口）、`fileleak`/`url`、`domain`/`ip` 分页样本。
3. 严格按第 4 节映射表批量调用 ARTEX `insert_assets` 写入 `root_domain`、`subdomain`、`ip`、`service`（Web 传 `url`，非 HTTP **严禁传 `url`**）与 `endpoint`（必传 `method`）。

### 链路 E：受控主动扫描与状态跟踪（需独立 `task:dispatch` 权限，仅推荐人工监督调用）
1. 先调用 `search_assets` 确认目标是否已有近期扫描覆盖，避免重复发扫。
2. 如需新建扫描，先调用 `list_policies()` 选择合适的 `policy_id`。
3. 调用 `create_scan_task(name="<任务名>", target="<目标>", policy_id="<policy_id>", scope_id="<授权资产组ID>")` 进入调度队列；传入 `scope_id` 可强制校验目标处于授权资产组边界内；10 分钟内相同目标默认触发幂等去重并返回已有任务 ID（如需强制重扫可显式传 `force=true`）。
4. 间隔调用 `get_task_status(task_id="<task_id>")` 跟踪执行进度直至进入「已完成」状态；若出现异常或需要提前结束，调用 `stop_scan_task(task_id="<task_id>")`。

---

## 6. 常见返回状态处理

- **`status: "not_found"`**：表示库内尚无该目标记录，不代表目标不存在；可检查拼写或走受控扫描补充覆盖。
- **`status: "duplicate"`**：`create_scan_task` 命中 10 分钟幂等去重保护，直接复用返回的 `task_id` 跟踪进度，切勿盲目循环重试。
- **HTTP `400` / `Unsupported asset_type`**：仅支持 10 种标准 `asset_type`（`site`/`domain`/`ip`/`vuln`/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service`）；切勿传入 `other_service`、`endpoint` 等 ARTEX 侧类型名。
- **`status: "denied"` / HTTP `403`**：表示当前 MCP Key 缺少 `task:dispatch` 权限或全局安全策略已关闭该工具，切勿反复重试，直接向操作者说明需在 ARL-Next「MCP 中心」授权。
- **HTTP `401`**：凭据失效、被吊销或过期，提示操作者更新 ARTEX MCP 配置中的密钥。
- **HTTP `429`**：触发每分钟调用配额限制，放慢调用节奏等待冷却后再试（多并发 Worker 场景建议在 ARL-Next「MCP 中心」提高 `rate_limit_per_min` 或为不同任务拆分独立 Key）。
