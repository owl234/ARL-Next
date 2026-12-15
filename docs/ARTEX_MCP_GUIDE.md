<div align="center">
  <p>
    <a href="./ARTEX_MCP_GUIDE_en.md"><b>English</b></a> |
    <b>简体中文</b>
  </p>
</div>

# ARTEX 接入 ARL-Next 完整指南（MCP + 资产同步）

> 本文档面向 **ARL-Next `v1.5.4+`** 与 **ARTEX（AI 自主渗透系统）** 联调场景，覆盖 **标准 MCP 三协议接入**、**配套技能包导入**、**受控扫描调度（`task:dispatch`）**、**`/mcp/scopesentry` 原生 0 Token 资产同步**、**`insert_assets` 精确补录契约** 与 **端到端验活排查**。
>
> *ARTEX 菜单文案、同步上限与 `insert_assets` 字段基于 ARTEX `0.3.15` 源码核验；若使用更新版本，请以实际界面为准。*

---

## 目录

- [1. 架构拓扑与双通道选型](#1-架构拓扑与双通道选型)
- [2. ARL-Next 侧前置准备](#2-arl-next-侧前置准备)
- [3. 功能一：标准 MCP 接入与技能包导入](#3-功能一标准-mcp-接入与技能包导入)
  - [3.1 方式 A：Streamable HTTP（推荐）](#31-方式-astreamable-http推荐)
  - [3.2 方式 B：Legacy SSE（兼容）](#32-方式-blegacy-sse兼容)
  - [3.3 方式 C：Local Stdio（本地子进程）](#33-方式-clocal-stdio本地子进程)
  - [3.4 导入配套技能包 `arl-next-mcp`](#34-导入配套技能包-arl-next-mcp)
  - [3.5 11 项标准工具速查表](#35-11-项标准工具速查表)
  - [3.6 受控写调度（`task:dispatch`）双门禁与护栏](#36-受控写调度taskdispatch双门禁与护栏)
  - [3.7 省 Token 编排原则与服务端并发参数](#37-省-token-编排原则与服务端并发参数)
- [4. 功能二：ARTEX 资产同步（双路径）](#4-功能二artex-资产同步双路径)
  - [4.1 双路径对比](#41-双路径对比)
  - [4.2 路径 1：`/mcp/scopesentry` 原生直连（推荐）](#42-路径-1mcpscopesentry-原生直连推荐)
  - [4.3 ScopeSentry 兼容工具与开关联动](#43-scopesentry-兼容工具与开关联动)
  - [4.4 已知边界与截断说明](#44-已知边界与截断说明)
  - [4.5 路径 2：Agent `insert_assets` 精确补录契约](#45-路径-2agent-insert_assets-精确补录契约)
- [5. 连通性验收与故障排查](#5-连通性验收与故障排查)
- [6. 相关文档](#6-相关文档)

---

## 1. 架构拓扑与双通道选型

所有外部请求均经 **Nginx HTTPS 反向代理网关（`:5173`）** 转发，`/mcp`、`/mcp/http`、`/mcp/sse`、`/mcp/scopesentry`、`/mcp/health` 与 `/api/` 均关闭前置 Basic Auth（`auth_basic off`），由 `arl-mcp` 或后端服务独立执行 API Key 鉴权、工具开关、频控与审计记录。

```mermaid
flowchart LR
    subgraph ARTEX["ARTEX (AI 自主渗透系统)"]
        Agent["AI Agent 编排层\nMCP: arl-next + Skill: arl-next-mcp"]
        Sync["资产同步后台 (Go 直连)\n0 LLM Token · 上限 5,000 条/类型"]
        Stdio["本地子进程 (可选)\npython3 arl_mcp.py"]
    end

    subgraph GW["Nginx 反向代理网关 (:5173)"]
        R1["/mcp · /mcp/http · /mcp/sse\nauth_basic off"]
        R2["/mcp/scopesentry\nauth_basic off"]
        R3["/api/ (REST)\nauth_basic off"]
        RH["GET /mcp/health\n免鉴权探活"]
    end

    subgraph ARL["ARL-Next 服务端 (v1.5.4+)"]
        subgraph MCP["arl-mcp 治理层 (24 线程池 · 频控 · 异步审计)"]
            S1["标准 MCP 端点 (flavor: default)\n11 项工具 (9 只读 + 2 受控调度)"]
            S2["ScopeSentry 兼容端点 (flavor: scopesentry)\n4 项只读工具 (独立会话隔离)"]
        end
        Web["arl-web REST API"]
        DB["MongoDB 7.0\n8 组复合索引 · asset_* / task / icp_task"]
    end

    Agent -->|"POST /mcp (Bearer / Token / X-API-Key)"| R1 --> S1
    Sync -->|"POST /mcp/scopesentry (X-API-Key)"| R2 --> S2
    Stdio -->|"HTTPS REST"| R3 --> Web
    S1 --> DB
    S2 --> DB
    Web --> DB
    RH -.->|"状态 / 会话 / 线程池"| MCP
```

| 使用场景 | 推荐通道 | 消耗 LLM Token | 说明 |
| :--- | :--- | :--- | :--- |
| 资产组/扫描任务批量入库 ARTEX | `/mcp/scopesentry` 原生同步 | **否（0 Token）** | ARTEX 后端直连分页拉取，不进入对话上下文 |
| 实时攻击面鸟瞰、条件检索、单点五维画像、企业排查 | `/mcp` 标准 MCP（`asset:read`） | 是 | 适合按需下钻 Top 指纹、非标端口、WIH、漏洞与旁站隔离 |
| 精准补录敏感路径（`fileleak`/`url`）或高危切入面 | `/mcp` + ARTEX `insert_assets` | 是 | 弥补批量同步不覆盖 `endpoint` 的场景 |
| 人工监督下发起或终止 ARL 扫描任务 | `/mcp` 标准 MCP（`task:dispatch`） | 是 | 默认关闭，需 Key 权限与全局安全策略双重授权 |

---

## 2. ARL-Next 侧前置准备

### 前置条件

- 已部署 **ARL-Next `v1.5.4` 及以上**（部署与升级步骤见 [`README.md`](../README.md) 与 [`QUICKSTART.md`](./QUICKSTART.md)）。
- ARTEX 运行节点可访问 ARL-Next 的 **`:5173`** HTTPS 端口（使用内网 IP 或自签证书时按本文勾选跳过 TLS 校验或配置 CA 证书）。
- 示例地址统一使用占位符 `arl.example.com` 与 RFC 5737 保留地址 `192.0.2.100`，操作时替换为实际地址。

### 步骤 1：进入「MCP 中心」

登录 ARL-Next Web 控制台（`https://arl.example.com:5173`），从**左侧菜单「MCP 中心」**（`/mcpCenter`）进入。页面顶部提供 4 个页签：`接入与联调`、`调用监控`、`密钥管理`、`安全策略`。

> [!NOTE]
> 顶部导航栏的 **「AI 助手接入 (MCP)」** 按钮打开的是**临时 Web 会话 Token 快捷弹窗**，不包含 ARTEX 页签、专用密钥管理、技能包 ZIP 导出与 `/mcp/scopesentry` 同步地址复制条。长期接入请务必使用左侧菜单「MCP 中心」。

### 步骤 2：签发最小权限 MCP API Key

1. 切换到 **「密钥管理」** 页签，点击 **「新建 API Key」**（或在 `接入与联调` 页签点击快捷按钮 **「新建专属 Key」**）。
2. 选择渗透场景预设：
   - **`只读研判`（推荐默认，`asset:read`）**：开放 9 项只读工具与 `/mcp/scopesentry` 资产同步端点。
   - **`读写调度协同`（受控，`asset:read` + `task:dispatch`）**：额外允许在全局开关开启时调用 `create_scan_task` / `stop_scan_task`。
3. 按需设置有效期 `expire_days`（`0` 为永不过期；支持 `1 天（24h 临时演练）` 等预设）。
4. 复制生成的 `arl_mcp_<token>`（仅创建时展示一次明文，服务端仅存 SHA-256 哈希）。

### 步骤 3：配置并发配额与检索上限（可选）

切换到 **「安全策略」** 页签按场景微调：

- **单 Key 每分钟配额（`rate_limit_per_min`）**：默认 `120`（可调范围 `10–1000`）。若 ARTEX 运行 3–5 个并发 Worker 或批量同步大资产组，可点击 **「多 Worker 并发只读（300/分）」** 预设（保持只读基线，将配额调至 `300/min`）。
- **单次检索上限（`max_search_limit`）**：默认 `50`（可调范围 `1–1000`，超过 `200` 时界面提示高阈值告警），保存后自动同步至工具 JSON Schema。
- **保存生效**：点选快捷预设仅更新表单状态，**必须点击「保存策略」按钮**才会持久化生效。

> [!IMPORTANT]
> **默认模式与 UI 文案备注**：
> 1. 通过 **IP 或 `localhost`** 访问 ARL-Next 控制台时，`接入与联调` 页签默认选中 `ARTEX` 客户端，但传输模式默认停在 **本地 Stdio**；使用远程接入请手动切换至 **`🚀 Streamable HTTP (推荐)`**。
> 2. `v1.5.4` 前端多语字典中仍有 3 处旧数字文案（徽标 `已对齐全部 9 项工具`、安全只读预设 `全部 7 个只读`、全能力预设 `全部 9 个工具`），实际服务端已开放 **11 项标准工具（9 只读 + 2 写调度）**，以工具列表实测为准。

### 步骤 4：使用在线试跑台预检

在 **「接入与联调」** 右侧 **「只读工具在线试跑台」** 填入刚签发的只读 Key，选择 `list_asset_groups` 或 `get_attack_surface_summary` 点击 **「立即试跑」**，确认返回 HTTP `200`、耗时（ms）与估算 Token 数，且 **「调用监控」** 中已记录审计流水。

<p align="center">
  <img src="../img/mcp-center.png" alt="ARL-Next MCP 中心 ARTEX 页签（技能包导出、ScopeSentry 同步地址与在线试跑台）" width="850">
</p>

*注：上图展示了 ARTEX 页签（IP/本地访问下默认停在 `本地脚本 (Stdio 桥接)`，远程接入请按上方说明切至 `Streamable HTTP (推荐)`，页内同时提供技能包 ZIP 导出与 `/mcp/scopesentry` 同步地址；页面上方浅蓝徽标仍为历史文案“9 项工具”，实际有效权限如左侧标签所示为 `只读 9/9`、`写调度 2/2`）；长期接入请点击右上角 **`+ 新建专属 Key`** 替代临时会话凭据。*

---

## 3. 功能一：标准 MCP 接入与技能包导入

在 ARTEX 控制台进入 **「系统 → MCP → 添加 MCP」**。添加抽屉默认选中 `stdio（本地）`，支持以下三种传输方式（优先推荐 **Streamable HTTP**）：

| 维度 | 方式 A：Streamable HTTP（推荐） | 方式 B：Legacy SSE（兼容） | 方式 C：Local Stdio（本地子进程） |
| :--- | :--- | :--- | :--- |
| **MCP 协议版本** | `2025-06-18`（兼容 `2025-03-26` / `2024-11-05`） | `2024-11-05` | JSON-RPC over Stdio（桥接 REST API） |
| **名称 (`name`)** | `arl-next` | `arl-next` | `arl-next` |
| **ARTEX 按钮文案** | `http（远程）` | `sse（旧版）` | `stdio（本地）` |
| **端点 / 命令** | `https://arl.example.com:5173/mcp`（亦支持 `/mcp/http`） | `https://arl.example.com:5173/mcp/sse` | `python3` + `/无空格绝对路径/arl_mcp.py` |
| **Nginx 读取超时** | `300s`（无缓冲） | `86400s`（无缓冲） | 走 `/api/` REST 通道 |
| **自签证书处理** | 勾选 `跳过 TLS 证书校验（自签证书）` | 同左 | `ARL_CA_BUNDLE`（或临时 `ARL_TLS_VERIFY=false`） |

### 3.1 方式 A：Streamable HTTP（推荐）

1. **名称**：填 **`arl-next`**（必须与技能包 frontmatter 中 `mcps: arl-next` 严格同名，以便自动解锁工具）。
2. **传输方式**：切换为 **`http（远程）`**。
3. **远程 URL**：`https://arl.example.com:5173/mcp`（`https://arl.example.com:5173/mcp/http` 等效）。
4. **请求头（每行 `KEY=VALUE`）**：
   ```text
   Authorization=Bearer arl_mcp_<your_token>
   ```
   > 也兼容 `Token=<Key>` 与 `X-API-Key=<Key>`（或兜底查询参数 `?token=` / `?api_key=`，但优先使用请求头以避免凭据进入网关访问日志）。若上游网关附带 `Authorization: Basic ...`，服务端会自动跳过它而不遮蔽 `Token` / `X-API-Key`。
5. **自签证书 / 内网 IP**：勾选 **`跳过 TLS 证书校验（自签证书）`**。
6. 点击 **「保存」** → 点开 `arl-next` 卡片 → 切到 **「工具列表」** 页签刷新，确认发现 **9 项只读工具**（若同时开放 `task:dispatch` 则显示 `工具列表 (11)`）→ 在卡片上勾选目标 **Agent 可见性**。

### 3.2 方式 B：Legacy SSE（兼容）

仅在需要兼容旧版 `2024-11-05` 流式会话时选用：

- **名称**：`arl-next`
- **传输方式**：`sse（旧版）`
- **远程 URL**：`https://arl.example.com:5173/mcp/sse`
- **请求头与 TLS 选项**：与方式 A 一致。

### 3.3 方式 C：Local Stdio（本地子进程）

1. 在 ARL-Next **「MCP 中心」** 导出 `arl_mcp.py` 至 ARTEX 宿主机本地路径（需确保当前 Key 持有 `asset:read`）。
   > [!CAUTION]
   > 通过「MCP 中心」导出的 `arl_mcp.py` 会将 `DEFAULT_HOST` 与 `DEFAULT_TOKEN` **明文内嵌**于脚本中（环境变量优先级更高）。**严禁将导出的 `arl_mcp.py` 提交至 Git 仓库或对外分享**；若需纯净脚本，请使用仓库中的 `mcp-server/server.py` 并通过环境变量注入凭据。
2. 在 ARTEX 选择 **`stdio（本地）`**：
   - **名称**：`arl-next`
   - **命令**：`python3`
   - **参数**：`/opt/tools/arl_mcp.py`（必须为**不含空格的绝对路径**；ARTEX 按空白符 `\s+` 拆分参数，勿填带空格路径或 `python3 -c "..."` 内联表达式）
   - **环境变量**（**仅粘贴纯 `KEY=VALUE` 行**；ARTEX 的 `parseEnv` 不会忽略包含 `=` 的 `#` 注释行）：
     ```text
     ARL_HOST=https://192.0.2.100:5173
     ARL_TOKEN=arl_mcp_<your_token>
     ARL_CA_BUNDLE=/opt/certs/arl.crt
     ```
     *(仅在临时测试自签证书时可改用 `ARL_TLS_VERIFY=false`，生产环境建议配置 `ARL_CA_BUNDLE` 保留证书链校验。)*

<p align="center">
  <img src="../img/artex-mcp-add-connected.jpg" alt="ARTEX 添加 arl-next MCP 服务配置抽屉" width="850">
</p>

*注：请求头应为单行 `Authorization=Bearer arl_mcp_<your_token>`（窄输入框内因空格自动折行属正常显示）；上图 Key 同时具备写调度权限故显示 `工具列表 (11)`，默认只读 Key 显示 `9`。*

### 3.4 导入配套技能包 `arl-next-mcp`

- **方式 1：上传 ZIP 压缩包（推荐）**
  1. 在 ARL-Next **「MCP 中心 → ARTEX 页签」** 点击 **「下载 ZIP (直接上传)」**（接口 `GET /api/mcp/export_artex_skill?format=zip`，包内路径为 `arl-next-mcp/SKILL.md`）。
  2. 打开 ARTEX **「系统 → Skill → 上传压缩包」**，上传 `arl-next-mcp.zip`。
  3. 为目标 Agent 同时开启 `arl-next` MCP 与 `arl-next-mcp` Skill 的可见性，Agent 将按需加载说明并自动解锁 `mcp__arl-next__*` 工具。
- **方式 2：手动放置文件**
  - 复制 [`mcp-server/artex-skill/SKILL.md`](../mcp-server/artex-skill/SKILL.md)（或在控制台点击「下载 SKILL.md」/ 访问静态路径 `/mcp/artex-skill/SKILL.md`）至 ARTEX 目录 `skills/arl-next-mcp/SKILL.md`。

> [!NOTE]
> 若你此前在本地手工修改过 `skills/arl-next-mcp/SKILL.md`（例如在 frontmatter 的 `mcps:` 中追加了其他 MCP 名称），上传同名 ZIP 前请先备份，避免本地定制被覆盖。

<p align="center">
  <img src="../img/artex-skill-upload.jpg" alt="ARTEX Skill 页面加载 arl-next-mcp 技能与 Agent 可见性授权" width="850">
</p>

*注：导入后在 **「关联 MCP」** 中默认仅需勾选 `arl-next`（`ScopeSentry` 供后台资产同步直连，无需挂载到 Agent 技能中；若本地还联动浏览器等其他 MCP，可按需一并勾选），并在 **「可见性（按 Agent 授权）」** 中勾选 `规划` / `执行` / `Auto` / `渗透测试` 等目标角色。*

### 3.5 11 项标准工具速查表

#### 只读发现、鸟瞰与检索层（`asset:read`，共 9 项，默认开放）

| 工具名 | 核心能力 | 关键参数 |
| :--- | :--- | :--- |
| `get_attack_surface_summary` | 一跳鸟瞰资产组或任务：13 维精确计数、Top 指纹、Top 非标端口/服务、WIH 类别、Top C 段、NPoC 协议、HTTP 状态码与漏洞摘要（生产环境默认 30s 缓存） | `scope_id` 或 `task_id`（互斥）、`top_n`（`1–50`，默认 `15`） |
| `list_enterprises` | 分页枚举全部企业全景测绘任务（含尚未建资产组或已删资产组的企业） | `keyword`、`status`、`page`、`size` |
| `list_asset_groups` | 分页枚举资产组、纳管范围预览与 13 维精确资产计数 | `keyword`、`scope_type`（`all`/`domain`/`ip`/`mixed`）、`page`、`size` |
| `search_assets` | 跨 **10 类资产**真分页检索：`site`/`domain`/`ip`/`vuln`（含 PoC 与 Nuclei）/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service`；返回 `total_matched`、`has_more`、`truncated` | `asset_type`、`scope_id`/`task_id`（互斥）、`query`、`finger`、`status_code`、`port`、`service_name`、`record_type`、`page`、`limit` |
| `get_asset_profile` | 单目标五维画像（IP/端口服务/Web 指纹/SSL 证书含 `asset_cert` 兜底/漏洞与泄露）；共享 CDN/WAF 同 IP 旁站隔离至 `same_ip_sites`（默认 30s 缓存） | `target`（必填）、`scope_id`（推荐传入以命中索引切片）、`task_id`（与 `scope_id` 互斥） |
| `get_enterprise_profile` | 企业全景生态画像与分类分页下钻 | `target`（必填）、`category`（`all`/`web`/`app`/`mapp`/`wechat`/`weibo`/`kapp`/`invest`）、`page`、`size`、`task_id` |
| `list_tasks` | 分页枚举扫描任务与产出统计（状态统一为：进行中 / 排队中 / 已完成 / 已停止 / 异常失败） | `keyword`、`status`（`all`/`active`/`running`/`waiting`/`done`/`stop`/`error`/`abnormal`）、`page`、`size` |
| `get_task_status` | 查询单个 24 位 `task_id` 的实时状态、起止时间与资产统计 | `task_id`（必填） |
| `list_policies` | 分页枚举扫描策略模板与能力摘要 | `keyword`、`page`、`size` |

#### 受控调度层（`task:dispatch`，共 2 项，默认关闭）

| 工具名 | 核心能力 | 关键参数 |
| :--- | :--- | :--- |
| `create_scan_task` | 将常规资产扫描任务提交进入 ARL 调度队列 | `name`、`target`、`policy_id`（可选）、`scope_id`（可选，推荐）、`force`（默认 `false`） |
| `stop_scan_task` | 请求终止「排队中」或「进行中」的扫描任务 | `task_id`（必填） |

### 3.6 受控写调度（`task:dispatch`）双门禁与护栏

仅建议在**人工监督的授权测试**场景下启用写调度，需同时满足两道门禁：

1. **密钥级授权**：在「密钥管理」为专用 Key 勾选 **`task:dispatch`** 权限域（不要与常规只读/资产同步 Key 混用）。
2. **全局策略开关**：在「安全策略」开启 `create_scan_task` / `stop_scan_task` 对应开关并点击 **「保存策略」**。

内置两项防误操作护栏：

- **资产组边界校验**：调用 `create_scan_task` 时传入 `scope_id`，服务端会校验目标是否落在该资产组纳管范围内，防止 Agent 越界发扫。
- **10 分钟幂等去重**：相同目标在 10 分钟内重复提交默认返回 `status: "duplicate"` 及已有 `task_id`，避免多 Worker 循环发扫；确需重扫时显式传 `force=true`。

### 3.7 省 Token 编排原则与服务端并发参数

- **黄金四步原则**：
  1. 先查上下文；缺少全貌时仅调用一次 `get_attack_surface_summary`（避免多 Worker 重复调用）；
  2. 使用 `search_assets` 结构化筛选直达目标，评估规模认准 **`total_matched`**（而非本页 `total`）；
  3. 仅对 Top 3–8 个高价值目标调用 `get_asset_profile`，已知资产组务必传 `scope_id`，切勿把 `same_ip_sites` 误判为目标自身站点；
  4. 盘点企业先调用 `list_enterprises`，再调 `get_enterprise_profile`。
- **协议兼容性与生产默认并发参数**：
  - 兼容 `Transfer-Encoding: chunked`（上限 16 MiB）、无参调用 `params: null` / `arguments: null`、`Mcp-Session-Id` 有状态会话（空闲 TTL `1800s`）及无 `Mcp-Session-Id` 的单次调用。
  - 服务端护栏：`MAX_SESSIONS = 256`、`MAX_PENDING_RPC = 64`、`MAX_SESSION_RPC = 16`、异步审计落盘队列 `256`；生产编排默认注入 `24` 线程执行池（`ARL_MCP_THREAD_WORKERS`，可配 `8–64`）、MongoDB 连接池 `64`（`ARL_MONGO_MAX_POOL_SIZE`）、策略缓存 `5s`、鸟瞰/画像缓存 `30s`。

---

## 4. 功能二：ARTEX 资产同步（双路径）

### 4.1 双路径对比

| 对比维度 | 路径 1：`/mcp/scopesentry` 原生直连（推荐） | 路径 2：Agent `search_assets` + `insert_assets` |
| :--- | :--- | :--- |
| **LLM Token 消耗** | **0 Token**（ARTEX Go 后端直连拉取） | 消耗 Agent 上下文与推理 Token |
| **ARTEX 入口** | `功能 → 资产同步 → ScopeSentry` | 对话框 / Agent 编排调用 `arl-next` MCP |
| **接入端点** | `https://arl.example.com:5173/mcp/scopesentry` | `https://arl.example.com:5173/mcp` |
| **同步维度** | 按 **资产组（项目）** 或 **扫描任务** 批量拉取 | 任意结构化筛选条件 |
| **覆盖资产类型** | 子域名（自动派生 IP）、HTTP 站点（含指纹/标题/状态码/Favicon）、去重后的非 HTTP 服务、关联企业 App（仅项目维度） | 6 种 ARTEX 枚举：`root_domain`/`subdomain`/`ip`/`app`/`service`/`endpoint`（可补录 `fileleak`/`url`） |
| **单次规模边界** | ARL 服务端支持大资产组低内存切片；ARTEX 侧上限 **5,000 条/类型**、总超时 **10 分钟** | 受单页上限与 Agent 上下文窗口限制 |

### 4.2 路径 1：`/mcp/scopesentry` 原生直连（推荐）

1. 在 ARL-Next **「MCP 中心 → ARTEX 页签」** 复制 **「ARTEX 资产同步兼容地址 (ScopeSentry 协议)」**：
   ```text
   https://arl.example.com:5173/mcp/scopesentry
   ```
2. 准备持有 `asset:read` 权限的只读 Key（大资产组建议先在「安全策略」启用 `300/分` 预设并保存）。
3. 在原版 ARTEX 进入 **「功能 → 资产同步 → ScopeSentry」**：
   - 首次状态为 `未创建`，先点击 **「创建数据源」**；
   - `MCP 地址` 填入上述 `/mcp/scopesentry` URL；
   - `API Key`（输入框占位符通常为 `ssk_...`）填入 **纯 `arl_mcp_...`（严禁加 `Bearer ` 前缀**，ARTEX 后端会自动保存为 `X-API-Key` 请求头）；
   - 点击 **「保存并启用」**。
4. **自签证书 / 内网 IP 必做步骤**：
   - 因 `insecure` 默认关闭，首次保存后会探测失败并显示红色 **`不可达`**（属正常现象）。
   - 前往 ARTEX **「系统 → MCP」**，点开 **`ScopeSentry`** 卡片，勾选 **`跳过 TLS 证书校验（自签证书）`** 并保存。
   - **无需**为 `ScopeSentry` 卡片勾选任何 Agent 可见性（由后台直接调用，不勾选可避免污染 Agent 工具列表）。
5. 返回 **「功能 → 资产同步 → ScopeSentry」** 点击 **「刷新」**，状态变为绿色 **`已连接`（`已发现 4 个工具`）**。
6. 选择 **「项目维度」**（映射 ARL 资产组，默认勾选「按项目建立企业并写入资产范围」，同步后自动重算归属）或 **「任务维度」**（映射 ARL 扫描任务），勾选目标与资产类型并开始同步。

<p align="center">
  <img src="../img/artex-scopesentry-sync.jpg" alt="ARTEX ScopeSentry 资产同步已连接（已发现 4 个工具）" width="850">
</p>

### 4.3 ScopeSentry 兼容工具与开关联动

`/mcp/scopesentry` 在服务端以独立会话 `flavor="scopesentry"` 与标准 `/mcp` 物理隔离（`POST` 跨端点复用 `Mcp-Session-Id` 会返回 `404`），但复用 `asset:read` 权限、分钟频控、全局工具开关与审计日志：

| ScopeSentry 兼容工具 | 映射的 ARL-Next 数据 | 联动的全局安全策略开关 |
| :--- | :--- | :--- |
| `list_projects_data` | `asset_scope` 资产组列表（`AssetCount = site + domain + service`） | `list_asset_groups` |
| `get_project` | 指定 24 位 `scope_id` 的名称与换行分隔目标范围 | `list_asset_groups` |
| `list_tasks` | `task` 扫描任务列表（进度映射：`done=100`、`waiting/error/stop=0`、其余 `50`） | `list_tasks` |
| `list_assets` | 按 `subdomain` / `asset`（HTTP 站点 + 去重后的统一非 HTTP `service`，不再重复查 `npoc_service`）/ `app`（`app`/`mapp`/`wechat`/`kapp`）分页切片（`pageSize` `1–500`） | `search_assets` |

- **审计日志**：所有调用（含 `429` 限流记录）均写入「调用监控」并带 `scopesentry:` 前缀（如 `scopesentry:list_assets`），支持点击跳转对应资产组或任务。
- **筛选说明**：当前「调用监控」的工具名下拉框仅列出 11 项标准工具，暂未包含 `scopesentry:*`；不选工具筛选条件时可正常查看全部同步流水。

### 4.4 已知边界与截断说明

1. **ARTEX 侧 5,000 条/类型硬上限**：ARL-Next 服务端采用 `count_documents` + `skip/limit` 偏移切片支持大资产组低内存分页，但原版 ARTEX `0.3.15` 客户端设置 `syncMaxPerType = 5000`（单目标单类型超限即截断并提示 warning）、单次同步总超时 **10 分钟**、单次 MCP HTTP 请求超时 **120 秒**。超大资产组建议按子业务拆分资产组或改用路径 2 按条件分批补录。
2. **`app` 维度限制**：关联企业生态资产（APP / 微信小程序 / 微信公众号 / 快应用）**仅在「项目维度（资产组）」同步时返回**，「任务维度」返回空列表；且 ARTEX `0.3.15` 写入 `app` 时未传入 `CompanyID`，需按需在 ARTEX 中手动归属企业。
3. **子域名自动派生 IP**：同步 `subdomain` 时，ARTEX 会自动将解析出的 IP 写入 IP 资产并计入 `ip` 同步数。
4. **短页提前终止边界**：ARTEX 在返回条数小于 `pageSize`（默认 `100`）时即结束翻页；若某页内存在缺关键字段被过滤的脏记录，可能提前停止该类型分页。
5. **跨页重名任务消歧**：ARL-Next 会为**同一 50 条分页内**的重名任务追加 `[24位ID]` 后缀消歧；若重名任务跨页分布，按名称回查时会命中最新创建的任务（按 `_id` 倒序）。

### 4.5 路径 2：Agent `insert_assets` 精确补录契约

当需要让 Agent 通过 `search_assets` 挑出高价值条目（如 `fileleak` / `url` 端点、特定指纹站点）写入 ARTEX 时，仅可使用 ARTEX 支持的 **6 种枚举**：`root_domain`、`subdomain`、`ip`、`app`、`service`、`endpoint`（勿使用 `domain`、`web_service`、`other_service`）。

下表已对照 **ARTEX `0.3.15` 源码（`agent/tools_insert.go`）** 核验：

| ARL-Next 来源 | ARTEX `type` | 真实接收字段 | 关键约束与注意事项 |
| :--- | :--- | :--- | :--- |
| 根域名 / ICP 主域 | `root_domain` | `domain`、`icp` | 仅填主域名（如 `example.com`） |
| `domain`（子域名） | `subdomain` | `domain`、`record_type`、`record_value`、`icp` | 仅填 FQDN；**不落库 `ip` 字段** |
| `ip` | `ip` | `ip`、`bound_domains`、`open_ports` | 仅填 IPv4/IPv6 地址 |
| `site`（HTTP 站点） | `service` | `url`（`http(s)://` 开头）、`page_title`、`status_code`、`content_length`、`technologies`、`favicon_mmh3`、`ip`（或 `service_ip`） | 检测到 `url` 非空即归类为 `service:http` |
| `service` / `npoc_service`（非 HTTP） | `service` | `service_name`、`port`（整数）、`ip` 或 `domain` | **严禁传 `url`**（如传 `ssh://x:22` 会被强制归类为 `service:http`）；**无 `host` / `banner` 字段** |
| `fileleak` / `url` | `endpoint` | `url`、`method`、`params`、`service_ip` | **`method` 为必填**（未知填 `"GET"`）；**无 `status_code` 字段** |
| 企业 APP / 小程序 | `app` | **`app_name`**（必填）、`bundle_id`、`category`、`description`、`app_icp`、`company_id` | 建议显式传 `company_id` 关联企业 |

> [!NOTE]
> **与 `v1.5.4` 随附 `SKILL.md` 的 4 处字段差异提示**：当前 `mcp-server/artex-skill/SKILL.md` 第 4 节表格中的 `app`（`name`/`platform`）、非 HTTP `service`（`host`/`banner`）、`subdomain`（可选 `ip`）及 `endpoint`（`status_code`）与 ARTEX `0.3.15` 实际接收字段存在偏差，会被反序列化忽略或导致 `app` 空名失败。编写自定义 Prompt 或批量补录时请以上表为准。

---

## 5. 连通性验收与故障排查

### 端到端 `curl` 验活

在 ARTEX 所在宿主机执行（自签证书环境加 `-k`；正式证书环境建议移除 `-k`）：

```bash
# 1. 免鉴权健康探活
curl -sk https://arl.example.com:5173/mcp/health

# 2. 标准 MCP Streamable HTTP 握手（注意响应头中的 Mcp-Session-Id）
curl -sk -i -X POST https://arl.example.com:5173/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer arl_mcp_<your_token>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}'

# 3. ScopeSentry 资产同步端点握手（使用 X-API-Key，无 Bearer 前缀）
curl -sk -i -X POST https://arl.example.com:5173/mcp/scopesentry \
  -H "Content-Type: application/json" \
  -H "X-API-Key: arl_mcp_<your_token>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}'

# 4. 主动关闭会话（幂等返回 204）
curl -sk -i -X DELETE https://arl.example.com:5173/mcp \
  -H "Authorization: Bearer arl_mcp_<your_token>" \
  -H "Mcp-Session-Id: <session_id>"
```

### 常见错误码与现象速查

| 状态码 / 现象 | 常见原因 | 处置方式 |
| :--- | :--- | :--- |
| **`400`** | 非 `notifications/<event>` 的 JSON-RPC 请求缺少 `id` 或 `id: null`；或传入非标准 `asset_type` / 非法 `task_id` | 确认客户端遵循 JSON-RPC 2.0；`search_assets` 仅接受 10 种标准 `asset_type` |
| **`401`** | 缺少凭据、Key 已过期/吊销、请求头格式错误；或**未鉴权**发起了 `GET /mcp` | 检查 `Authorization=Bearer arl_mcp_...`（标准 MCP）或纯 `arl_mcp_...`（ScopeSentry 同步） |
| **`403` / `denied`** | Key 缺少 `asset:read` 或 `task:dispatch`，或全局「安全策略」关闭了对应工具 | 在「密钥管理」核对 Scope，在「安全策略」核对开关（同步端点联动 `list_asset_groups`/`list_tasks`/`search_assets`）并保存 |
| **`404`** | 会话超过空闲 TTL（`1800s`），或 `POST` 跨端点混用了 `/mcp` 与 `/mcp/scopesentry` 的 `Mcp-Session-Id` | 刷新重连，确保两个端点各自维护会话 |
| **`405`** | **已鉴权**状态下向 `/mcp` 或 `/mcp/scopesentry` 发起了 `GET` 请求 | Streamable HTTP 端点仅允许 `POST` 与 `DELETE`（响应含 `Allow: POST, DELETE`）；旧版流式连接请改用 `/mcp/sse` |
| **`429`** | 命中单 Key 每分钟配额（`rate_limit_per_min`），或在途 RPC 达上限（全局 `64` / 单会话 `16`） | 在「安全策略」切换 `300/分` 预设并保存，或为并发任务拆分独立 Key |
| **`502`** | 运维单独重建 `arl-mcp-prod` 容器而未重启前端容器，Nginx 仍缓存旧容器 IP | 在 ARL-Next 宿主机执行 `docker exec arl-frontend-prod nginx -s reload`（全量升级脚本会自动重启前端） |
| **TLS 证书校验失败 / 同步初次 `不可达`** | 使用内网 IP 或默认自签 HTTPS 证书 | 标准 MCP 在 `arl-next` 勾选 `跳过 TLS 证书校验`；同步在 `系统 → MCP → ScopeSentry` 勾选并回同步页点 `刷新`；Stdio 配置 `ARL_CA_BUNDLE` |
| **任务提交返回 `status: "duplicate"`** | `create_scan_task` 命中 10 分钟同目标幂等去重 | 直接复用返回的 `task_id` 查询进度，或显式传 `force=true` 强制重扫 |

---

## 6. 相关文档

- [MCP 服务配置总览 (`mcp-server/README.md`)](../mcp-server/README.md)（含 Cursor / Claude Desktop / Claude Code / Windsurf 接入）
- [MCP 渗透测试实战用例库 (`docs/MCP_PENTEST_TEST_CASES.md`)](./MCP_PENTEST_TEST_CASES.md)
- [API 调用与二次开发约定指南 (`docs/API_GUIDE.md`)](./API_GUIDE.md)
- [ARL-Next 5 分钟快速入门 (`docs/QUICKSTART.md`)](./QUICKSTART.md)
