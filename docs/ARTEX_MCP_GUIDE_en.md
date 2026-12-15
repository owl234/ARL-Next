<div align="center">
  <p>
    <b>English</b> |
    <a href="./ARTEX_MCP_GUIDE.md"><b>简体中文</b></a>
  </p>
</div>

# Integrating ARTEX with ARL-Next (MCP + Asset Sync)

> End-to-end guide for connecting **ARTEX (Autonomous Penetration Testing Agent)** to **ARL-Next `v1.5.4+`**, covering **multi-transport MCP setup**, **companion skill import**, **scoped scan dispatch (`task:dispatch`)**, **0-LLM-Token native asset sync via `/mcp/scopesentry`**, **exact `insert_assets` field contracts**, and **verification/troubleshooting**.
>
> *ARTEX menu labels, sync limits, and `insert_assets` payload fields were verified against ARTEX `0.3.15` source code. If you run a newer ARTEX release, follow your live UI where labels differ.*

---

## Contents

- [1. Topology & Dual-Channel Selection](#1-topology--dual-channel-selection)
- [2. ARL-Next Prerequisites](#2-arl-next-prerequisites)
- [3. Feature 1: Standard MCP Setup & Companion Skill](#3-feature-1-standard-mcp-setup--companion-skill)
  - [3.1 Option A: Streamable HTTP (Recommended)](#31-option-a-streamable-http-recommended)
  - [3.2 Option B: Legacy SSE (Compatibility)](#32-option-b-legacy-sse-compatibility)
  - [3.3 Option C: Local Stdio (Subprocess Bridge)](#33-option-c-local-stdio-subprocess-bridge)
  - [3.4 Import the Companion Skill (`arl-next-mcp`)](#34-import-the-companion-skill-arl-next-mcp)
  - [3.5 11 Standard Tools Reference](#35-11-standard-tools-reference)
  - [3.6 Controlled Scan Dispatch (`task:dispatch`) Guardrails](#36-controlled-scan-dispatch-taskdispatch-guardrails)
  - [3.7 Token-Saving Workflow & Server Concurrency Defaults](#37-token-saving-workflow--server-concurrency-defaults)
- [4. Feature 2: ARTEX Asset Sync (Two Paths)](#4-feature-2-artex-asset-sync-two-paths)
  - [4.1 Path Comparison](#41-path-comparison)
  - [4.2 Path 1: Native `/mcp/scopesentry` Sync (Recommended)](#42-path-1-native-mcpscopesentry-sync-recommended)
  - [4.3 ScopeSentry Compatibility Tools & Policy Coupling](#43-scopesentry-compatibility-tools--policy-coupling)
  - [4.4 Known Limits & Edge Cases](#44-known-limits--edge-cases)
  - [4.5 Path 2: Selective Enrichment via `insert_assets`](#45-path-2-selective-enrichment-via-insert_assets)
- [5. Verification & Troubleshooting](#5-verification--troubleshooting)
- [6. Related Documentation](#6-related-documentation)

---

## 1. Topology & Dual-Channel Selection

All external requests pass through the **Nginx HTTPS reverse proxy gateway (`:5173`)**. Pre-gateway Basic Auth is disabled (`auth_basic off`) on `/mcp`, `/mcp/http`, `/mcp/sse`, `/mcp/scopesentry`, `/mcp/health`, and `/api/`, while `arl-mcp` and the backend enforce API key auth, tool switches, rate limits, and audit logging independently.

```mermaid
flowchart LR
    subgraph ARTEX["ARTEX (Autonomous Pentest Agent)"]
        Agent["AI Agent Orchestrator\nMCP: arl-next + Skill: arl-next-mcp"]
        Sync["Asset Sync Backend (Go Direct)\n0 LLM Token · Cap 5,000/type"]
        Stdio["Local Subprocess (Optional)\npython3 arl_mcp.py"]
    end

    subgraph GW["Nginx Reverse Proxy Gateway (:5173)"]
        R1["/mcp · /mcp/http · /mcp/sse\nauth_basic off"]
        R2["/mcp/scopesentry\nauth_basic off"]
        R3["/api/ (REST)\nauth_basic off"]
        RH["GET /mcp/health\nUnauthenticated probe"]
    end

    subgraph ARL["ARL-Next Server (v1.5.4+)"]
        subgraph MCP["arl-mcp Governance (24 Workers · Quotas · Async Audit)"]
            S1["Standard MCP Surface (flavor: default)\n11 Tools (9 Read-Only + 2 Dispatch)"]
            S2["ScopeSentry Surface (flavor: scopesentry)\n4 Read-Only Tools (Isolated Sessions)"]
        end
        Web["arl-web REST API"]
        DB["MongoDB 7.0\n8 Compound Indexes · asset_* / task / icp_task"]
    end

    Agent -->|"POST /mcp (Bearer / Token / X-API-Key)"| R1 --> S1
    Sync -->|"POST /mcp/scopesentry (X-API-Key)"| R2 --> S2
    Stdio -->|"HTTPS REST"| R3 --> Web
    S1 --> DB
    S2 --> DB
    Web --> DB
    RH -.->|"status / sessions / workers"| MCP
```

| Goal | Recommended Channel | LLM Token Cost | Notes |
| :--- | :--- | :--- | :--- |
| Bulk import an asset group or scan task into ARTEX | `/mcp/scopesentry` native sync | **No (0 Token)** | Pulled directly by ARTEX Go backend without entering chat context |
| Live attack-surface overview, filtered queries, host profiling, corporate lookup | `/mcp` standard MCP (`asset:read`) | Yes | Drill down by fingerprint, port, WIH secret type, vulns, and CDN-isolated hosts |
| Selective import of leaked paths (`fileleak`/`url`) or top targets | `/mcp` + ARTEX `insert_assets` | Yes | Covers `endpoint` items not imported by bulk sync |
| Human-supervised scan creation or cancellation | `/mcp` standard MCP (`task:dispatch`) | Yes | Disabled by default; requires both key scope and global policy toggle |

---

## 2. ARL-Next Prerequisites

### Requirements

- **ARL-Next `v1.5.4` or newer** deployed (see [`README_en.md`](../README_en.md) and [`QUICKSTART_en.md`](./QUICKSTART_en.md)).
- Network reachability from ARTEX to ARL-Next port **`:5173`** over HTTPS (for private IPs or self-signed TLS certificates, enable skip-TLS verification in ARTEX or provide a CA bundle).
- All examples use placeholder host `arl.example.com` and RFC 5737 address `192.0.2.100`. Replace them with your actual deployment address.

### Step 1: Open MCP Center

Sign in to the ARL-Next Web Console (`https://arl.example.com:5173`) and open **MCP Center** (`/mcpCenter`) from the **left sidebar**. The top bar exposes four tabs: `Setup & Testing`, `Call Monitoring`, `Key Management`, and `Security Policy` (in Chinese UI: `接入与联调`, `调用监控`, `密钥管理`, `安全策略`).

> [!NOTE]
> The **AI Assistant (MCP)** button (`AI 助手接入 (MCP)`) in the top header opens a **temporary Web session-token quick modal**. It does **not** include the ARTEX client tab, scoped key management, skill ZIP export, or the `/mcp/scopesentry` sync URL card. Always use **MCP Center** in the left sidebar for persistent integrations.

### Step 2: Issue a Least-Privilege MCP API Key

1. Open **Key Management** and click **Create API Key** (or the quick button in **Setup & Testing**).
2. Pick a scope preset:
   - **Read-only (`asset:read`, recommended default)**: Grants access to the 9 read-only tools and the `/mcp/scopesentry` sync endpoint.
   - **Read/Write dispatch (`asset:read` + `task:dispatch`, controlled)**: Also permits `create_scan_task` and `stop_scan_task` when enabled in **Security Policy**.
3. Set `expire_days` as needed (`0` = never expires; presets include 1-day drill keys).
4. Copy the generated `arl_mcp_<token>` immediately. The plaintext value is returned **once**; the server stores only its SHA-256 hash.

### Step 3: Adjust Rate Quota & Search Limit (Optional)

In **Security Policy**:

- **Per-key rate limit (`rate_limit_per_min`)**: Default `120` (range `10–1000`). For 3–5 concurrent ARTEX workers or large bulk syncs, select the **Multi-Worker Read-Only (`300/min`)** preset (keeps the read-only baseline while raising the per-key limit to `300/min`).
- **Max single-page results (`max_search_limit`)**: Default `50` (range `1–1000`; values above `200` display a high-threshold warning). Tool JSON Schemas update dynamically after saving.
- **Click Save**: Selecting a preset only modifies form state; click **Save Policy** to persist changes.

> [!IMPORTANT]
> **Default Transport & UI Label Notes**:
> 1. When accessing ARL-Next via an **IP address or `localhost`**, **Setup & Testing** selects the `ARTEX` tab by default, but sets the transport mode to **Local Stdio**. Manually switch to **Streamable HTTP (Recommended)** for remote connections.
> 2. Three i18n strings in `v1.5.4` still show older tool counts (`9 tools` / `7 read-only` / `9 tools`). The actual server exposes **11 standard tools (9 read-only + 2 write dispatch)**.

### Step 4: Dry-Run in the Built-In Playground

In the right-hand **Read-Only Tool Playground** on **Setup & Testing**, select `list_asset_groups` or `get_attack_surface_summary` using your newly issued key and click **Run**. Confirm HTTP `200`, latency (ms), estimated tokens, and a matching entry in **Call Monitoring**.

<p align="center">
  <img src="../img/mcp-center.png" alt="ARL-Next MCP Center ARTEX tab (skill ZIP export, ScopeSentry sync URL, and online playground)" width="850">
</p>

*Note: The screenshot shows the ARTEX tab with `Local Stdio` selected (the default when accessed via IP/`localhost`; switch to `Streamable HTTP (Recommended)` for remote connections), alongside the skill ZIP export, `/mcp/scopesentry` sync URL, and read-only playground. The teal badge still reads "9 tools", while the live permission pills beneath it show the actual `9/9` read-only and `2/2` dispatch counts. For persistent access, click **`+ New Dedicated Key`** (`+ 新建专属 Key`) instead of using the temporary Web session token.*

---

## 3. Feature 1: Standard MCP Setup & Companion Skill

In the ARTEX console, open **System → MCP → Add MCP**. The drawer defaults to `stdio` (local); all three transports are supported (**Streamable HTTP** is recommended):

| Aspect | Option A: Streamable HTTP (Recommended) | Option B: Legacy SSE (Compat) | Option C: Local Stdio (Subprocess) |
| :--- | :--- | :--- | :--- |
| **Protocol Version** | `2025-06-18` (compat `2025-03-26` / `2024-11-05`) | `2024-11-05` | JSON-RPC over Stdio (calls REST API) |
| **Name (`name`)** | `arl-next` | `arl-next` | `arl-next` |
| **ARTEX Mode (`zh` label)** | `http` (`http（远程）`) | `sse` (`sse（旧版）`) | `stdio` (`stdio（本地）`) |
| **Endpoint / Command** | `https://arl.example.com:5173/mcp` (or `/mcp/http`) | `https://arl.example.com:5173/mcp/sse` | `python3` + `/no-space/path/arl_mcp.py` |
| **Nginx Read Timeout** | `300s` (unbuffered) | `86400s` (unbuffered) | Uses `/api/` REST route |
| **Self-Signed TLS** | Check `Skip TLS verification (insecure)` | Same as left | `ARL_CA_BUNDLE` (or temp `ARL_TLS_VERIFY=false`) |

### 3.1 Option A: Streamable HTTP (Recommended)

1. **Name**: **`arl-next`** (must exactly match `mcps: arl-next` in the companion skill frontmatter for automatic deferred tool unlocking).
2. **Transport**: Switch to **`http`**.
3. **Remote URL**: `https://arl.example.com:5173/mcp` (`/mcp/http` is equivalent).
4. **Headers (one `KEY=VALUE` per line)**:
   ```text
   Authorization=Bearer arl_mcp_<your_token>
   ```
   > `Token=<Key>` and `X-API-Key=<Key>` are also accepted (`?token=` / `?api_key=` exist as a fallback, though headers are strongly preferred to keep credentials out of proxy access logs). If an upstream proxy injects `Authorization: Basic ...`, the server automatically ignores it so `Token` / `X-API-Key` stays effective.
5. **Self-signed TLS / IP deployments**: Check **Skip TLS verification** (`insecure`).
6. Save → open the `arl-next` card → switch to the **Tool List** (`工具列表`) tab and refresh to verify **9 read-only tools** (or **`(11)`** when `task:dispatch` is also enabled) → grant **Agent visibility**.

### 3.2 Option B: Legacy SSE (Compatibility)

Use only if an environment requires legacy `2024-11-05` SSE streaming:

- **Name**: `arl-next`
- **Transport**: `sse`
- **Remote URL**: `https://arl.example.com:5173/mcp/sse`
- **Headers & TLS**: Same as Option A.

### 3.3 Option C: Local Stdio (Subprocess Bridge)

1. Export `arl_mcp.py` from ARL-Next **MCP Center** onto the ARTEX host (requires an active key with `asset:read`).
   > [!CAUTION]
   > `arl_mcp.py` exported from **MCP Center** embeds `DEFAULT_HOST` and `DEFAULT_TOKEN` in **plaintext** inside the script (environment variables still take precedence). **Never commit or share an exported `arl_mcp.py` file.** For a clean script without embedded secrets, use `mcp-server/server.py` from the repository and inject credentials via environment variables.
2. In ARTEX, select **`stdio`**:
   - **Name**: `arl-next`
   - **Command**: `python3`
   - **Args**: `/opt/tools/arl_mcp.py` (must be an **absolute path without spaces**; ARTEX splits `args` by whitespace `\s+`, so avoid spaces or inline `python3 -c "..."` expressions)
   - **Environment Variables** (**pure `KEY=VALUE` lines only**; ARTEX `parseEnv` does not strip `#` comment lines containing `=`):
     ```text
     ARL_HOST=https://192.0.2.100:5173
     ARL_TOKEN=arl_mcp_<your_token>
     ARL_CA_BUNDLE=/opt/certs/arl.crt
     ```
     *(Use `ARL_TLS_VERIFY=false` only for temporary testing; prefer `ARL_CA_BUNDLE` in production.)*

<p align="center">
  <img src="../img/artex-mcp-add-connected.jpg" alt="ARTEX arl-next MCP server setup drawer" width="850">
</p>

*Note: Enter `Authorization=Bearer arl_mcp_<your_token>` on a single line (soft-wrapping at the space inside the narrow textarea is visual only). The screenshot uses a key with dispatch access enabled (`11` tools); read-only keys list `9`.*

### 3.4 Import the Companion Skill (`arl-next-mcp`)

- **Method 1: Upload ZIP Archive (Recommended)**
  1. In ARL-Next **MCP Center → ARTEX tab**, click **Download ZIP (Direct Upload)** (`GET /api/mcp/export_artex_skill?format=zip`, contains `arl-next-mcp/SKILL.md`).
  2. In ARTEX, open **System → Skill → Upload Archive** (`系统 → Skill → 上传压缩包`) and upload `arl-next-mcp.zip`.
  3. Enable both the `arl-next` MCP and the `arl-next-mcp` skill for target Agents so `mcp__arl-next__*` tools unlock on demand.
- **Method 2: Manual Placement**
  - Copy [`mcp-server/artex-skill/SKILL.md`](../mcp-server/artex-skill/SKILL.md) (or fetch `/mcp/artex-skill/SKILL.md`) to `skills/arl-next-mcp/SKILL.md` in ARTEX.

> [!NOTE]
> If you have customized `skills/arl-next-mcp/SKILL.md` locally (for example, adding extra MCP names to the `mcps:` frontmatter line), back it up before uploading a same-named ZIP archive.

<p align="center">
  <img src="../img/artex-skill-upload.jpg" alt="ARTEX Skill page showing arl-next-mcp loaded with linked MCPs and Agent visibility" width="850">
</p>

*Note: Under **Linked MCP** (`关联 MCP`), checking only `arl-next` is recommended by default (`ScopeSentry` is used by the backend asset-sync job and does not need to be attached to Agent skills). Enable visibility for the target Agent roles (`Planner` / `Worker` / `Auto` / `Pentest`, etc.).*

### 3.5 11 Standard Tools Reference

#### Read-Only Discovery, Summary & Search (`asset:read` — 9 tools, enabled by default)

| Tool | Purpose | Key Parameters |
| :--- | :--- | :--- |
| `get_attack_surface_summary` | One-hop overview of an asset group or task: 13-dim exact counts, top fingerprints, non-standard ports/services, WIH categories, top `/24` subnets, NPoC protocols, HTTP status codes, and vuln summary (30s cache in prod) | `scope_id` or `task_id` (mutually exclusive), `top_n` (`1–50`, default `15`) |
| `list_enterprises` | Paginated list of all enterprise mapping tasks (including entities without an asset group or whose group was deleted) | `keyword`, `status`, `page`, `size` |
| `list_asset_groups` | Paginated list of asset groups, scope preview, and 13-dim exact asset counts | `keyword`, `scope_type` (`all`/`domain`/`ip`/`mixed`), `page`, `size` |
| `search_assets` | True-paginated search across **10 asset types**: `site`, `domain`, `ip`, `vuln` (PoC + Nuclei), `service`, `fileleak`, `wih`, `url`, `cert`, `npoc_service`; returns `total_matched`, `has_more`, `truncated` | `asset_type`, `scope_id`/`task_id` (mutually exclusive), `query`, `finger`, `status_code`, `port`, `service_name`, `record_type`, `page`, `limit` |
| `get_asset_profile` | Five-dimensional profile for a host/IP/URL (IPs, ports/services, fingerprints, TLS certs with `asset_cert` fallback, vulns & leaks); isolates shared CDN/WAF neighbors into `same_ip_sites` (30s cache) | `target` (required), `scope_id` (recommended for indexed slicing), `task_id` (exclusive with `scope_id`) |
| `get_enterprise_profile` | Corporate ecosystem profile with paginated category drill-down | `target` (required), `category` (`all`/`web`/`app`/`mapp`/`wechat`/`weibo`/`kapp`/`invest`), `page`, `size`, `task_id` |
| `list_tasks` | Paginated list of scan tasks and output counts (`running` / `waiting` / `done` / `stop` / `error`) | `keyword`, `status` (`all`/`active`/`running`/`waiting`/`done`/`stop`/`error`/`abnormal`), `page`, `size` |
| `get_task_status` | Real-time status, timestamps, and asset stats for a 24-char `task_id` | `task_id` (required) |
| `list_policies` | Paginated list of reusable scan policy templates | `keyword`, `page`, `size` |

#### Controlled Dispatch (`task:dispatch` — 2 tools, disabled by default)

| Tool | Purpose | Key Parameters |
| :--- | :--- | :--- |
| `create_scan_task` | Enqueue a standard scan task into the ARL scheduler queue | `name`, `target`, `policy_id` (optional), `scope_id` (optional, recommended), `force` (default `false`) |
| `stop_scan_task` | Request cancellation of a queued or running scan task | `task_id` (required) |

### 3.6 Controlled Scan Dispatch (`task:dispatch`) Guardrails

Enable write dispatch **only for authorized, human-supervised operations**. Two independent gates must both be open:

1. **Key Scope**: Assign `task:dispatch` to a dedicated MCP key in **Key Management** (keep read-only / asset-sync keys separate).
2. **Global Policy Switch**: Toggle `create_scan_task` / `stop_scan_task` on in **Security Policy** and click **Save Policy**.

Built-in safeguards:

- **Scope Boundary Validation**: Passing `scope_id` to `create_scan_task` enforces that the target belongs to that asset group's authorized range.
- **10-Minute Idempotent Deduplication**: Repeating the same target within 10 minutes returns `status: "duplicate"` along with the existing `task_id`; pass `force=true` only when an intentional re-scan is needed.

### 3.7 Token-Saving Workflow & Server Concurrency Defaults

- **Four-Step Workflow**:
  1. Check existing context first; call `get_attack_surface_summary` once per target if no overview exists (avoid duplicate calls across concurrent workers).
  2. Filter directly with `search_assets` structured parameters and read **`total_matched`** (not per-page `total`) for dataset size.
  3. Call `get_asset_profile` only on the Top 3–8 high-value targets; always pass `scope_id` when known, and do not confuse `same_ip_sites` CDN neighbors with the target's own web apps.
  4. Start enterprise inventory with `list_enterprises`, then drill down with `get_enterprise_profile`.
- **Protocol & Production Concurrency Defaults**:
  - Supports `Transfer-Encoding: chunked` (up to 16 MiB), `params: null` / `arguments: null`, stateful `Mcp-Session-Id` sessions (`1800s` idle TTL), and stateless single-shot requests without a session header.
  - Server limits: `MAX_SESSIONS = 256`, `MAX_PENDING_RPC = 64`, `MAX_SESSION_RPC = 16`, async audit queue `256`. Production compose defaults inject a `24`-thread worker pool (`ARL_MCP_THREAD_WORKERS`, range `8–64`), MongoDB pool `64` (`ARL_MONGO_MAX_POOL_SIZE`), `5s` policy cache, and `30s` summary/profile cache.

---

## 4. Feature 2: ARTEX Asset Sync (Two Paths)

### 4.1 Path Comparison

| Aspect | Path 1: Native `/mcp/scopesentry` (Recommended) | Path 2: Agent `search_assets` + `insert_assets` |
| :--- | :--- | :--- |
| **LLM Token Cost** | **0 Token** (pulled by ARTEX Go backend) | Consumes Agent context & reasoning tokens |
| **ARTEX Entry** | `Function → Asset Sync → ScopeSentry` (`功能 → 资产同步 → ScopeSentry`) | Agent chat / workflow using `arl-next` MCP |
| **Endpoint URL** | `https://arl.example.com:5173/mcp/scopesentry` | `https://arl.example.com:5173/mcp` |
| **Granularity** | Bulk sync by **Asset Group (Project)** or **Scan Task** | Arbitrary structured filters |
| **Covered Asset Types** | Subdomains (auto-derives IPs), HTTP sites (fingerprints/title/status/favicon), deduplicated non-HTTP services, linked corporate apps (project mode only) | 6 ARTEX enums: `root_domain`, `subdomain`, `ip`, `app`, `service`, `endpoint` (can include `fileleak`/`url`) |
| **Scale Boundary** | Low-memory offset slicing on ARL server; ARTEX caps at **5,000 items/type** & **10 min** total timeout | Bounded by page limit and Agent context window |

### 4.2 Path 1: Native `/mcp/scopesentry` Sync (Recommended)

1. Copy the **ScopeSentry-compatible sync URL** from ARL-Next **MCP Center → ARTEX tab**:
   ```text
   https://arl.example.com:5173/mcp/scopesentry
   ```
2. Prepare a read-only key holding `asset:read` (for large asset groups, enable and save the `300/min` preset in **Security Policy** first).
3. In stock ARTEX, open **Function → Asset Sync → ScopeSentry** (`功能 → 资产同步 → ScopeSentry`):
   - On first visit (status `Not created` / `未创建`), click **Create Data Source** (`创建数据源`).
   - Enter the `/mcp/scopesentry` URL in **MCP URL**.
   - In **API Key** (placeholder typically `ssk_...`), paste the **raw `arl_mcp_...` value without a `Bearer ` prefix** (ARTEX automatically stores it as an `X-API-Key` header).
   - Click **Save & Enable** (`保存并启用`).
4. **Required for self-signed TLS / private IPs**:
   - Because `insecure` defaults to `false`, the initial health probe fails and shows red **`Unreachable` (`不可达`)** — this is expected.
   - Go to **System → MCP**, open the **`ScopeSentry`** card, check **Skip TLS verification**, and save.
   - **Do not** grant Agent visibility to `ScopeSentry`; the Go backend invokes it directly, and leaving visibility off keeps Agent tool lists clean.
5. Return to **Asset Sync → ScopeSentry** and click **Refresh**. Once status turns green **`Connected` (`4 tools discovered`)**, pick **Project mode** (maps to ARL asset groups; by default creates companies and writes asset scopes, then recalculates attribution) or **Task mode** (maps to ARL scan tasks) and start syncing.

<p align="center">
  <img src="../img/artex-scopesentry-sync.jpg" alt="ARTEX ScopeSentry asset sync connected (4 tools discovered)" width="850">
</p>

### 4.3 ScopeSentry Compatibility Tools & Policy Coupling

`/mcp/scopesentry` runs with an isolated session flavor (`flavor="scopesentry"`), separated from standard `/mcp` (reusing a `Mcp-Session-Id` across endpoints on `POST` returns `404`), while sharing `asset:read`, rate limits, global tool switches, and audit logging:

| Compatibility Tool | Mapped ARL-Next Data | Coupled Global Policy Switch |
| :--- | :--- | :--- |
| `list_projects_data` | `asset_scope` asset groups (`AssetCount = site + domain + service`) | `list_asset_groups` |
| `get_project` | Name and newline-separated target range for a 24-char `scope_id` | `list_asset_groups` |
| `list_tasks` | `task` scan tasks (`done=100`, `waiting/error/stop=0`, others `50`) | `list_tasks` |
| `list_assets` | Paginated slicing (`pageSize` `1–500`) across `subdomain`, `asset` (HTTP sites + deduplicated unified non-HTTP `service`, without duplicating `npoc_service`), and `app` (`app`/`mapp`/`wechat`/`kapp`) | `search_assets` |

- **Audit logs**: All calls (including `429` rejections) appear in **Call Monitoring** with a `scopesentry:` prefix (e.g., `scopesentry:list_assets`) and deep links back to the asset group or task.
- **Filter note**: The tool-name dropdown in **Call Monitoring** currently lists only the 11 standard tools; leave the filter blank to view `scopesentry:*` rows.

### 4.4 Known Limits & Edge Cases

1. **ARTEX 5,000-item per-type cap**: Although ARL-Next uses `count_documents` + `skip/limit` slicing for low-memory pagination on large groups, stock ARTEX `0.3.15` enforces `syncMaxPerType = 5000` (truncates with a warning above 5,000 per target/type), a **10-minute** overall sync timeout, and a **120-second** per-request HTTP timeout. Split oversized asset groups or use Path 2 for filtered enrichment.
2. **`app` dimension behavior**: Linked corporate apps (mobile apps, WeChat mini-programs, official accounts, quick apps) are returned **only in Project mode** (empty in Task mode). In addition, ARTEX `0.3.15` calls `UpsertApp` without `CompanyID`, so link imported apps to companies manually if needed.
3. **Automatic IP derivation**: Syncing `subdomain` automatically inserts resolved IPs into ARTEX IP assets (`ip` counter).
4. **Short-page early termination**: ARTEX stops paginating whenever `len(list) < pageSize` (default `100`). If malformed rows inside a page are dropped by formatters, pagination for that type may stop early.
5. **Cross-page duplicate task names**: ARL-Next appends `[24-char ID]` to disambiguate duplicate task names **within the same 50-item page**. If identical task names span different pages, lookup by name resolves to the most recently created task (sorted by `_id` descending).

### 4.5 Path 2: Selective Enrichment via `insert_assets`

When directing an Agent to write selected records (such as `fileleak` / `url` endpoints or specific fingerprinted sites) into ARTEX, use **only the 6 supported enums**: `root_domain`, `subdomain`, `ip`, `app`, `service`, `endpoint` (never invent `domain`, `web_service`, or `other_service`).

Verified against **ARTEX `0.3.15` (`agent/tools_insert.go`)**:

| ARL-Next Source | ARTEX `type` | Accepted Payload Fields | Key Constraints |
| :--- | :--- | :--- | :--- |
| Root / ICP domain | `root_domain` | `domain`, `icp` | Root domain only (e.g., `example.com`) |
| `domain` (subdomain) | `subdomain` | `domain`, `record_type`, `record_value`, `icp` | FQDN only; **`ip` is not persisted** on subdomain records |
| `ip` | `ip` | `ip`, `bound_domains`, `open_ports` | IPv4/IPv6 address |
| `site` (HTTP site) | `service` | `url` (`http(s)://`), `page_title`, `status_code`, `content_length`, `technologies`, `favicon_mmh3`, `ip` (or `service_ip`) | Non-empty `url` classifies the record as `service:http` |
| `service` / `npoc_service` (non-HTTP) | `service` | `service_name`, `port` (int), `ip` or `domain` | **Never pass `url`** (e.g., `ssh://x:22` is misclassified as `service:http`); **no `host` / `banner` fields** |
| `fileleak` / `url` | `endpoint` | `url`, `method`, `params`, `service_ip` | **`method` is required** (use `"GET"` if unknown); **no `status_code` field** |
| Corporate app / mini-program | `app` | **`app_name`** (required), `bundle_id`, `category`, `description`, `app_icp`, `company_id` | Pass `company_id` explicitly when associating with a company |

> [!NOTE]
> **Field mismatches in bundled `v1.5.4` `SKILL.md`**: Section 4 of `mcp-server/artex-skill/SKILL.md` currently lists `name`/`platform` for `app`, `host`/`banner` for non-HTTP `service`, optional `ip` for `subdomain`, and `status_code` for `endpoint`. Against ARTEX `0.3.15`, unknown keys are ignored during JSON decoding and `app` fails validation without `app_name`. Follow the verified table above when writing custom prompts or enrichment workflows.

---

## 5. Verification & Troubleshooting

### End-to-End `curl` Checks

Run from the ARTEX host (remove `-k` when using a CA-signed certificate):

```bash
# 1. Unauthenticated health probe
curl -sk https://arl.example.com:5173/mcp/health

# 2. Standard MCP Streamable HTTP handshake (note Mcp-Session-Id in response headers)
curl -sk -i -X POST https://arl.example.com:5173/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer arl_mcp_<your_token>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}'

# 3. ScopeSentry sync endpoint handshake (X-API-Key, raw key without Bearer prefix)
curl -sk -i -X POST https://arl.example.com:5173/mcp/scopesentry \
  -H "Content-Type: application/json" \
  -H "X-API-Key: arl_mcp_<your_token>" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{}}}'

# 4. Close session explicitly (idempotent 204)
curl -sk -i -X DELETE https://arl.example.com:5173/mcp \
  -H "Authorization: Bearer arl_mcp_<your_token>" \
  -H "Mcp-Session-Id: <session_id>"
```

### Status Codes & Common Issues

| Code / Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| **`400`** | Non-`notifications/<event>` JSON-RPC payload lacks `id` or passes `id: null`; invalid `asset_type` or `task_id` | Ensure valid JSON-RPC 2.0 request IDs; use only the 10 supported `asset_type` values |
| **`401`** | Missing/expired/revoked key, malformed header, or **unauthenticated** `GET /mcp` | Verify `Authorization=Bearer arl_mcp_...` (standard MCP) or raw `arl_mcp_...` (ScopeSentry) |
| **`403` / `denied`** | Key lacks `asset:read` or `task:dispatch`, or the tool is disabled in **Security Policy** | Check scopes in **Key Management** and switches in **Security Policy** (including coupled `list_asset_groups`/`list_tasks`/`search_assets`) |
| **`404`** | Session idle past `1800s` TTL, or `POST` reused `Mcp-Session-Id` across `/mcp` and `/mcp/scopesentry` | Reconnect to obtain a fresh session ID for the target endpoint |
| **`405`** | **Authenticated** `GET` sent to `/mcp` or `/mcp/scopesentry` | Streamable HTTP accepts only `POST` and `DELETE` (`Allow: POST, DELETE`); use `/mcp/sse` for legacy SSE |
| **`429`** | Per-key per-minute quota (`rate_limit_per_min`) or in-flight RPC cap (`64` global / `16` per session) reached | Apply and save the `300/min` preset, or assign separate keys to parallel workloads |
| **`502`** | `arl-mcp-prod` was recreated independently while Nginx cached the old container IP | Run `docker exec arl-frontend-prod nginx -s reload` on the ARL-Next host (full upgrade scripts restart Nginx automatically) |
| **TLS error / initial `Unreachable`** | Private IP or default self-signed HTTPS certificate | Enable `Skip TLS verification` on `arl-next` (or on `ScopeSentry` under `System → MCP`, then click `Refresh`); for Stdio configure `ARL_CA_BUNDLE` |
| **`status: "duplicate"` on task dispatch** | `create_scan_task` matched the 10-minute same-target deduplication window | Reuse the returned `task_id`, or explicitly pass `force=true` to re-scan |

---

## 6. Related Documentation

- [MCP Server Configuration Guide (`mcp-server/README_en.md`)](../mcp-server/README_en.md) (includes Cursor, Claude Desktop, Claude Code, and Windsurf)
- [MCP Pentest Prompt Cases (`docs/MCP_PENTEST_TEST_CASES_en.md`)](./MCP_PENTEST_TEST_CASES_en.md)
- [API Calling Guide (`docs/API_GUIDE_en.md`)](./API_GUIDE_en.md)
- [ARL-Next 5-Minute Quickstart (`docs/QUICKSTART_en.md`)](./QUICKSTART_en.md)
