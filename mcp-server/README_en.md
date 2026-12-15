<div align="center">
  <p>
    <b>English</b> |
    <a href="./README.md"><b>简体中文</b></a>
  </p>
</div>

# ARL-Next MCP Server (v2.1)

> **Bring Attack Surface Reconnaissance & Asset Intelligence to AI Agents**<br>
> Supports Model Context Protocol **Streamable HTTP (`2025-06-18`)**, **Legacy SSE (`2024-11-05`)**, and **Local Stdio** transports, compatible with **ARTEX, Cursor, Claude Desktop, Claude Code, Antigravity, and Windsurf**.

<p align="center">
  <a href="#artex"><b>🎯 ARTEX Integration</b></a> •
  <a href="#cursor"><b>⚡ Cursor Integration</b></a> •
  <a href="#claude-desktop"><b>🖥️ Claude Desktop</b></a> •
  <a href="#claude-code"><b>💻 Claude Code CLI</b></a> •
  <a href="#antigravity-windsurf"><b>🚀 Antigravity / Windsurf</b></a> •
  <a href="#tools"><b>🧩 Capabilities & Prompts</b></a> •
  <a href="../docs/MCP_PENTEST_TEST_CASES_en.md"><b>🎯 Pentest Prompt Library</b></a> •
  <a href="#faq"><b>🚨 Troubleshooting</b></a> •
  <a href="#architecture"><b>⚙️ Architecture & Internals</b></a>
</p>

---

## ⚡ Quick Start (Choose by Your Client)

> [!TIP]
> **💡 Recommended Practice**: Log in to the ARL-Next Web Console and open **「MCP Center」** in the left sidebar (or click **「MCP」** in the top navigation bar) to issue least-privilege scoped MCP keys (`asset:read` read-only intelligence vs. `task:dispatch` task scheduling), configure per-tool switches and rate quotas, inspect invocation audit logs, and copy or export ready-to-use client configurations with one click. For manual configuration, copy the snippet matching your client below:

<p align="center">
  <img src="../img/mcp-center.png" alt="MCP Service Governance Center" width="850">
</p>

### <span id="artex"></span>1. ARTEX (Autonomous Penetration Testing Agent)

> 📘 Full step-by-step walkthrough (multi-transport tips, skill ZIP import, `/mcp/scopesentry` initial setup & self-signed TLS flow, `5,000`-item cap, verified `insert_assets` fields, and `curl` checks): [**Integrating ARTEX with ARL-Next (`docs/ARTEX_MCP_GUIDE_en.md`)**](../docs/ARTEX_MCP_GUIDE_en.md)

Open **System → MCP → Add MCP** in the ARTEX console. All three ARTEX transports are supported (Streamable HTTP is recommended):

- **Option A: Streamable HTTP (Recommended)**
  - **Name (`name`)**: `arl-next` (matches `mcps: arl-next` in the companion skill for automatic deferred-tool unlocking)
  - **Transport (`transport`)**: `http`
  - **Remote URL (`url`)**: `https://arl.example.com:5173/mcp`
  - **Headers / Env (`env`)**: `Authorization=Bearer <Key issued in ARL MCP Center>` (`Token=<Key>` and `X-API-Key=<Key>` are also accepted)
  - **Skip TLS Verification (`insecure`)**: Check this option when connecting to a private IP or self-signed TLS deployment
- **Option B: Legacy SSE**
  - **Transport (`transport`)**: `sse`
  - **Remote URL (`url`)**: `https://arl.example.com:5173/mcp/sse`
  - Use the same header and self-signed TLS settings as above
- **Option C: Local Stdio**
  - Export `arl_mcp.py` from ARL-Next **「MCP Center」**
  - **Transport (`transport`)**: `stdio`
  - **Command (`command`)**: `python3`
  - **Args (`args`)**: `/absolute/path/to/arl_mcp.py` (avoid inline `-c "..."` strings because ARTEX splits `args` by whitespace)
  - **Env (`env`)**: `ARL_HOST=https://192.0.2.100:5173`, `ARL_TOKEN=<Key>`, `ARL_CA_BUNDLE=/absolute/path/to/arl.crt` (or `ARL_TLS_VERIFY=false` for temporary self-signed testing)
- **Import Companion ARTEX Skill (Recommended)**:
  - Open **「MCP Center」 → ARTEX tab** and click **Download ZIP (Direct Upload)** (or call `GET /api/mcp/export_artex_skill?format=zip`), then upload `arl-next-mcp.zip` in ARTEX **System → Skills → Upload**; alternatively place [`artex-skill/SKILL.md`](./artex-skill/SKILL.md) at `skills/arl-next-mcp/SKILL.md`.
  - Grant the target Agent visibility to `arl-next` MCP and the `arl-next-mcp` skill so ARTEX automatically unlocks `mcp__arl-next__*` tools on demand.
- **ARTEX Asset Sync Compatibility (Optional, 0 LLM Token Bulk Sync)**:
  - ARL-Next exposes a dedicated read-only ScopeSentry-compatible endpoint at `https://arl.example.com:5173/mcp/scopesentry` (`list_projects_data`, `get_project`, `list_tasks`, `list_assets`), isolated from the standard `/mcp` 11-tool surface.
  - In stock ARTEX **Asset Sync → ScopeSentry**, enter that URL and a read-only ARL MCP key (`arl_mcp_...`); for IP or self-signed HTTPS, check **Skip TLS verification** on the `ScopeSentry` entry in ARTEX **System → MCP**. You can then bulk-sync asset groups (projects) or scan tasks including subdomains/IPs, HTTP sites (with fingerprints/titles/status/favicon), non-HTTP services, and linked enterprise apps.

---

### <span id="cursor"></span>2. Cursor

- **Configuration File Path**: Project root `.cursor/mcp.json` or Global Settings (Features ➔ MCP Servers)
- **Preferred Mode: Remote Direct (Streamable HTTP / SSE)** *(For domain deployments with valid TLS certificates; use `/mcp` for Streamable HTTP clients or `/mcp/sse` for legacy SSE clients)*:
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "url": "https://arl.example.com:5173/mcp",
        "headers": {
          "Authorization": "Bearer <Token copied from ARL Web Console>"
        }
      }
    }
  }
  ```
  *(Note: For legacy SSE-only clients, set `url` to `https://arl.example.com:5173/mcp/sse`. If your client does not support custom headers, prefer a least-privilege dedicated MCP key with `?token=<MCP_Key>`; headers remain recommended to avoid exposing credentials in gateway logs)*
- **Alternative Mode: Private IP / Self-Signed TLS (Stdio Bridge)** *(Copy server `certs/arl.crt` locally and set `ARL_CA_BUNDLE` to keep chain verification while avoiding Node.js TLS rejection)*:
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "command": "python3",
        "args": ["/absolute/path/to/ARL-Next/mcp-server/server.py"],
        "env": {
          "ARL_HOST": "https://192.0.2.100:5173",
          "ARL_TOKEN": "<Token copied from ARL Web Console>",
          "ARL_CA_BUNDLE": "/absolute/path/to/arl.crt"
        }
      }
    }
  }
  ```

---

### <span id="claude-desktop"></span>3. Claude Desktop

- **Configuration File Path**:
  - **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
  - **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`
- **Preferred Mode: Remote Direct (SSE)**:
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "url": "https://arl.example.com:5173/mcp/sse",
        "headers": {
          "Authorization": "Bearer <Token copied from ARL Web Console>"
        }
      }
    }
  }
  ```
- **Alternative Mode: Private IP / Self-Signed TLS (Stdio Bridge)**:
  ```json
  {
    "mcpServers": {
      "arl-next": {
        "command": "python3",
        "args": ["/absolute/path/to/ARL-Next/mcp-server/server.py"],
        "env": {
          "ARL_HOST": "https://192.0.2.100:5173",
          "ARL_TOKEN": "<Token copied from ARL Web Console>",
          "ARL_CA_BUNDLE": "/absolute/path/to/arl.crt"
        }
      }
    }
  }
  ```

---

### <span id="claude-code"></span>4. Claude Code CLI

Register globally with a single CLI command without creating virtual environments or installing third-party dependencies (choose Streamable HTTP or local Stdio):

```bash
# Option 1: Remote Streamable HTTP
claude mcp add -s user --transport http arl-next \
  "https://arl.example.com:5173/mcp" \
  --header "Authorization: Bearer <Token copied from ARL Web Console MCP Center>"

# Option 2: Local Stdio Script
claude mcp add -s user arl-next \
  python3 "$(pwd)/mcp-server/server.py" \
  --env ARL_HOST="https://arl.example.com:5173" \
  --env ARL_TOKEN="<Token copied from ARL Web Console MCP Center>"
```

---

### <span id="antigravity-windsurf"></span>5. Antigravity / Windsurf

- **Configuration File Path**:
  - **Windsurf**: `~/.codeium/windsurf/mcp_config.json`
  - **Antigravity**: Workspace `.gemini/antigravity-cli/mcp/` or Global Settings
- **Configuration Content**: Identical to Cursor; paste the snippet into your client's `mcpServers` node.

---

## <span id="tools"></span>🧩 Core Capabilities & Agent Interactions

ARL-Next MCP registers 11 standardized tools: 9 read-only intelligence, overview, and discovery tools enabled by default and 2 guarded task dispatch tools:

### 1. Tool Matrix

| Tool Name | Core Purpose | Default Access | Typical Application |
| :--- | :--- | :--- | :--- |
| `get_asset_profile` | 5-Dimensional Asset Profile | **Read-Only (Open)** | Query ports, services, Web fingerprints, TLS certs (with `asset_cert` fallback), vulnerabilities, and file leaks; supports optional `scope_id` (`asset_*` index slicing) and 30s caching, and isolates shared CDN/WAF sibling hosts into `same_ip_sites` for hostname queries |
| `get_attack_surface_summary` | One-Shot Attack Surface Overview | **Read-Only (Open)** | Retrieve 13-dim exact counts, top fingerprints (`stat_finger`), top non-web ports & services, high-value WIH categories, top C-segments (`cip`), NPoC protocols, and vulnerability highlights for a `scope_id`, multiple `scope_ids`, organization `group_id` (including `unassigned`), or `task_id` |
| `get_enterprise_profile` | Enterprise Ecosystem Profile | **Read-Only (Open)** | Query corporate structure, ICP domains, mobile apps, mini programs, quick apps, official accounts, Weibo, and investments |
| `list_enterprises` | Paginated Enterprise Discovery | **Read-Only (Open)** | List all enterprise reconnaissance tasks (`icp_task`, including enterprises without asset groups) with `task_id`, status, and linked scope info |
| `search_assets` | 10-Type Paginated Filtered Search | **Read-Only (Open)** | Search `site`/`domain`/`ip`/`vuln` (PoC + Nuclei)/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service` with mutually exclusive `task_id`/`scope_id`/`scope_ids`/`group_id` scoping plus `finger`/`status_code`/`port`/`service_name`/`record_type`/`page` filters and exact `total_matched` count |
| `get_task_status` | Single Task Status Tracking | **Read-Only (Open)** | Inspect execution status, timestamps, and asset metric summaries of a 24-character task ID |
| `list_tasks` | Paginated Task Discovery | **Read-Only (Open)** | Filter scan tasks by keyword and status to obtain `task_id` values and output summaries |
| `list_asset_groups` | Paginated Asset Group Discovery | **Read-Only (Open)** | Enumerate asset group `scope_id` values, scope previews, and exact 13-dimension asset counts (`all`/`domain`/`ip`/`mixed`) |
| `list_policies` | Scan Policy Discovery | **Read-Only (Open)** | List scan policy `policy_id` values, default flag, and capability summaries before dispatching scans |
| `create_scan_task` | Submit Scan Task | **Guarded (Requires Auth)** | Enqueue a regular ARL reconnaissance scan task (supports optional `scope_id` scope-boundary validation and 10-minute target idempotency deduplication) |
| `stop_scan_task` | Cancel Scan Task | **Guarded (Requires Auth)** | Request cancellation of a queued or in-progress scan task |

### 2. Typical Agent Prompts & Interactions

Once connected, interact with your AI Agent using natural language (see [`docs/MCP_PENTEST_TEST_CASES_en.md`](../docs/MCP_PENTEST_TEST_CASES_en.md) for the complete penetration testing prompt library and multi-step workflows):

- **Scenario 1: Single Target Attack Surface Drill-Down**
  > **💬 Prompt**: "Analyze the network exposure and known vulnerabilities of `target.example.com`."<br>
  > **🤖 Agent Action**: Invokes `get_asset_profile(target="target.example.com")` to gather open ports, tech fingerprints, SSL certificates, and CVE findings in a single request, presenting a structured security summary.
- **Scenario 2: Enterprise Ecosystem Reconnaissance & ASM Correlation**
  > **💬 Prompt**: "Find out what mobile apps and mini programs Xiaomi operates, and list its primary ICP domains."<br>
  > **🤖 Agent Action**: Invokes `get_enterprise_profile(target="Xiaomi")` to retrieve an overview profile and top asset samples, drills down with `get_enterprise_profile(target="Xiaomi", category="app")` as needed, and evaluates exposure risks via `get_asset_profile` on core domains.
- **Scenario 3: Component & Tech Stack Reconnaissance**
  > **💬 Prompt**: "Search our database for all site assets running Spring Boot or Nginx."<br>
  > **🤖 Agent Action**: Invokes `search_assets(query="Spring Boot", asset_type="site")` and returns matching endpoints, IP mappings, and associated scan jobs.
- **Scenario 4: Controlled Task Dispatch & Status Monitoring**
  > **💬 Prompt**: "Launch a reconnaissance task against IP `192.0.2.1` and summarize the results when done."<br>
  > **🤖 Agent Action**: Invokes `create_scan_task(target="192.0.2.1")`, monitors progress via `get_task_status(task_id="...")`, and notifies upon completion.

---

## <span id="faq"></span>🚨 Troubleshooting & Self-Healing FAQ

### Q1: Client fails with `DEPTH_ZERO_SELF_SIGNED_CERT` or `UNABLE_TO_VERIFY_LEAF_SIGNATURE`
- **🔴 Symptom**: Cursor or Claude Desktop rejects connection with an untrusted certificate error.
- **🔍 Root Cause**: Cursor and Claude Desktop run on Electron / Node.js, which strictly validates TLS certificates against trusted system CAs and rejects private LAN IPs or self-signed certs.
- **⚡ Solution (Recommended)**:
  1. **Preferred**: Switch to the **「Local Stdio Bridge」** configuration. Same-host loopback deployments auto-discover local `certs/arl.crt`; for remote self-signed IP deployments, copy the server certificate to the client and set `ARL_CA_BUNDLE` (keeps chain verification while skipping hostname checks for missing IP SANs).
  2. **If persisting with Remote SSE**: Import the server's CA certificate (`certs/arl.crt`) into your operating system's trusted root certification authorities (macOS Keychain set to "Always Trust" / Windows Certificate Manager). (Note: Adding `NODE_TLS_REJECT_UNAUTHORIZED` in `mcp.json` has no effect as SSE transport does not spawn subprocesses).

### Q2: Requests return `401 Unauthorized` or `Invalid or expired token`
- **🔴 Symptom**: Tool calls fail with authentication errors.
- **🔍 Root Cause**: Missing Authorization header, or an administrator clicked "Refresh Token" in the Web Console, immediately revoking previous credentials.
- **⚡ Solution**: Open **「MCP Center」** from the ARL-Next left sidebar (or click **「MCP」** in the top navigation bar), issue or copy an active key, and update your client configuration.

### Q3: Task dispatch returns `Task dispatching is disabled on this MCP server`
- **🔴 Symptom**: Calling `create_scan_task` or `stop_scan_task` is rejected.
- **🔍 Root Cause**: Security safeguard. ARL-Next MCP defaults to read-only mode to prevent agents from unintentionally flooding the scan queue.
- **⚡ Fix**: Enable the tool in the MCP Governance Center and grant the key `task:dispatch`. Discovery and execution use saved switches immediately; `ARL_MCP_ENABLE_DISPATCH` provides a default only when no corresponding switch is saved.

### Q4: Remote SSE connection frequently disconnects or returns `504 Gateway Timeout`
- **🔴 Symptom**: Connection terminates unexpectedly after several minutes, or streaming requests time out.
- **🔍 Root Cause**: An external upstream proxy (e.g., custom SLB, WAF, or outer Nginx) has response buffering enabled or short timeout thresholds.
- **⚡ Solution**: Ensure outer reverse proxies specify `proxy_read_timeout 86400s; proxy_buffering off;`. ARL-Next's built-in Nginx container includes these streaming optimizations by default.

---

## <span id="architecture"></span><details><summary><b>⚙️ Architecture & Technical Reference (Click to expand)</b></summary>

### 1. Dedicated Asynchronous Microservice for Stream Isolation
ARL-Next's primary Web API runs on Gunicorn's multi-process worker model (16 worker threads). Direct persistent SSE streams would quickly starve the Web thread pool. To resolve this, ARL-Next isolates MCP streaming inside a dedicated `arl-mcp` microservice container (powered by Python 3.13 `asyncio`), consuming only ~60MB of RAM and ensuring fast handshakes without impacting the Web UI.

### 2. Context-Efficient Recursive Pruning
To prevent token waste in agent contexts, both the MCP server and client scripts implement recursive JSON pruning:
- Strips all `null` values, empty arrays `[]`, and empty objects `{}`.
- Excludes redundant HTTP headers and verbose debugging metadata.
- Flattens port and vulnerability indicators so critical security signals are never truncated.

### 3. Local Script TLS Certificate Policy

| Deployment Scenario | `ARL_HOST` Value | Verification Behavior |
| :--- | :--- | :--- |
| **Client on the same host** | `https://127.0.0.1:5173` | **None needed.** Automatically trusts local `certs/arl.crt` |
| **Trusted public certificate** | `https://arl.example.com` | **None needed.** Full certificate chain and hostname verification |
| **Remote self-signed (IP access)** | `https://<server-ip>:5173` | Copy server certificate to client and set `ARL_CA_BUNDLE=/abs/path/arl.crt` |

- Under remote self-signed scenarios where the certificate lacks SAN extensions for the IP, the script verifies the certificate chain and automatically skips hostname matching (printing a notice to stderr). To enforce strict hostname checks, set `ARL_STRICT_HOSTNAME=true`.
- For temporary testing only, `ARL_TLS_VERIFY=false` disables all TLS verification (a warning will be printed to stderr).

</details>
