<div align="center">
  <p>
    <a href="./README_en.md"><b>English</b></a> |
    <b>简体中文</b>
  </p>
</div>

# ARL-Next MCP Server (v2.1)

> **让 AI Agent 原生接入网络资产测绘与漏洞情报能力**<br>
> 支持 Model Context Protocol **Streamable HTTP (`2025-06-18`)**、**Legacy SSE (`2024-11-05`)** 与 **Local Stdio** 三通道，兼容 **ARTEX、Cursor、Claude Desktop、Claude Code、Antigravity、Windsurf** 等标准 MCP 客户端。

<p align="center">
  <a href="#artex"><b>🎯 ARTEX 接入</b></a> •
  <a href="#cursor"><b>⚡ Cursor 接入</b></a> •
  <a href="#claude-desktop"><b>🖥️ Claude Desktop</b></a> •
  <a href="#claude-code"><b>💻 Claude Code CLI</b></a> •
  <a href="#antigravity-windsurf"><b>🚀 Antigravity / Windsurf</b></a> •
  <a href="#tools"><b>🧩 工具能力与实战</b></a> •
  <a href="../docs/MCP_PENTEST_TEST_CASES.md"><b>🎯 渗透测试实战用例库</b></a> •
  <a href="#faq"><b>🚨 故障排查</b></a> •
  <a href="#architecture"><b>⚙️ 架构与进阶</b></a>
</p>

---

## ⚡ 快速接入（按你的客户端选择）

> [!TIP]
> **💡 最省心的做法**：登录 ARL-Next Web 控制台，进入左侧菜单 **「MCP 中心」**（或点击顶部导航栏右上角 **「MCP」**），可按需签发最小权限的 MCP 专用密钥（支持 `asset:read` 只读情报与 `task:dispatch` 任务调度分级授权）、配置单工具开关与速率配额、查看调用审计日志，并一键复制或导出预生成配置。若手动配置，请直接对号入座复制下方卡片：

<p align="center">
  <img src="../img/mcp-center.png" alt="MCP 服务治理中心" width="850">
</p>

### <span id="artex"></span>1. ARTEX（AI 自主渗透系统）

> 📘 完整分步教程（含三协议防呆、技能包导入、`/mcp/scopesentry` 首次创建与 TLS 跳过步骤、`5,000` 条上限、`insert_assets` 真实字段与 `curl` 验活）：[**ARTEX 接入 ARL-Next 完整指南 (`docs/ARTEX_MCP_GUIDE.md`)**](../docs/ARTEX_MCP_GUIDE.md)

在 ARTEX 控制台进入 **系统 → MCP → 添加 MCP**，支持以下全部三种传输方式（推荐首选 Streamable HTTP）：

- **方式 A：Streamable HTTP（推荐）**
  - **名称 (`name`)**：`arl-next`（与配套技能 `mcps: arl-next` 保持同名以支持按需自动解锁）
  - **传输方式 (`transport`)**：`http`
  - **远程 URL (`url`)**：`https://arl.example.com:5173/mcp`
  - **请求头 / 环境变量 (`env`)**：`Authorization=Bearer <从 ARL MCP 中心签发的 Key>`（同时兼容 `Token=<Key>` 与 `X-API-Key=<Key>`）
  - **跳过 TLS 证书校验 (`insecure`)**：如 ARL-Next 使用内网 IP 或自签证书，直接勾选即可
- **方式 B：Legacy SSE（兼容旧版流式连接）**
  - **传输方式 (`transport`)**：`sse`
  - **远程 URL (`url`)**：`https://arl.example.com:5173/mcp/sse`
  - 请求头与自签证书勾选项同上
- **方式 C：Local Stdio（本地 Python 子进程）**
  - 在 ARL-Next **「MCP 中心」** 导出 `arl_mcp.py` 至本地路径
  - **传输方式 (`transport`)**：`stdio`
  - **命令 (`command`)**：`python3`
  - **参数 (`args`)**：`/绝对路径/arl_mcp.py`（请勿填写带空格的内联 `-c` 表达式，避免被 ARTEX 参数表单按空格拆分）
  - **环境变量 (`env`)**：`ARL_HOST=https://192.0.2.100:5173`、`ARL_TOKEN=<Key>`、`ARL_CA_BUNDLE=/绝对路径/arl.crt`（临时自签测试可设 `ARL_TLS_VERIFY=false`）
- **导入 ARTEX 配套技能（推荐）**：
  - 在 ARL-Next **「MCP 中心」→ ARTEX 页签** 直接点击 **「下载 ZIP (直接上传)」**（或访问 `GET /api/mcp/export_artex_skill?format=zip`），在 ARTEX **系统 → 技能 → 上传技能包** 上传 `arl-next-mcp.zip`；或将 [`artex-skill/SKILL.md`](./artex-skill/SKILL.md) 放入 ARTEX 的 `skills/arl-next-mcp/SKILL.md`。
  - 为目标 Agent 开启 `arl-next` MCP 与 `arl-next-mcp` 技能可见性后，ARTEX 将按需加载技能说明并自动解锁 `mcp__arl-next__*` 全部工具。
- **ARTEX 资产同步直连兼容（可选，0 LLM Token 批量入库）**：
  - ARL-Next 提供独立的 ScopeSentry 协议只读兼容端点 `https://arl.example.com:5173/mcp/scopesentry`（实现 `list_projects_data` / `get_project` / `list_tasks` / `list_assets`，与标准 `/mcp` 11 工具隔离）。
  - 在原版 ARTEX **功能 → 资产同步 → ScopeSentry** 中填入该地址与 ARL 只读 Key（`arl_mcp_...`）并保存启用；若使用 IP 或自签证书，请在 ARTEX **系统 → MCP** 点开 `ScopeSentry` 卡片勾选 **跳过 TLS 证书校验**。随后即可按资产组（项目）或扫描任务批量同步子域名/IP、Web 站点（含指纹/标题/状态码/Favicon）、非 HTTP 网络服务及关联企业 APP/小程序。

---

### <span id="cursor"></span>2. Cursor

- **配置文件路径**：项目根目录 `.cursor/mcp.json` 或 全局设置（Features ➔ MCP Servers）
- **首选配置：远程直连 (Streamable HTTP / Remote SSE)** *(适用于公网域名或合规证书；支持 Streamable HTTP 的客户端优先使用 `/mcp`，旧版客户端可使用 `/mcp/sse`)*：
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "url": "https://arl.example.com:5173/mcp",
        "headers": {
          "Authorization": "Bearer <从 ARL 控制台复制的 Token>"
        }
      }
    }
  }
  ```
  *(注：若客户端仅支持旧版 SSE，请将 `url` 改为 `https://arl.example.com:5173/mcp/sse`；若不支持自定义 Headers，仅建议使用最小权限的 MCP 专用密钥配合 `?token=<MCP_Key>`，优先仍推荐使用请求头避免凭据进入网关日志)*
- **备选配置：私网 IP / 自签证书环境 (Stdio 桥接)** *(复制服务端 `certs/arl.crt` 到本地并配置 `ARL_CA_BUNDLE`，在保留证书链校验的同时规避 Node.js TLS 拦截)*：
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "command": "python3",
        "args": ["/绝对路径/ARL-Next/mcp-server/server.py"],
        "env": {
          "ARL_HOST": "https://192.0.2.100:5173",
          "ARL_TOKEN": "<从 ARL 控制台复制的 Token>",
          "ARL_CA_BUNDLE": "/绝对路径/arl.crt"
        }
      }
    }
  }
  ```

---

### <span id="claude-desktop"></span>3. Claude Desktop

- **配置文件路径**：
  - **macOS**：`~/Library/Application Support/Claude/claude_desktop_config.json`
  - **Windows**：`%APPDATA%\Claude\claude_desktop_config.json`
- **首选配置：远程直连 (Remote SSE)**：
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "url": "https://arl.example.com:5173/mcp/sse",
        "headers": {
          "Authorization": "Bearer <从 ARL 控制台复制的 Token>"
        }
      }
    }
  }
  ```
- **备选配置：私网 IP / 自签证书环境 (Stdio 桥接)**：
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "command": "python3",
        "args": ["/绝对路径/ARL-Next/mcp-server/server.py"],
        "env": {
          "ARL_HOST": "https://192.0.2.100:5173",
          "ARL_TOKEN": "<从 ARL 控制台复制的 Token>",
          "ARL_CA_BUNDLE": "/绝对路径/arl.crt"
        }
      }
    }
  }
  ```

---

### <span id="claude-code"></span>4. Claude Code CLI

无需创建虚拟环境或下载第三方依赖，在终端中直接执行一行命令完成用户级全局注册（远程 Streamable HTTP 或本地 Stdio 任选其一）：

```bash
# 方式 1：远程 Streamable HTTP
claude mcp add -s user --transport http arl-next \
  "https://arl.example.com:5173/mcp" \
  --header "Authorization: Bearer <从 ARL 控制台「MCP 中心」获取的 Token>"

# 方式 2：本地 Stdio 脚本
claude mcp add -s user arl-next \
  python3 "$(pwd)/mcp-server/server.py" \
  --env ARL_HOST="https://arl.example.com:5173" \
  --env ARL_TOKEN="<从 ARL 控制台「MCP 中心」获取的 Token>"
```

---

### <span id="antigravity-windsurf"></span>5. Antigravity / Windsurf

- **配置文件路径**：
  - **Windsurf**：`~/.codeium/windsurf/mcp_config.json`
  - **Antigravity**：工作区 `.gemini/antigravity-cli/mcp/` 或全局设置
- **配置内容**：与 Cursor 完全一致，将配置填入对应的 `mcpServers` 节点即可立即生效。

---

## <span id="tools"></span>🧩 核心能力与 Agent 交互实战

ARL-Next MCP 注册了 11 项标准化工具，默认开启 9 项只读情报、鸟瞰与发现工具，2 项扫描调度工具严格受控：

### 1. 工具矩阵清单

| 工具名称 | 核心职责 | 默认权限 | 典型应用场景 |
| :--- | :--- | :--- | :--- |
| `get_asset_profile` | 五维资产画像下钻 | **只读（开放）** | 查询指定域名、IP 或 URL 的端口服务、Web 指纹、证书（含 `asset_cert` 兜底）、历史漏洞及敏感泄露；支持可选 `scope_id` 限定资产组 `asset_*` 索引切片与 30s 缓存，按域名查询时自动隔离同 IP CDN/WAF 旁站到 `same_ip_sites` |
| `get_attack_surface_summary` | 攻击面全局鸟瞰 | **只读（开放）** | 按 `scope_id`、多 `scope_ids`、集团 `group_id`（含 `unassigned`）或 `task_id` 一跳获取 13 维资产精确计数、Top Web 指纹（`stat_finger`）、Top 非标端口与服务、WIH 高危凭据类别、Top C 段（`cip`）、NPoC 协议分布及漏洞摘要 |
| `get_enterprise_profile` | 企业全景生态画像 | **只读（开放）** | 查询企业组织架构、ICP 备案域名、移动 APP、小程序、快应用、公众号、微博及投资控股关系 |
| `list_enterprises` | 企业全景任务发现 | **只读（开放）** | 分页列出全部企业测绘任务（`icp_task`，含尚未建立资产组的企业），获取 `task_id`、测绘状态及关联资产组信息 |
| `search_assets` | 10 类资产分页条件检索 | **只读（开放）** | 跨 `site`/`domain`/`ip`/`vuln`（含 Nuclei）/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service` 检索；支持 `task_id`/`scope_id`/`scope_ids`/`group_id`（互斥）及 `finger`/`status_code`/`port`/`service_name`/`record_type`/`page` 筛选与精确 `total_matched` 计数 |
| `get_task_status` | 单任务状态跟踪 | **只读（开放）** | 查询指定 24 位任务 ID 的执行状态、起止时间与资产统计摘要 |
| `list_tasks` | 扫描任务分页发现 | **只读（开放）** | 按名称/目标关键词与运行状态筛选任务列表，获取 `task_id` 与产出统计 |
| `list_asset_groups` | 资产组分页发现 | **只读（开放）** | 枚举资产组 `scope_id`、范围预览及 13 维精确资产计数（支持 `all`/`domain`/`ip`/`mixed`） |
| `list_policies` | 扫描策略模板发现 | **只读（开放）** | 列出可用扫描策略 `policy_id`、默认标记与核心能力摘要，辅助选择发扫策略 |
| `create_scan_task` | 下发扫描任务 | **受控（需授权开启）** | 驱动 ARL 创建常规资产扫描任务并进入调度队列（支持可选 `scope_id` 边界校验与 10 分钟同目标幂等去重） |
| `stop_scan_task` | 终止扫描任务 | **受控（需授权开启）** | 请求终止排队中或进行中的特定任务 |

### 2. 典型 Agent 交互指令示例

在连接 MCP 后，直接在 AI 对话框中用自然语言对 Agent 下达指令（更多完整渗透测试提示词与多步协同案例请参阅 [`docs/MCP_PENTEST_TEST_CASES.md`](../docs/MCP_PENTEST_TEST_CASES.md)）：

- **场景一：单资产暴露面深度画像**
  > **💬 提问**：“帮我分析 `target.example.com` 的网络暴露面与已知风险。”<br>
  > **🤖 Agent 动作**：自动调用 `get_asset_profile(target="target.example.com")`，单次获取网络层（开放端口/协议）、应用层（标题/中间件指纹）、证书链及攻防层历史漏洞，输出结构化安全态势摘要。
- **场景二：企业生态资产穿透与暴露面联动**
  > **💬 提问**：“查一下小米有哪些移动 APP 和小程序，主要备案域名是什么？”<br>
  > **🤖 Agent 动作**：自动调用 `get_enterprise_profile(target="小米")` 获取生态画像总览与核心资产样本，按需调用 `get_enterprise_profile(target="小米", category="app")` 下钻明细，并对核心域名调用 `get_asset_profile` 评估暴露风险。
- **场景三：技术栈特征与组件资产排查**
  > **💬 提问**：“检索我们资产库中所有运行 Spring Boot 或 Nginx 的站点。”<br>
  > **🤖 Agent 动作**：自动调用 `search_assets(query="Spring Boot", asset_type="site")`，返回匹配的站点列表、IP 及关联任务。
- **场景四：受控任务创建与进度追踪**
  > **💬 提问**：“对 IP `192.0.2.1` 下发一次常规扫描，并在完成后告诉我资产发现情况。”<br>
  > **🤖 Agent 动作**：调用 `create_scan_task(target="192.0.2.1")` 创建任务，周期性通过 `get_task_status(task_id="...")` 追踪执行进度并汇报。

---

## <span id="faq"></span>🚨 常见排错与自愈专栏

### Q1: 客户端报错 `DEPTH_ZERO_SELF_SIGNED_CERT` 或 `UNABLE_TO_VERIFY_LEAF_SIGNATURE`
- **🔴 症状**：Cursor / Claude Desktop 无法连接，错误日志提示证书不受信任。
- **🔍 根因**：客户端运行于 Electron / Node.js 体系，默认严格拦截未受系统信任机构签名的自签名证书或局域网 IP。
- **⚡ 解决（推荐）**：
  1. **首选方案**：改用各客户端卡片中的 **「本地 Stdio 桥接」** 模式。同机回环部署时脚本可自动发现本地 `certs/arl.crt`；远程 IP 自签部署需将服务端证书复制到客户端并配置 `ARL_CA_BUNDLE`（保留证书链校验，自动跳过缺失 IP SAN 的主机名匹配）。
  2. **若坚持远程 SSE 直连**：需将服务端的 CA 证书（`certs/arl.crt`）导入客户端操作系统的受信任根证书库（macOS 钥匙串设置为“始终信任” / Windows 受信任的根证书颁发机构），使系统网络栈天然信任。（注：请勿在 `mcp.json` 中配置 `NODE_TLS_REJECT_UNAUTHORIZED`，SSE 模式下不会被识别）。

### Q2: 接口调用返回 `401 Unauthorized` 或 `Invalid or expired token`
- **🔴 症状**：客户端所有工具调用均提示鉴权失败。
- **🔍 根因**：未配置正确的 Authorization 请求头，或管理员在 Web 端点击了「刷新 Token」使旧凭据立即作废。
- **⚡ 解决**：在 ARL-Next 左侧菜单进入 **「MCP 中心」**（或点击顶部导航栏 **「MCP」**），签发或复制有效密钥并同步更新客户端配置中的凭据字段。

### Q3: 执行任务下发提示 `Task dispatching is disabled on this MCP server`
- **🔴 症状**：调用 `create_scan_task` 或 `stop_scan_task` 时被拒绝。
- **🔍 根因**：安全保护策略。ARL-Next 默认仅开放只读查询，防止 Agent 意外触发全量扫描挤占扫描队列。
- **⚡ 解决**：管理员在 MCP 治理中心启用对应工具，并为 Key 授予 `task:dispatch`。工具发现与执行会立即使用已保存的开关；`ARL_MCP_ENABLE_DISPATCH` 仅在未保存对应开关时提供默认值。

### Q4: 远程 SSE 连接频繁断开或出现 `504 Gateway Timeout`
- **🔴 症状**：建立连接后几分钟无响应自动中断，或流式推送超时。
- **🔍 根因**：外部反向代理（如额外的 SLB、WAF 或自建 Nginx）开启了代理缓冲（buffering）或读写超时阈值过短。
- **⚡ 解决**：确保外层反向代理配置中包含 `proxy_read_timeout 86400s; proxy_buffering off;`。ARL-Next 内置 Nginx 已默认配置流式无缓冲代理。

---

## <span id="architecture"></span><details><summary><b>⚙️ 深入了解：底层架构设计哲学与证书细节（点击展开）</b></summary>

### 1. 独立异步微服务解耦长连接
ARL-Next 主 Web API 采用 Gunicorn 多进程线程池模型（16 线程），若直接承载持久化 SSE 长连接，几个 Agent 连接即可耗尽 Web 线程池导致控制台响应受阻。为此，ARL-Next 设计了独立的 `arl-mcp` 异步微服务容器（基于 Python 3.13 原生 `asyncio`），内存占用仅约 60MB，与主业务线程池物理隔离，支持低延迟握手与高并发事件流分发。

### 2. 紧凑数据递归剪枝（Context-Efficient）
为规避 Agent 上下文 Token 的无效消耗，MCP 服务端与客户端内置递归剪枝算法：
- 剔除所有响应中的 `null`、空列表 `[]` 与空对象 `{}`。
- 去除 HTTP 冗余响应头与大段底层调试字段。
- 将端口与脆弱性指标平铺结构化，确保关键安全情报在高密度上下文中不被截断。

### 3. 本地脚本证书策略全景

| 部署形态 | `ARL_HOST` 取值 | 证书校验逻辑 |
| :--- | :--- | :--- |
| **客户端与服务端同机** | `https://127.0.0.1:5173` | **无需配置**。脚本检测到本地 `certs/arl.crt` 即自动信任 |
| **已配置受信任公共证书** | `https://arl.example.com` | **无需配置**。完整校验证书链与主机名 |
| **远程自签部署（经 IP 访问）** | `https://<服务器IP>:5173` | 将服务端证书复制到客户端后设置 `ARL_CA_BUNDLE=/绝对路径/arl.crt` |

- 远程自签场景下证书默认不包含该 IP 的 SAN 扩展，脚本校验证书链后自动跳过主机名匹配，并在 stderr 输出提示。如需强制主机名匹配，设置 `ARL_STRICT_HOSTNAME=true`。
- 临时测试环境可显式设置 `ARL_TLS_VERIFY=false` 关闭全部证书校验（客户端将在 stderr 输出一次性安全告警）。

</details>
