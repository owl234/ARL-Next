<div align="center">
  <p>
    <a href="./API_GUIDE_en.md"><b>English</b></a> |
    <b>简体中文</b>
  </p>
</div>

# ARL-Next REST API 调用与二次开发约定指南

> 本指南汇总了 ARL-Next 平台的 API 基础规范、鉴权机制、特殊 HTTP 方法约定、状态流转约束以及数据命名空间说明，供自动化脚本、CI/CD 流水线及安全编排系统对接参考。<br>
> 完整且实时的 OpenAPI / Swagger 接口文档，可在平台部署拉起后访问 `https://<your-arl-host>:5173/api/doc` 在线调试。

---

## 1. 基础规范与网关路由

- **基础路径**：后端接口统一以 `/api` 为前缀。
- **协议与端口**：生产环境下所有请求均通过前端 Nginx 网关反向代理，默认地址为 `https://<your-arl-host>:5173/api/...`。
- **响应体格式**：所有接口均返回 JSON 格式数据，标准顶层响应字段包含业务码 `code` 与提示信息 `message`：
  ```json
  {
    "code": 200,
    "message": "success",
    "data": { ... }
  }
  ```
  > [!IMPORTANT]
  > 客户端**不能仅凭 HTTP 200 状态码判定业务成功**，必须同时校验响应体中的 `code === 200`（或对应业务成功码）。

---

## 2. 身份鉴权与安全机制

- **Header 鉴权（必需）**：启用平台鉴权时，请在 HTTP 请求头中传入：
  ```http
  Token: <your-token>
  ```
- **URL 中不接受账号凭据**：所有 `/api/*` REST 接口已停用 `?token=`，避免完整账号凭据进入网关和代理日志（`/mcp/sse` 仅建议配合专用受限 MCP Key 且优先使用请求头）。受保护接口的认证拦截返回 HTTP 401 与 JSON `code: 401`；其他存量业务错误仍应检查 JSON `code`。
- **会话与迁移**：登录/刷新生成密码学随机令牌，有效期 24 小时；旧会话迁移时仅补一次 24 小时到期时间，重复启动不会续期。旧 MD5 密码在成功登录时升级为 scrypt，升级不重置已有密码。新建/重置账号不再使用固定初始密码；新密码长度为 12–1024 个字符。长期集成可配置独立的全权限 `API_KEY`，并在 MCP 客户端通过 `ARL_TOKEN` 使用；该 Key 仍需按管理制度轮换。
- **登录限速**：后端使用 MongoDB 原子计数，单账号每 5 分钟最多 10 次尝试，成功后清除账号计数；每个后端连接地址每分钟最多 60 次。生产网关另按实际客户端 IP 限制为每分钟 5 次、突发 5 次。超限返回 HTTP 429；后端同时提供 `Retry-After`。代理层限速不依赖客户端提供的转发头。
- **截图与文件**：截图需要同样的 Header 鉴权，前端获取 Blob 后显示并回收 URL。Nuclei 导出使用 Header 下载。大文件备份先通过已认证的 `POST /api/backup/download_ticket` 提交 `{"filename":"arl_backup_....tar.gz"}`，然后以 `GET /api/backup/download/<filename>?ticket=<ticket>` 下载。票据有效期 60 秒、仅限该文件、原子消费一次；账号登出、刷新令牌或 API Key 轮换后失效。票据不能访问其他 API；下载中断后重新申请票据。
- **更新服务**：控制操作仅接受 POST（请求体上限 64KB），令牌通过 `X-Update-Token` 或 JSON body 发送；`POST /api/system_config/request_update_token` 返回 5 分钟有效的控制令牌。查询网关状态（`GET /update_stream/auth_status`）与当前镜像源状态（`GET /update_stream/source_status`，返回 `registry_source`、`image_registry`、`image_tag`、`is_pinned_tag`、`update_in_progress`）时需先传 `{"purpose":"status"}` 获取独立状态令牌（服务端以有界多槽方式保存近期未过期状态令牌，避免并发查询互相覆写）。受控切换官方镜像源通过 `POST /update_stream/set_source`（JSON body `{"source":"aliyun"|"dockerhub"}`）执行，当更新/宿主机部署正在运行或 `.env` 配置了企业自定义私有仓时返回 HTTP 409 拒绝覆盖；触发更新（`POST /update_stream/trigger`）在版本标签被锁定为非 `latest`、已有在线更新或宿主机 `start-prod.sh` 在途时同样返回 HTTP 409（`error_code`: `pinned_tag` / `update_in_progress` / `deploy_in_progress`），成功触发后返回仅用于日志的 `log_token`，轮询 `/update_stream/log` 时放在 `X-Update-Read-Token` 请求头。只读令牌有效期 1 小时，摘要保存在宿主机 `/var/lib/arl-updater/read_token.json`（0600），容器重启不影响日志读取；每次更新会撤销上次的只读令牌。匿名日志读取和跨域通配访问已关闭。
- **安全红线**：严禁将真实 API Token 提交至公开代码仓库、Issue 讨论、公开运行日志或终端命令历史。
- **免鉴权环境**：若在测试或私有内网环境下于配置中关闭了平台鉴权，接口将跳过 Token 校验。对外开放部署时请务必确认网关与平台鉴权策略处于启用状态。

### 安全修复方案与验收范围

| 问题 | 修复措施 | 回归验收 |
| :--- | :--- | :--- |
| 备份解压越界 | 外层固定构件清单、SHA256、拒绝链接/特殊文件/重复成员；内层仅允许各自的截图、字典、插件目录；先暂存并校验所有构件及目标路径，再执行数据库覆盖恢复 | 路径穿越、软硬链接、目录错放、目标已有链接、哈希错误均在数据库恢复前拒绝；正常归档可还原 |
| favicon SSRF | HTTP(S) URL 校验、拒绝用户凭据、检查全部 DNS 地址和 IP/域名黑名单；连接固定到校验过的 IP，保留 Host/SNI，禁用重定向并限制响应为 2MB | 回环、链路本地、混合地址及黑名单目标不发请求；直连与代理均使用已校验的字面 IP |
| 第三方凭据 TLS | 通用请求默认验证证书；扫描目标显式选择自签兼容，且使用隔离连接池 | 不可信证书收不到 API 凭据，包括先访问自签扫描目标再访问 API 的情况 |
| 截图匿名读取 | 后端统一鉴权，前端携带请求头取图并设置私有不可缓存响应 | 匿名 401，合法凭据能显示和预览 |
| 下载 URL 泄露 Token | Header 下载与资源限定的短时单次票据 | 过期、重复使用、跨文件或会话撤销后的票据均失败 |
| 黑名单范围绕过 | 对完整 IP 区间/CIDR 检查交集，解析或策略读取失败时拒绝 | 范围中任意地址被禁止即阻止扫描 |
| CSV 公式注入 | 对数据和表头中的公式触发前缀按文本转义 | 包括带空白、制表和换行前缀的公式值 |
| 登录安全基线 | 随机初始密码、scrypt、失败限速、会话到期与凭据撤销 | 旧密码成功登录后升级；现有账号不被启动脚本重置 |
| 更新日志匿名读取 | 独立、短期、只读令牌；控制令牌限制用途和到期时间 | 匿名读取拒绝；后端不可达时有效日志令牌仍可用；状态令牌不能执行更新 |
| MCP 导出代码拼接 | 校验服务端 Origin，并将凭据作为字符串字面量序列化 | 恶意 Host 被拒绝；特殊字符 API Key 不能变为 Python 语句 |

升级应同步交付后端、前端网关和宿主机 updater。旧的 `?token=` 调用方需迁移到请求头；含链接或非标准构件的历史备份需先整理为标准归档。备份可能包含可执行的 Python PoC，只应恢复可信来源的归档；SHA256 用于完整性检查。第三方私有 API 使用自签证书时，应挂载可信 CA 并配置 `REQUESTS_CA_BUNDLE`，不得关闭 API 的 TLS 校验。本次 SSRF 修复限定 favicon 抓取链路；扫描浏览器、PoC 等执行环境仍应与管理网和云元数据网络隔离。回退到旧版会重新暴露本节列出的风险。

隔离回归入口：安装后端依赖及 `pytest`、`mongomock` 后运行 `python backend/test/run_security_regressions.py`。测试使用 MongoDB 替身、临时文件和本机 HTTP/TLS 服务，不触发真实扫描或部署操作。前端文件鉴权测试可在 `frontend/` 中运行 `node --test test/authenticatedFiles.test.js`。

---

## 3. 任务操作约定与状态流转约束

> [!WARNING]
> ARL-Next 任务管理接口包含部分由于历史兼容保留的特定 HTTP 方法与前置状态约束，对接时请务必遵循以下规范，避免盲目猜测 RESTful 动词。

### 核心任务接口速查表

| 操作事项 | HTTP 方法及完整路径 | 请求参数 / 请求体格式 | 状态要求与注意事项 |
| :--- | :--- | :--- | :--- |
| **查询任务列表** | `GET /api/task/` | 查询参数：`target`、`status`、`asset_yield`、`asset_types`、`statistic.*`、`page`、`size`；可追加 `include_statistics=1` | 分页返回任务列表；支持按资产产出状态（`has_asset` / `no_asset`）、资产维度 OR 过滤及 6 维数值比较 |
| **查询扫描任务统计** | `GET /api/task/statistics` | 无 | 仅返回各状态任务数量汇总，不遍历任务详情 |
| **查询企业任务统计** | `GET /api/icp/task/statistics` | 无 | 仅返回企业工商/ICP 任务的全局状态统计 |
| **停止单个任务** | `GET /api/task/stop/<task_id>` | URL 路径参数：`task_id` (24位十六进制) | ⚠️ **注意：此接口使用 GET 方法执行状态变更**（终止任务执行），切勿误认为只读接口，亦不要使用 `POST` 或 `DELETE` |
| **批量停止任务** | `POST /api/task/batch_stop/` | JSON：接口文档所示请求体 | 批量停止指定任务列表 |
| **停止单个企业任务** | `GET /api/icp/stop/<task_id>` | URL 路径参数：`task_id` (24位十六进制) | ⚠️ **注意：此接口使用 GET 方法执行状态变更**；终止 `osint-service` 测绘协程并释放关联资产组更新锁；已结束任务返回错误码 `105` |
| **批量停止企业任务** | `POST /api/icp/batch_stop/` | JSON：`{"task_ids": ["<task_id>"]}`（兼容 `task_id` 字段） | 逐项终止活跃企业测绘任务并释放关联资产组更新锁，自动跳过已结束任务，返回 `stopped_ids` / `skipped_ids` / `failed_ids` 明细 |
| **断点续跑企业任务** | `POST /api/icp/resume/<task_id>` | URL 路径参数：`task_id` | 仅允许处于 `stop` 或 `error` 且存在未完成 `recon_checkpoint` 的任务；原位恢复剩余主体与维度测绘，保留已入库资产 |
| **原位补全缺失详情** | `POST /api/icp/backfill_details/<task_id>` | URL 路径参数：`task_id`；可选 JSON：`{"query_types": ["app", "mapp", "kapp"]}` | 仅允许终态任务；取消单批 100 条截断上限，原位补全 `serviceName` 为空的条目（对 `dataId=0` 或已轮换失效记录按备案号重刷最新 `dataId`），并执行跨源同名合并与统计校准，不新建任务 |
| **删除任务** | `POST /api/task/delete/` | JSON：`{"task_id": ["<task_id>"], "del_task_data": false, "del_synced_asset": false}` | ⚠️ **前置条件约束**：仅允许删除处于 `done`、`stop` 或 `error` 结束态的任务；进行中任务将返回错误码 `104`。`del_synced_asset` 默认为 `false`（保留资产组台账），仅在同时指定 `del_task_data: true` 时生效，清理仅由被删任务独占同步至资产组的记录并重算派生统计 |
| **重启任务** | `POST /api/task/restart/` | JSON：`{"task_id": ["<task_id>"]}` | 仅允许重启已结束的任务 |
| **立即执行计划任务** | `POST /api/task_schedule/run/` | JSON：`{"_id": ["<schedule_id>"]}` | 立即将所选扫描计划任务派发进入调度队列（不限当前计划状态），派发成功后原子递增 `run_number` 并刷新 `last_run_date`（周期计划处于 `scheduled` 时同步重算 `next_run_date`）；空列表或非法 ID 返回业务错误 |

### 任务目标格式 (`target`)

`POST /api/task/` 的 `target` 字段可一次提交多个目标，用逗号、空格或换行分隔，支持以下格式：

| 格式 | 示例 | 处理方式 |
| :--- | :--- | :--- |
| 域名 | `example.com` | 每个域名单独创建一个域名任务 |
| IPv4 / CIDR / IP 区间 | `192.0.2.1`、`192.0.2.0/24`、`192.0.2.1-192.0.2.15`、`192.0.2.1-15` | 同一批的 IP 目标合并为一个 IP 任务 |
| http / https URL | `https://a.example.com:8090/abc?q=123` | 提取主机名 `a.example.com`，按单 IPv4 或普通域名创建任务；端口和路径作为站点种子 `https://a.example.com:8090/abc` 直接探测 |

URL 的解析规则：

- 只接受 `http://` 和 `https://`（不区分大小写），其他 scheme（如 `ftp://`、`file://`）按无效目标拒绝；
- 主机名去掉用户信息、端口、路径、查询参数和片段后作为任务目标，任务按所选策略扫描该主机。端口非空时仅接受 `1`–`65535`（拒绝 `:0`、超范围或非数字端口，保留 RFC 3986 空端口写法如 `http://example.com:/`）；
- 从 URL 提取的主机位仅接受单个 IPv4 或标准域名，不支持 IPv6（如 `http://[2001:db8::1]/`）、IPv4 区间（如 `http://192.0.2.1-15/`）或 `{fuzz}` 模板（如 `http://{fuzz}.example.com/`）；
- 提取出的主机名与直接输入的目标走同样的检查：IP 黑名单、禁止域名、系统黑名单，关联资产组时还会校验范围；任务记录的 `target` 保存主机名；
- 同一批目标按主机名去重，例如 `example.com` 与 `https://example.com/login` 只创建一个任务；
- 任一目标无效时整批拒绝，不创建任何任务；
- 逗号是目标分隔符，查询参数中含逗号的 URL 会被切开，提交前请删去这部分查询参数。

URL 的端口和路径（站点种子）：

- URL 带非缺省端口或非根路径时，该地址写入对应任务的可选参数 `options.seed_sites`。站点发现阶段结束后，按 `scheme://主机[:端口][/路径]` 探测，存活的种子直接并入站点列表，参与站点识别、截图、WIH、PoC、文件泄露和 Nuclei 等后续步骤，不需要端口扫描先发现该端口。带路径站点的现有规则不变：PoC、文件泄露和 Nuclei 以地址所在目录为目标，站点爬虫只处理不带路径的站点；
- 目标中没有 URL，或者 URL 都是缺省端口加根路径时，任务参数中不出现 `seed_sites` 和 `blocked_seed_sites`，执行过程与之前相同；
- 任务参数保存输入时的路径和查询参数，用于核对站点黑名单，用户信息和片段不保存；接口返回、Webhook 和日志只显示探测地址。探测时不带查询参数，路径区分大小写，并归一化为实际请求的形式（消去 `.` 和 `..`，还原不必要的百分号编码），探测地址相同的只探测一次；探测地址超过 200 个字符，或者带查询参数的完整地址超过 2000 个字符时，只按主机名处理；
- 端口在策略排除端口（`exclude_ports`）中，或者命中站点黑名单的地址不会探测，写入可选参数 `options.blocked_seed_sites`，创建任务的返回和任务详情里可以看到。排除端口与是否开启端口扫描无关；站点黑名单按输入的写法、添加站点接口使用的小写写法和实际探测的地址分别核对，任一命中即不探测；探测地址相同、只有查询参数等写法不同的几条 URL 一起核对，有一条命中就不探测这个地址，与先后顺序无关。对应的主机名仍会创建任务；
- 单次提交最多 500 条种子，查询参数不同的分别计数，超过时整批拒绝并返回错误；
- `seed_sites` 由服务端从 `target` 生成，不接受调用方直接传入。种子的主机必须是该任务的目标主机。任务执行到站点阶段时，会重新核对主机、排除端口、IP 黑名单、禁止域名、系统黑名单和站点黑名单；域名解析到的 IP 有一个在黑名单中就不探测；
- 重启任务时，`seed_sites` 和 `blocked_seed_sites` 中的地址一起重新核对，黑名单规则删除后之前未探测的地址会恢复探测；计划任务的 `target` 会同时保存主机名和种子地址，每次执行时重新解析和核对。

示例：

```json
{"name": "URL 目标示例", "target": "https://a.example.com:8090/abc?q=123\nhttp://192.0.2.10:8080/x\nexample.com"}
```

上例创建 3 个任务：`a.example.com` 和 `example.com` 两个域名任务，以及包含 `192.0.2.10` 的 1 个 IP 任务。

同样的规则适用于 `POST /api/task/policy/`（`task_tag` 为 `task`）、`POST /api/task_schedule/`（`task_tag` 为 `task`）、`POST /api/asset_domain/` 的 `domain` 字段（仅接受域名或域名 URL，传入 IP 或 IP URL 将显式拒绝）以及 MCP 工具 `create_scan_task`。其中 `POST /api/asset_domain/` 只使用主机名，不产生站点种子；其余入口都支持站点种子。风险巡航任务和添加站点接口原本就接受完整 URL，行为不变；资产组范围（`/api/asset_scope/`）的新建和追加仍只接受域名或 IP/CIDR/IP 区间。

### 新建任务与策略下发关联资产组

新建资产侦查任务（`POST /api/task/`）或通过策略下发任务（`POST /api/task/policy/`）时，均支持可选传入 `related_scope_id` 将任务按次关联至单个已有资产组，也可保持不关联。选择后，任务完成会通过资产同步流程将结果自动同步到该资产组，不创建周期监控，也不自动扩展资产组范围。

`POST /api/task/` 与 `POST /api/task/policy/` 可选 JSON 字段示例：

```json
{"name": "边界资产探测", "target": "www.example.com", "related_scope_id": "<asset_scope_id>"}
```

- **范围与归属校验**：
  - **IP 目标格式与规范化（资产组与侦查任务统一）**：`POST /api/asset_scope/`、`POST /api/asset_scope/add/`、`POST /api/asset_scope/update/`、`POST /api/task/`、`POST /api/task/policy/`（`task_tag="task"`）及监控任务均支持单 IP、CIDR 与 IPv4 区间（全写如 `192.0.2.1-192.0.2.15`、跨 C 段如 `192.0.2.250-192.0.3.5` 与同 C 段简写如 `192.0.2.1-15`）。服务端入库及派发时统一规整：同 C 段简写转为全写 `起始IP-结束IP`，起止相同收敛为单 IP，显式 CIDR 规整为标准网络地址（`/32` 收敛为单 IP），即使区间恰好对齐 CIDR 边界也保持区间原貌存储；Nmap 端口扫描执行前自动将 IPv4 区间透明拆分为精确 CIDR 列表。范围归属判定（`ip_in_scope`、`GET /api/task/sync_scope/`、`POST /api/asset_site/`）统一采用闭区间并集覆盖语义；资产组录入不做黑名单拦截（允许纳管内网资产组），扫描任务派发与执行阶段按黑名单策略校验区间交集。
  - 资产侦查任务（`POST /api/task/` 与 `POST /api/task/policy/` 中 `task_tag="task"`）：批量创建前校验资产组存在性及全部域名、IP/CIDR/IPv4 区间目标是否落在资产组范围内；保留系统原有目标与黑名单校验。越界时 `POST /api/task/policy/` 返回业务错误码 `TaskTargetNotInScope` 并在 `data.out_of_scope` 返回越界目标清单。
  - 风险巡航任务（`POST /api/task/policy/` 中 `task_tag="risk_cruising"`）：
    - 支持传入 `use_scope_sites: true`（需搭配有效 `related_scope_id`）由后端在校验策略与资产组后单请求原子打包该组全部 `asset_site` 生成结果集（派发异常自动回滚清理，避免残留孤儿结果集）；亦继续支持外部传入 `result_set_id`（`GET` / `POST /api/asset_site/save_result_set/` 生成的结果集会持久化 `scope_id`，跨组结果集将被拒绝）。任务文档记录 `result_set_scope_id` 与 `related_scope_name`。
    - 手工传入 `target` 时，统一拦截 CIDR 网段/IP 区间（返回 `code: 400` 及 `data.invalid_targets`，引导先执行资产侦查或填写具体 URL/单 IP/域名）及黑名单 IP/禁止域名；若绑定 `related_scope_id`，按主机名与单 IP 执行严格范围校验，并按 Origin（`scheme://host[:port]`）兼容该资产组 `asset_site` 已沉淀站点（含带路径 URL）及 `asset_ip`，越界返回 `TaskTargetNotInScope` 与 `data.out_of_scope`。
  - 重启关联任务时保留组 ID，重新校验当前范围，并清除新任务的旧同步状态。

任务列表的资产组列区分完成后同步、等待同步、同步中、已同步和同步失败；失败原因在提示中展示（同步失败状态支持点击重试）。扫描结果与同步状态独立保留，选择了资产组不代表已经同步成功。同步前再次检查资产组是否存在及任务目标范围；资产组被删除或范围收缩时不继续同步。

`POST /api/task/sync/` 支持已结束的域名、IP 与风险巡航（`risk_cruising`）任务，参数为 `task_id`、`scope_id`；仍需完整范围与归属校验（结果集在巡航执行期被消费后，同组同步以 `result_set_scope_id` 归属与资产组仍存在为准，避免被带路径漏洞或 301 跳转误拦截；跨组手动同步按任务产出目标严格校验目标资产组边界）。同步任务派发前记录等待状态，派发失败记录原因。自动同步和手动同步成功后记录 `synced_scope_id` / `synced_scope_name` 及 `sync_summary`（包含 `total_new` 新增计数、`total_update` 存量更新计数与按资产维度的 `new` / `update` 明细），失败时记录 `sync_error`，不自动重试。对于非核心阶段发生的局部异常，任务仍保留已发现资产并正常进入终态，同时在 `error_msg` 与 `phase_errors` 字段记录分阶段异常明细；核心发现阶段失败则使任务进入 `error` 状态。

任务创建支持按资产组圈定范围；Nuclei YAML/ZIP 导入由 PoC 管理页提供，此处不再重复实现。

### 端口扫描存活探测策略 (`host_discovery_mode`)

`POST /api/task/`（顶层字段 `host_discovery_mode`）、`POST /api/policy/add/` 与 `POST /api/policy/edit/`（位于 `policy.ip_config.host_discovery_mode`）支持设置端口扫描前的主机存活探测模式，同时支持通过 `GET /api/task/?options.host_discovery_mode=<mode>` 按策略筛选任务：

| 取值 | 行为说明 |
| :--- | :--- |
| `skip`（默认，缺失或空值时按此处理） | 跳过存活探测，直接使用 `-Pn` 扫描端口，降低禁 ping 且仅开放非标端口主机被跳过的风险 |
| `probe` | 先执行存活探测（`-PE -PS<alive_port>`），仅对响应探测的主机继续扫描，适用于稀疏大网段 |

> **约束说明**：写接口仅接受 `skip` / `probe`（省略、`null` 或空串默认归一化为 `skip`），传入其他非空值将被服务端拒绝。历史存量活跃配置（`policy`、`scheduler`）中的 `auto` 会在启动迁移与运行时读取时平滑转换为 `skip`，历史任务文档保留原值。启用 `-PE -PS` 探活时，系统会自动从常用探测端口集（`port_alive.txt`）中剔除 `exclude_ports` 所列端口；若探测端口全部被排除，则退化为仅发送 `-PE` 探测。

示例（对稀疏网段手动开启先探活再扫）：

```json
{"name": "稀疏网段扫描", "target": "192.0.2.0/24", "port_scan": true, "port_scan_type": "top100", "host_discovery_mode": "probe"}
```

### 端口扫描字典联动 (`port_scan_type` / `port_custom`)

`POST /api/task/`（顶层字段 `port_scan_type`）、`POST /api/policy/add/` 与 `POST /api/policy/edit/`（位于 `policy.ip_config.port_scan_type`）统一使用系统设置「字典武器库」中的端口字典（如 `port_top100.txt`、`port_top1000.txt`、`port_custom.txt`、`port_all.txt` 或用户自建的 `port_*.txt`），任务执行时动态实时读取对应字典文件（内置别名 `top100` / `top1000` / `all` / `custom` 与历史别名 `test` 均自动映射至对应字典）：

| 配置组合 | 执行期行为说明 |
| :--- | :--- |
| `port_scan_type: "port_custom.txt"`（或 `"custom"` 且未传/留空 `port_custom`） | 执行时实时读取系统设置维护的 `port_custom.txt`；若字典为空，回退至默认端口 `80,443` |
| `port_scan_type: "custom"` 且显式传入非空 `port_custom`（兼容历史策略/外部调用） | 按策略中保存的 `port_custom` 端口串执行（经 `build_port_custom` 校验）；通过前端编辑页重新保存策略后将切换为 `port_custom.txt` 并清空 `port_custom` |
| 其他 `port_*.txt` 字典（含自建端口字典） | 执行时实时读取对应端口字典文件；切换为非 `custom` 类型时自动清空策略内历史 `port_custom` 残留 |

### 站点截图开关 (`site_capture`)

`POST /api/task/`（顶层字段 `site_capture`）、`POST /api/policy/add/` 与 `POST /api/policy/edit/`（位于 `policy.site_config.site_capture`）支持控制 ASM 任务是否执行无头浏览器页面截图；所有基于策略下发的任务（策略侦察、风险巡航、计划任务、资产组域名/IP 监控与一次性扫描、手动添加站点/域名、Fofa 及 MCP 调度）均自动继承策略中的 `site_capture` 配置：

| 取值 | 行为说明 |
| :--- | :--- |
| `true`（默认，缺失或 `null` 时按此处理） | 对存活且未被识别为默认后端（`catch_all`）的站点执行无头浏览器截图并写入 `/image/<task_id>/<file>.jpg` |
| `false` | 跳过截图阶段，站点文档 `screenshot` 字段写入空串 `""`；同步至资产组时若存量站点已有历史截图，将予以保留而不覆盖抹除 |

> **边界说明**：WIH 独立监控（对新增子域的存活站点补截）与站点变更监控（轻量 HTTP 巡检，不截图）不绑定扫描策略，维持既有行为；被 `catch_all` 机制识别的默认后端站点即使开启 `site_capture` 也会跳过截图。

示例（关闭截图以加快大批量侦察任务执行）：

```json
{"name": "快速资产探测", "target": "example.com", "port_scan": true, "site_identify": true, "site_capture": false}
```

### 任务生命周期与删除最佳实践

若需通过自动化脚本删除进行中的任务，必须严格执行两阶段操作：
1. 先调用 `GET /api/task/stop/<task_id>` 将任务终止至 `stop` 状态；
2. 校验任务状态确认进入终态后，再调用 `POST /api/task/delete/` 提交删除。直接对进行中或排队中任务请求删除将被服务端拒绝并返回 `{"code": 104, "message": "任务运行中"}`。

### 任务资产产出筛选 (`asset_yield` / `asset_types` / `statistic.*`)

`GET /api/task/` 支持基于 `task.statistic` 核心 6 维可见资产（`site_cnt`、`domain_cnt`、`ip_cnt`、`wih_cnt`、`vuln_cnt`、`nuclei_result_cnt`）筛选有效任务或无产出任务，并与 `status` 及数值条件正交组合：

| 参数 | 取值与行为说明 |
| :--- | :--- |
| `asset_yield=has_asset` | 匹配核心 6 维资产计数任一 `> 0` 的任务（不限任务状态） |
| `asset_yield=no_asset` | 匹配处于终态（`done` / `stop` / `error`）且核心 6 维计数均为 `0`（或缺失）的任务；与进行中/排队状态（如 `status=active`）叠加时交集返回空集 |
| `asset_types=<dims>` | 逗号分隔白名单：`site`、`domain`、`ip`、`wih`、`vuln`、`nuclei`（兼容 `nuclei_result` 别名），多选按 **OR（满足任一 > 0）** 匹配；全部为非法取值时 fail-closed 返回空集 |
| `statistic.<key>` / `__gt` / `__lt` | 数值精确/范围过滤（AND 组合），支持 `site_cnt`、`domain_cnt`、`ip_cnt`、`wih_cnt`、`vuln_cnt`、`nuclei_result_cnt`（注意大于/小于为双下划线后缀，如 `statistic.ip_cnt__gt=0`） |

### 统计指标参数 (`include_statistics=1`)

- 在调用 `GET /api/task/?include_statistics=1` 或 `GET /api/icp/task?include_statistics=1` 时，响应结构中将附加 `statistics` 字段：
  ```json
  {
    "total": 120,
    "running": 2,
    "waiting": 1,
    "done": 110,
    "error": 5,
    "stop": 2,
    "active": 3,
    "abnormal": 7
  }
  ```
  - `active`：活跃任务总数（`running + waiting`）。
  - `abnormal`：非正常结束任务总数（`error + stop`）。
  - `running`：对于扫描任务，涵盖了端口扫描、服务识别、风险巡航等各阶段中间态。
  - **统计范围**：统计数据是按对应任务集合全局聚合计算的，不随当前分页或关键词筛选发生变动。
- **容错降级设计**：若后端在统计聚合阶段遇到偶发异常，列表主数据依然会正常返回，并附加 `statistics_error: true`（省略 `statistics` 字段）。客户端应做容错兜底，保留上一轮有效统计值，避免界面闪烁或误显为零任务。

---

## 4. 查询结果的命名空间隔离规范

ARL-Next 将资产数据分为**任务临时成果**与**资产组归档资产**两个独立的数据集，在接口路径上存在明确的命名空间隔离：

| 资产类型 | 单任务检索命名空间 (按 `task_id`) | 资产组检索命名空间 (按 `scope_id`) |
| :--- | :--- | :--- |
| **子域名** | `/api/domain/` | `/api/asset_domain/` |
| **IP 地址** | `/api/ip/` | `/api/asset_ip/` |
| **Web 站点** | `/api/site/` | `/api/asset_site/` |
| **其他维度** | `/api/wih/`、`/api/vuln/`、`/api/fileleak/` 等 | `/api/asset_wih/`、`/api/asset_vuln/` 等 |

> [!NOTE]
> - 按任务查询时，入参必须指定对应探测的 `task_id`；
> - 按资产组查询时，入参必须指定目标资产组的 `scope_id`；
> - 两个命名空间对应不同的 MongoDB 底层持久化集合与联合索引，字段定义与筛选维度请以 `/api/doc` 最新说明为准。

### WIH 接口候选（静态识别）

在当前生效的 `WIH_RULE_PATH` 规则文件中新增或启用以下规则，然后运行已有的 WIH 任务：

```yaml
rules:
  # 保留其他已有规则，仅新增或修改这一项。
  - id: api_endpoint
    enabled: true
```

此规则默认关闭，不替代已有的 `path`、URL 或敏感信息规则。仅启用 `enabled` 时复用已下载的页面内联脚本和外部 JS，不请求候选接口。主动采集需要单独启用下文的 `probe`。

- 支持静态字符串参数的 `fetch`、`window.fetch`、`globalThis.fetch`、`axios(config)`、`axios(url, config)`、`axios.request(...)` 和 `axios.get/post/put/patch/delete/head/options(...)`。
- Fetch 相对地址按页面实际响应地址及首个 `<base href>` 补全，外部 JS 位于 CDN 时也不使用 CDN 目录。Axios 按调用内明确的 `baseURL` 拼接，保留 `/v1` 等路径前缀；未能确定基址时保留原始路径，`api_request.url` 为 `null`。未知方法记为 `UNKNOWN`。
- 不执行动态表达式，不推断变量、字符串拼接、带插值的模板、Axios 实例别名、运行时 defaults 或拦截器。无法静态确认的表达式不会被标为完整接口；原有 WIH 规则继续按原方式提取。
- 每个站点最多新增 200 条候选；每段脚本最多处理 100,000 个词法单元，单个调用最多处理 512 个词法单元，单个字符串最多解码 8,192 个源字符。达到上限只停止附加接口提取，不停止原有 WIH 扫描。该提取器是有明确语法范围的静态分析，并非完整 JavaScript 解析器。

结果复用 `/api/wih/`（任务）和 `/api/asset_wih/`（资产组），可按 `record_type__eq=api_endpoint` 筛选，再用 `content=POST` 或路径片段缩小范围。`content` 包含方法、补全后的地址及原始路径，`source` 保留来源和脚本内行号；内联脚本行号相对于提取后的脚本文本。示例：

```json
{
  "record_type": "api_endpoint",
  "content": "GET https://app.example.test/api/users [path: /api/users]",
  "site": "https://app.example.test/",
  "source": "https://cdn.example.test/app.js [script:line 12]",
  "risk_level": "LOW",
  "api_request": {
    "method": "GET", "path": "/api/users", "url": "https://app.example.test/api/users",
    "client": "fetch", "line": 12, "verified": false
  }
}
```

`verified: false` 表示尚未收到候选接口的 HTTP 响应；`LOW` 为现有 WIH 分类中的低风险候选。`api_request` 为可选附加信息，历史记录无需回填，旧记录的序列化和去重标识保持原样。同一方法、原始路径和补全地址的候选复用现有站点级去重，保留首次来源，不合并不同方法。

列表和对应的 `/export/` 共用筛选参数；单项、任务批量及资产组批量 WIH 文本导出均保留接口候选的来源，其他类型的导出格式保持原样。

### WIH 接口可达性与响应采集

在上述内置规则中同时启用两个布尔开关，随后运行 WIH 任务：

```yaml
rules:
  - id: api_endpoint
    enabled: true
    probe: true
```

`probe` 默认 `false`。仅配置 `probe`、禁用规则、使用自定义 `pattern` 或填写字符串 `"true"` 均不会开启主动采集。

- 只请求与任务原始 `site` 的协议、主机、有效端口完全相同的完整 GET、HEAD 候选；相对路径须先能按静态规则补全。跨域 API、不同端口、页面跨域重定向后生成的接口仍保留为候选，但不自动扩展扫描范围。
- 保留原始方法，不将 POST、PUT、PATCH、DELETE、OPTIONS 或 UNKNOWN 改为 GET。请求不带请求体、页面 Cookie、脚本认证头或 netrc 认证；沿用 WIH 的显式代理与 TLS 证书校验设置。URL 的路径和查询参数按提取结果发送。
- 每站点最多探测 20 个不同的 `(method, url)`，重复候选复用结果。同源重定向最多跟随 3 次，每次发送前校验同源、循环及现有 `api_endpoint` 排除规则；跨域、不同端口、协议变化和含用户密码的地址会停止跟随。
- 连接及读取超时分别为 3 秒；每个候选按 10 秒、每个站点按 60 秒的预算，在请求前及正文读取期间检查。底层 DNS、连接和阻塞读取仍受网络库行为影响，这些预算不构成任务总时长的硬上限。配额用尽或采集失败不删除静态候选，也不影响先行完成的原有 WIH 提取。
- 保存最后一次已收到的 HTTP 响应状态、URL、UTC 检查时间、耗时和重定向链。仅保存 Content-Type、Content-Length、Server、Allow 四种响应头，各最多 1,024 字符，不保存 Set-Cookie 等认证头。GET 文本响应最多保留 16 KiB 解码前字节的摘要；JSON、XML、JavaScript 等按文本处理，HEAD、二进制及未知类型不读取正文。摘要可能包含敏感数据，沿用现有 WIH 接口鉴权；不会执行或渲染其中的 HTML、脚本。

响应通过现有 `/api/wih/` 和 `/api/asset_wih/` 的 JSON 列表返回，位于 `api_request.probe`。本阶段未新增响应详情界面、接口截图或漏洞判断，文本导出也不附带响应正文。示例：

```json
{
  "verified": true,
  "probe": {
    "state": "responded", "method": "GET", "status_code": 403,
    "url": "https://app.example.test/api/users",
    "last_attempt_url": "https://app.example.test/api/users",
    "checked_at": "2026-01-01T00:00:00+00:00", "elapsed_ms": 12,
    "headers": {"content-type": "application/json"}, "redirects": [],
    "body_preview": "{\"error\":\"forbidden\"}", "body_bytes": 21, "body_truncated": false
  }
}
```

`state=responded` 和 `verified=true` 仅证明收到 HTTP 响应，401、403、404、5xx 同样会记录，不能证明接口有效、无需认证或存在漏洞。重定向停止时用 `redirect_stop` 说明原因；后续一跳失败会保留上一跳响应，在 `error` 和 `last_attempt_url` 中标明失败，不能据此认定最终地址可达。正文读取失败仍保留状态和已读摘要，使用 `body_error`、`body_truncated` 标记不完整。

未收到任何 HTTP 响应时 `state=error`，`error` 区分 `timeout`、`connection_error`、`tls_error`、`request_error`、`time_budget`，不保存异常原文。未尝试的候选为 `state=skipped`，`reason` 区分 `unsupported_method`、`unresolved_url`、`outside_origin`、`excluded`、`site_quota`、`site_budget`。资产组监控会刷新已有候选的本次采集状态，不因状态变化重复发送新增通知；关闭主动采集后的静态扫描保留先前响应，响应时间以 `checked_at` 为准。新增嵌套字段均为可选，不需迁移或回填历史数据。

### 维度计数接口与多资产组 / 集团范围检索

`GET /api/asset_overview/count` 一次性返回底层 13 个资产集合的维度计数，用于客户端渲染维度页签的数量徽标，避免为每个维度单独发起计数请求。支持可选查询参数 `scope_mode`、`scope_id`、`scope_ids` 与 `group_id`（后三者互斥）：

- **默认 / `scope_mode=all`（省略范围参数）**：统计全局无前缀资产集合（`site`、`domain`、`ip` 等 13 个集合，含未纳管独立任务）的聚合总量；
- **`scope_mode=managed`**：统计全部已纳管资产组（13 张 `asset_*` 台账集合全量）的维度总量；
- **`scope_id=<asset_scope_id>`**：统计单个资产组下 `asset_*` 集合的维度总量；
- **`scope_ids=<id1,id2,...>`**：统计最多 100 个指定资产组并集在 `asset_*` 集合中的维度总量；
- **`group_id=<group_id|unassigned>`**：展开指定集团（或 `unassigned` 未归属集团）下属资产组，统计其在 `asset_*` 集合中的维度总量；空集团直接返回全 `0`，不回退全表。

全部 13 个 `/api/asset_*/` 列表、导出与 `/api/asset_site/save_result_set/` 接口均同步支持 `scope_id`、`scope_ids`（逗号分隔，最多 100 个 24 位 ObjectId）与 `group_id`（24 位集团 ID 或 `unassigned`），互斥传参或非法 ID 返回 HTTP 400：

- **台账行归属补齐**：`/api/asset_*/` 返回单页记录时，后端按当页唯一 `scope_id` 单次批量查询 `asset_scope` 补齐 `scope_name`（及可选 `group_name`）；
- **跨组统计口径**：除 `asset_stat_finger` 按指纹名跨组汇总计数外，其余 `asset_*` 维度（含 `asset_service`、`asset_cip`）按资产组台账行返回，跨组不合并，与 `/api/asset_overview/count` 的计数口径保持一致；
- **URL 正文长度筛选对齐**：`GET /api/asset_url/` 与 `GET /api/asset_url/export/` 已同步支持 `content_length__gt` 与 `content_length__lt`；
- **前端「资产搜索」四档数据范围**：页面顶部支持在「全库（含独立任务）」「全部已纳管资产组」「按集团」「指定资产组」间切换，并与 URL query（`scope_mode`、`group_id`、`scope_id`）双向同步；仪表盘「站点总量 / Top 指纹」卡片下钻默认携带 `scope_mode=managed`，与 `asset_site` 统计口径保持一致。

响应示例：

```json
{
  "code": 200,
  "message": "success",
  "counts": {
    "site": 12800, "domain": 45600, "ip": 9800, "cert": 3200,
    "service": 15400, "fileleak": 210, "url": 76200, "vuln": 540,
    "npoc_service": 1300, "cip": 860, "stat_finger": 320,
    "nuclei_result": 97, "wih": 44
  }
}
```

> [!IMPORTANT]
> - 省略范围参数（`all`）返回的是**全局无前缀集合聚合口径**，而 `scope_mode=managed` 或传入 `scope_id` / `scope_ids` / `group_id` 返回的是 **`asset_*` 资产组台账口径**（多组并集除 `stat_finger` 外不跨组去重），二者统计范围不同，不可混用推导；
> - `counts` 返回底层 **13 个资产集合**的计数；前端「资产搜索」「资产组详情」「任务详情」与资产关联画像抽屉统一展示 **12 个资产维度**（含 `nuclei_result`），其中 `service` 已在后端按 `(ip, port_id)` 单端点融合 Nmap 端口服务与 Python 插件服务（`npoc_service` 集合保留用于内部扫描链路与向下兼容），「服务」页签徽标与 `GET /api/service/`（全局按 `(ip, port_id)` 跨任务去重）及 `GET /api/asset_service/` 的 `total` 严格一致；
> - 各维度计数口径与其对应列表接口保持一致，例如全局 `service` 统计跨任务去重后的 `(ip, port_id)` 端点数、`cip` 统计去重后的 C 段数、`stat_finger` 统计去重后的指纹名数量，而非原始集合文档数；
> - 单个维度计数失败时该字段返回 `null`，客户端应视为「未知」并避免渲染为 `0`。

### 系统服务单端点融合查询与导出约定

`GET /api/service/`（全局与任务级）与 `GET /api/asset_service/`（资产组级）统一返回按 `(ip, port_id)` 归并后的单端点服务记录（融合 Nmap 端口服务与 Python 插件握手识别结果）：

- **融合与校准规则**：同一 `(ip, port_id)` 同时命中 Nmap 与 Python 插件时自动合并为单条记录，Python 协议握手结果优先校准 `unknown` / `tcpwrapped` 等弱服务名，保留 Nmap 探测到的 `product` 与 `version`，并通过 `sources` 数组标注识别来源（`["nmap"]`、`["npoc"]` 或 `["nmap", "npoc"]`）；全局查询（不传 `task_id`）按 `(ip, port_id)` 跨任务去重归并。
- **筛选与导出**：支持按 `service_name`、`ip`、`port_id`、`product`、`version`、`sources`（`nmap` | `npoc`）筛选（向下兼容 `service_info.*`、`host`、`port`、`scheme` 参数）；`GET /api/service/export/` 与 `GET /api/asset_service/export/` 支持按相同筛选条件导出去重后的 `scheme://ip:port` 文本清单。

### 资产级联删除与派生重算约定

平台 26 个维度删除接口（13 个无前缀 `/api/<dim>/delete/`，含 `POST /api/stat_finger/delete/`；13 个前缀 `/api/asset_<dim>/delete/`）共用统一的层级级联、作用域隔离与派生集合重算规则：

- **批量上限与参数校验**：单次删除请求最多接受 **500** 项待删标识（`_id` / `name` / CIDR），空列表、非法 ID 或超过上限统一返回业务错误码 `code: 400`。`GET /api/stat_finger/` 与 `GET /api/asset_stat_finger/` 的返回项均包含 `"_id"` 字段（与指纹 `name` 等值），删除时支持传入 `_id` 或 `name`；`POST /api/cip/delete/` 与 `POST /api/asset_cip/delete/` 同时接受 24 位 ObjectId 与 CIDR 字符串。
- **作用域隔离（`source_type`）**：
  - **资产组视图（`/api/asset_<dim>/delete/`）**：支持传入 `scope_id`，仅清理该资产组 `asset_*` 台账及显式绑定至该组的任务（`scope_id`、`sync_scope_id`、`synced_scope_id`、`options.scope_id`、`options.related_scope_id`、`options.scheduler_id`）内的对应记录，不影响其他存活资产组或未绑定该组的独立扫描任务；当批量删除命中分属多个不同资产组的记录（且未传单 `scope_id`）时，后端按每条记录真实的 `scope_id` 分组逐组隔离执行级联清理，规避跨组误删。
  - **任务与全局视图（`/api/<dim>/delete/`）**：支持可选字段 `task_id` 与 `source_type`（可选 `"task"` 或 `"global"`，缺省为 `"task"`）。`source_type: "task"` 时仅作用于对应任务（若任务已显式绑定资产组，则同步清理所属资产组及关联绑定任务）；仅当显式传入 `source_type: "global"` 时，才执行跨资产组、跨任务的全局级联清理。
- **层级级联与派生重算**：
  - 根实体删除自动向下清理关联记录（例如删域名级联清理同域站点、URL、文件泄露、漏洞、Nuclei、WIH 与不再被其他存活域名或网段配置引用的孤儿 IP；删 IP 解除 `domain.ips` 关联但保留域名文档；删服务仅精准剥离该记录所含 `(service_name, ip, port_id)` 端点而不误删同服务名下的其他 IP；删指纹统计仅从宿主站点 `finger` 数组中剥离对应指纹标签而保留站点本身）。
  - 删除完成后自动从存活主表重算受影响范围的派生集合（`cip` / `asset_cip`、`stat_finger` / `asset_stat_finger`、`service` / `asset_service`），校准受影响任务的 `statistic` 计数，并失效跨进程仪表盘与监控缓存。
- **资产组与持续监控联动**：
  - 删除资产组（`POST /api/asset_scope/delete/`）或移除范围目标（`GET /api/asset_scope/delete/`、`POST /api/asset_scope/update/`）同步清理该组 13 个 `asset_*` 集合、关联监控计划及显式绑定任务；若资产组存在进行中的企业测绘更新任务（`updating_icp_task_id`），将先尝试终止并解除 `icp_task` 的 `synced_scope_id`/`synced_scope_name` 绑定（保留 `icp_task` 与 `icp_asset` 原始记录）。资产组改名时同步刷新默认命名的 `scheduler.name`、`icp_task.synced_scope_name` 及绑定任务中的资产组名称字段。
  - 停止或删除持续监控计划（`POST /api/scheduler/stop/`、`POST /api/scheduler/stop/batch`、`POST /api/scheduler/delete/`）会同步终止该计划派生的进行中与排队中监控任务（停止时将 `next_run_date` 置为 `"-"`）并刷新 `asset_scope.domain_status`，历史已完成任务与已入库资产保持保留；`GET /api/scheduler/` 返回列表项时自动关联 `asset_scope` 补齐可读的 `scope_name` 字段。

### 资产列表 HTTP 状态码多选筛选

全局资产搜索、任务详情和资产组详情中的站点、URL、文件泄露列表支持状态码多选，选择或清除后立即生效。同一字段的多个状态码按 OR 匹配，与其他条件及 `task_id` / `scope_id` 按 AND 组合；列表查询、导出接口以及站点结果集共用筛选参数规范：

- **站点接口**（`/api/site/`、`/api/asset_site/`）：使用 `status__in=200,301,403`。
- **URL 与文件泄露接口**（`/api/url/`、`/api/asset_url/`、`/api/fileleak/`、`/api/asset_fileleak/`）：使用 `status_code__in=200,403`。
- **参数格式与约束**：参数为逗号分隔的字符串，单项仅接受 100 到 599 的整数状态码，最多支持 500 项；空字符串、无效值或重复参数均返回 HTTP 400 业务错误。若需清除筛选，直接省略该参数即可。
- **向下兼容性**：原有单值标量参数（`status=200`、`status_code=200`）保持兼容；若同时传入单值与多选参数，系统将自动取二者的交集。任务自身运行状态的过滤不受影响，保持原格式。

> [!NOTE]
> - 示例：`GET /api/site/?task_id=<task_id>&status__in=200,403` 查询该任务中状态码为 200 或 403 的站点。相同参数亦完全适用于 `/api/site/export/` 导出及 `GET /api/site/save_result_set/` 按筛选条件保存结果集；按资产组检索时只需将查询参数替换为 `scope_id` 并访问 `/api/asset_site/`。
> - **按勾选记录保存站点结果集**：支持 `POST /api/site/save_result_set/`（JSON：`{"_id": ["<site_id>"], "task_id": "<可选任务 ID>"}`）与 `POST /api/asset_site/save_result_set/`（JSON：`{"_id": ["<asset_site_id>"], "scope_id": "<可选资产组 ID>"}`），单次最多 500 条，严格校验 24 位 ObjectId 非空与合法性（非法或空列表返回业务错误码 `code: 400`，避免空条件退化为全集合查询）。
> - 当前接口实现仅支持针对状态码字段的枚举匹配与字段间 AND 组合，暂不支持自由输入布尔表达式或跨任意字段的 OR 逻辑。

### 12 维资产发现时间、更新时间筛选与排序

任务集合（`site`、`domain`、`ip`、`cert`、`service`、`fileleak`、`url`、`cip`、`stat_finger`、`wih`、`vuln`、`nuclei_result` 及兼容表 `npoc_service`）与对应资产组集合（`asset_*`）统一将发现时间 `save_date`（以及资产组表的更新时间 `update_date`）以服务器本地时区 BSON `datetime` 持久化，并在响应中序列化为 `YYYY-MM-DD HH:MM:SS` 字符串：

- **时间范围筛选（闭区间）**：
  - 全部 12 维任务接口与资产组接口均支持 `save_date__dgt`（发现时间 ≥）与 `save_date__dlt`（发现时间 ≤）；
  - 全部 12 维资产组接口（`/api/asset_*/`）同时支持 `update_date__dgt`（更新时间 ≥）与 `update_date__dlt`（更新时间 ≤）；
  - 参数格式支持 `YYYY-MM-DD HH:MM:SS` 或 `YYYY-MM-DD`（仅传日期时，下界自动按 `00:00:00` 解析，上界按 `23:59:59` 解析）。
- **服务端排序**：全部列表接口均支持 `order=-save_date`（按发现时间倒序）与 `order=+save_date`（按发现时间正序）；不传 `order` 时保持各维度默认排序（普通维度按 `_id` 倒序，`cip`/`asset_cip` 按 IP+域名数降序，`stat_finger`/`asset_stat_finger` 按命中数降序）。
- **跨任务聚合口径**：全局资产搜索中按端点/网段/指纹跨任务归并的 `GET /api/service/`、`GET /api/cip/` 与 `GET /api/stat_finger/`，严格以最早记录（`$min`）作为 `save_date`（首次发现时间），以最近观测（`$max`）作为 `update_date`（最近出现时间），且 `save_date__dgt`/`save_date__dlt` 过滤作用于归并后的首次发现时间，确保列表与总数口径一致。
- **同步入组与导出**：任务资产首次同步至资产组时，`asset_*` 沿用任务记录的原始 `save_date`，并将 `update_date` 对齐该值，仅在后续复扫或监控刷新时推进 `update_date`。文本清单导出（`.txt`）保持原单目标格式不变，证书 JSON 导出（`/api/cert/export/`、`/api/asset_cert/export/`）同步包含 `save_date` 与 `update_date` 字段。

### 资产侦查任务批量/单任务多工作表 Excel 导出

`POST /api/export/batch/` 支持将 1 至 100 个资产侦查任务的资产数据合并导出为单个 `.xlsx` 多工作表报告（原有 `GET /api/export/<task_id>` 单任务导出接口保持向下兼容）：

- **请求体（JSON）**：
  - `task_id`（必填，`string[]`）：24 位任务 ID 列表，自动去重保序，单次上限 **100** 个任务。
  - `sheets`（可选，`string[]`）：导出工作表白名单，支持 `overview`（任务概览）、`site`（站点）、`domain`（域名）、`ip`（IP）、`service`（系统服务）、`vuln`（风险漏洞）、`nuclei_result`（Nuclei 漏洞）、`statist`（资产统计）、`wih`（WIH）、`fileleak`（文件泄露）、`cert`（SSL 证书）、`url`（URL）、`cip`（C段）；缺省导出前 8 个默认维度。
  - `deduplicate`（可选，`boolean`，默认 `true`）：开启时按各维度主键跨任务合并重复记录并在「来源任务」列汇总命中任务，同时「资产统计」按去重后口径计算；设为 `false` 时保留逐任务原始明细。
- **边界与响应头**：
  - 所选资产维度无数据（0 条）时自动跳过不建空工作表并在「任务概览」说明；若全部资产维度均无数据，保留「任务概览」作为兜底工作表。
  - 进行中/排队中任务允许按导出时刻已入库数据快照导出，并在「任务概览」标注实时任务状态。
  - 后端使用 `openpyxl` 流式写入并对所有文本单元格执行字面值转义与 XML 非法字符清理；单个工作表上限 **50,000** 行，达到上限时截断并通过响应头 `X-Export-Truncated`（`1` / `0`）与 `X-Export-Truncated-Sheets`（逗号分隔维度标识）告知客户端（同步通过 `Access-Control-Expose-Headers` 暴露）。

### 站点时间线笔记（`/api/site_note/`）与站点筛选联动

站点笔记存储在独立集合 `site_note` 中，按标准化站点 URL（`scheme://host[:port][path]`，区分协议、小写主机、去除默认端口 `:80`/`:443` 与根尾斜杠）在任务详情页、资产组详情页与资产搜索页之间共享同一条跟进时间线，不随任务、站点或资产组删除而级联清空：

| 接口 | 方法 | 说明 | 核心参数 / 请求体 |
| :--- | :--- | :--- | :--- |
| `/api/site_note/` | `GET` | 分页查询单站点时间线（时间倒序） | Query：`site`（必填）、`page`（默认 1）、`size`（默认 50，最大 200） |
| `/api/site_note/` | `POST` | 向单站点追加一条多行纯文本笔记 | JSON：`{"site": "https://app.example.com", "content": "...", "source_type": "asset_site \| site \| chain \| batch", "scope_id": "<可选>", "task_id": "<可选>"}` |
| `/api/site_note/update/` | `POST` | 编辑单条笔记正文（自动记录 `updated_at` 与 `updated_by`） | JSON：`{"_id": "<note_id>", "content": "..."}` |
| `/api/site_note/delete/` | `POST` | 删除单条笔记 | JSON：`{"_id": "<note_id>"}` |
| `/api/site_note/batch_add/` | `POST` | 批量向多站点追加同一条笔记（自动按标准化 URL 去重） | JSON：`{"sites": ["https://a.example.com", "..."], "content": "...", "source_type": "batch", "scope_id": "<可选>", "task_id": "<可选>"}` |

- **校验与约束**：单条 `content` 去除首尾空白后须为 1–2000 字符纯文本；`batch_add` 单次上限 **500** 个去重站点；非法参数或空值返回 HTTP 400。
- **站点列表富化与筛选**：`GET /api/site/` 与 `GET /api/asset_site/` 返回项自动附带 `site_key`、`note_count`、`latest_note`、`latest_note_at`、`latest_note_by`；同时支持新增筛选参数 `has_note`（`true` 仅有笔记 / `false` 无笔记）与 `note`（笔记内容关键词大小写不敏感模糊搜索），并同步生效于 `/api/site/export/`、`/api/asset_site/export/`、`/api/site/save_result_set/` 与 `/api/asset_site/save_result_set/`。
- **画像、导出与 MCP 联动**：`GET /api/asset_site/subdomain_chain/` 返回的站点数组同步附带笔记摘要及最近 20 条记录；任务 Excel 导出（`GET /api/export/<task_id>` 与 `POST /api/export/batch/`）的「站点」工作表自动附带「笔记」列；MCP 资产画像与站点搜索只读透出站点笔记摘要与近期记录（暂不开放 MCP 写入工具）。

---

## 5. 错误码约定与客户端分支建议

| 错误码 | 含义 | 典型场景 |
| :--- | :--- | :--- |
| `200` | 业务成功 | 所有成功响应 |
| `104` | 任务进行中 | 删除/操作进行中任务时返回，需先停止任务 |
| `999` | 参数校验错误 | 参数缺失、格式非法或超出上限（如资产组 ID 列表为空或单次超过 500 个、无效的资产组/集团 ID 等） |

> [!NOTE]
> - `999` 为通用的参数校验错误码，具体原因请读取响应中的 `message` 与 `data.error` 字段。
> - 客户端在 `switch/if` 分支中应保留 `default` 兜底分支，避免因未枚举的错误码导致静默失败。
> - 错误码在任务类接口与企业任务接口间尚未完全统一（例如企业任务删除在活跃状态下可能返回 `400`），对接时请以 `/api/doc` 与实测响应为准。

### WIH 接口请求与响应详情

任务详情、全局资产搜索和资产组详情的 WIH 列表中，`record_type=api_endpoint` 的记录提供接口详情入口。三个页面复用同一抽屉，展示列表已返回的 `api_request` 和 `api_request.probe`，打开详情不会请求目标接口，也不会触发截图或主动复测。

- 请求信息保留原始路径、补全 URL、方法、所属站点、脚本来源、调用方式及脚本内行号。
- 未采集、已收到 HTTP 响应、请求失败和已跳过分别展示；401、403、404、5xx 仍按实际 HTTP 观测显示，不判定为接口有效、无需认证或存在漏洞。
- 最后收到响应的地址与最近尝试地址分别展示，保留重定向链、停止原因、失败信息、采集时间和耗时；后续跳转失败不能证明最终地址可达。
- 响应头和正文摘要按纯文本显示，可复制已保存的内容，不执行 HTML 或脚本。截断、正文读取失败、空正文、HEAD 及未采集的响应类型分别提示；复制摘要不会补取完整正文。
- 历史记录缺少结构化信息时保留原始内容和来源，不推断方法或可达性。切换任务、资产组、页签或离开页面时关闭详情，避免混淆记录归属。界面文案随中、英、俄语言设置更新，原始响应及来源保持原值。

列表查询、筛选、计数、导出、删除权限及扫描流程沿用原有行为，新增详情不要求迁移历史记录。

---

## 6. MCP 协议端点约定 (Model Context Protocol)

ARL-Next 集成了 Model Context Protocol，同时支持 **Streamable HTTP (`2025-06-18` / `2025-03-26`)**、**Legacy SSE (`2024-11-05`)** 与 **本地 Stdio 桥接** 三种接入通道，适配 ARTEX、Cursor、Claude Code、Antigravity 等标准 MCP 客户端。

> [!NOTE]
> 详细的渗透测试实战用例体系与全维可观测性验证方案参见 [MCP 渗透测试实战用例体系](./MCP_PENTEST_TEST_CASES.md)。配套自动化测试套件位于 [verify_mcp_pentest.py](../tools/verify_mcp_pentest.py)。

### 端点清单

| 访问路径 | 协议与动词 | 说明 | 鉴权通道 |
| :--- | :--- | :--- | :--- |
| `/mcp`（及 `/mcp/http`） | HTTP POST / DELETE (`application/json`) | 远程 MCP Streamable HTTP 端点（`POST` 处理 JSON-RPC 2.0 请求与通知并经 `Mcp-Session-Id` 维护会话，`DELETE` 关闭会话，`GET` 返回 `405`） | `Authorization: Bearer <TOKEN>`、`Token: <TOKEN>`、`X-API-Key: <TOKEN>` 或 `?token=<TOKEN>` |
| `/mcp/scopesentry` | HTTP POST / DELETE (`application/json`) | ARTEX 资产同步兼容只读端点（ScopeSentry 协议适配器，实现 `list_projects_data`/`get_project`/`list_tasks`/`list_assets`，供原版 ARTEX「功能 → 资产同步 → ScopeSentry」直连批量同步资产组与任务；不污染标准 `/mcp` 11 工具集） | 同上（需 `asset:read` Scope） |
| `/mcp/health` | HTTP GET (`application/json`) | 远程 MCP 异步服务网关健康探活端点（返回运行状态、活跃会话数、线程池容量与在途异步审计数） | 免鉴权（仅返回运行状态计数） |
| `/mcp/sse` | HTTP GET (`text/event-stream`) | 远程 MCP Legacy SSE 握手端点，维持长连接并推送 `endpoint` 与消息事件 | `Authorization: Bearer <TOKEN>`、`Token: <TOKEN>`、`X-API-Key: <TOKEN>` 或 `?token=<TOKEN>` |
| `/mcp/message` | HTTP POST (`application/json`) | 远程 MCP Legacy SSE 消息上行端点，接收 JSON-RPC 2.0 请求（需携带 `?sessionId=`，兼容 `chunked` 编码与 `null` 参数） | 同 `/mcp/sse`（校验会话绑定凭据与有效 `sessionId`） |
| `/api/mcp/tools` | HTTP GET (`application/json`) | 按当前凭据 Scope 与全局开关交集返回可用 MCP 工具列表与参数 Schema | `Token: <TOKEN>`、`Authorization: Bearer <TOKEN>` 或 `X-API-Key: <TOKEN>` |
| `/api/mcp/asset_profile` | HTTP GET (`application/json`) | 原生多维资产画像聚合接口（支持 `target`、可选互斥 `task_id` / `scope_id`），跨集合提取网络/Web/证书（含 `asset_cert` 兜底）/漏洞/泄露情报，内置短期缓存并自动隔离同 IP 共享 CDN/WAF 旁站至 `same_ip_sites` | 同上 |
| `/api/mcp/attack_surface_summary` | HTTP GET (`application/json`) | 攻击面全局鸟瞰聚合接口（`scope_id` 或 `task_id` 二选一，`top_n` 1–50），单次返回 13 维计数、Top 指纹/非标端口/服务/WIH/C 段/NPoC 与漏洞摘要 | 同上 |
| `/api/mcp/enterprise_profile` | HTTP GET (`application/json`) | 原生企业生态资产画像聚合接口，自适应解析企业、提供概览统计与分维度下钻 | 同上 |
| `/api/mcp/enterprises` | HTTP GET (`application/json`) | 分页列出全部企业全景测绘任务（`icp_task`，含未创建资产组的企业），支持 `keyword`/`status`/`page`/`size` | 同上 |
| `/api/mcp/search_assets` | HTTP GET (`application/json`) | 10 类资产分页条件检索接口（支持 `query`、`task_id`、`scope_id`、`asset_type`、`finger`、`status_code`、`port`、`service_name`、`record_type`、`page`、`limit`；`scope_id` 切换至 `asset_*` 集合，非法 `asset_type` 返回 400） | 同上 |
| `/api/mcp/task_status` | HTTP GET (`application/json`) | 查询指定 24 位扫描任务执行进度、状态与资产发现统计摘要 | 同上 |
| `/api/mcp/tasks` | HTTP GET (`application/json`) | 分页列出扫描任务（支持 `keyword`、`status` 聚合筛选与 `page`/`size`，上限 50 条/页） | 同上 |
| `/api/mcp/asset_groups` | HTTP GET (`application/json`) | 分页列出资产组（支持 `scope_type`: `all`/`domain`/`ip`/`mixed`，含 `scope_id`、范围预览与 13 维精确资产计数） | 同上 |
| `/api/mcp/policies` | HTTP GET (`application/json`) | 分页列出扫描策略模板（含 `policy_id`、是否默认与核心能力摘要） | 同上 |
| `/api/mcp/create_scan_task` | HTTP POST (`application/json`) | 受控创建资产扫描任务（需 `task:dispatch` Scope 且全局工具开关启用） | 同上 |
| `/api/mcp/stop_scan_task` | HTTP POST (`application/json`) | 受控终止排队中或进行中的资产扫描任务（需 `task:dispatch` Scope 且全局工具开关启用） | 同上 |
| `/api/mcp/export_server` | HTTP GET / POST (`text/x-python`) | 导出客户端脚本；专用 Key 使用 POST JSON 的 `raw_key`，GET 仅使用当前登录凭据 | 登录 Token 或系统 API Key |
| `/api/mcp/export_artex_skill` | HTTP GET (`text/markdown` / `application/zip`) | 导出 ARTEX 配套技能文件（默认返回 `SKILL.md`，传 `?format=zip` 返回 `arl-next-mcp.zip`） | 登录 Token 或系统 API Key |
| `/api/mcp/task_detail_export`| HTTP GET (`text/csv`) | 任务详情分维度安全 CSV 数据导出（内置公式注入防御） | `Token: <TOKEN>` |
| `/api/mcp/overview` | HTTP GET (`application/json`) | MCP 治理中心大盘与调用统计概览（调用量、活跃 Key、异常数、异步服务实时探活 `sse_status`/`sse_sessions`/`http_sessions`） | `Token: <TOKEN>` |
| `/api/mcp/keys` | HTTP GET / POST (`application/json`) | MCP 专用 API Key 列表查询（支持 `keyword` 与 `status`: active/expired/revoked 筛选及 `is_expired` 状态计算）与签发 | `Token: <TOKEN>` |
| `/api/mcp/logs` | HTTP GET (`application/json`) | MCP 调用审计日志分页查询（支持 `time_range`：today/24h/7d，`status`：success/error/denied/abnormal） | `Token: <TOKEN>` |
| `/api/mcp/logs/export` | HTTP GET (`text/csv`) | 导出符合筛选条件的审计日志 CSV 文件 | `Token: <TOKEN>` |
| `/api/mcp/config` | HTTP GET / POST (`application/json`) | 获取与保存 MCP 全局工具开关与频控配额策略 | `Token: <TOKEN>` |

### 渐进式工具集规范

| 工具名称 | 类别 | 核心入参 | 功能说明 | 启用条件 |
| :--- | :--- | :--- | :--- | :--- |
| `get_asset_profile` | 只读画像 | `target` (必填), `scope_id` (可选，限定 `asset_*`), `task_id` (可选，与 `scope_id` 互斥) | 综合资产情报关联（IP/端口/服务/Web指纹/证书含 `asset_cert` 兜底/漏洞/泄露，支持按 `scope_id` 索引切片查询与 30s 短期缓存，按域名查询隔离同 IP 旁站到 `same_ip_sites`） | 默认启用 |
| `get_attack_surface_summary` | 只读鸟瞰 | `scope_id` 或 `task_id` (二选一互斥), `top_n` (可选，1–50，默认 15) | 一跳汇总 13 维精确计数、Top Web 指纹、Top 非标端口与服务、WIH 类别（含高危凭据拆分）、Top C 段、NPoC 协议与漏洞摘要 | 默认启用 |
| `get_enterprise_profile` | 只读画像 | `target` (必填), `category`, `page`, `size`, `task_id` | 企业全景生态资产画像与组织架构（工商背景、ICP备案、APP、小程序、快应用、公众号、微博、投资关系） | 默认启用 |
| `list_enterprises` | 只读发现 | `keyword`, `status`, `page`, `size` (均可选) | 分页枚举全部企业全景测绘任务（`icp_task`，含未创建资产组的企业）及关联资产组状态 | 默认启用 |
| `search_assets` | 只读检索 | `asset_type`（10 类），及 `query`/`task_id`/`scope_id`/`finger`/`status_code`/`port`/`service_name`/`record_type`（至少一项），`page`, `limit` | 跨 10 类集合（`site`/`domain`/`ip`/`vuln`[PoC+Nuclei]/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service`）分页检索，返回精简条目与精确 `total_matched` | 默认启用 |
| `get_task_status` | 只读状态 | `task_id` (必填) | 查询任务执行状态、进度与统计数据 | 默认启用 |
| `list_tasks` | 只读发现 | `keyword`, `status`, `page`, `size` (均可选) | 分页枚举扫描任务，沿用任务列表聚合状态口径（`active` / `abnormal` 等）与标准中文状态文案 | 默认启用 |
| `list_asset_groups` | 只读发现 | `keyword`, `scope_type` (`all`/`domain`/`ip`/`mixed`), `page`, `size` (均可选) | 分页枚举资产组、纳管范围预览及 13 维精确资产计数（`site`/`domain`/`ip`/`service`/`vuln`/`nuclei_result`/`fileleak`/`wih`/`url`/`stat_finger`/`cert`/`cip`/`npoc_service`） | 默认启用 |
| `list_policies` | 只读发现 | `keyword`, `page`, `size` (均可选) | 分页枚举扫描策略模板及核心能力摘要 | 默认启用 |
| `create_scan_task` | 受控调度 | `name`, `target`, `policy_id`, `scope_id` (可选), `force` (可选，默认 `false`) | 通过标准目标校验、可选资产组白名单边界校验（`scope_id`）及 10 分钟同目标幂等去重后投递扫描任务 | 管理台启用工具且 Key 具有 `task:dispatch` |
| `stop_scan_task` | 受控调度 | `task_id` (必填) | 撤销 Celery 任务并记录停止状态 | 管理台启用工具且 Key 具有 `task:dispatch` |

- `tools/list` 和执行入口使用相同的全局开关及 Key Scope。数据库中的显式开关优先；没有保存开关时，`ARL_MCP_ENABLE_DISPATCH` 作为写工具的默认值。
- `max_search_limit` 仅约束 `search_assets` 单页返回上限，可配置范围为 `1–1000`（默认 `50`，未传 `limit` 时默认返回 `10` 条；`get_enterprise_profile` 单页上限 `100` 条，`list_tasks`/`list_asset_groups`/`list_policies`/`list_enterprises` 单页上限 `50` 条）。Streamable HTTP / SSE `tools/list` 与 `GET /api/mcp/tools` 会按当前策略动态生成 `search_assets.inputSchema.properties.limit` 的 `maximum` 与说明。`search_assets` 严格校验 `asset_type`（非法类别直接返回 HTTP `400`），响应包含 `items`、`total`（兼容字段，当前页返回条数）、`returned`（当前页返回条数）、`total_matched`（全库精确匹配总数）、`type`、`page`、`limit`（实际生效每页上限）、`max_search_limit`（当前策略上限）、`has_more` 与 `truncated`（兼容别名）；传入 `task_id` 或 `scope_id` 时额外返回对应作用域 ID 与查询集合 `collection`（`vuln` 返回 `vuln+nuclei_result` 或 `asset_vuln+asset_nuclei_result`）；各集合响应自动裁剪大体积字段（如 `site` 排除 `favicon.data`、`body`、`header`、`headers`、`screenshot`、`simhash`、`update_diff` 并将 `finger` 扁平化为 `fingerprints` 字符串数组）。
- Streamable HTTP 与 SSE 每次上行请求均重新校验凭据及会话归属；吊销、删除、到期或轮换凭据后，既有会话立即失效。显式请求头必须与会话绑定凭据一致，有效期统一按 UTC 判断。
- Stdio 专用 Key 可通过 `/api/mcp/tools` 动态发现可用工具，并按 Scope 与全局开关访问对应工具端点（只读 `asset:read` 对应 9 个只读工具端点；受控调度 `task:dispatch` 对应 `/api/mcp/create_scan_task`、`/api/mcp/stop_scan_task`），不具备其他管理 REST 接口权限。Streamable HTTP、SSE 和全部 11 个 REST 工具端点共用每个凭据的固定分钟限额；超限返回 HTTP `429` 和 `Retry-After`，每分钟仅记录首次超限审计，配额存储不可用时返回 `503`。
- 管理台生成配置需要完整 Key。新建 Key 的明文仅保留在当前页面；再次打开页面时需粘贴先前保存的完整值，不能使用列表中的脱敏前缀。导出脚本使用 `POST /api/mcp/export_server`，JSON 为 `{"host":"https://arl.example","raw_key":"<完整 MCP Key>"}`；账号凭据仍放在 `Token` 请求头。GET 不接受 `raw_key`。
- `create_scan_task` 对混合目标可能创建多个任务，响应通过 `task_ids` 返回全部 ID，兼容字段 `task_id` 为第一个 ID。传入 `scope_id` 时将校验策略绑定一致性并强制执行 `validate_task_scope` 资产组范围白名单检查；默认开启 10 分钟同目标活跃/近期任务幂等去重（命中时返回 `status: "duplicate"`、`deduplicated: true` 及已有 `task_id`/`task_ids`，显式传 `force=true` 可跳过）。去重只比较主机名，同一主机换端口或路径也视为重复：已有任务没有包含的 URL 地址不会探测，在 `skipped_seed_sites` 中列出，传 `force=true` 会为它们新建任务，其中端口被策略排除或命中站点黑名单的仍不探测。端口在策略排除端口中或命中站点黑名单的地址在 `blocked_seed_sites` 中列出。这两个字段没有内容时不返回。
- 多 Worker 并发优化与配额建议：`arl-mcp` 默认采用专用有界线程池（`ARL_MCP_THREAD_WORKERS=24`）、后台非阻塞审计落盘（`ARL_MCP_ASYNC_AUDIT=true`）、`get_attack_surface_summary` 与 `get_asset_profile` 30 秒短期内存缓存（`ARL_MCP_SUMMARY_CACHE_TTL=30`、`ARL_MCP_PROFILE_CACHE_TTL=30`）及策略 5 秒短期缓存（`ARL_MCP_POLICY_CACHE_TTL=5`，保存策略时即刻失效）。多并发 Agent（如 ARTEX `workers=3~5`）共享同一 Key 时，建议在「MCP 中心」将 `rate_limit_per_min` 调整至 `300–500` 或按任务拆分独立 Key。

> [!NOTE]
> - 生产反向代理已针对 `/mcp/sse` 配置专用流式转发（禁用缓冲、长连接保活 24 小时）；
> - 经 IP 访问自签证书部署时，客户端若因 TLS 校验阻断直连，推荐使用本地 Stdio 脚本接入（客户端与服务端同机回环时可自动加载 `certs/arl.crt`；远程 IP 部署需将服务端证书复制到客户端并配置 `ARL_CA_BUNDLE`，在保留证书链校验的同时自动适配缺失 IP SAN 的主机名校验），或将服务端 CA 证书导入操作系统信任库。

- MCP Scope、有效期和工具开关拒绝非法输入；局部策略更新保留未提交的开关。搜索条件按文字匹配，列表分页限制为 1–100 条。
- MCP 请求体最大 16 MiB；每个会话最多 16 个在途请求、服务最多 64 个。请求在发出 202 前进入处理队列，断连后已接收的执行仍计入容量，无法投递的回复有超时清理。

## 7. 备份恢复时的任务处理

恢复先校验完整归档，再暂停扫描队列消费并检查 Worker、运行任务和排队任务。存在未完成任务时需要 `force=true`；强制恢复会撤销运行、预取、定时和排队任务，并等待 Worker 确认停止后才执行 `mongorestore --drop`。恢复期间队列保持暂停，恢复前数据对应的剩余消息在恢复后清理，未完成任务状态置为已停止，再恢复消费。

Worker 不可达、控制指令没有完整确认或停止超时，均中止恢复。数据库覆盖已经开始后若恢复失败，队列保持暂停；管理员应先检查数据和恢复错误，确认后再重启 Worker。Web 与 CLI 都使用此检查，需要可响应控制指令的 Worker 和消息队列。

`running_tasks` 统计扫描与 GitHub 任务中的未完成项，包含排队中的任务。

- 恢复前除 Celery 确认外，还核对 broker 消费者为零、原任务子进程已退出；无法确认时不执行数据库覆盖。备份与恢复共用持久目录内的跨进程操作锁；恢复暂停锁同样落盘在 `arl-web` 与 `arl-worker` 共享的备份持久化卷中，供 Worker 健康探针识别恢复暂停态与清库失败后的只读锁定标记。
- `force` 必须为 JSON 布尔值，字符串 `"false"` 不被接受；未结束的企业测绘任务不能由 Celery 强制恢复中断，必须先结束这些任务。
- 恢复须在维护窗口暂停外部数据库写入、任务提交和计划调度。本流程不代替对外部写入者的维护隔离，也不保证在节点重启或网络分区下的分布式一致性。

## 8. 系统代理池与三域分流治理

代理节点池、三域流量策略（`osint` / `scan` / `intel`）与旁路白名单统一持久化在 `system_config`（`_id: "proxy_config"`）中，运行态切换与冷却状态由 `_id: "proxy_runtime_status"` 维护；所有代理治理接口均需携带管理员 `Token` 请求头。

| 方法 | 路径 | 用途 |
| :--- | :--- | :--- |
| `GET` | `/api/system_config/proxy` | 读取节点池配置（`password` 置空、`has_password` + 掩码 `display_url`）、`osint` 运行态及能力清单（`pysocks_installed`、`protocols`、`presets`） |
| `POST` | `/api/system_config/proxy/nodes` | 新增代理节点（`protocol` 支持 `http` / `https` / `socks5` / `socks5h`，端口 `1–65535`） |
| `PUT` | `/api/system_config/proxy/nodes/<node_id>` | 更新节点信息；未传入新密码时保留原密码，传入 `clear_password: true` 可清除密码 |
| `DELETE` | `/api/system_config/proxy/nodes/<node_id>` | 删除节点并从三域绑定中自动摘除；失去可用节点且无直连兜底的域将平滑回退为 `direct_only` |
| `PUT` | `/api/system_config/proxy/policies` | 增量更新 `policies`（`osint` / `scan` / `intel`）与 `bypass`（`bypass_private_cidr`、`bypass_domestic_webhooks`、`custom_no_proxy`） |
| `POST` | `/api/system_config/proxy/probe` | 基于固定安全白名单预设探测节点连通性（禁止自定义外部 URL 以防 SSRF） |
| `POST` | `/api/system_config/proxy/cooldown/reset` | 手动重置 `osint` 出口冷却状态并通知 `osint-service`，返回 `osint_notified` 与最新 `runtime` |

- **分流模式与域级开关**：支持 `direct_only`、`failover`、`round_robin`、`fixed_proxy`。其中 `osint.cooldown_sec` 取值范围限制为 `30–3600` 秒（默认 `300`）；`scan` 域另提供 `apply_to_nuclei`、`apply_to_npoc`、`apply_to_puppeteer` 开关。
- **探针预设枚举**：`POST /api/system_config/proxy/probe` 的 `preset` 仅接受 `egress_ip`、`miit`、`tianyancha`、`github`；其中 `miit` 预设将无创宇盾 WAF 拦截特征的 HTTP `521` 挑战视为连通可用（未阻断）。
- **关联状态与兼容约束**：
  - `GET /api/dashboard/sysinfo`（`data.proxy`）与 `GET /api/icp/tyc_check`（`data.proxy_status`）均复用同一 `runtime` 运行态势模型，核心 `state` 枚举为 `direct_ok`、`backup_active`、`proxy_active`、`degraded_blocked`、`proxy_unavailable`。
  - 当 `scan` 域启用 `apply_to_puppeteer` 且绑定了含账号密码的代理节点时，由于 Chromium `--proxy-server` 原生不支持带鉴权代理，Puppeteer 会自动降级直连并在 `runtime.puppeteer_compat_warning` 中返回提示。
  - 旧版 `POST /api/system_config/general` 传入 `proxy_url` 时仍会兼容同步至 `legacy-default` 节点。

## 9. GitHub 监控与泄露研判接口

代码泄露命中统一按文件指纹（`hash_md5`）跨单次任务（`github_result`）与周期策略（`github_monitor_result`）合并去重，研判状态持久化于 `github_triage`，屏蔽仓库持久化于 `github_ignored_repo`；以下接口均需携带管理员 `Token` 请求头。

| 方法 | 路径 | 用途 |
| :--- | :--- | :--- |
| `GET` | `/api/github_result/overview/` | 分页查询跨任务去重后的代码泄露命中；支持 `source_type`（`all`/`task`/`scheduler`）、`channel`（`code`/`commit`/`issue`/`repo`/`gist`）、`triage_status`、`risk_level`（`high`/`medium`/`low`）、`sort_by`（`latest`/`risk`）、`group_by`（`flat`/`repo`）、`only_ignored` 与关键词筛选 |
| `GET` | `/api/github_result/stats/` | 获取去重后的研判口径统计（`pending`、`confirmed`、`false_positive`、`total`、`high_risk`、`medium_risk`、`ignored_repos`、`running_tasks`、`running_schedulers`） |
| `GET` | `/api/github_result/intent_templates/` | 获取内置渗透测试泄露意图模板组定义（`creds`、`cloud_aksk`、`db_dsn`、`sensitive_files`、`api_internal`） |
| `POST` | `/api/github_result/triage/` | 按 `hash_md5s` 批量更新研判状态（`pending` / `confirmed` / `false_positive`）与备注 `note`，同步回写存量结果并供后续任务自动继承 |
| `GET` / `POST` | `/api/github_result/ignored_repos/` | 读取、新增或移出噪声仓库屏蔽列表（`action`: `add` / `remove`，`repo_full_names`）；已屏蔽仓库默认从待研判视图隐去且不触发周期告警推送 |
| `GET` | `/api/github_result/export/` | 按当前筛选条件导出去重命中结果（`format`: `csv` / `json`，单次上限 50,000 条，含 `channel`、`risk_level` 与 `matched_rules`，CSV 对公式前缀做字面转义） |
| `GET` | `/api/github_result/raw_content/` | 按 `hash_md5`（或经合法性校验的 `repo_full_name` + `path`）按需实时拉取完整源码（上限 384 KB）及最近 5 条 Commit 记录 |
| `POST` | `/api/github_task/` | 创建单次 GitHub 泄露检索任务；支持 `channels`（多通道组合：`code`/`commit`/`issue`/`repo`/`gist`，默认 `["code"]`）、`query_mode`（`raw` \| `template`）、`exclude_keywords`、`scope_id`、`use_builtin_rules`、`enable_size_sharding` 及 `skip_syntax_check` |
| `POST` | `/api/github_scheduler/` / `/api/github_scheduler/update/` | 新增或修改周期监控策略；支持 `channels`、`query_mode` / `target_expr` / `intent_templates`、`exclude_keywords`、`scope_id`、`use_builtin_rules`、`enable_size_sharding` 与 `push_min_risk`（`all` \| `medium` \| `high`） |
| `POST` | `/api/github_scheduler/run/` | 传入 `_id` 列表，立即触发指定周期监控策略执行一次（若该策略存在排队或阶段执行中的任务将被防重入拦截） |
| `GET` | `/api/github_threat/token_status` | 经 `intel` 代理域探测多 Token 池中全部 GitHub Token 的连通性与三桶限额（聚合返回 `code_search`、`search`、`core` 及逐条 `tokens` 健康状态） |
| `GET` | `/api/github_threat/cve_history` | 查询 CVE 漏洞雷达历史（跨年多页检索，有 Token 单查询最多 5 页 / 500 条并按 `last_finish_time - 2h` 早停、无 Token 最多 2 页；多 PoC 聚合 `poc_repos` 按质量分保留前 30 个，`poc_count` 为累计去重发现数且单洞追踪上限 500；含秒级最近活跃时间 `last_pushed_at`、防假 PoC 质量分与风险标签、GHSA/CVE Services 富化 `severity`/`cvss_score`/`affected_products` 及本地 Nuclei/指纹联动）；支持服务端分页与排序（`page`、`size` 或兼容参数 `limit`，上限均为 500；`sort_by`: `active`\|`insert_time`\|`poc_count`，默认 `active` 按 `last_pushed_at` 降序），以及可选 `cve_name`、`desc`、`severity`、`nuclei_matched`、`asset_matched`、`today_only`（按 `insert_time`/`last_pushed_at`/`pushed_at` 当日活跃）、`q` 过滤；保持 `data` 为数组并在顶层返回筛选总数 `total` 与全库总数 `all_total` |
| `GET` / `POST` | `/api/github_threat/cve_config` | 读取/配置 CVE 雷达开关、轮询周期及推送过滤条件（`min_severity`: `all`/`medium`/`high`/`critical`、`watch_keywords`、`only_asset_matched`） |
| `GET` / `POST` | `/api/github_threat/tools_target` / `/tools_target/update` | 管理武器库监控目标；检测按 `Release` → `Tag` → `Commit` 三级自动回退并持久化 `etag`（304 零配额），支持单工具 `include_prerelease` 开关与 `release_assets` 产物列表 |
| `GET` / `POST` | `/api/github_threat/hackers_config` | 读取/配置安全研究员监控开关、周期及追踪维度（`track_repos`、`track_stars`、`track_gists`；采用首次建基线 + 增量差集 + ETag 304） |
| `GET` | `/api/github_threat/hackers_history` | 查询监控研究员动态记录，支持可选 `github_id`、`event_type`（`repo`/`star`/`gist`）与 `q`（仓库名/简介/语言）过滤 |

- **GitHub REST `/search/code` 语法校验、配额治理与变更感知**：
  - 新建/编辑单次任务与周期策略时，后端会校验引号外语法——拦截裸括号 `()`、布尔 `OR`、正则字面量 `/.../`、Web 专属限定符（`content:`/`symbol:`/`is:`/`stars:`/`pushed:` 等）、超过 5 个布尔运算符、仅含限定符缺少搜索词（作用域限定符 `org:`/`repo:`/`user:` 与文件目标限定符 `filename:`/`path:`/`extension:` 的组合除外，如 `org:acme filename:.env`）、以及去限定符后超过 256 字符的查询（返回错误码 `1502`）；双引号内的字面量（如 `"getPassword()"`）正常放行。
  - `GET /api/system_config/general` 中的 `github_token` 支持单/多行 PAT 池配置并脱敏回显；`POST` 提交时自动合并保留未改动的脱敏行。客户端按 `code_search`（10 次/分）、`search`（30 次/分）、`core`（5,000 次/时）分桶节流并在 401/429 时自动切换池内可用 Token，检索请求默认携带 `Accept: application/vnd.github.text-match+json` 与 `X-GitHub-Api-Version: 2022-11-28`。
  - 检索任务持久化 `api_total_count` 与 `truncated` 截断标记；已屏蔽仓库与噪声路径在抓取前前置剪枝跳过额外 Core 请求；周期监控在保留 `hash_md5` 兼容存量的基础上记录 `blob_sha`，当同文件内容发生变化时重新入库（标记 `content_updated: true`）、恢复待研判并触发告警。
  - 执行阶段遇到认证失败（`401`/无 Token）或语法错误（`422`）立即失败并写入 `github_task.error_msg`；多桶检索部分失败时保留已命中结果并写入 `github_task.warning_msg`。
- **仪表盘统计口径同步**：`GET /api/dashboard/stats` 中的 `github_monitors` 统计 `github_scheduler` 集合记录数；`POST /api/github_threat/tools_target` 与 `POST /api/github_threat/hackers_target` 均同时兼容单条提交与批量数组（`repo_urls` / `github_ids`）。

## 10. 消息推送与 Nuclei 漏洞告警回调

全局推送配置通过 `GET` / `POST /api/system_config/general` 读写（需管理员 `Token` 请求头），覆盖钉钉、飞书、企业微信、Telegram、SMTP 邮件及全局 Webhook 回调六类通道。

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `push_options` | `string[]` | 订阅事件列表，新增 `nuclei_vuln`（Nuclei 漏洞告警）；存量环境启动迁移时默认自动补齐并尊重后续手动取消 |
| `nuclei_push_severities` | `string[]` | Nuclei 告警严重等级白名单，可选 `critical`、`high`、`medium`、`low`、`info`，默认 `["critical", "high", "medium", "low"]` |

- **触发时机与去重边界**：
  - 常规域名/IP 扫描、风险巡航（`RiskCruising`）、添加资产站点与资产组监控任务均在全部扫描阶段与资产同步完成后（任务处于 `done` 且写入 `end_time`）统一触发推送；单任务聚合发送 1 条告警，按严重等级排序并展示前 20 条明细（企业微信通道按 2,000 UTF-8 字节边界安全截断）。
  - 关联资产组或监控任务仅推送首次新发现且尚不存在于 `asset_nuclei_result` 的漏洞；未关联资产组的独立任务推送本次任务的全部匹配结果。手动同步（`POST /api/task/sync/`）与模板在线调试（`POST /api/nuclei/template/test/`）不触发推送。
- **全局 Webhook `nuclei_vuln` 载荷格式**：当配置 `webhook_url` 且订阅 `nuclei_vuln` 并命中等级过滤条件时，向 `webhook_url` 发送 `POST` 请求（配置 `webhook_token` 时附带请求头 `Token: <webhook_token>`）：

```json
{
  "type": "nuclei_vuln",
  "task_id": "65f0...",
  "task_data": {
    "name": "example.com",
    "target": "https://arl.example.com",
    "type": "domain",
    "task_tag": "task",
    "start_time": "2026-11-18 20:00:00",
    "status": "done",
    "end_time": "2026-11-18 20:05:00"
  },
  "scope_id": "65f1...",
  "scope_data": { "name": "核心资产组", "scope_type": "domain" },
  "summary": {
    "total": 1,
    "truncated": false,
    "severity_counts": { "critical": 0, "high": 1, "medium": 0, "low": 0, "info": 0 }
  },
  "nuclei_results": [
    {
      "template_id": "CVE-2026-0001",
      "template_source": "community",
      "vuln_name": "Example Vulnerability",
      "vuln_severity": "high",
      "vuln_url": "https://arl.example.com/probe",
      "target": "https://arl.example.com",
      "host": "https://arl.example.com"
    }
  ]
}
```

> 单次 Webhook 回调中 `nuclei_results` 最多携带 100 条明细，超出时 `summary.truncated` 为 `true`。

## 11. Nuclei 自建模板管理与在线单目标即时调试

自建模板生命周期与在线调试通过 `/api/nuclei/template/*` 端点管理（需携带有效 `Token` 请求头）：

| 端点 | 方法 | 说明 |
| :--- | :--- | :--- |
| `/api/nuclei/template/create/` | `POST` | 新建自建 YAML 模板，接收 `content`（必填）与 `enable`（可选布尔值，默认 `true`），返回 `template_id` 与 `enable` |
| `/api/nuclei/template/update/` | `POST` | 更新已有自建模板，接收 `template_id` 与 `content`；支持在 YAML 中修改 `id` 完成重命名（与存量冲突时返回 `code: 999`） |
| `/api/nuclei/template/import/` | `POST` | 批量导入 `.yaml` / `.yml` 或 `.zip` 模板；先完成静态校验，再批量调用 `nuclei -duc -no-color -validate` 语义校验（失败条目写入 `fail_details` 且不落库） |
| `/api/nuclei/template/test/` | `POST` | 在线单目标即时调试（Dry Run），限时 30 秒执行；接收 `target`（必填）与 `content`（或已入库的 `template_id`） |

- **模板静态与语义校验契约**：
  - `create` / `update` / `import` 强制校验顶层 YAML 映射、`id`（仅限 `a-zA-Z0-9_.-`）、`info.name`、`info.author`（字符串或非空字符串列表）、`info.severity` 白名单（`info` / `low` / `medium` / `high` / `critical` / `unknown`）及至少一个非空协议/工作流块（`http`、`requests`、`dns`、`tcp`、`network`、`ssl`、`websocket`、`whois`、`code`、`javascript`、`headless`、`file`、`workflows`）。
  - 当运行环境检测到 `nuclei` 二进制时，额外执行 `nuclei -duc -no-color -validate` 深度语义校验（缺失二进制时自动降级为静态校验）；`create` / `update` 校验失败或 `template_id` 重复均返回 `code: 999` 与明确提示，`import` 校验失败条目被拒收并汇总至 `fail_details`。
- **在线单目标即时调试（`POST /api/nuclei/template/test/`）规范**：
  - **受限协议拦截与目标协议自适应**：在线调试禁止执行包含 `code`、`headless`、`file`、`workflows` 等受限协议的模板；拒绝空白符、换行/控制字符及以 `-` 开头的目标输入；对 `http` 自动补齐 `http://`（`websocket` 保留 `ws(s)://` / `http(s)://`），对 `dns` / `tcp` / `network` / `ssl` / `whois` 自动剥离多余的 `http(s)://` 前缀与路径段。
  - **代理与输出清洗**：复用全局 `scan` 域代理策略（`apply_to_nuclei`）并在日志与回显中对代理凭据脱敏；移除终端 ANSI 颜色转义序列并优先基于 `-jle` 解析结构化命中（旧版引擎自动回退无 ANSI 文本行判定）。
  - **响应字段**：成功（`code: 200`）时 `data` 包含 `matched`、`matched_count`、`findings`（每项含 `template_id`、`name`、`severity`、`matched_at`、`curl_command`、`extracted_results`）、`target`、`output`、`returncode`、`cost_seconds`；当 `nuclei` 退出码非 0 时返回 `code: 999`，`message` 给出核心错误摘要，`data.output` 与 `data.returncode` 仍保留完整诊断日志。
- **ASM 任务通道隔离与按协议分流**：
  - `nuclei_config`（可用于 `POST /api/task/`、`POST /api/policy/add/`、`POST /api/policy/edit/`）支持字段：`include_community`（布尔值，默认 `true`；设为 `false` 可仅运行自建模板）、`severity`（社区通道等级过滤，默认 `["low","medium","high","critical"]`）、`exclude_blacklist`（布尔值，默认 `true`，仅作用于社区通道）、`custom_template_mode`（`all_enabled` / `selected` / `tags` / `none`）、`selected_custom_templates`、`selected_tags`、`extra_exclude_ids`。
  - 社区模板通道保持 `-tags cve,http`、策略 `severity` 与全局黑名单 `-eid` 约束；自建模板通道不受社区 `-tags`、`severity` 与全局黑名单限制（含 `info`/`unknown` 级别均执行），并按协议自动分流投喂 ASM 资产：`http`/`websocket` 扫描存活 Web 站点（含 WIH 衍生站点），`tcp`/`network`/`ssl`/`javascript` 额外投喂开放端口 `ip:port`，`dns`/`whois` 额外投喂发现的子域名；`code`/`headless`/`file`/`workflows` 协议出于安全边界考量，在在线单目标调试中禁止执行，在自动化 ASM 任务执行前亦会自动跳过并记录告警日志。
  - 双通道与分桶执行相互隔离：单通道异常不会丢弃其余已成功通道的命中结果；无可执行模板或无匹配目标时安全跳过。
  - 命中结果写入 `template_source`（`custom` / `community`），`GET /api/nuclei_result/` 与 `GET /api/asset_nuclei_result/` 均支持按 `template_source` 筛选；`POST /api/task/policy/` 支持可选字段 `related_scope_id`，用于资产组风险巡航任务完成后将命中结果同步回 `asset_nuclei_result` / `asset_vuln`。

## 12. 情报凭据探测接口（搜索引擎 & 域名收集扩展插件）

被动子域名信息收集插件配置（`query_plugin_config`）与搜索引擎反爬 Cookie（`so_search_cookie` / `bing_search_cookie`）统一通过 `GET` / `POST /api/system_config/general` 读写（需携带管理员 `Token` 请求头）。对应原位连通性探测接口如下：

| 端点 / 配置路径 | 方法 | 说明 |
| :--- | :--- | :--- |
| `query_plugin_config.zerozone`（`GET` / `POST /api/system_config/general`） | `GET` / `POST` | 零零信安配置字段：`api_key`（0.zone API Key）、`page_size`（`1–100`，默认 `100`）、`max_page`（`1–100`，默认 `3`）、`enable_site`（布尔值，默认 `true`，开启后额外融合 `site` 站点模块与 TLS 证书 SAN）、`enable`（布尔值，默认 `false`） |
| `/api/system_config/test_zerozone` | `POST` | 轻量探测零零信安 API Key 连通性并返回今日配额概况（保留向下兼容）；请求体可选传入 `{"api_key": "<key>"}`，留空时回退使用已保存的 `query_plugin_config.zerozone.api_key` |
| `/api/system_config/test_search_engines` | `POST` | 并发探测 360 搜索与必应搜索连通性及反爬状态（草稿优先、不落库）；请求体可选传入 `so_search_cookie` / `bing_search_cookie`，传空字符串按匿名探测、省略字段时回退读取已保存配置 |
| `/api/system_config/test_query_plugin` | `POST` | 探测单个域名收集扩展插件连通性与凭据有效性（草稿优先、不落库）；请求体需传入 `plugin`，可选传入草稿 `config` 及 `fofa_url` / `fofa_key`（省略时回退读取已保存配置） |

- **搜索引擎探测口径（`POST /api/system_config/test_search_engines`）**：
  - 统一经 `intel` 代理域并发请求 360 搜索与必应搜索首页（单次请求、不跟随外部跳转），返回 `data.so`、`data.bing` 与 `data.summary`。
  - 单引擎 `status` 枚举：`ok`（已带 Cookie 且正常解析到结果）、`ok_anonymous`（未带 Cookie 匿名抓取正常）、`anti_bot`（命中验证码/重定向拦截或必应非中文结果页）、`unreachable`（网络超时或上游 HTTP 异常）；错误文案会对 Cookie 做脱敏处理。
- **扩展插件分层探测口径（`POST /api/system_config/test_query_plugin`）**：
  - 统一经 `intel` 代理域执行单次请求探测（超时约 9 秒，禁用多页翻页与长重试休眠），返回 `data` 字段包含 `plugin`、`ok`、`status`（`ok` / `unconfigured` / `auth_error` / `rate_limited` / `unreachable` / `unsupported`）、`probe_mode`（`account` / `minimal_query` / `none`）、`consumes_quota`、`latency_ms`、`message`、`quota_summary` 与 `detail`。
  - **免扣额度账号接口优先**：`fofa`（`/api/v1/info/my`）、`quake_360`（`/api/v3/user/info`）、`securitytrails`（`/v1/account/usage`）、`zoomeye`（`POST /v2/userinfo`）均走账号/配额校验接口并返回余量摘要，不消耗搜索积分。
  - **单次最小查询**：`zerozone`、`hunter_qax`（使用官方合规 `page_size=10` 查保留域 `nonexistent-arl-probe.invalid`）、`virustotal`、`chaos`、`alienvault`（携带免费 `X-OTX-API-KEY`）与其余免凭据公网源（`anubis`、`certspotter`、`crtsh`（查 `nonexistent-arl-probe.invalid` 规避大域超时）、`hackertarget`、`rapiddns`、`wayback`）均执行单次最小请求；所有异常文案均对 API Key / Token 及 URL 查询参数做脱敏处理。
- **零零信安兼容与演进**：`POST /api/system_config/test_zerozone` 仍保持原有响应契约（成功 `code: 200` 含 `quota.domain`/`quota.site`/`today_api_search_count`，失败 `code: 400`）；插件运行期融合 `domain` 模块（`url=$.<target>`）与可选 `site` 模块（`url==<target>`，提取 `url`、`redirect_url`、`hostname`、`ssl_hostname` 及证书 CN/SAN），存量环境升级时由 `arlupdate.py` 幂等补齐 `query_plugin_config.zerozone` 默认结构且不覆盖既有插件配置。

## 13. 任务队列健康诊断接口

为定位单队列 Worker 离线、无消费者、队列持续停滞或备份恢复异常锁定等场景，系统提供以下只读诊断接口（需管理员 `Token`）：

| 方法 | 路径 | 用途 |
| :--- | :--- | :--- |
| `GET` | `/api/system_config/queue_health` | 返回各托管队列（`arltask_heavy` / `arltask_light` / `arlgithub`）的消费健康快照；默认优先读取调度器落库快照（`system_config._id="queue_health"`）并叠加实时恢复锁状态，支持 `?live=1` 触发实时 Broker 与 Celery 探测 |
| `GET` | `/api/system_config/performance` | 在原有目标并发与运行进程数响应基础上，增量附带 `data.queue_health` 实时诊断对象（保持向后兼容） |

- **`queue_health` 关键字段**：
  - `status`：`healthy`（正常）/ `paused`（数据库恢复正常暂停消费中）/ `degraded`（存在异常项）；
  - `healthy`：布尔值，与容器健康检查口径一致（任一已启用队列离线、Broker 探测异常或非恢复暂停态下 `consuming == 0` 时为 `false`；数据库恢复进行中或清库失败锁定期间为 `true`，规避 `autoheal` 误重启）；
  - `restore_paused` / `restore_dirty_paused` / `restore_dirty_reason`：跨容器共享卷锁与脏库锁定状态；
  - `queues.<queue>`：单队列明细，含 `enabled`、`target_concurrency`、`runtime_concurrency`、`online`、`consuming`、`ready`、`active`、`reserved`、`waiting_db`、`stall_streak` 与 `status`（`healthy` / `disabled` / `restore_paused` / `restore_dirty_paused` / `worker_offline` / `zero_consumers` / `stalled` / `broker_error`）；
  - `anomalies`：当前异常数组，每项包含 `queue`、`code`、`ready`、`waiting_db`、`consuming` 与 `detected_at`。
