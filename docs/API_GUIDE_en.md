<div align="center">
  <p>
    <b>English</b> |
    <a href="./API_GUIDE.md"><b>简体中文</b></a>
  </p>
</div>

# ARL-Next REST API Calling Guide & Integration Conventions

> This guide outlines basic API specifications, authentication methods, legacy HTTP verb conventions, task state lifecycle rules, and data namespace architectures for automated scripts, CI/CD pipelines, and Security Orchestration, Automation, and Response (SOAR) workflows.<br>
> For full OpenAPI / Swagger schemas and interactive debugging, visit `https://<your-arl-host>:5173/api/doc` on your running deployment.

---

## 1. Core Conventions & Gateway Routing

- **Base Path**: All backend API endpoints are prefixed with `/api`.
- **Protocol & Gateway Port**: In production environments, all requests are routed through the frontend Nginx reverse proxy at `https://<your-arl-host>:5173/api/...`.
- **Payload Schema**: All endpoints return JSON objects. Top-level responses include business status code `code` and descriptive `message`:
  ```json
  {
    "code": 200,
    "message": "success",
    "data": { ... }
  }
  ```
  > [!IMPORTANT]
  > Clients **must not rely solely on HTTP 200 status codes** to infer business success; always inspect `code === 200` (or appropriate success codes) in the response payload.

---

## 2. Authentication & Security Policy

- **Header Authentication (Required)**: Pass the token in the HTTP header when authentication is enabled:
  ```http
  Token: <your-token>
  ```
- **No account credentials in URLs**: `?token=` is no longer accepted on `/api/*` REST endpoints so full account credentials stay out of gateway and proxy logs (`/mcp/sse` should only use a dedicated scoped MCP key when query auth is unavoidable, preferring headers). Authentication decorators return HTTP 401 with JSON `code: 401`; continue checking JSON `code` for other legacy business errors.
- **Sessions and migration**: Login/refresh tokens use cryptographic randomness and expire after 24 hours. Legacy sessions receive a one-time 24-hour grace period; restarts do not extend it. Successful legacy-password login upgrades MD5 to scrypt. Existing passwords are preserved; new/reset passwords require 12–1024 characters and no longer use a fixed initial value. Long-running integrations may use a separately configured, full-privilege `API_KEY` (MCP: `ARL_TOKEN`), with an appropriate rotation policy.
- **Login limits**: MongoDB atomic counters allow 10 attempts per account per five minutes (account counter cleared on success) and 60 per backend peer address per minute. The production gateway separately limits each actual client IP to five per minute with a burst of five. Excess attempts return HTTP 429; backend responses include `Retry-After`.
- **Screenshots and downloads**: Screenshots require Header authentication; the frontend displays authenticated Blobs and releases their URLs. Nuclei exports use authenticated downloads. For large backups, call authenticated `POST /api/backup/download_ticket` with `{"filename":"arl_backup_....tar.gz"}`, then download using `GET /api/backup/download/<filename>?ticket=<ticket>`. Tickets expire after 60 seconds, are scoped to one file, are consumed atomically once, and are revoked by logout/session rotation/API Key rotation. They cannot authenticate other APIs. Request a new ticket after an interrupted download.
- **Updater**: Control operations require POST (64KB body cap) with `X-Update-Token` or a JSON token. Authenticated `POST /api/system_config/request_update_token` issues a five-minute control token; pass `{"purpose":"status"}` to obtain a separate status token (stored in a bounded multi-slot list so concurrent status checks do not overwrite one another) for querying gateway auth status (`GET /update_stream/auth_status`) and registry source status (`GET /update_stream/source_status`, returning `registry_source`, `image_registry`, `image_tag`, `is_pinned_tag`, and `update_in_progress`). Controlled switching between official registries uses `POST /update_stream/set_source` with `{"source":"aliyun"|"dockerhub"}` and returns HTTP 409 if an update or host deployment is in progress or `.env` configures a custom private registry. Triggering an update (`POST /update_stream/trigger`) likewise returns HTTP 409 (`error_code`: `pinned_tag`, `update_in_progress`, or `deploy_in_progress`) when `ARL_IMAGE_TAG` is pinned to a non-`latest` tag, an online update is running, or a host `start-prod.sh` deployment lock is active; on success it returns `log_token` for `X-Update-Read-Token` when polling `/update_stream/log`. Log-only tokens last one hour and survive backend restarts; their digest is stored on the host at `/var/lib/arl-updater/read_token.json` (0600). A new update revokes the previous log token. Anonymous logs and wildcard CORS are disabled.
- **Security Red Line**: Never commit real API tokens to public version control, GitHub issues, publicly shared debug logs, or terminal command histories.
- **Unauthenticated Environments**: If authentication is explicitly disabled in the system configuration for air-gapped or testing environments, token verification is bypassed. Always ensure platform authentication and gateway access controls are enforced on exposed networks.

### Remediation and acceptance scope

| Issue | Remediation | Regression coverage |
| :--- | :--- | :--- |
| Backup extraction | Fixed component manifest and SHA256 checks; reject links, special files and duplicates; stage all components and validate dedicated data directories before database restore | Traversal, sibling-directory writes, existing symlinks and corrupt hashes rejected; valid archives restored |
| Favicon SSRF | Validate HTTP(S), domains and every resolved IP; pin the connection to a checked address with Host/SNI preserved; disable redirects and cap responses at 2MB | Forbidden targets never contacted; direct and proxied requests use literal checked IPs |
| Credential TLS | Verify certificates by default; explicit self-signed scan support uses a separate connection pool | Untrusted certificates receive no API credentials, including after an insecure scan |
| Anonymous screenshots | Header authentication and private/no-store responses | Anonymous denial and authenticated display/preview |
| Download credentials in URLs | Header downloads or short-lived, single-use scoped tickets | Expiry, replay, wrong-file and session-revocation rejection |
| IP blacklist bypass | Compare complete ranges/networks; fail closed on invalid policy/targets | Any overlap blocks scanning |
| CSV formulas | Escape formula prefixes in cells and headers | Includes whitespace, tab and newline prefixes |
| Login baseline | Random initial passwords, scrypt, throttling, expiry and revocation | Legacy hash upgrade and preservation of existing accounts |
| Updater logs | Scoped read-only tokens and expiring control/status tokens | Anonymous denial, backend-independent log polling, status tokens cannot trigger updates |
| MCP code generation | Validate server origins and serialize credentials as string literals | Host injection rejected; special-character keys remain data |

Upgrade the backend, frontend gateway and host updater together. Migrate `?token=` callers to headers. Historical archives containing links or nonstandard components must be normalized before restore. Archives can contain executable Python PoCs, so restore only trusted backups; SHA256 provides integrity checking. Private third-party APIs should use a mounted CA via `REQUESTS_CA_BUNDLE`, not disabled TLS verification. The SSRF change covers favicon fetching; browser/PoC execution still requires network isolation from management and cloud metadata services. Rolling back reopens these vulnerabilities.

For isolated regression checks, install the backend dependencies plus `pytest` and `mongomock`, then run `python backend/test/run_security_regressions.py`. The suites use a MongoDB substitute, temporary files and loopback HTTP/TLS servers, without real scanning or deployment. Run frontend file-authentication tests from `frontend/` with `node --test test/authenticatedFiles.test.js`.

---

## 3. Task Management & Lifecycle State Constraints

> [!WARNING]
> Due to backward compatibility, certain task endpoints retain specific HTTP method bindings and prerequisite lifecycle state checks. Strictly follow these conventions instead of guessing generic RESTful patterns.

### Core Task Operations Reference

| Operation | HTTP Method & Path | Parameters / Request Payload | Prerequisites & Constraints |
| :--- | :--- | :--- | :--- |
| **List Tasks** | `GET /api/task/` | Query params: `target`, `status`, `asset_yield`, `asset_types`, `statistic.*`, `page`, `size`; optionally `include_statistics=1` | Returns paginated task records; supports asset output filtering (`has_asset` / `no_asset`), OR asset-type selection, and 6-dimension numeric comparisons |
| **Scan Task Statistics** | `GET /api/task/statistics` | None | Returns aggregated count per state without loading records |
| **Enterprise Task Statistics** | `GET /api/icp/task/statistics` | None | Returns status statistics for enterprise OSINT / ICP tasks |
| **Stop Single Task** | `GET /api/task/stop/<task_id>` | URL path param: `task_id` (24-char hex) | ⚠️ **Note: Uses GET to perform state mutation** (terminates the task). Do not use `POST` or `DELETE` |
| **Batch Stop Tasks** | `POST /api/task/batch_stop/` | JSON: see OpenAPI schema | Stops multiple tasks simultaneously |
| **Stop Single Enterprise Task** | `GET /api/icp/stop/<task_id>` | URL path param: `task_id` (24-char hex) | ⚠️ **Note: Uses GET to perform state mutation**; cancels the `osint-service` task and clears any asset group update lock; returns code `105` if already finished |
| **Batch Stop Enterprise Tasks** | `POST /api/icp/batch_stop/` | JSON: `{"task_ids": ["<task_id>"]}` (`task_id` alias also accepted) | Stops active enterprise OSINT tasks, clears group update locks, skips finished tasks, and returns `stopped_ids`, `skipped_ids`, and `failed_ids` |
| **Resume Enterprise Task** | `POST /api/icp/resume/<task_id>` | URL path param: `task_id` | Requires terminal state (`stop` or `error`) with an incomplete `recon_checkpoint`; resumes remaining entities/dimensions in place while preserving existing assets |
| **Backfill Missing Details** | `POST /api/icp/backfill_details/<task_id>` | URL path param: `task_id`; optional JSON: `{"query_types": ["app", "mapp", "kapp"]}` | Requires terminal task state; backfills empty `serviceName` entries without a 100-item batch cap (refreshing `dataId=0` or rotated IDs by filing number), merges cross-source duplicates, and recalculates statistics in place |
| **Delete Task** | `POST /api/task/delete/` | JSON: `{"task_id": ["<task_id>"], "del_task_data": false, "del_synced_asset": false}` | ⚠️ **State Constraint**: Only tasks in terminal states (`done`, `stop`, `error`) can be deleted; active tasks return error code `104`. `del_synced_asset` defaults to `false` (preserving asset group archives) and only takes effect when `del_task_data: true`, removing `asset_*` records exclusively produced by the deleted task(s) and rebuilding derived collections |
| **Restart Task** | `POST /api/task/restart/` | JSON: `{"task_id": ["<task_id>"]}` | Only stopped/finished tasks can be restarted |
| **Run Scheduled Task Now** | `POST /api/task_schedule/run/` | JSON: `{"_id": ["<schedule_id>"]}` | Immediately dispatches the selected scheduled scan(s) into the scheduling queue (regardless of current schedule status), atomically incrementing `run_number` and updating `last_run_date` only after dispatch succeeds (recalculates `next_run_date` when a recurring schedule is in `scheduled` state); rejects empty lists or invalid IDs |

### Task Target Format (`target`)

The `target` field of `POST /api/task/` accepts multiple targets separated by commas, spaces, or line breaks. Supported formats:

| Format | Example | Handling |
| :--- | :--- | :--- |
| Domain | `example.com` | Each domain creates its own domain task |
| IPv4 / CIDR / IP range | `192.0.2.1`, `192.0.2.0/24`, `192.0.2.1-192.0.2.15`, `192.0.2.1-15` | All IP targets in one batch are combined into a single IP task |
| http / https URL | `https://a.example.com:8090/abc?q=123` | The host name `a.example.com` becomes the task target (single IPv4 or standard domain); the port and path are probed directly as the seed site `https://a.example.com:8090/abc` |

URL parsing rules:

- Only `http://` and `https://` are accepted (case-insensitive). Other schemes such as `ftp://` or `file://` are rejected as invalid targets.
- The host name, without user info, port, path, query string, and fragment, becomes the task target, and the task scans that host according to the selected policy. When specified, ports must be `1`–`65535` (port `:0`, out-of-range, or non-numeric ports are rejected; RFC 3986 empty port syntax such as `http://example.com:/` is accepted).
- Extracted URL hosts must be a single IPv4 address or standard domain. IPv6 (e.g. `http://[2001:db8::1]/`), IPv4 ranges (e.g. `http://192.0.2.1-15/`), and `{fuzz}` templates (e.g. `http://{fuzz}.example.com/`) are rejected as invalid targets.
- The extracted host goes through the same checks as a directly entered target: IP blacklist, forbidden domains, system blacklist, and the scope check when an asset group is linked. The task record stores the host name in `target`.
- Targets in one batch are deduplicated by host name; for example, `example.com` and `https://example.com/login` create only one task.
- If any target is invalid, the whole batch is rejected and no task is created.
- Commas separate targets, so a URL whose query string contains a comma is split; remove that part of the query string before submitting.

Port and path of a URL (seed sites):

- When a URL has a non-default port or a non-root path, the address is stored in the optional task parameter `options.seed_sites`. After site discovery, it is probed as `scheme://host[:port][/path]`, and live seed sites are added to the site list and go through site identification, screenshots, WIH, PoC, file leak, Nuclei, and other later steps, without waiting for the port scan to find that port. Existing rules for sites with a path still apply: PoC, file leak, and Nuclei start from the directory of the address, and the site spider only handles sites without a path.
- If the targets contain no URL, or every URL uses the default port and the root path, `seed_sites` and `blocked_seed_sites` do not appear in the task parameters and the task runs as before.
- The task parameters store the path and query string as entered so that they can be checked against the site blacklist; user info and fragments are not stored. API responses, webhooks, and logs only show the probe address. Probing does not send the query string. Paths are case-sensitive and normalized to the form actually requested (`.` and `..` resolved, unnecessary percent-encoding decoded). Addresses that share the same probe address are probed once. If the probe address is longer than 200 characters, or the full address with its query string is longer than 2000 characters, the target is handled by host name only.
- Addresses whose port is in the excluded ports of the policy (`exclude_ports`) or that match the site blacklist are not probed. They are stored in the optional parameter `options.blocked_seed_sites` and shown in the response that creates the task and in the task details. Excluded ports apply whether or not port scanning is enabled. The site blacklist is checked against the address as entered, the lowercase form used by the add-site endpoint, and the address actually probed; one match is enough. URLs that share a probe address and differ only in how they are written, such as the query string, are checked together: if one of them matches, the address is not probed, regardless of their order. The host name still gets its task.
- A single submission accepts at most 500 seed sites, and URLs with different query strings count separately; larger batches are rejected with an error.
- `seed_sites` is generated by the server from `target` and cannot be passed by the caller. The host of a seed site must be a target host of the same task. When the task reaches the site stage, the host, excluded ports, IP blacklist, forbidden domains, system blacklist, and site blacklist are checked again. A domain is skipped if any of its resolved IPs is blacklisted.
- Restarting a task checks the addresses in `seed_sites` and `blocked_seed_sites` again; once a blacklist rule is removed, addresses that were not probed before are probed again. A scheduled task stores both host names and seed addresses in `target`, which are parsed and checked on every run.

Example:

```json
{"name": "URL target example", "target": "https://a.example.com:8090/abc?q=123\nhttp://192.0.2.10:8080/x\nexample.com"}
```

This creates 3 tasks: two domain tasks for `a.example.com` and `example.com`, and one IP task containing `192.0.2.10`.

The same rules apply to `POST /api/task/policy/` (with `task_tag` set to `task`), `POST /api/task_schedule/` (with `task_tag` set to `task`), the `domain` field of `POST /api/asset_domain/` (domain names and domain URLs only; IP or IP-URL targets are explicitly rejected), and the MCP tool `create_scan_task`. `POST /api/asset_domain/` uses host names only and does not create seed sites; all other entry points support them. Risk cruising tasks and the add-site endpoint already accept full URLs and are unchanged. Creating or extending asset group scopes (`/api/asset_scope/`) still accepts only domains or IP/CIDR/IP ranges.

### Associate New Scan & Policy-Dispatched Tasks with Asset Groups

Both direct scan creation (`POST /api/task/`) and policy-based task dispatch (`POST /api/task/policy/`) accept an optional `related_scope_id` to bind a task to a single existing asset group on a per-run basis. Completed tasks use the asset synchronization pipeline; this does not create periodic monitoring or extend the group's configured scope.

Example optional JSON field for `POST /api/task/` and `POST /api/task/policy/`:

```json
{"name": "Boundary discovery", "target": "www.example.com", "related_scope_id": "<asset_scope_id>"}
```

- **Scope & Ownership Validation**:
  - **IP Target Syntax & Canonicalization (Asset Groups & Discovery Tasks)**: `POST /api/asset_scope/`, `POST /api/asset_scope/add/`, `POST /api/asset_scope/update/`, `POST /api/task/`, `POST /api/task/policy/` (`task_tag="task"`), and monitor tasks all support single IPs, CIDRs, and IPv4 ranges (full `start-end` such as `192.0.2.1-192.0.2.15`, cross-`/24` such as `192.0.2.250-192.0.3.5`, and same-`/24` shorthand such as `192.0.2.1-15`). On write and task dispatch, same-`/24` shorthand is canonicalized to `start-end`, identical endpoints collapse to a single IP, explicit CIDRs normalize to their network address (`/32` collapses to a single IP), and range inputs remain stored as ranges even when aligned with a CIDR boundary; before invoking Nmap, IPv4 ranges are transparently decomposed into exact minimal CIDRs. Scope membership checks (`ip_in_scope`, `GET /api/task/sync_scope/`, `POST /api/asset_site/`) evaluate closed-interval union coverage; asset group writes do not block private/blocklisted IPs, while scan dispatch and execution enforce blocklist overlap checks.
  - Discovery tasks (`POST /api/task/` and `POST /api/task/policy/` with `task_tag="task"`): Before creating tasks, the backend verifies group existence and checks that all domain, IP, CIDR, or IPv4 range targets fall within the group's scope while keeping existing target and blocklist validation. Out-of-scope policy dispatches return `TaskTargetNotInScope` with a structured `data.out_of_scope` list.
  - Risk cruising tasks (`POST /api/task/policy/` with `task_tag="risk_cruising"`):
    - Accepts `use_scope_sites: true` (with a valid `related_scope_id`) so the backend atomically packages all `asset_site` entries of that asset group into a result set after policy and group validation (rolling back the created result set on dispatch failure to avoid orphan records). External `result_set_id` dispatches remain supported (`GET` / `POST /api/asset_site/save_result_set/` persists `scope_id`; cross-group result sets are rejected). Task documents record `result_set_scope_id` and `related_scope_name`.
    - Manual `target` inputs reject CIDR/IP ranges (returning `code: 400` with `data.invalid_targets`, since risk cruising does not expand subnets) as well as blocked IPs and forbidden/blocklisted domains. When `related_scope_id` is set, hosts and single IPs are strictly validated against group scope while matching existing `asset_site` entries by Origin (`scheme://host[:port]`, supporting path URLs) and `asset_ip`, returning `TaskTargetNotInScope` and `data.out_of_scope` on violation.
  - Restarting an associated task retains the group ID, revalidates the current scope, and clears the new task's previous sync outcome.

The task list distinguishes synchronization after completion, queued synchronization, active synchronization, success, and failure (failed badges can be clicked to retry). Scan results and synchronization status are retained independently; selecting a group does not indicate successful synchronization. The group and target scope are checked again before synchronization.

`POST /api/task/sync/` supports finished domain, IP, and risk cruising (`risk_cruising`) tasks with `task_id` and `scope_id`. Full scope and ownership validation still applies (after a cruising `result_set` is consumed during execution, same-group sync verifies `result_set_scope_id` ownership and group existence to avoid false rejections from path URLs or 301 redirects, whereas cross-group manual sync strictly validates produced targets against the destination group). The request records a queued state before dispatch and records dispatch errors. Both automatic and manual synchronization record `synced_scope_id` / `synced_scope_name` along with `sync_summary` (`total_new`, `total_update`, and per-type `new` / `update` breakdowns) on success or `sync_error` on failure, without automatic retries. Partial errors in auxiliary phases preserve discovered assets and record details in `error_msg` and `phase_errors`, while failures in critical discovery phases transition the task to `error`.

Task creation supports scoping by asset group; Nuclei YAML/ZIP import is provided by the PoC management page and is not duplicated here.

### Port Scan Host Discovery Strategy (`host_discovery_mode`)

`POST /api/task/` (top-level `host_discovery_mode`), `POST /api/policy/add/`, and `POST /api/policy/edit/` (`policy.ip_config.host_discovery_mode`) configure Nmap host discovery before TCP port scanning. Tasks can also be filtered via `GET /api/task/?options.host_discovery_mode=<mode>`:

| Value | Behavior |
| :--- | :--- |
| `skip` (default; omitted, `null`, or empty resolves to `skip`) | Skip host discovery and scan directly with `-Pn`, reducing the risk of skipping hosts that block ping and expose only non-standard ports |
| `probe` | Run host discovery (`-PE -PS<alive_port>`) first and scan only responsive hosts, suited for sparse large ranges |

> **Validation & Exclusions**: Write endpoints only accept `skip` and `probe` (omitted, `null`, or empty values resolve to `skip`); any other non-empty value is rejected. Existing `auto` entries in active `policy` and `scheduler` records are converted to `skip` during startup migration and non-strict reads, while historical `task` documents remain unchanged. When host discovery runs (`-PE -PS`), ports configured in `exclude_ports` are automatically subtracted from `port_alive.txt` (falling back to `-PE` only if every alive port is excluded).

Example (enable host discovery manually on a sparse RFC 5737 block):

```json
{"name": "Sparse segment scan", "target": "192.0.2.0/24", "port_scan": true, "port_scan_type": "top100", "host_discovery_mode": "probe"}
```

### Port Scan Dictionary Linkage (`port_scan_type` / `port_custom`)

`POST /api/task/` (top-level `port_scan_type`), `POST /api/policy/add/`, and `POST /api/policy/edit/` (`policy.ip_config.port_scan_type`) resolve ports from the port dictionaries managed under System Settings → Dictionary Arsenal (`port_top100.txt`, `port_top1000.txt`, `port_custom.txt`, `port_all.txt`, or user-created `port_*.txt` files). Tasks read the selected dictionary dynamically at execution time (shorthands `top100`, `top1000`, `all`, `custom`, and legacy alias `test` map to their corresponding dictionaries):

| Configuration | Runtime Behavior |
| :--- | :--- |
| `port_scan_type: "port_custom.txt"` (or `"custom"` with omitted/empty `port_custom`) | Dynamically reads `port_custom.txt` from System Settings at scan time; falls back to `80,443` if the dictionary is empty |
| `port_scan_type: "custom"` with an explicit non-empty `port_custom` (legacy/API compatibility) | Validates via `build_port_custom` and scans the stored `port_custom` string; re-saving the policy in the UI converts it to `port_custom.txt` and clears `port_custom` |
| Any other `port_*.txt` dictionary (including user-created port dictionaries) | Dynamically reads that dictionary file at scan time; switching away from `custom` clears any stale `port_custom` value |

### Website Screenshot Toggle (`site_capture`)

`POST /api/task/` (top-level `site_capture`), `POST /api/policy/add/`, and `POST /api/policy/edit/` (`policy.site_config.site_capture`) control whether ASM tasks run headless-browser screenshots. Policy-driven tasks (policy scans, risk cruising, scheduled scans, asset-group domain/IP monitoring and one-shot scans, manual site/domain additions, Fofa tasks, and MCP dispatch) inherit `site_capture` from the selected policy:

| Value | Behavior |
| :--- | :--- |
| `true` (default; omitted or `null` resolves to `true`) | Captures screenshots for alive sites not marked as default-backend (`catch_all`) and records `/image/<task_id>/<file>.jpg` |
| `false` | Skips the screenshot stage and stores `screenshot: ""`; syncing to an asset group preserves any existing screenshot on the stored `asset_site` record rather than clearing it |

> **Scope Notes**: Standalone WIH monitoring (which screenshots newly discovered subdomain sites) and website change monitoring (lightweight HTTP polling without screenshots) do not bind scan policies and keep their existing behavior. Sites marked as `catch_all` default backends skip screenshots even when `site_capture` is `true`.

Example (disable screenshots to reduce runtime on large scans):

```json
{"name": "Fast asset recon", "target": "example.com", "port_scan": true, "site_identify": true, "site_capture": false}
```

### Best Practices for Task Deletion

To delete currently running tasks programmatically, execute a two-stage sequence:
1. Call `GET /api/task/stop/<task_id>` to transition the task to `stop` state;
2. Confirm the task has reached a terminal state, then call `POST /api/task/delete/`. Deletion requests on active tasks are rejected by the server with `{"code": 104, "message": "任务运行中"}`.

### Task Asset Output Filtering (`asset_yield` / `asset_types` / `statistic.*`)

`GET /api/task/` supports filtering tasks by the 6 core visible asset counters in `task.statistic` (`site_cnt`, `domain_cnt`, `ip_cnt`, `wih_cnt`, `vuln_cnt`, `nuclei_result_cnt`), composing orthogonally with `status` and numeric range filters:

| Parameter | Values & Behavior |
| :--- | :--- |
| `asset_yield=has_asset` | Matches tasks where any of the 6 core asset counters is `> 0` (regardless of task status) |
| `asset_yield=no_asset` | Matches tasks in terminal states (`done` / `stop` / `error`) with all 6 core counters equal to `0` (or absent); combining with active statuses (e.g., `status=active`) intersects to an empty set |
| `asset_types=<dims>` | Comma-separated allowlist: `site`, `domain`, `ip`, `wih`, `vuln`, `nuclei` (`nuclei_result` alias accepted); multiple selections match via **OR (any counter > 0)**. Non-empty input containing no valid dimension fails closed with an empty result |
| `statistic.<key>` / `__gt` / `__lt` | Numeric equality/range filters (AND-composed) for `site_cnt`, `domain_cnt`, `ip_cnt`, `wih_cnt`, `vuln_cnt`, and `nuclei_result_cnt` (double-underscore suffix, e.g., `statistic.ip_cnt__gt=0`) |

### Aggregated Statistics Parameter (`include_statistics=1`)

- Supplying `include_statistics=1` to `GET /api/task/` or `GET /api/icp/task` appends an aggregated `statistics` object to the response payload:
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
  - `active`: Total active tasks (`running + waiting`).
  - `abnormal`: Total abnormally terminated tasks (`error + stop`).
  - `running`: Includes intermediate stages (port scan, service recognition, risk cruising, etc.).
  - **Scope**: Statistics represent the entire collection and do not change with page number or keyword filters.
- **Degradation Resilience**: If metric aggregation encounters an error, the core task list is still returned, annotated with `statistics_error: true` (and `statistics` omitted). Clients should retain previous valid statistics rather than zeroing them out.

---

## 4. Result Query Namespaces

ARL-Next separates reconnaissance outputs into **Task-Specific Outputs** and **Asset Group Archives**, using dedicated API namespaces:

| Asset Type | Single Task Query Namespace (via `task_id`) | Asset Group Query Namespace (via `scope_id`) |
| :--- | :--- | :--- |
| **Subdomain** | `/api/domain/` | `/api/asset_domain/` |
| **IP Address** | `/api/ip/` | `/api/asset_ip/` |
| **Web Site** | `/api/site/` | `/api/asset_site/` |
| **Other Dimensions** | `/api/wih/`, `/api/vuln/`, `/api/fileleak/`, etc. | `/api/asset_wih/`, `/api/asset_vuln/`, etc. |

> [!NOTE]
> - Task-level queries require a valid `task_id`;
> - Group-level queries require a valid `scope_id`;
> - These namespaces map to separate underlying MongoDB collections and indexing schemes. Consult `/api/doc` for exact query fields and filtering options.

### WIH API candidates (static discovery)

Add or enable the following entry in the active `WIH_RULE_PATH` file, keeping the other rules, then run an existing WIH task:

```yaml
rules:
  - id: api_endpoint
    enabled: true
```

This rule is disabled by default. It supplements existing path, URL and sensitive-information rules. Enabling only `enabled` reuses downloaded scripts without requesting candidate endpoints. Active collection requires the separate `probe` option below.

Supported calls with static string arguments are `fetch`, `window.fetch`, `globalThis.fetch`, `axios(config)`, `axios(url, config)`, `axios.request(...)` and the `get/post/put/patch/delete/head/options` Axios methods. Fetch URLs use the final document response URL and first `<base href>`, never the CDN script directory. Axios uses an explicit per-call `baseURL` with Axios concatenation semantics, preserving prefixes such as `/v1`. An unknown base keeps the original path with `api_request.url: null`; an unknown method is `UNKNOWN`.

Variable evaluation, concatenation, interpolated templates, Axios instance aliases, runtime defaults and interceptors are outside this stage. Unsupported expressions are not reported as resolved endpoints. Existing WIH matching continues unchanged. The lexical extractor is not a full JavaScript parser. Limits are 200 additional candidates per site, 100,000 tokens per script 512 tokens per call and 8,192 source characters per string literal; reaching a limit never stops the existing WIH scan.

Results use `/api/wih/` for tasks and `/api/asset_wih/` for asset groups. Filter by `record_type__eq=api_endpoint`, then `content=POST` or a path fragment. The `content` field includes the method, resolved URL when available and original path. The `source` field includes the script URL and line; inline-script line numbers are relative to the extracted script text. For example:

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

`verified: false` means no HTTP response has been received for the candidate. These candidates are not confirmed vulnerabilities. The optional `api_request` metadata requires no backfill; legacy serialization and deduplication identifiers are unchanged. Candidates with the same method, original path and resolved URL use existing site-level deduplication and retain the first source. Different methods remain distinct.

List and `/export/` endpoints share filters. Single, task-batch and asset-group-batch WIH text exports preserve the candidate source. Export formats for existing record types remain unchanged.

### WIH endpoint reachability and response collection

Enable both boolean options on the built-in rule, then run a WIH task:

```yaml
rules:
  - id: api_endpoint
    enabled: true
    probe: true
```

`probe` defaults to `false`. A disabled rule, a custom `pattern`, the string `"true"`, or `probe` alone does not enable requests.

- Only resolved GET and HEAD URLs with the original task site's exact scheme, hostname and effective port are requested. Cross-origin APIs, other ports and endpoints derived from a cross-origin document redirect remain candidates without expanding the request scope.
- Methods are preserved. POST, PUT, PATCH, DELETE, OPTIONS and UNKNOWN are not converted to GET. No body, page cookies, script authentication headers or netrc authentication is sent. Existing explicit WIH proxy and TLS verification settings apply. Extracted URL paths and query parameters are preserved.
- Up to 20 distinct `(method, url)` candidates are attempted per site; duplicates reuse the observation. Up to 3 same-origin redirects are followed, checking origin, loops and existing `api_endpoint` exclusions before each hop. Cross-origin, port/scheme changes and URLs containing user credentials stop redirect following.
- Connect/read timeouts are 3 seconds each. A 10-second candidate budget and a 60-second site budget are checked before requests and while reading bodies. DNS, connection and blocking reads remain subject to the network library; these budgets are not a hard limit on total task duration. Limits and failures preserve passive candidates and the existing WIH extraction completed before probing.
- Observations include the last received HTTP status/URL, UTC check time, elapsed time and redirect chain. Only Content-Type, Content-Length, Server and Allow headers are stored, capped at 1,024 characters each. Set-Cookie and other authentication headers are omitted. GET text responses retain at most 16 KiB before decoding, including JSON, XML and JavaScript. HEAD, binary and unknown media types have no captured body. Previews may contain sensitive data and remain behind existing WIH authentication. HTML and scripts are not executed or rendered.

Existing `/api/wih/` and `/api/asset_wih/` JSON lists return observations under `api_request.probe`. This stage does not add a response detail UI, endpoint screenshots or vulnerability classification. Text exports omit response bodies. Example metadata:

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

`state=responded` and `verified=true` indicate an HTTP response, including 401, 403, 404 and 5xx. They do not establish endpoint validity, unauthenticated access or a vulnerability. `redirect_stop` explains a stopped redirect. If a later hop fails, the last HTTP response remains, with `error` and `last_attempt_url` identifying the failed attempt; the final destination has not been verified. Body failures preserve headers and partial data, using `body_error` and `body_truncated`.

With no received HTTP response, `state=error` uses `timeout`, `connection_error`, `tls_error`, `request_error` or `time_budget`, without raw exception messages. Unattempted candidates use `state=skipped` with `reason` set to `unsupported_method`, `unresolved_url`, `outside_origin`, `excluded`, `site_quota` or `site_budget`. Asset-group monitoring refreshes existing observations without repeating new-record notifications. Passive scans after disabling probes preserve earlier observations; use `checked_at` for their age. All nested fields are optional and require no historical migration or backfill.

### Dimension Counts & Multi-Group / Organization Scoped Search

`GET /api/asset_overview/count` returns counts for all 13 underlying asset collections in a single response to render per-tab badges without issuing one count request per dimension. Optional scope parameters `scope_mode`, `scope_id`, `scope_ids`, and `group_id` select the counting scope (`scope_id`, `scope_ids`, and `group_id` are mutually exclusive):

- **Default / `scope_mode=all` (no scope parameters)**: Returns global aggregate totals across the 13 unprefixed collections (`site`, `domain`, `ip`, etc., including standalone tasks).
- **`scope_mode=managed`**: Returns totals across all managed asset groups (full 13 `asset_*` collections).
- **`scope_id=<asset_scope_id>`**: Returns per-dimension `asset_*` totals for a single asset group.
- **`scope_ids=<id1,id2,...>`**: Returns combined `asset_*` totals for up to 100 comma-separated 24-hex asset group IDs.
- **`group_id=<group_id|unassigned>`**: Expands asset groups belonging to the organization group (or `unassigned` for ungrouped asset groups) and counts their `asset_*` records; an organization group with no asset groups returns all zeros without falling back to the full collection.

All 13 `/api/asset_*/` list, export, and `/api/asset_site/save_result_set/` endpoints also accept `scope_id`, `scope_ids` (comma-separated, up to 100 24-hex ObjectIds), and `group_id` (24-hex ObjectId or `unassigned`), rejecting conflicting or malformed parameters with HTTP 400:

- **Scope Metadata Enrichment**: `/api/asset_*/` list responses resolve `scope_name` (and optional `group_name`) for unique `scope_id` values on the current page in a single batched `asset_scope` lookup.
- **Cross-Group Counting Semantics**: Except `asset_stat_finger` (which aggregates counts by fingerprint name across matched groups), all other `asset_*` dimensions (including `asset_service` and `asset_cip`) return per-group inventory rows without cross-group deduplication, staying strictly aligned with `/api/asset_overview/count`.
- **URL Length Filter Parity**: `GET /api/asset_url/` and `GET /api/asset_url/export/` support `content_length__gt` and `content_length__lt` in addition to exact `content_length`.
- **UI Data Scope Modes**: The **Asset Search** view provides 4 scope modes (`all`, `managed`, `group`, `scope`) synchronized bidirectionally with URL query parameters (`scope_mode`, `group_id`, `scope_id`); Dashboard site total and Top fingerprint cards drill down with `scope_mode=managed` to align with `asset_site` counts.

Example response:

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
> - Omitting scope parameters (`all`) returns **global unprefixed collection aggregates**, whereas `scope_mode=managed` or providing `scope_id` / `scope_ids` / `group_id` returns **managed `asset_*` inventory totals** (multi-group unions keep per-group rows except `stat_finger`); do not conflate the two scopes;
> - `counts` returns totals for all **13 underlying asset collections**; the UI views (**Asset search**, **Asset group details**, **Task details**, and the asset relationship profile drawer) consistently present **12 asset dimensions** (including `nuclei_result`), where `service` fuses Nmap port services and Python plugin services per `(ip, port_id)` endpoint on the backend (the `npoc_service` collection is retained for internal scan pipelines and backward compatibility). The **Services** badge matches `total` from `GET /api/service/` (deduplicated globally by `(ip, port_id)` across tasks) and `GET /api/asset_service/`;
> - Each dimension's counting rule matches its corresponding list endpoint — for example global `service` counts distinct `(ip, port_id)` endpoints across tasks, `cip` counts distinct C-blocks, and `stat_finger` counts distinct fingerprint names, rather than raw document counts;
> - A dimension whose count fails is returned as `null`. Clients should treat it as "unknown" and avoid rendering it as `0`.

### Unified Per-Endpoint Service Query & Export Conventions

`GET /api/service/` (global and per-task) and `GET /api/asset_service/` (per-asset-group) return unified per-endpoint `(ip, port_id)` records combining Nmap port service detection and Python sniffer plugin results:

- **Fusion & Calibration**: When both Nmap and Python sniffer plugins detect the same `(ip, port_id)`, they merge into a single record. Python protocol handshakes take precedence over weak service labels such as `unknown` or `tcpwrapped`, while preserving Nmap `product` and `version` metadata and recording detection origins in `sources` (`["nmap"]`, `["npoc"]`, or `["nmap", "npoc"]`). Global queries (omitting `task_id`) deduplicate across tasks by `(ip, port_id)`.
- **Filtering & Export**: Supports filtering by `service_name`, `ip`, `port_id`, `product`, `version`, and `sources` (`nmap` | `npoc`), with backward-compatible aliases (`service_info.*`, `host`, `port`, `scheme`). `GET /api/service/export/` and `GET /api/asset_service/export/` export deduplicated `scheme://ip:port` lists using the same query parameters.

### Asset Cascade Deletion & Derived Collection Recalculation

All 26 dimension delete endpoints (13 unprefixed `/api/<dim>/delete/`, including `POST /api/stat_finger/delete/`; and 13 prefixed `/api/asset_<dim>/delete/`) follow unified hierarchy cascading, scope isolation, and derived-collection rebuild rules:

- **Batch Limit & Input Validation**: Each delete call accepts at most **500** target identifiers (`_id` / `name` / CIDR); empty lists, invalid IDs, or oversized batches fail fast with business error `code: 400`. Both `GET /api/stat_finger/` and `GET /api/asset_stat_finger/` project `"_id"` equal to the fingerprint `name`, and their delete endpoints accept `_id` or `name`. `POST /api/cip/delete/` and `POST /api/asset_cip/delete/` accept both 24-hex ObjectIds and CIDR strings.
- **Scope Isolation (`source_type`)**:
  - **Asset Group Namespace (`/api/asset_<dim>/delete/`)**: Accepts optional `scope_id`; deletes strictly within that group's `asset_*` collections and tasks explicitly bound to it (`scope_id`, `sync_scope_id`, `synced_scope_id`, `options.scope_id`, `options.related_scope_id`, `options.scheduler_id`), leaving other asset groups and unbound standalone tasks intact. When a batch deletion without a single `scope_id` spans records belonging to multiple asset groups, the backend groups records by each record's actual `scope_id` and runs isolated per-group cascade deletes to prevent cross-group spillover.
  - **Task & Global Namespace (`/api/<dim>/delete/`)**: Accepts optional `task_id` and `source_type` (`"task"` default or `"global"`). Under `"task"`, deletion stays scoped to the target task (plus its explicitly bound asset group and sibling bound tasks if bound); pass `"source_type": "global"` explicitly to cascade across all asset groups and tasks.
- **Hierarchy Cascade & Derived Rebuilds**:
  - Deleting higher-level entities cascades down the asset hierarchy (e.g., deleting a domain removes matching sites, URLs, file leaks, vulns, Nuclei findings, WIH records, and orphan IPs unreferenced by surviving domains or CIDR configs; deleting an IP unbinds `domain.ips` while preserving the domain; deleting a `service` strips only the exact `(service_name, ip, port_id)` endpoints in that document without wiping unrelated IPs sharing the same service name; deleting `stat_finger` pulls the fingerprint entry from host sites while retaining the sites).
  - After mutation, derived collections (`cip` / `asset_cip`, `stat_finger` / `asset_stat_finger`, `service` / `asset_service`) are rebuilt from surviving host tables, affected `task.statistic` counters are recalculated, and cross-process dashboard/monitor caches are invalidated.
- **Asset Group & Scheduler Linkage**:
  - Deleting an asset group (`POST /api/asset_scope/delete/`) or removing seed targets (`GET /api/asset_scope/delete/`, `POST /api/asset_scope/update/`) synchronously cleans up its 13 `asset_*` collections, schedulers, and explicitly bound tasks; any in-flight enterprise recon update (`updating_icp_task_id`) is terminated and `icp_task.synced_scope_id`/`synced_scope_name` are unset while preserving `icp_task` and `icp_asset`. Renaming an asset group updates default-named `scheduler.name`, `icp_task.synced_scope_name`, and bound task scope-name fields.
  - Stopping or deleting continuous monitors (`POST /api/scheduler/stop/`, `POST /api/scheduler/stop/batch`, `POST /api/scheduler/delete/`) revokes active or queued tasks spawned by those schedulers (resetting `next_run_date` to `"-"` when stopped) and refreshes `asset_scope.domain_status`, while retaining historical completed tasks and archived assets; `GET /api/scheduler/` automatically enriches each returned item with its resolved `scope_name`.

### Multiple HTTP Status Code Filtering for Asset Lists

The site, URL, and file leak lists in Global Asset Search, Task Details, and Asset Group Details support multiple status selection, taking effect immediately upon selection or clearance. Status codes within the same field are matched with OR; other filters and `task_id` / `scope_id` are combined with AND. List queries, export endpoints, and site result sets share the same filter conversion:

- **Site Endpoints** (`/api/site/`, `/api/asset_site/`): Use `status__in=200,301,403`.
- **URL & File Leak Endpoints** (`/api/url/`, `/api/asset_url/`, `/api/fileleak/`, `/api/asset_fileleak/`): Use `status_code__in=200,403`.
- **Parameter Format & Validation**: Send a single comma-separated parameter containing integer codes from 100 to 599, with at most 500 entries. Empty strings, invalid values, and repeated parameters return HTTP 400. Omit the parameter to clear the filter.
- **Backward Compatibility**: Existing scalar parameters (`status=200`, `status_code=200`) remain supported; if both scalar and multiselect parameters are provided, their intersection is applied. Task execution status filters retain their existing format.

> [!NOTE]
> - Example: `GET /api/site/?task_id=<task_id>&status__in=200,403` selects sites from that task with status 200 or 403. The same parameters apply to `/api/site/export/` and filter-based `GET /api/site/save_result_set/`. For asset group queries, replace the parameter with `scope_id` and query `/api/asset_site/`.
> - **Save Result Set by Selected Site IDs**: `POST /api/site/save_result_set/` (`{"_id": ["<site_id>"], "task_id": "<optional task_id>"}`) and `POST /api/asset_site/save_result_set/` (`{"_id": ["<asset_site_id>"], "scope_id": "<optional scope_id>"}`) save result sets from up to 500 selected site records, strictly validating non-empty 24-hex ObjectIds (returning business `code: 400` on invalid/empty input to prevent empty-filter fallback).
> - Current support is restricted to status code field enumeration and field-level AND combinations; arbitrary boolean expressions or cross-field OR logic are not supported.

### Discovery & Update Time Filtering and Sorting Across 12 Asset Dimensions

All task collections (`site`, `domain`, `ip`, `cert`, `service`, `fileleak`, `url`, `cip`, `stat_finger`, `wih`, `vuln`, `nuclei_result`, plus legacy `npoc_service`) and their asset-group counterparts (`asset_*`) persist `save_date` (first discovered timestamp, plus `update_date` on `asset_*`) as server-local BSON `datetime` values and serialize them as `YYYY-MM-DD HH:MM:SS` strings in responses:

- **Inclusive Date-Range Filtering**:
  - All 12 task and asset-group endpoints accept `save_date__dgt` (`>=`) and `save_date__dlt` (`<=`);
  - All 12 asset-group endpoints (`/api/asset_*/`) additionally accept `update_date__dgt` (`>=`) and `update_date__dlt` (`<=`);
  - Values accept `YYYY-MM-DD HH:MM:SS` or date-only `YYYY-MM-DD` (expanded to `00:00:00` for lower bounds and `23:59:59` for upper bounds).
- **Server-Side Sorting**: All list endpoints accept `order=-save_date` (newest discovered first) and `order=+save_date` (oldest discovered first). Omitting `order` preserves each dimension's default ordering (`-_id` for standard lists, IP+domain count descending for `cip`/`asset_cip`, hit count descending for `stat_finger`/`asset_stat_finger`).
- **Cross-Task Aggregation Semantics**: Global deduplicated endpoints (`GET /api/service/`, `GET /api/cip/`, and `GET /api/stat_finger/` without `task_id`) compute `save_date` via `$min` (first discovered) and `update_date` via `$max` (last seen). Date-range filters on `save_date` are applied post-aggregation so listed rows and `total` counts remain strictly consistent.
- **Asset-Group Sync & Exports**: When task assets are synced to an asset group for the first time, `asset_*` inherits the task record's original `save_date` and initializes `update_date` to match; `update_date` advances only on subsequent re-scans or monitor refreshes. Plain-text `.txt` target exports remain unchanged, while certificate JSON exports (`/api/cert/export/`, `/api/asset_cert/export/`) include `save_date` and `update_date`.

### Multi-Sheet Excel Report Export for Discovery Tasks

`POST /api/export/batch/` exports asset data from 1 to 100 discovery tasks into a single multi-sheet `.xlsx` workbook (the legacy `GET /api/export/<task_id>` endpoint remains backward compatible):

- **Request Body (JSON)**:
  - `task_id` (required, `string[]`): 24-hex task IDs, deduplicated in input order, capped at **100** tasks per request.
  - `sheets` (optional, `string[]`): Whitelist of sheet keys to include: `overview`, `site`, `domain`, `ip`, `service`, `vuln`, `nuclei_result`, `statist`, `wih`, `fileleak`, `cert`, `url`, `cip`. Defaults to the first 8 core and risk dimensions when omitted.
  - `deduplicate` (optional, `boolean`, default `true`): When `true`, merges duplicate records across tasks by dimension key and aggregates matching source tasks into the source-task column, aligning the `statist` sheet with the deduplicated dataset; when `false`, preserves raw per-task rows.
- **Limits & Response Headers**:
  - Selected asset dimensions with 0 records are skipped automatically and noted in Task Overview; if all asset dimensions are empty, Task Overview is preserved as a fallback sheet.
  - Running or queued tasks are exported as a snapshot of currently stored records, with live status labeled in Task Overview.
  - The server streams output via `openpyxl` write-only mode with literal string cell encoding (mitigating formula injection) and XML control-character sanitization. Each sheet is capped at **50,000** rows; truncation is recorded in Task Overview and reported via `X-Export-Truncated` (`1` / `0`) and `X-Export-Truncated-Sheets` (comma-separated sheet keys), exposed through `Access-Control-Expose-Headers`.

### Website Timeline Notes (`/api/site_note/`) & Site Query Integration

Website notes are stored in a standalone `site_note` collection keyed by normalized site URL (`scheme://host[:port][path]`, preserving scheme, lowercasing host, stripping default `:80`/`:443` ports and root trailing slash). The same follow-up timeline is shared across Task Details, Asset Group Details, and Asset Search, and is retained independently when tasks, site rows, or asset groups are deleted:

| Endpoint | Method | Purpose | Query / JSON Payload |
| :--- | :--- | :--- | :--- |
| `/api/site_note/` | `GET` | Paginated timeline for a single site (reverse chronological) | Query: `site` (required), `page` (default `1`), `size` (default `50`, max `200`) |
| `/api/site_note/` | `POST` | Append a multiline plain-text note entry | JSON: `{"site": "https://app.example.com", "content": "...", "source_type": "asset_site \| site \| chain \| batch", "scope_id": "<optional>", "task_id": "<optional>"}` |
| `/api/site_note/update/` | `POST` | Edit an existing note entry (records `updated_at` and `updated_by`) | JSON: `{"_id": "<note_id>", "content": "..."}` |
| `/api/site_note/delete/` | `POST` | Delete a single note entry | JSON: `{"_id": "<note_id>"}` |
| `/api/site_note/batch_add/` | `POST` | Append the same note to multiple sites (deduplicated by normalized URL) | JSON: `{"sites": ["https://a.example.com", "..."], "content": "...", "source_type": "batch", "scope_id": "<optional>", "task_id": "<optional>"}` |

- **Validation & Limits**: `content` must be 1–2000 non-whitespace characters of plain text; `batch_add` accepts up to **500** deduplicated sites per request; invalid or empty parameters return HTTP 400.
- **List Enrichment & Filtering**: `GET /api/site/` and `GET /api/asset_site/` enrich returned rows with `site_key`, `note_count`, `latest_note`, `latest_note_at`, and `latest_note_by`. Both endpoints also accept `has_note` (`true` for noted sites / `false` for unnoted sites) and `note` (case-insensitive substring match against note content), which automatically apply to `/api/site/export/`, `/api/asset_site/export/`, `/api/site/save_result_set/`, and `/api/asset_site/save_result_set/`.
- **Profile, Export & MCP Integration**: `GET /api/asset_site/subdomain_chain/` enriches site records with note summaries and up to 20 recent entries; task Excel exports (`GET /api/export/<task_id>` and `POST /api/export/batch/`) include a Notes column on the Site sheet; MCP asset profile and site search expose site notes read-only (MCP note-writing tools are not exposed).

---

## 5. Error Code Conventions & Client Branching

| Code | Meaning | Typical Scenario |
| :--- | :--- | :--- |
| `200` | Business success | All successful responses |
| `104` | Task is running | Returned when deleting/operating on a running task; stop the task first |
| `999` | Parameter validation error | Missing/invalid parameters or exceeded limits (e.g. empty asset group ID list or more than 500 in a single request, invalid asset group/group ID) |

> [!NOTE]
> - `999` is a generic parameter-validation code; read `message` and `data.error` for the specific cause.
> - Clients should always keep a `default` branch in `switch/if` handling to avoid silently ignoring unmapped codes.
> - Error codes are not yet fully unified between task and enterprise-task endpoints (for example, enterprise task deletion may return `400` when the task is active); always verify against `/api/doc` and actual responses.

### WIH API request and response details

WIH lists in task details, global asset search and asset-group details provide an API details action for `record_type=api_endpoint`. All three views share one drawer, using the `api_request` and `api_request.probe` metadata already returned by the list. Opening it does not request the endpoint, capture a screenshot or rerun a probe.

- Request details preserve the original path, resolved URL, method, site, script source, client and line within the script.
- Not collected, HTTP response received, request failed and skipped are separate states. Statuses including 401, 403, 404 and 5xx remain HTTP observations and do not establish endpoint validity, unauthenticated access or a vulnerability.
- The last HTTP response URL and last attempted URL are shown separately, alongside redirect history, stop reasons, errors, collection time and duration. A failed later hop does not verify its destination.
- Headers and body previews are displayed as plain text and can be copied without executing HTML or scripts. Incomplete reads, truncation, empty bodies, HEAD and skipped body types have separate notices. Copying a preview does not fetch the full body.
- Legacy records retain their content and source without inferring methods or reachability. Changing task, asset group or tab, or leaving the view, closes the drawer to avoid mixing record contexts. Labels follow Chinese, English or Russian preferences; raw responses and sources remain unchanged.

Existing list queries, filters, counts, exports, deletion permissions and scans are unchanged. No historical migration is required.

---

## 6. MCP Protocol Conventions (Model Context Protocol)

ARL-Next integrates the Model Context Protocol across **Streamable HTTP (`2025-06-18` / `2025-03-26`)**, **Legacy SSE (`2024-11-05`)**, and **Local Stdio Bridge** transports for ARTEX, Cursor, Claude Code, Antigravity, and other standard MCP clients.

> [!NOTE]
> For full-lifecycle penetration testing test case specifications and observability verification matrices, see [MCP Penetration Testing Test Cases](./MCP_PENTEST_TEST_CASES_en.md). The accompanying automated test suite is located at [verify_mcp_pentest.py](../tools/verify_mcp_pentest.py).

### Endpoint Matrix

| Path | Protocol & Method | Description | Authentication Channel |
| :--- | :--- | :--- | :--- |
| `/mcp` (and `/mcp/http`) | HTTP POST / DELETE (`application/json`) | Remote MCP Streamable HTTP endpoint (`POST` handles JSON-RPC 2.0 requests/notifications with `Mcp-Session-Id` session tracking; `DELETE` closes a session; `GET` returns `405`) | `Authorization: Bearer <TOKEN>`, `Token: <TOKEN>`, `X-API-Key: <TOKEN>`, or `?token=<TOKEN>` |
| `/mcp/scopesentry` | HTTP POST / DELETE (`application/json`) | ARTEX Asset Sync read-only compatibility endpoint (ScopeSentry protocol adapter implementing `list_projects_data`, `get_project`, `list_tasks`, and `list_assets` for stock ARTEX `Asset Sync -> ScopeSentry` bulk sync; isolated from standard `/mcp` 11 tools) | Same as above (requires `asset:read` scope) |
| `/mcp/health` | HTTP GET (`application/json`) | Remote MCP async service health probe routed via Nginx (status, active sessions, worker pool size, pending async audits) | Unauthenticated (runtime counters only) |
| `/mcp/sse` | HTTP GET (`text/event-stream`) | Remote MCP Legacy SSE handshake endpoint; maintains persistent stream and yields `endpoint` events | `Authorization: Bearer <TOKEN>`, `Token: <TOKEN>`, `X-API-Key: <TOKEN>`, or `?token=<TOKEN>` |
| `/mcp/message` | HTTP POST (`application/json`) | Remote MCP Legacy SSE upstream channel; receives JSON-RPC 2.0 messages (requires `?sessionId=`; supports `chunked` encoding and `null` params/arguments) | Same as `/mcp/sse` (validates session-bound credential and active `sessionId`) |
| `/api/mcp/tools` | HTTP GET (`application/json`) | Return effective MCP tool definitions and schemas under current credential scopes and global policy | `Token: <TOKEN>`, `Authorization: Bearer <TOKEN>`, or `X-API-Key: <TOKEN>` |
| `/api/mcp/asset_profile` | HTTP GET (`application/json`) | Native multi-dimensional asset profiling REST endpoint (`target`, optional mutually exclusive `task_id` / `scope_id`) across network/web/cert (with `asset_cert` fallback)/vuln collections with short-term caching; isolates shared CDN/WAF IP sibling hosts into `same_ip_sites` for hostname queries | Same as above |
| `/api/mcp/attack_surface_summary` | HTTP GET (`application/json`) | One-shot attack surface summary endpoint (`scope_id` or `task_id`, `top_n` 1–50): 13-dim exact counts, top fingerprints/non-web ports/services/WIH/C-segments/NPoC protocols, and vulnerability highlights | Same as above |
| `/api/mcp/enterprise_profile` | HTTP GET (`application/json`) | Native enterprise ecosystem asset profiling endpoint with adaptive target routing, overview metrics, and dimension drilldown | Same as above |
| `/api/mcp/enterprises` | HTTP GET (`application/json`) | Paginated enterprise reconnaissance task discovery (`icp_task`, including enterprises without asset groups) with `keyword`, `status`, `page`, `size` | Same as above |
| `/api/mcp/search_assets` | HTTP GET (`application/json`) | 10-type paginated asset search endpoint (`query`, `task_id`, `scope_id`, `asset_type`, `finger`, `status_code`, `port`, `service_name`, `record_type`, `page`, `limit`; `scope_id` queries `asset_*`, invalid `asset_type` returns `400`) | Same as above |
| `/api/mcp/task_status` | HTTP GET (`application/json`) | Query scanning progress, execution state, and metric summary for a 24-hex task ID | Same as above |
| `/api/mcp/tasks` | HTTP GET (`application/json`) | Paginated scan task discovery (`keyword`, aggregate `status`, `page`/`size` capped at 50) | Same as above |
| `/api/mcp/asset_groups` | HTTP GET (`application/json`) | Paginated asset group discovery (`scope_type`: `all`/`domain`/`ip`/`mixed`, `scope_id`, scope preview, and exact 13-dimension asset counts) | Same as above |
| `/api/mcp/policies` | HTTP GET (`application/json`) | Paginated scan policy discovery (`policy_id`, default flag, and capability summaries) | Same as above |
| `/api/mcp/create_scan_task` | HTTP POST (`application/json`) | Controlled scan task submission endpoint (requires `task:dispatch` scope and enabled tool switch) | Same as above |
| `/api/mcp/stop_scan_task` | HTTP POST (`application/json`) | Controlled scan task cancellation endpoint (requires `task:dispatch` scope and enabled tool switch) | Same as above |
| `/api/mcp/export_server` | HTTP GET / POST (`text/x-python`) | Export a client script; dedicated keys use POST JSON `raw_key`, GET uses the current account credential only | Login token or system API key |
| `/api/mcp/export_artex_skill` | HTTP GET (`text/markdown` / `application/zip`) | Export the companion ARTEX skill (`SKILL.md` by default, or `arl-next-mcp.zip` with `?format=zip`) | Login token or system API key |
| `/api/mcp/task_detail_export`| HTTP GET (`text/csv`) | Task detail CSV export across specific tabs with formula injection mitigation | `Token: <TOKEN>` |
| `/api/mcp/overview` | HTTP GET (`application/json`) | MCP Governance Center dashboard & call stats (call count, active keys, error count, live async service `sse_status`/`sse_sessions`/`http_sessions` probe) | `Token: <TOKEN>` |
| `/api/mcp/keys` | HTTP GET / POST (`application/json`) | Query and issue dedicated MCP API Keys (supports `keyword` and `status`: active/expired/revoked filtering plus `is_expired`) | `Token: <TOKEN>` |
| `/api/mcp/logs` | HTTP GET (`application/json`) | MCP invocation audit logs pagination (supports `time_range`: today/24h/7d, `status`: success/error/denied/abnormal) | `Token: <TOKEN>` |
| `/api/mcp/logs/export` | HTTP GET (`text/csv`) | Export filtered invocation audit logs to CSV | `Token: <TOKEN>` |
| `/api/mcp/config` | HTTP GET / POST (`application/json`) | Retrieve and update MCP global tool switches and rate-limit quotas | `Token: <TOKEN>` |

### Progressive Toolset Matrix

| Tool Name | Category | Primary Inputs | Description | Activation Condition |
| :--- | :--- | :--- | :--- | :--- |
| `get_asset_profile` | Read-only Profile | `target` (required), `scope_id` (optional, scopes to `asset_*`), `task_id` (optional, mutually exclusive with `scope_id`) | Unified asset intelligence correlation (IPs, ports, services, fingerprints, certs with `asset_cert` fallback, vulns, leaks) with optional `scope_id` index-sliced queries, 30s short-term cache, and shared CDN/WAF IP sibling isolation (`same_ip_sites`) | Enabled by default |
| `get_attack_surface_summary` | Read-only Overview | `scope_id` or `task_id` (mutually exclusive), `top_n` (optional, 1–50, default 15) | One-shot overview of 13-dim exact counts, top fingerprints, top non-web ports & services, WIH categories (with high-value split), top C-segments, NPoC protocols, and vulnerability highlights | Enabled by default |
| `get_enterprise_profile` | Read-only Profile | `target` (required), `category`, `page`, `size`, `task_id` | Enterprise ecosystem profile and organizational structure (corporate background, ICP domains, mobile apps, mini programs, quick apps, official accounts, Weibo, investments) | Enabled by default |
| `list_enterprises` | Read-only Discovery | `keyword`, `status`, `page`, `size` (all optional) | Lists all enterprise reconnaissance tasks (`icp_task`, including enterprises without asset groups) and linked scope status | Enabled by default |
| `search_assets` | Read-only Search | `asset_type` (10 types), plus at least one of `query`/`task_id`/`scope_id`/`finger`/`status_code`/`port`/`service_name`/`record_type`, `page`, `limit` | Paginated search across 10 collections (`site`/`domain`/`ip`/`vuln`[PoC+Nuclei]/`service`/`fileleak`/`wih`/`url`/`cert`/`npoc_service`) with compact items and exact `total_matched` | Enabled by default |
| `get_task_status` | Read-only Status | `task_id` (required) | Inspects scanning progress, execution state, and metric counts | Enabled by default |
| `list_tasks` | Read-only Discovery | `keyword`, `status`, `page`, `size` (all optional) | Lists scan tasks using the same aggregate status semantics (`active`, `abnormal`, etc.) and unified status labels | Enabled by default |
| `list_asset_groups` | Read-only Discovery | `keyword`, `scope_type` (`all`/`domain`/`ip`/`mixed`), `page`, `size` (all optional) | Lists asset groups with scope previews and exact 13-dimension counts (`site`/`domain`/`ip`/`service`/`vuln`/`nuclei_result`/`fileleak`/`wih`/`url`/`stat_finger`/`cert`/`cip`/`npoc_service`) | Enabled by default |
| `list_policies` | Read-only Discovery | `keyword`, `page`, `size` (all optional) | Lists scan policy templates and compact capability summaries | Enabled by default |
| `create_scan_task` | Controlled Dispatch | `name`, `target`, `policy_id`, `scope_id` (optional), `force` (optional, default `false`) | Standard target validation, optional asset-group scope boundary enforcement (`scope_id`), and 10-minute target idempotency deduplication before queue routing | Tool enabled in governance settings and `task:dispatch` scope |
| `stop_scan_task` | Controlled Dispatch | `task_id` (required) | Revokes the Celery task and records its stopped state | Tool enabled in governance settings and `task:dispatch` scope |

- Discovery and execution share tool switches and key scopes. Explicit database switches take precedence; `ARL_MCP_ENABLE_DISPATCH` supplies the write-tool default only when no switch is saved.
- `max_search_limit` applies only to `search_assets` per-page size, with a configurable range of `1–1000` (default `50`; omitted `limit` defaults to `10`; `get_enterprise_profile` remains capped at `100` items per page, and `list_tasks`/`list_asset_groups`/`list_policies`/`list_enterprises` are capped at `50` items per page). Streamable HTTP / SSE `tools/list` and `GET /api/mcp/tools` dynamically populate `maximum` and the description on `search_assets.inputSchema.properties.limit` from the active policy. `search_assets` strictly validates `asset_type` (rejecting unsupported values with HTTP `400`) and returns `items`, `total` (backward-compatible current-page item count), `returned` (current-page item count), `total_matched` (exact full-collection match count), `type`, `page`, `limit` (effective per-page cap), `max_search_limit` (active policy cap), `has_more`, and `truncated` (backward-compatible alias for `has_more`); when `task_id` or `scope_id` is specified, the response also includes that identifier and the queried `collection` (`vuln+nuclei_result` or `asset_vuln+asset_nuclei_result` for `vuln`). Responses prune oversized fields (e.g., `site` excludes `favicon.data`, `body`, `header`, `headers`, `screenshot`, `simhash`, and `update_diff`, flattening `finger` into a `fingerprints` string array).
- Every Streamable HTTP and SSE request revalidates the credential and session ownership. Revocation, deletion, expiry or rotation immediately prevents an existing session from making further calls. Explicit headers must match the session-bound credential. Expiry is evaluated in UTC.
- Dedicated Stdio keys discover permitted tools via `/api/mcp/tools` and access the matching tool REST endpoints under key scopes and global policy (`asset:read` for the 9 read-only tool endpoints; `task:dispatch` for `/api/mcp/create_scan_task` and `/api/mcp/stop_scan_task`), without acquiring general administrator REST access. Streamable HTTP, SSE, and all eleven tool REST endpoints share a per-credential fixed-minute quota. Exceeding it returns HTTP `429` with `Retry-After`, with only the first over-limit attempt per minute audited; an unavailable quota store returns `503`.
- Configuration generation requires a complete key. Newly created plaintext stays in the current page only; after reopening it, paste the previously saved full value. Masked prefixes are never credentials. Export with `POST /api/mcp/export_server` and JSON `{"host":"https://arl.example","raw_key":"<complete MCP key>"}`, keeping the account credential in the `Token` header. GET rejects `raw_key`.
- Mixed targets may create multiple scan tasks. `task_ids` contains all resulting IDs; the compatibility field `task_id` contains the first. Passing `scope_id` checks policy binding compatibility and enforces `validate_task_scope` before submission; a 10-minute idempotency deduplication guard skips targets with active or recent tasks (`status: "duplicate"`, `deduplicated: true`) unless `force=true` is explicitly supplied. Deduplication compares host names only, so the same host with a different port or path is also a duplicate: URL addresses not covered by the existing task are not probed and are listed in `skipped_seed_sites`; pass `force=true` to submit them in a new task, where addresses on an excluded port or in the site blacklist are still not probed. Addresses whose port is excluded by the policy or that match the site blacklist are listed in `blocked_seed_sites`. Both fields are omitted when empty.
- Multi-worker concurrency & quota guidance: `arl-mcp` uses a dedicated bounded thread pool (`ARL_MCP_THREAD_WORKERS=24`), non-blocking background audit writes (`ARL_MCP_ASYNC_AUDIT=true`), 30s TTL caches for `get_attack_surface_summary` and `get_asset_profile` (`ARL_MCP_SUMMARY_CACHE_TTL=30`, `ARL_MCP_PROFILE_CACHE_TTL=30`), and a 5s policy cache (`ARL_MCP_POLICY_CACHE_TTL=5`, invalidated on policy save). When running 3–5 concurrent Agent workers sharing one key, raise `rate_limit_per_min` to `300–500` in the MCP Center (or use the Multi-Worker Read-Only preset / separate keys per task).

> [!NOTE]
> - Production Nginx reverse proxy routes `/mcp/sse` with unbuffered streaming and a 24-hour persistent timeout;
> - When accessing self-signed IP deployments, if the client drops connections due to TLS chain verification, use the local Stdio script (auto-loads `certs/arl.crt` on local loopback; for remote IP deployments, copy the server certificate to the client and set `ARL_CA_BUNDLE` to keep chain verification while adapting for missing IP SAN hostnames) or import the server CA certificate into the operating system trust store.

- Invalid scopes, expiry values and tool switches are rejected. Partial policy updates retain omitted switches. Search filters are literal text and list page sizes are bounded to 1–100.
- MCP bodies are limited to 16 MiB, with at most 16 in-flight requests per session and 64 per service. Processing is enqueued before HTTP 202; accepted work remains counted after disconnect and undeliverable responses time out.

## 7. Task handling during backup restoration

After validating the entire archive, restoration pauses scan consumers and checks workers, active work and queued work. Pending work requires `force=true`. Forced restoration revokes active, reserved, scheduled and queued tasks, then waits for workers to confirm termination before `mongorestore --drop`. Consumers remain paused throughout restoration. Remaining messages belonging to the old data are cleared, unfinished tasks are marked stopped, and consumption resumes.

Unreachable workers, missing control acknowledgements or a stop timeout abort restoration. A failure after database replacement starts leaves consumers paused; inspect the data and restore error before restarting workers. Both Web and CLI restoration require responsive workers and a reachable broker for these checks.

`running_tasks` now counts unfinished scan and GitHub tasks, including queued tasks.

- Restoration checks that broker consumer counts reach zero and the original pool children exit, in addition to Celery acknowledgements. Backup and restore share an operation lock in their persistent directory; the restore pause lock and post-drop failure marker also reside in the backup volume shared by `arl-web` and `arl-worker`, allowing worker health probes to distinguish active/locked restores from unexpected consumer loss.
- `force` must be a JSON boolean; the string `"false"` is rejected. Unfinished enterprise recon cannot be terminated through Celery and blocks restoration.
- Use a maintenance window with external database writers, new submissions and schedulers paused. This workflow does not isolate external writers or promise distributed consistency across node restarts or network partitions.

## 8. System Proxy Pool & Traffic Domain Routing

The proxy node pool, three traffic-domain policies (`osint` / `scan` / `intel`), and bypass rules are persisted in `system_config` (`_id: "proxy_config"`), while exit switching and WAF cooldown state live in `_id: "proxy_runtime_status"`. All proxy management endpoints require the administrator `Token` header.

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/system_config/proxy` | Fetch pool configuration (`password` cleared, with `has_password` and masked `display_url`), `osint` runtime status, and server capabilities (`pysocks_installed`, `protocols`, `presets`) |
| `POST` | `/api/system_config/proxy/nodes` | Create a proxy node (`protocol`: `http`, `https`, `socks5`, `socks5h`; `port`: `1–65535`) |
| `PUT` | `/api/system_config/proxy/nodes/<node_id>` | Update a node; omitting password preserves the existing credential, while `clear_password: true` clears it |
| `DELETE` | `/api/system_config/proxy/nodes/<node_id>` | Delete a node and detach it from domain policies; domains left without usable exits fall back to `direct_only` |
| `PUT` | `/api/system_config/proxy/policies` | Incrementally update `policies` (`osint`, `scan`, `intel`) and `bypass` (`bypass_private_cidr`, `bypass_domestic_webhooks`, `custom_no_proxy`) |
| `POST` | `/api/system_config/proxy/probe` | Probe connectivity using fixed allowlisted presets only (arbitrary custom URLs are rejected to prevent SSRF) |
| `POST` | `/api/system_config/proxy/cooldown/reset` | Reset `osint` cooldown state manually and notify `osint-service`, returning `osint_notified` and updated `runtime` |

- **Routing Modes & Domain Options**: Modes include `direct_only`, `failover`, `round_robin`, and `fixed_proxy`. `osint.cooldown_sec` accepts `30–3600` seconds (default `300`), and `scan` additionally exposes `apply_to_nuclei`, `apply_to_npoc`, and `apply_to_puppeteer`.
- **Probe Presets**: `POST /api/system_config/proxy/probe` restricts `preset` to `egress_ip`, `miit`, `tianyancha`, and `github`. For `miit`, an HTTP `521` challenge without WAF block signatures is treated as reachable (not blocked).
- **Runtime Fields & Compatibility**:
  - `GET /api/dashboard/sysinfo` (`data.proxy`) and `GET /api/icp/tyc_check` (`data.proxy_status`) expose the same runtime model (`state`: `direct_ok`, `backup_active`, `proxy_active`, `degraded_blocked`, or `proxy_unavailable`).
  - When `scan.apply_to_puppeteer` is enabled with credentialed nodes, Puppeteer falls back to direct egress (Chromium `--proxy-server` does not natively support proxy authentication) and reports the notice in `runtime.puppeteer_compat_warning`.
  - Legacy `proxy_url` updates via `POST /api/system_config/general` remain synchronized to the `legacy-default` node.

## 9. GitHub Monitoring & Leak Triage Endpoints

Code leak findings are deduplicated across one-time scans (`github_result`) and recurring policies (`github_monitor_result`) by `hash_md5`. Triage state persists in `github_triage`, and ignored repositories persist in `github_ignored_repo`. All endpoints require the administrator `Token` header.

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/github_result/overview/` | Query deduplicated leak findings with pagination; supports `source_type` (`all`/`task`/`scheduler`), `channel` (`code`/`commit`/`issue`/`repo`/`gist`), `triage_status`, `risk_level` (`high`/`medium`/`low`), `sort_by` (`latest`/`risk`), `group_by` (`flat`/`repo`), `only_ignored`, and field filters |
| `GET` | `/api/github_result/stats/` | Return deduplicated triage counters (`pending`, `confirmed`, `false_positive`, `total`, `high_risk`, `medium_risk`, `ignored_repos`, `running_tasks`, `running_schedulers`) |
| `GET` | `/api/github_result/intent_templates/` | List built-in pentest leak intent templates (`creds`, `cloud_aksk`, `db_dsn`, `sensitive_files`, `api_internal`) |
| `POST` | `/api/github_result/triage/` | Update triage status (`pending` / `confirmed` / `false_positive`) and `note` by `hash_md5s`, propagating to existing hits and future scans |
| `GET` / `POST` | `/api/github_result/ignored_repos/` | List, add, or remove ignored repositories (`action`: `add` / `remove`, `repo_full_names`); ignored repos are hidden from default triage and muted from recurring alerts |
| `GET` | `/api/github_result/export/` | Export filtered deduplicated findings (`format`: `csv` / `json`, capped at 50,000 rows, including `channel`, `risk_level`, and `matched_rules`, with CSV formula prefix neutralization) |
| `GET` | `/api/github_result/raw_content/` | Fetch full file source (capped at 384 KB) and up to 5 recent commits on demand by `hash_md5` (or validated `repo_full_name` + `path`) |
| `POST` | `/api/github_task/` | Create a one-time GitHub leak scan; supports `channels` (`code`/`commit`/`issue`/`repo`/`gist`, default `["code"]`), `query_mode` (`raw` \| `template`), `exclude_keywords`, `scope_id`, `use_builtin_rules`, `enable_size_sharding`, and `skip_syntax_check` |
| `POST` | `/api/github_scheduler/` / `/api/github_scheduler/update/` | Create or update a recurring monitoring policy; supports `channels`, `query_mode` / `target_expr` / `intent_templates`, `exclude_keywords`, `scope_id`, `use_builtin_rules`, `enable_size_sharding`, and `push_min_risk` (`all` \| `medium` \| `high`) |
| `POST` | `/api/github_scheduler/run/` | Trigger immediate execution for one or more recurring policies (`_id` list); overlap guard rejects re-dispatch while a prior run is queued or in an active stage |
| `GET` | `/api/github_threat/token_status` | Probe all tokens in the GitHub PAT pool via the `intel` proxy domain and return aggregated `code_search`, `search`, `core` quotas alongside per-token `tokens` health |
| `GET` | `/api/github_threat/cve_history` | Query CVE radar records (cross-year paginated search: up to 5 pages / 500 repos per query with `last_finish_time - 2h` watermark early-stop when authenticated, or up to 2 pages unauthenticated; `poc_repos` retains the top 30 ranked by quality score while `poc_count` tracks deduplicated discovered repos up to 500 per CVE; includes second-level `last_pushed_at`, anti-fake-PoC scoring/flags, GHSA/CVE Services `severity`/`cvss_score`/`affected_products` enrichment, and local Nuclei/fingerprint matching); supports server-side pagination and sorting (`page`, `size` or legacy `limit`, both capped at 500; `sort_by`: `active`\|`insert_time`\|`poc_count`, defaulting to `active` by `last_pushed_at` desc) plus optional `cve_name`, `desc`, `severity`, `nuclei_matched`, `asset_matched`, `today_only` (matching today across `insert_time`/`last_pushed_at`/`pushed_at`), and `q` filters; preserves `data` as an array and returns top-level filtered `total` and unfiltered `all_total` |
| `GET` / `POST` | `/api/github_threat/cve_config` | Read or update CVE radar schedule and push filter rules (`min_severity`: `all`/`medium`/`high`/`critical`, `watch_keywords`, `only_asset_matched`) |
| `GET` / `POST` | `/api/github_threat/tools_target` / `/tools_target/update` | Manage tracked security tool repositories with 3-tier `Release` → `Tag` → `Commit` fallback, `ETag` `304` caching, per-tool `include_prerelease` toggle, and `release_assets` metadata |
| `GET` / `POST` | `/api/github_threat/hackers_config` | Read or update researcher radar schedule and tracking dimensions (`track_repos`, `track_stars`, `track_gists`) backed by baseline-diff and `ETag` `304` |
| `GET` | `/api/github_threat/hackers_history` | Query events discovered from tracked researchers with optional `github_id`, `event_type` (`repo`/`star`/`gist`), and `q` (repo/description/language) filters |

- **GitHub REST `/search/code` Validation, Quota Pacing & Change Tracking**:
  - Creating or updating tasks/policies validates unquoted query syntax—rejecting bare parentheses `()`, boolean `OR`, regex literals `/.../`, web-only qualifiers (`content:`/`symbol:`/`is:`/`stars:`/`pushed:`, etc.), more than 5 boolean operators, qualifier-only queries without search terms (except scoped file-target combinations pairing `org:`/`repo:`/`user:` with `filename:`/`path:`/`extension:`, such as `org:acme filename:.env`), and search terms exceeding 256 characters (code `1502`), while allowing quoted literals such as `"getPassword()"`.
  - `github_token` in `GET /api/system_config/general` supports single- or multi-line PAT pools and is returned masked; `POST` merges unmodified masked lines back to stored tokens. The client paces `code_search` (10 req/min), `search` (30 req/min), and `core` (5,000 req/hr) independently with automatic failover on HTTP `401`/`429`, sending `Accept: application/vnd.github.text-match+json` and `X-GitHub-Api-Version: 2022-11-28`.
  - Tasks persist `api_total_count` and `truncated`; ignored repos and noisy paths are pruned prior to Core API fetches; recurring monitors retain `hash_md5` compatibility while tracking `blob_sha` to re-surface modified files (`content_updated: true`, reset to `pending`, and alert).
  - Unrecoverable auth/syntax errors (`401`/`422`/missing token) fail fast and persist `github_task.error_msg`; partial bucket failures preserve collected findings and record `github_task.warning_msg`.
- **Dashboard & Batch Alignment**: `github_monitors` in `GET /api/dashboard/stats` counts `github_scheduler` documents; `POST /api/github_threat/tools_target` and `POST /api/github_threat/hackers_target` accept both single items and batch lists (`repo_urls` / `github_ids`).

## 10. Notifications & Nuclei Vulnerability Alert Callbacks

Global notification settings are managed via `GET` / `POST /api/system_config/general` (administrator `Token` header required) across DingTalk, Feishu, WeCom, Telegram, SMTP email, and Global Webhook callbacks.

| Field | Type | Description |
| :--- | :--- | :--- |
| `push_options` | `string[]` | Subscribed event list, now including `nuclei_vuln` (Nuclei vulnerability alert); existing configurations are backfilled once during startup migration while preserving subsequent opt-outs |
| `nuclei_push_severities` | `string[]` | Severity allowlist for Nuclei alerts (`critical`, `high`, `medium`, `low`, `info`), defaulting to `["critical", "high", "medium", "low"]` |

- **Trigger Timing & Deduplication**:
  - Regular domain/IP scans, risk cruising (`RiskCruising`), add-asset-site tasks, and scope monitoring tasks dispatch alerts after all scan phases and asset synchronization complete (`status = "done"` and `end_time` recorded). Each task sends one aggregated alert ordered by severity with up to 20 detail items (WeCom text payloads are truncated cleanly at 2,000 UTF-8 bytes).
  - Scope-bound and monitoring tasks push only newly discovered vulnerabilities absent from `asset_nuclei_result`, whereas standalone unscoped tasks push all matched findings of the task. Manual task sync (`POST /api/task/sync/`) and online template dry-runs (`POST /api/nuclei/template/test/`) do not emit alerts.
- **Global Webhook `nuclei_vuln` Payload**: When `webhook_url` is configured, `nuclei_vuln` is subscribed, and filtered findings are non-empty, ARL-Next sends a `POST` request to `webhook_url` (with `Token: <webhook_token>` header when configured):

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
  "scope_data": { "name": "Core Asset Scope", "scope_type": "domain" },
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

> Each Webhook callback includes up to 100 entries in `nuclei_results`; when exceeded, `summary.truncated` is `true`.

## 11. Custom Nuclei Templates & Online Single-Target Dry Run

Custom template lifecycle and online debugging are exposed under `/api/nuclei/template/*` (valid `Token` header required):

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/nuclei/template/create/` | `POST` | Creates a custom YAML template; accepts `content` (required) and `enable` (optional boolean, default `true`), returning `template_id` and `enable` |
| `/api/nuclei/template/update/` | `POST` | Updates an existing custom template with `template_id` and `content`; supports renaming via YAML `id` (returns `code: 999` on ID conflict) |
| `/api/nuclei/template/import/` | `POST` | Bulk imports `.yaml`/`.yml` or `.zip` templates; runs static checks followed by batch `nuclei -duc -no-color -validate` semantic validation (invalid items are rejected into `fail_details`) |
| `/api/nuclei/template/test/` | `POST` | Runs an online single-target dry run (30-second timeout); accepts `target` (required) and `content` (or stored `template_id`) |

- **Template Static & Semantic Validation Contract**:
  - `create`, `update`, and `import` validate top-level YAML mapping, `id` (`a-zA-Z0-9_.-`), `info.name`, `info.author` (string or non-empty list of strings), `info.severity` allowlist (`info`, `low`, `medium`, `high`, `critical`, `unknown`), and at least one non-empty protocol/workflow section (`http`, `requests`, `dns`, `tcp`, `network`, `ssl`, `websocket`, `whois`, `code`, `javascript`, `headless`, `file`, `workflows`).
  - When the `nuclei` binary is present on `PATH`, semantic validation additionally runs `nuclei -duc -no-color -validate` (falling back to static checks when absent). Validation errors and duplicate IDs return `code: 999` on `create`/`update`, while failed items in `import` are rejected and reported in `fail_details`.
- **Online Single-Target Dry Run (`POST /api/nuclei/template/test/`)**:
  - **Restricted Protocol Guard & Protocol-Aware Target Normalization**: Rejects templates containing restricted protocols (`code`, `headless`, `file`, `workflows`). Rejects whitespace, newlines/control characters, and leading `-` arguments. Prepends `http://` for `http` targets without a scheme (preserving `ws(s)://`/`http(s)://` for `websocket`), and strips unintended `http(s)://` schemes and paths for `dns`/`tcp`/`network`/`ssl`/`whois` templates.
  - **Proxy Alignment & Output Cleaning**: Reuses the `scan` domain proxy policy (`apply_to_nuclei`) with credentials masked in logs and output; strips ANSI escape codes and extracts structured matches via `-jle` (falling back to plain stdout parsing on legacy Nuclei builds).
  - **Response Fields**: On success (`code: 200`), `data` contains `matched`, `matched_count`, `findings` (`template_id`, `name`, `severity`, `matched_at`, `curl_command`, `extracted_results`), `target`, `output`, `returncode`, and `cost_seconds`. When `nuclei` exits non-zero, the endpoint returns `code: 999` with a concise error summary in `message` while preserving diagnostic `output` and `returncode` in `data`.
- **ASM Channel Isolation & Protocol-Based Target Routing**:
  - `nuclei_config` (supported by `POST /api/task/`, `POST /api/policy/add/`, and `POST /api/policy/edit/`) accepts `include_community` (boolean, default `true`; set `false` for custom-only scans), `severity` (community channel allowlist, default `["low","medium","high","critical"]`), `exclude_blacklist` (boolean, default `true`, community channel only), `custom_template_mode` (`all_enabled` / `selected` / `tags` / `none`), `selected_custom_templates`, `selected_tags`, and `extra_exclude_ids`.
  - The community channel enforces `-tags cve,http`, policy `severity`, and global `-eid` blocklist rules. Custom template channels bypass community `-tags`, `severity` (allowing `info`/`unknown` templates to run), and the global blocklist, routing ASM assets by protocol: `http`/`websocket` target alive web sites (including WIH-discovered sites), `tcp`/`network`/`ssl`/`javascript` also target discovered open `ip:port` endpoints, and `dns`/`whois` also target discovered subdomains. For security boundary isolation, `code`, `headless`, `file`, and `workflows` templates are blocked from online single-target dry runs and skipped before automated ASM execution with warning logs.
  - Channels are fault-isolated: an error in one channel preserves findings from succeeded channels, and channels with zero runnable templates or zero targets are skipped cleanly.
  - Findings record `template_source` (`custom` or `community`), filterable via `GET /api/nuclei_result/` and `GET /api/asset_nuclei_result/`. `POST /api/task/policy/` accepts an optional `related_scope_id` so risk cruising tasks launched from an asset group sync findings back to `asset_nuclei_result` and `asset_vuln`.

## 12. Intelligence Credential Probes (Search Engines & Query Plugins)

Passive subdomain query plugin settings (`query_plugin_config`) and search engine anti-bot cookies (`so_search_cookie` / `bing_search_cookie`) are managed via `GET` / `POST /api/system_config/general` (administrator `Token` header required). In-place connectivity probe endpoints follow the contract below:

| Endpoint / Config Path | Method | Description |
| :--- | :--- | :--- |
| `query_plugin_config.zerozone` (`GET` / `POST /api/system_config/general`) | `GET` / `POST` | ZeroZone fields: `api_key` (0.zone API key), `page_size` (`1–100`, default `100`), `max_page` (`1–100`, default `3`), `enable_site` (boolean, default `true`, supplementing results with the `site` module and TLS SANs), and `enable` (boolean, default `false`) |
| `/api/system_config/test_zerozone` | `POST` | Lightweight connectivity probe for a 0.zone API key returning today's quota summary (kept for backwards compatibility); accepts optional `{"api_key": "<key>"}` and falls back to stored `query_plugin_config.zerozone.api_key` when omitted |
| `/api/system_config/test_search_engines` | `POST` | Concurrently probes 360 Search and Bing Search reachability and anti-bot status (draft-first, does not persist to DB); accepts optional `so_search_cookie` / `bing_search_cookie` (empty string runs an anonymous check; omitted fields fall back to saved config) |
| `/api/system_config/test_query_plugin` | `POST` | Probes a single `QUERY_PLUGIN` source for reachability and credential validity (draft-first, does not persist to DB); requires `plugin` and accepts optional draft `config` plus `fofa_url` / `fofa_key` (omitted fields fall back to saved config) |

- **Search Engine Probe Contract (`POST /api/system_config/test_search_engines`)**:
  - Sends single-page requests to 360 Search and Bing Search concurrently via the `intel` proxy domain (without following external redirects) and returns `data.so`, `data.bing`, and `data.summary`.
  - Per-engine `status` values: `ok` (cookie supplied and search results parsed), `ok_anonymous` (accessible without a cookie), `anti_bot` (CAPTCHA, verification redirect, or non-Chinese Bing page incompatible with parser), and `unreachable` (network timeout or upstream HTTP error). Cookie values are masked in error messages.
- **Tiered Query Plugin Probe Contract (`POST /api/system_config/test_query_plugin`)**:
  - Executes a single-request probe via the `intel` proxy domain (~9s timeout, pagination and long retry sleeps disabled) and returns `plugin`, `ok`, `status` (`ok` / `unconfigured` / `auth_error` / `rate_limited` / `unreachable` / `unsupported`), `probe_mode` (`account` / `minimal_query` / `none`), `consumes_quota`, `latency_ms`, `message`, `quota_summary`, and `detail`.
  - **Zero-cost account endpoints first**: `fofa` (`/api/v1/info/my`), `quake_360` (`/api/v3/user/info`), `securitytrails` (`/v1/account/usage`), and `zoomeye` (`POST /v2/userinfo`) verify credentials and return quota summaries without consuming search credits.
  - **Minimal single-request queries**: `zerozone`, `hunter_qax` (using compliant `page_size=10` against reserved `nonexistent-arl-probe.invalid`), `virustotal`, `chaos`, `alienvault` (with a free `X-OTX-API-KEY`), and the remaining credential-free public sources (`anubis`, `certspotter`, `crtsh` querying `nonexistent-arl-probe.invalid` to avoid large-domain timeouts, `hackertarget`, `rapiddns`, `wayback`) execute a single minimal lookup; API keys, tokens, and credential query parameters are sanitized from all error messages.
- **ZeroZone Compatibility & Migration**: `POST /api/system_config/test_zerozone` retains its original response format (`code: 200` with `quota.domain`, `quota.site`, `today_api_search_count`; `code: 400` on failure). At runtime the plugin merges the `domain` module (`url=$.<target>`) with the optional `site` module (`url==<target>`, extracting `url`, `redirect_url`, `hostname`, `ssl_hostname`, and certificate CN/SAN domains), and existing installations receive default `query_plugin_config.zerozone` entries idempotently via `arlupdate.py` without overwriting existing settings.

## 13. Task Queue Health Diagnostics

To diagnose offline per-queue workers, zero-consumer queues, stalled consumption, or failed-restore locks, the backend exposes the following read-only endpoints (administrator `Token` required):

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/system_config/queue_health` | Returns consumption health for managed queues (`arltask_heavy`, `arltask_light`, `arlgithub`); reads the scheduler-persisted snapshot (`system_config._id="queue_health"`) overlaid with live restore lock state by default, or runs a live Celery/RabbitMQ probe when `?live=1` is passed |
| `GET` | `/api/system_config/performance` | Extends the existing concurrency response with an additive `data.queue_health` live diagnostic object (backwards compatible) |

- **`queue_health` Key Fields**:
  - `status`: `healthy`, `paused` (consumers paused during an active database restore), or `degraded` (one or more anomalies present);
  - `healthy`: boolean matching the container healthcheck contract (`false` when an enabled queue worker is offline, the broker probe fails, or `consuming == 0` outside a restore pause/lock; remains `true` during active restore or post-drop failure lock to prevent unintended `autoheal` restarts);
  - `restore_paused` / `restore_dirty_paused` / `restore_dirty_reason`: cross-container restore pause lock and dirty-restore lock state;
  - `queues.<queue>`: per-queue details including `enabled`, `target_concurrency`, `runtime_concurrency`, `online`, `consuming`, `ready`, `active`, `reserved`, `waiting_db`, `stall_streak`, and `status` (`healthy`, `disabled`, `restore_paused`, `restore_dirty_paused`, `worker_offline`, `zero_consumers`, `stalled`, `broker_error`);
  - `anomalies`: list of active anomaly items containing `queue`, `code`, `ready`, `waiting_db`, `consuming`, and `detected_at`.
