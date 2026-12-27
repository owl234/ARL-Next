# 更新日志 (Changelog)

本文档记录 ARL-Next 项目的所有重大版本演进、新特性、性能优化与漏洞修复。

> 英文版 English: [CHANGELOG_en.md](./CHANGELOG_en.md)

---

## [v1.6.2] - 2026-12-27

> 特别感谢社区师傅 **你那倾城**（策略配置任务下发与资产组绑定灵感）、**湫東坡_UP**（新建资产组手工录入小范围 IP 网段灵感）、**小饼干**（全局黑名单拦截支持通配符灵感）、**Daniel**（Web 指纹库规则贡献）以及社区贡献者 **@WeilianC**（PR #103 资产侦查目标支持粘贴 URL 解析主机名）对本版本演进与共建的支持。

### 🚀 新增功能
- **策略任务下发与资产组绑定闭环及风险巡航原子同步**（灵感致谢：**你那倾城**）：扩展 `POST /api/task/policy/` 支持 `related_scope_id` 绑定已有资产组，并在风险巡航模式新增 `use_scope_sites: true` 单请求原子打包该组全部 `asset_site` 生成结果集（派发异常自动回滚清理，避免残留孤儿结果集）；`backend/app/helpers/scope.py` 新增 `validate_risk_cruising_targets_format_and_security`、`check_risk_cruising_targets_in_scope`（按 Origin 兼容 `asset_site` 带路径站点及 `asset_ip`，统一拦截 CIDR/IP 区间与黑名单）与 `validate_task_doc_scope` 统一手动/自动同步归属校验；前端新增 `frontend/src/utils/scopeTargetCheck.js`，升级 `Policy.vue` 下发弹窗支持结果集/手工模式切换、快捷范围筛选、实时越界告警一键移除与策略风险能力摘要，`TaskList.vue` 同步失败标签支持点击重试。
- **全链路 IPv4 区间录入、并集范围判定与 Nmap 透明 CIDR 展开**（灵感致谢：**湫東坡_UP**）：在 `backend/app/utils/ip.py` 新增统一解析器 `_parse_ip_spec`、`parse_ip_interval`、`normalize_ip_target` 与 `expand_ip_target_for_nmap`，覆盖 `POST /api/asset_scope/`（新建/追加/更新）、`POST /api/task/`、`POST /api/task/policy/`、`POST /api/scheduler/` 与资产监控任务，支持全写区间（`192.0.2.1-192.0.2.15`）、跨 C 段区间（`192.0.2.250-192.0.3.5`）及同 C 段简写（`192.0.2.1-15`）；入库统一规整全写并保持区间原貌，范围归属判定统一采用闭区间并集覆盖语义，Nmap 端口扫描前自动透明拆分为精确最少 CIDR；前端 `AssetScope.vue`、`scopeTargetCheck.js` 与 `targetParse.js` 同步适配等价区间去重、展开 IP 计数与并集预检。
- **资产侦查目标支持粘贴 http/https URL 并提取主机名（#98 第一阶段）及全业务流适配**（代码贡献致谢：**@WeilianC**，PR #103）：在 `backend/app/helpers/task.py` 新增线性字符串切分函数 `url_target_to_host`（规避正则回溯与超长端口溢出），于 `get_ip_domain_list` 中提取小写主机名并按原有顺序执行黑名单、禁止域与资产组范围校验，拒绝非 `http`/`https` 协议及端口 `:0`（保留 RFC 3986 空端口写法），并限定 URL 提取主机仅匹配单 IPv4 或标准域名以拦截 IPv4 区间与 `{fuzz}` 模板穿透；`target2list` 保持不变以隔离风险巡航与添加站点入口；同步覆盖 `POST /api/task/`、`POST /api/task/policy/`、`POST /api/task_schedule/`、`POST /api/asset_domain/` 及 MCP `create_scan_task`（同步三副本 Schema 描述），前端 `TaskList.vue` 与 `Policy.vue` 同步提供 IDN 域名 URL 对齐、去歧义三语派生预告及无效 URL 实时告警与一键移除。
- **域名/站点黑名单通配符匹配与文件指纹热重载**（灵感致谢：**小饼干**）：新增 `backend/app/utils/blacklist.py`，支持 `blackdomain.txt` 通配符（`*`/`?`）规则与 `blackhexie.txt` 基于文件变更指纹的自动热重载，接入 `domain.py`、`checkHTTP.py`、`fetchSite.py`、`probeHTTP.py` 与 `asset_site_monitor.py`；`dictionary.py` 与 `SystemSettings.vue` 补齐字典保存实时刷新及前端回归测试（`blacklistDictUI.test.js`）。

### 🛠️ 性能与重构
- **企业全景测绘 TYC/ICP 双轨解耦与全出口封禁探活自愈**：重构 `backend/osint_service/clients/job_runner.py`、`proxy_router.py`、`backend/app/routes/icp.py` 与 `icp_sync_service.py`，将天眼查快轨主任务与独立 `icp_enrich` 慢轨子任务解耦（新增 `icp_task.parent_task_id` 索引），引入 `miit`/`tyc` 出口作用域隔离、约 10 分钟抖动周期探活、代理配置变更 5 秒热重载唤醒、`done` + `is_partial` 精确断点续跑及 `osint_egress_alert` 封禁/超时推送；前端 `EnterpriseTaskDetailPanel.vue`、`ProxyManagePanel.vue`、`TaskList.vue` 与 `SystemSettings.vue` 补齐父子双轨联动跳转、种子企业进度页签、全封禁探活倒计时告警栏及探活间隔/最大等待时长配置。

### 🐛 问题修复与加固
- **Issue #110 fuzz 域名黑名单绕过修复、MassDNS 发包前过滤与禁止域尾随点加固**：收紧 `backend/app/utils/domain.py` 中 `is_valid_domain` 与 `is_valid_fuzz_domain` 的 RFC 标签及字符边界，新增 `extract_fuzz_parent_domain` 与 `build_domain_block_checker`，并为 `is_forbidden_domain` 补齐协议/路径/尾随点归一化；在 `get_ip_domain_list` 的 fuzz 分支补齐父域与双中性探针黑名单/禁止域校验，在 `restart_task` 对常规域名/IP 任务重启前复核当前黑名单与禁止域策略；在 `massdns.py`（`domain_write`）与 `tasks/domain.py`（泛解析探针、单目标查询与 `_resolver`）实现发包前批次快照过滤（0 剩余直接跳过 MassDNS 执行）。
- **URL 目标周边业务流错误回显与路由边界修复**：`POST /api/asset_domain/` 显式拦截 IP 与 IP-URL 目标并返回明确报错，避免静默丢弃或误报未找到新域名；`POST /api/task_schedule/` 规整任务目标拼接以消除纯域名/纯 IP 计划任务落库首尾空格；修复 `PlanningTasks.vue` 与 `GroupAssetsDetail.vue` 仅读取 `res.message` 而吞掉后端 `res.data.error` 具体原因的问题；修正前端 `targetParse.js` 将非法 URL 误计入有效域名预告的问题并消除 `vue-i18n` 文案字面量插值冲突。

### 🛡️ 安全与配置
- **持久化卷兼容、平滑数据迁移与社区致谢归档**：`docker-compose.prod.yml`、`Dockerfile.prod` 与既有持久化卷名称/挂载路径保持不变；`backend/app/utils/arlupdate.py` 新增单次哨兵保护的幂等迁移 `migrate_osint_dual_track_and_egress_config`（为存量 `proxy_config.policies.osint` 补齐探活与等待默认值、补充 `osint_egress_alert` 推送选项并容错创建 `icp_task.parent_task_id` 索引）；同步更新中英双语 `docs/API_GUIDE*.md`、三语字典、MCP 三副本脚本及双语 `README*.md` 社区贡献墙（归档 **你那倾城**、**湫東坡_UP**、**WeilianC**、**Daniel**、**小饼干** 头像），完成全量前后端回归测试与提交前敏感信息扫描校验。

---

## [v1.6.1] - 2026-12-18

> 特别感谢社区师傅 **淡墨**（Nginx Basic Auth 挂载权限报错排查与修复灵感）、**Dong**（指纹正则 ReDoS 扫描卡死排查与防护灵感）以及社区贡献者 **@WeilianC**（PR #105 IP 类型资产组 WIH 域名监控修复）对本版本稳定性与安全加固的贡献与启发。

### 🚀 新增功能
- **Worker PID-1 进程守护、逐队列健康探针与异常诊断提示**：新增纯标准库守护器 `backend/worker_supervisor.py`（接管 `arltask_light`、`arltask_heavy`、`arlgithub`、`celery_beat` 与 `scheduler`，保留扫描队列 `500` / GitHub 队列 `700` OOM 优先级分层，支持指数退避自动拉起、高频崩溃熔断退出、冷却限频单队列定向重启与 `SIGTERM`/`SIGINT` 有序优雅停机）及 `backend/app/utils/worker_health.py`（按 MongoDB 并发配置逐一校验已启用队列的 Celery inspect 与 RabbitMQ `consuming > 0` 状态，替换 `docker-compose.prod.yml` 中的单节点 ping 探针，并经共享备份卷文件锁 `.restore_pause.lock` 与脏库标记 `.restore_dirty_pause.json` 对齐备份恢复暂停态以规避 `autoheal` 误重启）；新增 `GET /api/system_config/queue_health`（支持 `?live=1` 实时探测）并在 `GET /api/system_config/performance` 增量返回 `data.queue_health`；前端新增 `frontend/src/utils/queueHealth.js`，在 `TaskList.vue` 与 `SystemSettings.vue` 按需展示队列异常/恢复锁定诊断提示并同步中/英/俄三语文案与双语 `docs/API_GUIDE*.md` 第 13 节。
- **在途扫描任务心跳停滞限频告警**（排查与防护灵感致谢：**Dong**）：`backend/app/scheduler.py` 新增 `_check_inflight_heartbeat_stall`（可配 `ARL_INFLIGHT_STALL_ALERT_SECONDS`，默认 3600s、冷却 30 分钟），对仍处于 Celery `active` 槽位但心跳长期未更新的任务写入 `syslog` 诊断告警供人工核查（不自动强制终止超长扫描任务）；`backend/app/tasks/github.py` 为 `github_task_task` 与 `github_task_monitor` 接入 `TaskHeartbeat(interval=60)` 保活。

### 🛠️ 性能与重构
- **指纹预检锚点扩展与零截断全文 Simhash 优化**（排查与优化灵感致谢：**Dong**）：`fingerprint_cache.py` 扩展 Aho-Corasick 预筛提取逻辑，支持从正则子句（`~=`/`~`）提取正向必现字面量锚点并择优选择 `&&`/`||` 必要析取分支（保证不误短路）；新增 `backend/app/utils/simhash_helper.py`（`compute_body_simhash`，供 `fetchSite.py` 与 `commonTask.py` 共用），`<= 256 KiB` 正文沿用既有 `simhash.Simhash` 保持存量兼容，`> 256 KiB` 超大正文切换为零截断全文 8 字节直方图 64-bit Simhash，缓解超大页面计算耗时抖动并保留中间正文变更检测能力。
- **任务列表核心/投资与资产统计胶囊多主题配色重构**：`TaskList.vue` 拆分企业测绘「核心/投资」独立语义类名，为 6 维资产统计胶囊补充 Fluent 2 浅色/深色/壁纸多主题语义配色与 0 值视觉降噪（`is-zero`），并修复 scoped 样式中 `:global(body.dark-mode ...)` 选择器截断泄漏问题。

### 🐛 问题修复与加固
- **Nginx Basic Auth（`.htpasswd`）挂载权限自愈、容器可读预检熔断与前端错误透传**（排查与修复灵感致谢：**淡墨**）：加固 `start-prod.sh`（新增 `ensure_frontend_htpasswd`、`ensure_frontend_nginx_conf`、`verify_frontend_basic_auth_readability` 以 `nginx` uid 101 核验容器可读性，并确保 `./certs` 权限 `0755`）与 `updater/updater.py`（新增 `_ensure_dir_traversable` 与 `_has_valid_htpasswd_entry`，显式收敛 `./frontend` 目录 `0755`、`.htpasswd` 与 `default.conf.prod` 文件 `0644`，开启前增加容器内可读性预检熔断并在 `nginx -t` 或 `nginx -s reload` 失败时原地回滚），规避严格 `umask` 或存量 `0600` 权限引发的 HTTP 500；`Layout.vue` 透传后端具体错误原因，开启失败时保留配置弹窗便于修正重试。
- **指纹正则 ReDoS 超时预算防护与 26 条内置高危规则平滑清洗**（排查与防护灵感致谢：**Dong**）：在 `backend/requirements.txt` 引入 `regex>=2024.11.6`（缺失时安全回退标准库 `re`），在 `backend/app/services/expr.py` 与 `fingerprint.py` 新增 `RegexBudget`、`regex_budget_scope` 与 `slice_regex_text`（单次匹配 `200ms` 硬超时、单站点正则总预算 `1.5s`、超大正文 `512 KiB` 头尾 `384+128 KiB` 双端窗口），缓解恶意或复杂正则灾难性回溯导致的 Worker 卡死；在 `backend/app/dicts/webapp.json` 清洗 26 条内置高危/坏语法规则，并在 `backend/app/utils/arlupdate.py` 补充幂等原地修复映射 `REDOS_REMEDIATION_RULES`（仅在存量规则精确命中旧内置值且未删除时替换，保留用户手动定制）。
- **反向僵尸槽位驱逐、队列停滞自愈与入槽即时脱离 `waiting`**：`scheduler.py` 新增 `evict_reverse_zombie_slots`（自动驱逐数据库已终态或已删除但仍占据 Celery `active` 槽位的孤儿任务）与 `monitor_worker_queue_health`（落库队列健康快照，并在确认零消费者或连续零推进停滞达到阈值后向 PID-1 守护器下发冷却限频的单队列定向重启）；`celerytask.py` 补充 `broker_connection_max_retries=None`、`broker_heartbeat=30`、`worker_cancel_long_running_tasks_on_connection_loss=True`、空安全 `sigterm_handler` 及清理前原子 `waiting -> running` 状态切换；`task_recovery.py` 补充活跃任务元数据提取，`backup_workers.py` 将恢复暂停锁与脏库标记统一落盘至共享备份卷。
- **IP 类型资产组 WIH 域名恢复保存与范围回退二次核验加固**（代码贡献致谢：**@WeilianC**，PR #105）：合入 PR #105，修复 IP 类型资产组在 `domain_array` 为空时 WIH 发现的域名记录被误丢弃的问题（保留资产组存活、站点与黑名单校验）；跟进加固将 `AssetWihMonitor._scope_domain_array` 与 `asset_cascade_service._normalize_scope_arrays` 口径对齐（兼容历史 mixed 资产组 `domain_array` 为 `None` 或缺失时的 IP/域名分拣回退），统一 `domain_in_scope_domain` 大小写与空白归一化，并在 `AssetWihUpdateTask.run_wih_domain_update` 增加最新域名范围二次核验、黑名单过滤与去重。

### 🛡️ 安全与配置
- **持久化卷兼容、依赖增量与回归验证**：`docker-compose.prod.yml` 仅调整 `arl-worker` 入口（追加 `exec`）与健康检查命令（切换为 `python3 -m app.utils.worker_health`），全部持久化卷名称与挂载路径保持不变；`backend/requirements.txt` 增量引入 `regex>=2024.11.6`；`arlupdate.py` 内置指纹规则清洗迁移幂等且不覆盖用户定制；双语 `README*.md` 归档并补充社区贡献者致谢（**淡墨**、**Dong**、**WeilianC**），全量 282 项前端单测与 55 项本次变更后端回归测试全部通过。

---

## [v1.6.0] - 2026-12-15

> 特别感谢社区师傅 **彼岸花**（站点时间线笔记灵感）、**H0ng**（任务 Excel 导出弹窗排版校正建议）与 **Felix**（一键系统更新异常排查与修复灵感）对本版本演进提供的启发与反馈，同时感谢社区赞助者 **Black Man** 的支持。

### 🚀 新增功能
- **站点时间线笔记（独立集合跨页共享与全链路只读联动）**（灵感致谢：**彼岸花**）：新增独立 `site_note` 集合（`arlupdate.py` 补充非唯一复合索引）、`backend/app/services/site_note_service.py` 与 `backend/app/routes/site_note.py`（`GET/POST /api/site_note/`、`POST /api/site_note/update/`、`POST /api/site_note/delete/`、`POST /api/site_note/batch_add/`）；在资产搜索、任务详情与资产组详情三页统一上线「笔记」列（`SiteNoteCell.vue`）、右侧时间线笔记抽屉（`SiteNoteDrawer.vue`）、`has_note` / `note` 筛选及批量追加弹窗（`BatchSiteNoteModal.vue`），并同步接入单任务/批量 Excel 导出（`export.py`、`task_excel_export.py`）、全链路资产画像抽屉（`ChainDrawer.vue`）及 MCP `get_asset_profile` / `search_assets` 只读返回。
- **资产搜索四档数据范围筛选与 MCP 多作用域检索**：新增公共范围解析模块 `backend/app/helpers/asset_scope_filter.py`，为全部 13 张 `asset_*` 路由与 `/api/asset_overview/count` 统一接入 `scope_ids`（单次上限 100）与 `group_id`（含 `unassigned` 与空集团零回退短路），并批量补齐 `scope_name` / `group_name`；前端 `AssetSearch.vue` 新增四档数据范围栏（全库 / 全部已纳管资产组 / 按集团 / 指定资产组）与 URL 双向同步、跨组归属列及口径提示，并联动仪表盘已纳管下钻、资产组页集团检索入口及资产组详情 Nuclei 严重级别筛选；同步扩展 MCP `search_assets` 与 `get_attack_surface_summary` 支持 `scope_ids` / `group_id`（同步双副本 `mcp-server/server.py` 与 `frontend/public/mcp/server.py`）。
- **全站 Fluent 2 明暗视觉升级与企业色板**：收敛默认主题为 Fluent 微软蓝（`#0F6CBD`，深色提亮 `#479EF5`）与 5 组企业预设色板（含历史预设平滑迁移至 `theme.js` v3），重构浅色侧栏与仪表盘总览布局及双模式图表配色，全面收敛各业务视图深色模式对比度与高密度表格溢出；同步升级 `Login.vue` 柔和主题适配、右上角主题/语言切换、智能聚焦、回车跳转、Caps Lock 提示、401 密码回焦、429 `Retry-After` 倒计时与安全站内 `redirect` 回跳。
- **ARTEX MCP 与资产同步双语接入指南及全站双语截图刷新**：新增 `docs/ARTEX_MCP_GUIDE.md` 与 `docs/ARTEX_MCP_GUIDE_en.md`（覆盖三协议接入、配套技能包导入、`task:dispatch` 双门禁与 `/mcp/scopesentry` 资产同步）；全量刷新双语 `README*.md`、`docs/QUICKSTART*.md` 与 `docs/ARTEX_MCP_GUIDE*.md` 的 Fluent 2 截图（新增深色总览、资产搜索四档范围筛选、站点时间线笔记抽屉、统一调度中心与批量 Excel 导出弹窗 5 张新图，首屏启用 `<picture>` 明暗自适应，清理 4 张冗余旧副本），并升级 `tools/make_social_preview.py` 为 Fluent 蓝系平滑光晕/阴影重绘 `img/social-preview.png`。

### 🛠️ 性能与重构
- **端口扫描存活探测收敛为 `skip`/`probe` 两档并默认 `-Pn` 直扫**：简化 `portScan.py`、`policy.py`、`domain.py`、`ip.py` 与前端任务/策略表单的主机存活策略，移除易误跳禁 Ping 非标端口主机的 `auto` 档位，默认采用 `skip`（`-Pn` 直扫），扫描稀疏大网段时保留手动切换 `probe`（`-PE -PS`）并新增大网段数量提醒（`targetParse.js`）；`arlupdate.py` 新增幂等迁移 `migrate_host_discovery_auto_to_skip` 将存量活跃策略与调度配置中的 `auto` 平滑迁移为 `skip`（不改写历史任务审计原值）。
- **CVE 雷达服务端分页、活跃度排序与采集上限扩充**：重构 `github_threat.py` 与 `GithubManage.vue` CVE 漏洞雷达为服务端真分页与按最近 PoC 活跃度（`last_pushed_at`）排序，补充 `today_only` / `asset_matched` 服务端筛选与防乱序请求令牌；`github_threat_monitor.py` 扩充搜索翻页上限（鉴权 5 页 / 匿名 2 页，每页 100 条）、引入 2 小时游标重叠窗口与每 CVE 最多 30 条 PoC 展示 / 500 条去重键上限；`arlupdate.py` 新增 `backfill_cve_last_pushed_at` 与 `github_cve_history` 活跃度复合索引。
- **资产搜索页与任务 Excel 导出弹窗交互重构**（排版校正致谢：**H0ng**）：`AssetSearch.vue` 收敛顶栏胶囊与 Hero 布局、外置高频高级筛选栏并统一表格语义标签与虚拟滚动渲染；优化 `TaskExcelExportModal.vue` 分组卡片排版结构、工作表计数与跨页任务复核清单交互体验。

### 🐛 问题修复与加固
- **一键系统更新 Python 3.6 兼容、多槽状态令牌与全链路自愈加固**（排查与修复灵感致谢：**Felix**）：修复 `updater/updater.py` 在 CentOS 7 等 Python 3.6 宿主机上的标准库/语法不兼容问题（避免 3.7+ 语法与 `ThreadingHTTPServer` 缺失），并在 `.github/workflows/release-images.yml` `arl-web` 推送前冒烟门禁与 `start-prod.sh` 重启前预检中强制执行 Python 3.6 AST 与导入校验；`updater_token.py` 升级为带文件锁的 16 槽位并发状态令牌池，缓解多标签页并发查询互相覆写令牌引发的鉴权失效；`updater.py` 与 `start-prod.sh` 补齐 `DEPLOY_LOCK_FILE` 互斥锁（部署在途返回 HTTP 409 `deploy_in_progress`）、前端容器未重建时的 Nginx 热重载校验及 `SystemUpdatePanel.vue` 状态机/三语文案加固。
- **跨资产组隔离级联删除与整型范围查询修复**：加固 `asset_cascade_service.py` 在跨资产组多选删除时按每条记录真实 `scope_id` 隔离执行级联清理，规避跨组越界删除；修复 `ARLResource` 同时传入整型 `__gt` 与 `__lt` 条件时后者覆盖前者的问题，并为 `asset_url` 补齐 `content_length` 区间过滤参数。
- **CVE 雷达推送送达标记修正与前端全量单测对齐**：`push.py` 的 `unified_push` 改为返回真实投递布尔结果，`github_threat_monitor.py` 仅在至少一个渠道实际送达时才标记 `push_sent=True`（并在 72 小时重试窗口内允许失败补推）；同步补齐 5 份历史前端 VM 测试夹具，全量 273 项前端单测与 90 项变更相关后端单测全部通过。

### 🛡️ 安全与配置
- **一键更新接口请求体上限与超时防护**：`updater/updater.py` 为 HTTP 请求套接字增加 `15s` 超时与 `64 KB` JSON 请求体上限防护，并在双语 `docs/API_GUIDE*.md` 中同步记录 `deploy_in_progress` 冲突码、站点笔记路由、多作用域参数与 `host_discovery_mode` 两档语义。
- **持久化卷与存量数据向下兼容**：`docker-compose.prod.yml`、`Dockerfile.prod` 与既有持久化卷名称/挂载路径保持不变；新增 `site_note` 集合索引、`backfill_cve_last_pushed_at` 与 `migrate_host_discovery_auto_to_skip` 均具备幂等容错机制；同步在双语 `README*.md` 致谢区归档社区贡献者与赞助者头像并完成全量敏感信息扫描校验。

---

## [v1.5.4] - 2026-12-09

### 🚀 新增功能
- **MCP 多协议接入（Streamable HTTP `2025-06-18`）、11 工具升级与 ARTEX 技能导出**：`mcp_server.py` 新增 Streamable HTTP 端点（`POST/DELETE /mcp` 及 `/mcp/http`，支持 `2025-06-18` / `2025-03-26`、`Mcp-Session-Id` 会话维护、`chunked` 编码与 `null` 参数兼容、`X-API-Key` 多头鉴权），保留 Legacy SSE（`2024-11-05`）与本地 Stdio 桥接；标准工具集扩展至 **11 项**（新增 `get_attack_surface_summary` 13 维攻击面鸟瞰与 `list_enterprises` 企业测绘列表，`list_asset_groups` 补齐 13 维资产计数，`search_assets` 扩展至 10 类资产、结构化筛选、`page` 真分页与 `total_matched`，单次检索上限 `max_search_limit` 放宽至 `1–1000` 并动态同步工具 Schema）；新增 `GET /api/mcp/export_artex_skill`（支持 `format=zip` 导出配套 `SKILL.md`），并同步更新 `Layout.vue`、`McpCenter.vue`、`frontend/default.conf.prod`、双副本 `server.py` / `SKILL.md` 与中/英/俄三语字典。
- **`/mcp/scopesentry` 只读兼容端点（ARTEX 原生资产同步）**：新增 `backend/app/mcp_scopesentry.py`，实现 `list_projects_data`、`get_project`、`list_tasks` 与 `list_assets`（支持资产组与扫描任务双维度及 `subdomain`/`asset`/`app` 三类资产偏移分页切片）；在 `mcp_server.py` 中以独立路由与会话 `flavor` 同标准 11 工具隔离，复用 `asset:read` Scope、全局 `tool_switches` 映射（`list_projects_data`/`get_project` → `list_asset_groups`、`list_tasks` → `list_tasks`、`list_assets` → `search_assets`）、分钟速率配额与 `scopesentry:*` 审计日志；`McpCenter.vue` ARTEX 页签新增兼容地址复制卡片。
- **搜索引擎与 `QUERY_PLUGIN` 分层探测、AlienVault API Key 支持及原位批量校验**：新增 `intel_probe_service.py` 与 `POST /api/system_config/test_search_engines`、`POST /api/system_config/test_query_plugin`（保留 `test_zerozone` 向下兼容），草稿优先不自动落库并显式经 `intel` 代理域发起探测；`fofa`/`quake_360`/`securitytrails`/`zoomeye`（`POST /v2/userinfo`）优先调用免扣额度账号接口并返回余量，其余源执行单次轻量查询（`hunter_qax` 使用 `page_size=10`，`crtsh` 使用 `.invalid` 保留域与 `502`/`503`/`504` 一次短重试）；`alienvault` 插件支持 `X-OTX-API-KEY`，`arlupdate.py` 新增一次性幂等迁移 `migrate_query_plugin_alienvault_key`（保留存量开关），`config.yaml.example` 与 `config.py` 默认关闭 `alienvault` 与受 Cloudflare 拦截的 `anubis`，`proxy_service.py` 补齐 `api.zoomeye.ai` 与 `0.zone` 代理域提示；`SystemSettings.vue` 新增 `INTEL` 代理域快捷标签、模块级批量测试（并发上限 4、扣额度确认清单、实时进度汇总与中途停止）及单卡原位测试。
- **RabbitMQ 固定节点名、任务队列重启自愈与孤儿排队对账**：`docker-compose.prod.yml` 为 `rabbitmq` 固定 `hostname: rabbitmq` 与 `RABBITMQ_NODENAME=rabbit@rabbitmq`（保留 `rabbitmq_data` 卷名不变），规避容器重建时因随机容器 ID 变更遗弃 Mnesia 历史队列消息；新增 `backend/app/helpers/task_recovery.py` 并在 `scheduler.py` 接入 `reconcile_task_queues`，结合 MongoDB（`task`/`github_task`）、RabbitMQ 被动队列探测与 Celery `active()`/`reserved()` 快照执行 fail-closed 对账：队列存在 `ready` 消息、无消费者（含备份恢复暂停）或探测失败时暂缓收敛，队空且目标队列组全部在线消费者完成 `active()`/`reserved()` 双响应后，原地恢复中断任务（默认最多 2 次，可配 `ARL_TASK_MAX_RECOVERY_ATTEMPTS`，超限保留半程资产收敛为「异常失败」）并按 FIFO 补发孤儿「排队中」工单（不耗重试次数，不回溯历史 `error` 任务）。

### 🛠️ 性能与重构
- **MCP 服务端并发线程池、短期缓存与 8 组复合索引**：`mcp_server.py` 与 `backend/start_mcp_prod.sh` 引入 24 线程专用执行池、可配 MongoDB 连接池上限（`ARL_MONGO_MAX_POOL_SIZE`）与非阻塞异步审计写入；`mcp_asset.py` 与 `mcp_security.py` 增加攻击面鸟瞰/资产画像 30s 缓存与策略 5s 缓存，`search_assets` 投影排除站点 `headers` 字段、经 `stat_finger` 反解精确指纹并通过 `limit+1` 探针返回 `truncated`；`get_asset_profile` 支持可选 `scope_id` 资产组索引切片、B-Tree 精确快路径、共享 CDN/WAF 同 IP 旁站隔离及 `asset_cert`/`asset_service`/`site.ip` 兜底；`arlupdate.py` 新增 8 组非唯一复合索引（`asset_site`×2、`asset_service`、`asset_npoc_service`、`asset_fileleak`、`asset_stat_finger`、`asset_wih`、`asset_cip`，均 `background=True` 容错创建）；Nginx 暴露免 Basic Auth 的 `GET /mcp/health` 探活端点，MCP 中心新增 `300/min` 多并发只读预设。
- **CI 官方基础镜像按需同步与 Worker 就绪探活优化**：`.github/workflows/release-images.yml` 在常规 Tag 发版时若 ACR 已存在目标官方基础镜像（`mongo`/`rabbitmq`/`autoheal`）则跳过覆写，仅缺失或手动 `workflow_dispatch` 勾选 `push_official_images` 时推送，降低应用升级触发基础设施无谓重建的风险；`start-prod.sh` 新增 `wait_worker_ready()` Celery 消费者探活，采用 wall-clock 计时（`SECONDS`）、非负整数超时校验与截止时刻末次探活。

### 🐛 问题修复与加固
- **任务终态重复投递保护、世代校验与原生重投熔断**：`celerytask.py` 新增 `celery_id` 世代校验（豁免复用原任务 ID 的 `DOMAIN_TASK_SYNC_TASK`）、`setup_task_context` 守卫与 AMQP 原生 `redelivered` 恢复上限熔断；将 `allow_after_done` 收口为仅保留 `DOMAIN_TASK_SYNC_TASK`，为 `asset_site_update_task` 与 `asset_wih_update_task` 补充终态早退守卫，避免重复投递触发 `clean_task_data` 误清已完成任务数据；熔断更新增加 `$nin: [DONE, STOP, ERROR]` 与 `modified_count` 竞态校验，并补齐临时文件清理、发包互斥槽位释放与监控 `next_run_time` 延后（`+60s`）；`poc.py` 与 `asset_site.py` 入口调整为终态拦截以兼容中断重投。
- **`arl-mcp` 优雅停机审计落盘与 ScopeSentry 非 HTTP 服务去重**：`backend/start_mcp_prod.sh` 补充 `exec` 避免 `bash` 滞留 PID 1；`mcp_server.py` 注册 `SIGTERM`/`SIGINT` 处理并以 `stop_event.wait()` 规避 Python 3.12+ 下活跃 SSE 或空闲 TCP 取消 `serve_forever()` 导致的停机死锁，限时排空 SSE 与 Streamable HTTP 在途 RPC 并循环 `flush_audit_logs()`；`ss_list_assets(asset_type="asset")` 改为仅查询统一 `service`/`asset_service` 集合，消除 NPoC 非 HTTP 服务重复导出。
- **MCP 分页边界、试跑台与审计深链修复**：`mcp_asset.py` 收敛 `page`/`skip` 上限并在到达 `max_page` 时返回 `has_more=False`（保留 `truncated`），补充 `skip >= total` 短路（含 `build_enterprise_profile`）、`isascii() and isdigit()` 端口解析防护（规避 Unicode 数字触发 500）及 `build_asset_profile` 非法 `task_id` 返回 400；`McpCenter.vue` 修复在线试跑台重复 `v-else-if` 导致 `limit` 输入框未渲染的问题；`mcpCredentials.js` 修复 `extractAuditPivot` 将 `scope_id`/`policy_id` 误作 `taskId` 的错链、补齐 `get_asset_profile` 资产组跳转、将 `npoc_service` 跳转对齐至统一 `service` 页签，并将原始正则兜底限定在 JSON 截断时触发；`tools/list` 捕获 `MCPRequestError(503)` 避免静默断连；`record_mcp_audit` 对非 `dict` 参数防御降级。

### 🛡️ 安全与配置
- **MCP 协议护栏、受控调度与情报探活防泄漏**：`mcp_server.py` 在 Streamable HTTP 通道拒收非 `notifications/*`（及空事件名 `"notifications/"`）的无 `id` 或 `id: null` 请求，防止绕过并发上限与会话配额；`_normalize_jsonrpc_request` 校验前先对 `method` 去空白；补齐 Streamable HTTP 与 SSE `429` 审计日志的 `scopesentry:` 前缀与 `target` 提取；`create_scan_task` 增加可选 `scope_id` 边界校验与 10 分钟幂等去重；`intel_probe_service.py` 在 `_probe_fofa` 传入自定义 `fofa_url` 且省略 `fofa_key` 时拒绝携带已落库 `Config.FOFA_KEY` 外发，Bing 3xx 重定向限定 `https` 并捕获 `urljoin`/`urlparse` 的 `ValueError`。
- **编排参数透传、双语文档与回归测试**：`docker-compose.prod.yml` 为 `arl-mcp` 与 `arl-worker` 透传 `.env` 运行参数（`ARL_MCP_*`、`ARL_MONGO_MAX_POOL_SIZE`、`ARL_TASK_MAX_RECOVERY_ATTEMPTS`、`ARL_WAITING_REQUEUE_GRACE_SECONDS`，全部持久化卷保持不变）；修正双语 `docs/API_GUIDE*.md` 中 `/mcp/sse` 与 `/mcp/message` 误标免鉴权的表格项并同步 `README*.md`、`mcp-server/README*.md`；补充/更新前后端、Stdio 与队列恢复回归测试及 `tools/verify_mcp_e2e.py`（含修复 `test_wih_api_probe.py` 存量夹具缺少 `logger` 的问题）。
- **升级与运维注意**：首次从 `v1.5.3` 及更早版本升级时，`arl-rabbitmq-prod` 固定节点名为 `rabbit@rabbitmq` 后会在原 `rabbitmq_data` 卷内新建 `mnesia/rabbit@rabbitmq` 目录（历史随机容器 ID 目录保留不删，在途任务由 `task_recovery` 对账补发，建议在任务空闲时段升级）；若日常运维中单独重建 `arl-mcp-prod` 而未重启前端容器，需执行 `docker exec arl-frontend-prod nginx -s reload` 刷新 Nginx 缓存的上游容器 IP（全量升级脚本会重启前端，不受影响）。

---

## [v1.5.3] - 2026-12-04

### 🚀 新增功能
- **GitHub 监控多 Token 池、五通道泄露检索与 WIH 凭据风险分级**：新增 `github_client.py`（支持单/多行 GitHub PAT 池脱敏回显与合并保存，按 `code_search`/`search`/`core` 三桶独立节流并在 `401`/`429` 时自动切备）、`github_channels.py`（扩展 `code`/`commit`/`issue`/`repo`/`gist` 五通道组合检索）、`github_secret_scanner.py`（结合 WIH 规则与熵值校验实现 `high`/`medium`/`low` 风险分级及 `push_min_risk` 分级告警）与 `github_templates.py`（`creds`/`cloud_aksk`/`db_dsn`/`sensitive_files`/`api_internal` 五类渗透泄露意图模板）；新增 `GET /api/github_result/intent_templates/` 与 `GET /api/github_result/raw_content/`（上限 384 KB 及最近 5 条 Commit 按需拉取），并在 `GithubManage.vue`、`SystemSettings.vue` 与中/英/俄三语字典同步升级研判界面与多 Token 配置。
- **Docker Hub 与阿里云 ACR 双镜像源分发及受控在线切源**：将原 `aliyun-docker.yml` 重构为 `.github/workflows/release-images.yml`（配套 `plan_release.py`、`install_skopeo.sh`、`push_oci_fanout.sh`），采用「一次构建本地 OCI → `skopeo` v2s2 退避重试扇出推送与远程 Digest 校验」架构同步交付至阿里云 ACR（国内默认）与 Docker Hub（海外 `docker.io/owl234`），具备并发锁、分服务缓存隔离、`arl-web` 推送前容器冒烟门禁、预发布标签不覆盖 `:latest` 保护及双语 Release Notes 自动提取；参数化 `docker-compose.prod.yml`（保留持久化卷与默认 ACR 行为），`start-prod.sh` 新增 `--source` / `--tag` 持久化写入 `.env`、`ARL_SKIP_PULL` 及海外裸机跳过国内加速源；`SystemUpdatePanel.vue` 与 `updater/updater.py` 新增镜像源可视化及受控官方双源切换（`GET /update_stream/source_status`、`POST /update_stream/set_source`）。
- **零零信安（0.zone）被动子域名信息收集插件与连通性探活**：新增 `backend/app/services/dns_query_plugin/zerozone.py`，支持 `domain`（`url=$.<target>`）与可选 `site`（`url==<target>`，提取 `url`/`redirect_url`/`hostname`/`ssl_hostname` 及 TLS 证书 CN/SAN）双源融合采集与点分边界严格过滤，统一经 `intel` 代理域发起请求；新增 `POST /api/system_config/test_zerozone` 轻量探活与今日配额查询接口、`config.py` 非破坏性插件默认合并（`merge_query_plugin_config`）及 `arlupdate.py` 一次性幂等迁移（`migration_query_plugin_zerozone`），并在 `SystemSettings.vue` 同步提供配置与配额探测入口。

### 🛠️ 性能与重构
- **GitHub 威胁情报三雷达重构与泄露弹窗交互精简**：重构 `github_threat_monitor.py` 与 `github_threat.py`——CVE 雷达新增跨年检索、多 PoC 聚合（`poc_repos`）、反假 PoC 质量评分、GHSA/CVE Services 富化（`severity`/`cvss_score`/`affected_products`）、本地 Nuclei/指纹资产联动与可配推送过滤；武器库监控支持 `Release` → `Tag` → `Commit` 三级回退、`ETag` `304` 零配额缓存与单工具 `include_prerelease` 开关；研究员监控新增 `repo`/`star`/`gist` 基线差集与 `ETag` `304` 追踪；`arlupdate.py` 补齐 `github_result`、`github_monitor_result`、`github_hash`、`github_cve_history` 与 `github_hackers_history` 复合索引；`GithubManage.vue` 精简扫描与策略弹窗交互（移除资产组下拉并修正 Cron 预设）。
- **在线更新并发保护、两阶段暂存拉取与版本检测加固**：将 `updater/updater.py` 升级为 `ThreadingHTTPServer`，引入并发更新锁（HTTP 409 防止在途日志被覆盖）、锁定版本标签拦截（`pinned_tag`）、两阶段暂存拉取（缓解拉取失败导致的容器状态撕裂）与 Basic Auth 跨升级保留；`system_config_service.py` 修正预发布版与补丁版本号比较并补齐 GitHub Releases `302` 重定向回退以缓解匿名 API 限流；`SystemUpdatePanel.vue` 增加跨国高延迟轮询并发防重入保护。

### 🐛 问题修复与加固
- **Ubuntu 26.04 初次部署 `timeout` SIGTTOU 挂起修复与 `apt`/Compose 兼容加固**：在 `start-prod.sh` 的 `run_with_spinner` 与 `run_cmd_with_timeout` 中强制 `</dev/null` 切断交互式 stdin，探测并优先启用 `--foreground` 与 `-k 5`，规避 Ubuntu 26.04 `rust-coreutils` `timeout` 导致的 `apt-get` 进程组挂起死锁（兼容 GNU coreutils 与 BusyBox）；为 `apt-get` 统一注入 `DEBIAN_FRONTEND=noninteractive`、`NEEDRESTART_SUSPEND=1`、`DPkg::Lock::Timeout=60` 与 `confdef/confold` 非交互参数，在 Compose 安装链路探测兼容 `docker-compose-plugin` 与 `docker-compose-v2`；补齐 Docker Hub `429` 快速识别与 120s 严格后端就绪探针。
- **仪表盘漏洞严重级别跳转与资产搜索 KeepAlive 深链联动修复**：抽离 `frontend/src/utils/assetFilters.js` 的 `parseAssetSearchDeepLink()` 解析外部深链 query（兼容 `npoc_service` → `service` 别名与类型化筛选值，普通切页保留 KeepAlive 缓存态）；修复 `Dashboard.vue` 总资产/今日新发现卡片与漏洞严重级别环形图扇区及图例点击跳转，并加固 `AssetSearch.vue` 在 KeepAlive 激活与路由变更下的深链筛选同步。
- **GitHub 检索语法校验、变更感知与插件布尔配置修正**：加固 `githubSearch.py` 引号外 REST `/search/code` 语法校验（放行双引号字面量与 `org:`/`repo:`/`user:` + `filename:`/`path:`/`extension:` 作用域文件查询），支持 `size` 分片、前置噪声剪枝、基于 `blob_sha` 的同文件内容变更重提（`content_updated: true`）、周期策略防重入拦截及 `error_msg`/`warning_msg` 透出；修复 `dns_query.py` 将显式 `False` 布尔配置项误判为未配置的问题。

### 🛡️ 安全与配置
- **前端网关 Nginx 升级至 `1.30.8` 并保留 Debian Bookworm 运行环境**：`frontend/Dockerfile.prod` 保留旧内核兼容的 `debian:bookworm-slim`（glibc）运行环境，经官方签名源安装并固定 `nginx=1.30.8-1~bookworm` 及配套动态模块，复用官方容器入口脚本与 `STOPSIGNAL SIGQUIT`（PR #100）。
- **凭据脱敏、受控切源边界、双语文档与自动化回归验证**：`GET /api/system_config/general` 对多行 `github_token` 池脱敏回显，`zerozone` 探活与异常日志对 API Key 做脱敏处理；`updater/updater.py` 仅允许 `aliyun`/`dockerhub` 白名单切源并拒绝覆盖 `.env` 自定义私有仓；同步更新中英文 `README*.md`、`docs/QUICKSTART*.md` 与 `docs/API_GUIDE*.md`，并新增双仓交付、Ubuntu 防挂起、零零信安插件、GitHub 监控及仪表盘深链前后端回归测试。

---

## [v1.5.2] - 2026-11-25

### 🚀 新增功能
- **资产侦查任务批量与单任务多工作表 Excel 导出**：后端新增 `POST /api/export/batch/` 与流式构建服务 `task_excel_export.py`，支持将 1~100 个侦查任务合并导出为单个多工作表 `.xlsx` 报告（保留原有 `GET /api/export/<task_id>` 向下兼容），覆盖 13 个资产维度（默认预选核心与风险 8 维，其余 5 维按需可选）；支持跨任务按维度主键去重合并并聚合「来源任务」列、按 `(task_id, ip, port_id)` 融合 `service` 集合并兼容补齐历史任务 `ip.port_info` 端点，资产统计与去重口径保持一致；采用 `openpyxl` `write_only` 流式写入、自动跳过空维度（全空兜底保留「任务概览」）、标注进行中任务快照并通过 `X-Export-Truncated` / `X-Export-Truncated-Sheets` 响应头通报单工作表 50,000 行截断；前端新增 `TaskExcelExportModal.vue` 统一接入批量操作条与单行导出入口（含跨页勾选对象复核清单与截断告警提示），同步更新中/英/俄三语文案与双语 `docs/API_GUIDE*.md`。
- **任务资产产出多维筛选与高级数值比较补齐**：后端 `GET /api/task/` 新增 `asset_yield`（`has_asset` / `no_asset`，其中 `no_asset` 限定 `done`/`stop`/`error` 终态任务）与 `asset_types` 6 维（`site`/`domain`/`ip`/`wih`/`vuln`/`nuclei`）OR 筛选，经 `$and` 与状态及数值条件正交组合，非法维度输入时 Fail-Closed 返回空集；前端 `TaskList.vue` 常驻检索栏新增「资产产出」组合筛选器，补齐 IP、风险与 Nuclei 高级数值筛选参数并修复单下划线 `_gt`/`_lt` 传参失效问题（修正为 `__gt`/`__lt`），同步三语文案与双语 API 文档。

### 🛠️ 性能与重构
- **低内存自适应运行档位与 Puppeteer 串行轮转重构**：`docker-compose.prod.yml` 与 `backend/start_web_prod.sh` 参数化 `ARL_WEB_WORKERS`、`MONGO_WT_CACHE_GB` 与 `PUPPETEER_MAX_REQUESTS`（保留 `mongo_data_v7` 等持久化卷与既有默认行为），`start-prod.sh` 在宿主机物理内存 `≤ 4608MB` 时仅补缺写入 `.env` 轻量默认值（`ARL_WEB_WORKERS=2`、`MONGO_WT_CACHE_GB=0.5`、`PUPPETEER_MAX_REQUESTS=100`）；`arl-puppeteer` 增设 `init: true` 并将 `oom_score_adj` 调至 `600`（高于扫描 Worker `500`）；`puppeteer_server.js` 浏览器轮转改为先排空在途页面、销毁回收旧进程组后再启动新实例的串行状态机，规避双 Chromium 并存内存峰值，并为 `page/context.close()` 增加 3 秒超时与幂等收尾以缓解信号量泄漏。
- **策略端口配置收敛至系统字典并与 `port_custom.txt` 实时联动**：`PolicyDetail.vue` 移除对 `port_custom.txt` 的排除及策略内手填端口输入框，统一从系统端口字典（含 `port_custom.txt` 与自建 `port_*.txt`）选择并提供实时端口预览与直达系统设置对应字典的深链（`SystemSettings.vue` 支持 `?dict=<filename>` 路由定位）；抽离 `dictHelpers.js` 修复非中文环境下 4 类字典过滤失效问题，归一化 `test`/`all`/`custom` 历史别名并统一 `Policy.vue`、`PolicyDetail.vue` 与 `TaskList.vue` 端口策略展示文案；后端 `policy.py` 不再为留空的 `port_custom` 写入硬编码 `"80,443"`，同时平滑兼容存量手填 `custom` 策略。
- **`domain_sync` 泛解析探测并发裁剪与耗时预算控制**：`scheduler.py` 将 `DomainExecutor.set_wildcard_ip_set()` 重构为受控线程池并发探测（并发度 `15`），按父域子节点聚簇裁剪单子域叶子并设 `200` 父域上限与 `120s` 耗时预算，对确定性 `NXDOMAIN` 在首轮早退跳过 CNAME 查询，并补充大候选集与慢构建告警日志，缓解域名监控任务泛解析串行探测卡顿。

### 🐛 问题修复与加固
- **边缘网关 418/421 准入过滤、跨 IP 默认后端收敛与目录扫描早退**：`checkHTTP.py` 直接丢弃空体 `418`/`421` 网关拒收响应并跳过 6 路径回退探测，带正文响应放行交由 `WebSiteFetch` 双防线收敛；`fetchSite.py` 同步跳过 `418`/`421` 网关路径回退与空体 favicon 请求；`autoTag.py` 与 `commonTask.py` 抽离统一基础设施指纹判定（`is_infra_fingerprint`/`has_business_fingerprint`）将 EdgeOne 等云 CDN/边缘网关移出业务特赦与 AutoTag 豁免，修复首道对照探针首条裸 IP 跳过并对齐 `proxy_domain='scan'`，第二道防线扩充 `418`/`421` 并新增跨 IP 同质默认错误页聚类（`>= 10` 收敛为单代表站点），同时补齐 `site_spider` 与 `run_web_info_hunter` 跳过 `catch_all_sites`；`fileLeak.py` 在双随机基线一致命中 `400`/`418`/`421`/`502`/`503`/`504` 时提前跳过字典爆破；`cdn.py` 与 `domain.py` 补充 EdgeOne 响应头与严格路由域规则并在域名任务 `FindSite` 跳过已识别 CDN IP 的裸 IP 探测。
- **上游 DNS 动态熔断冷却、第三方 CDN 路由子域过滤与持久化卷清理**：移除 `dnsserver.txt` 中 3 个失效公共 DNS，并在 `dns_client.py` 补齐上游节点故障阈值冷却、局部超时剔除与全冷却兜底；`cdn.py`、`dns_query.py` 与 `domain.py` 新增 `is_cdn_cname_routing_subdomain()` 过滤已知多租户 CDN CNAME 边缘路由下的第三方客户子域（豁免根域、常规子域及显式定向目标）；`arlupdate.py` 新增带 `system_config` 哨兵（`migration_prune_dead_dnsservers_v1`）的 `ensure_dnsserver_dict()`，确保存量持久化卷 `arl_app_dicts` 平滑剔除上述失效 IP 并保留用户自定义条目。
- **任务终态统计容错回写与存量幂等回填**：在 `celerytask.py`、`scheduler.py` 及各任务执行入口补齐 `stop`、`error` 及 OOM 失败路径的 `task.statistic` 容错回写（新增 `task_statistics.py`）；在 `arlupdate.py` 延迟迁移串行队列中新增 `backfill_terminal_task_statistics()`（带 `migration_backfill_terminal_task_statistics_v1` 哨兵），一次性幂等补齐存量终态任务缺失的核心资产统计计数。

### 🛡️ 安全与配置
- **Excel 导出公式注入防护与边界校验**：`task_excel_export.py` 与 `export.py` 对单元格文本执行字面值编码以规避 Excel 公式注入，清理 XML 非法控制字符，严格校验批量任务 ID 列表非空、合法性与单次 100 任务上限及单工作表 50,000 行截断保护。
- **宿主机防换页死锁护栏、内核连接表调优与双语文档同步**：`start-prod.sh` 新增 `nf_conntrack` 连接表只升不降扩容（至少 `262144`）与连接超时收敛（`established=600s`、`time_wait=30s`），并按 best-effort 启用 `earlyoom`（优先回收 Chromium、保护 `sshd`/`mongod`/`rabbitmq`，兼容 `systemd 219` 并支持通过 `ARL_EARLYOOM_CUSTOM=1` 保留手工配置，无源环境优雅跳过）；同步更新中英文 `docs/QUICKSTART*.md` 低内存部署参数说明、`docs/API_GUIDE*.md` 新增接口规范及 `README*.md` 社区赞助者致谢名单。

---

## [v1.5.1] - 2026-11-21

### 🚀 新增功能
- **26 维统一级联删除引擎、派生表重建与 7 大 KeepAlive 视图联动**：新增 `asset_cascade_service.py`，实现基于显式绑定隔离的资产组、目标范围、任务、持续监控及 26 个资产维度删除接口统一级联清理（单次上限 500 条），支持 L1/L2/L3 依赖边界、孤儿 IP 回收与 CIDR 保护、端点级服务剥离及 `dict`/`str` 大小写不敏感指纹剥离；基于存活宿主表重建 `cip`/`asset_cip`、`stat_finger`/`asset_stat_finger` 与 `service`/`asset_service`，并通过 `system_config` 版本号触发跨进程缓存失效；新增 `POST /api/stat_finger/delete/`、`/api/asset_overview/count` 可选 `scope_id` 并发 13 集合计数及 `POST /api/task/delete/` 的 `del_synced_asset` 开关；前端覆盖资产组详情、任务详情、资产搜索、资产组列表、任务列表、计划与监控任务及大盘共 7 大 KeepAlive 视图，通过 `assetMutationVersion`、`deletedScopeIdSet`、跨页对象清单确认（默认展开前 20 项）与越界分页自动回退保持视图状态一致。
- **Nmap 与 Python 插件服务融合为统一单端点视图**：新增 `service_fusion.py`，在任务扫描、站点反哺、Python 插件识别与资产组派生重建链路按 `(ip, port_id)` 归一合流，优先采用协议握手结果校准 `unknown` 等弱服务名并保留 `product`、`version` 与多来源标签（`sources`）；`/api/service/` 全局模式按 `(ip, port_id)` 跨任务去重并与 `/api/asset_overview/count` 计数口径一致，新增 `/api/service/export/` 与 `/api/asset_service/export/`；资产搜索、资产组详情、任务详情与 `ChainDrawer.vue` 统一为 12 个资产维度与单端点服务表，移除二级引擎切换栏及废弃组件 `ServiceDetailModal.vue`。
- **统一调度中心单表胶囊视图与计划任务立即执行**：重构 `PlanningTasks.vue` 将计划任务与资产持续监控融合为统一表格，通过语义胶囊区分 6 类调度类型，对齐任务列表三段式头部（顶栏大类胶囊、4 维可点击状态指标卡、检索栏与浮动批量操作条）；新增 `POST /api/task_schedule/run/` 支持任意状态手动立即派发（先派发成功后再原子递增 `run_number`），`GET /api/scheduler/` 补充 `scope_name` 关联字段，批量停止与恢复按状态预过滤并展示跳过数量。
- **12 维度资产发现时间与更新时间统一展示、筛选及排序**：统一 26 张资产集合（13 张任务表 + 13 张资产组表）的 `save_date` 与 `update_date` 为本地时区 BSON `datetime`，全量 26 路由开放 `save_date` 区间过滤与排序（资产组接口同步支持 `update_date`），统一带时区 ISO 8601 边界归一与全局聚合表（`service`、`cip`、`stat_finger`）按最早发现/最新更新时间筛选导出的一致口径；新增 `AssetTimeCell.vue` 与单日全天区间归一，覆盖资产搜索、资产组详情、任务详情与资产画像抽屉的 12 个维度。

### 🛠️ 性能与重构
- **MongoDB 连接池治理、索引精简与幂等增量迁移加固**：规范 `MongoClient` 连接池默认参数，移除 `cip` 数组多键索引及冲突/冗余索引，全局聚合查询统一启用 `allowDiskUse=True`；在 `arlupdate.py` 中新增基于 `system_config` 原子哨兵的三项一次性幂等迁移——统一服务表两阶段安全展开迁移（先 upsert 后清理旧分组文档、保留由 `_id` 推导的 `save_date`，迁移未完成时跳过唯一索引创建）、存量级联与派生表自愈迁移、以及 26 张资产集合发现时间戳分批回填，并将启动期延迟后台迁移收敛为单串行线程以避开 Gunicorn 预加载分叉窗口。
- **下线失效 `port_top_10` 配置并收敛默认端口类型**：移除未被扫描链路读取的 `port_top_10` 前端设置、配置接口字段、`Config.TOP_10` 与孤立函数/多语言键，`port_scan` 兜底切换为 Top100 字典；内部默认 `port_scan_type` 由 `test` 收敛为 `top100` 并保留 `test` 别名向下兼容。
- **双语文档重构与界面截图刷新**：以使用流程视角重构中英文 `README`，同步刷新仪表盘、任务创建、系统设置、威胁情报雷达与 MCP 治理中心界面截图并修复 `tools/make_social_preview.py` 预览卡片裁切；同步更新中英双语 `docs/API_GUIDE*.md` 与 `mcp-server/README*.md`。

### 🐛 问题修复与加固
- **任务参数摘要过滤与目标域名来源修正**：后端任务启动日志（`celerytask.py`）与前端配置详情（`TaskList.vue`）按父开关过滤未启用阶段（`domain_brute`/`alt_dns`/`port_scan`/`file_leak` 等）的附属字典与端口参数；未启用 `domain_brute` 时目标域名入库来源由 `domain_brute` 更正为 `target`（`CollectSource.TARGET`）。
- **资产组删改联动、在途任务撤销与存活栅栏**：资产组删除时同步终止运行中的企业测绘更新任务（`updating_icp_task_id`）并解绑引用（保留原始测绘数据）；资产组改名同步更新关联监控与任务显示名；监控停止与批停同步撤销在途扫描任务并重置 `next_run_date`；在 `SyncAsset` 与监控链路提交前增加资产组/目标存活校验；加固 C 段删除畸形 IP 容错与 `npoc_service` 删除后统一服务表重算。
- **前端资产详情、搜索与调度页回归修复**：修复 `AssetSearch.vue` 批量删除缺失的 i18n 键；修复 `GroupAssetsDetail.vue` 总资产重复计入 `npoc_service`、筛选请求覆盖总量徽标、WIH `source` 列与域名来源冲突、新增站点/域名后计数与变更通知未刷新及跨页勾选清理不完整；修复 `PlanningTasks.vue` 胶囊切换未清选、批量操作异常吞错与失败误清空勾选、行按钮术语统一为「停止」及 KeepAlive 返回刷新策略列表；同步修复多套历史单测夹具并补充前后端回归测试。

### 🛡️ 安全与配置
- **风险巡航勾选站点接口 Fail-Closed 加固**：新增 `POST /api/site/save_result_set/` 与 `POST /api/asset_site/save_result_set/` 接收 JSON `_id` 列表，严格校验非空、ObjectId 合法性与单次 500 条上限，异常返回业务 `code: 400`，规避空条件退化为大范围扫描；前端资产搜索、任务详情与资产组详情勾选巡航切换为 POST 提交并在非 200 响应时阻断打开弹窗。
- **外链安全属性、MCP E2E 凭据隔离与文档事实校准**：`GroupAssetsDetail.vue` WIH 来源链接增加 `isHttpUrl` 校验与 `rel="noopener noreferrer"`；`tools/verify_mcp_e2e.py` 向 Stdio 子进程显式注入测试密钥以规避本地管理员凭据覆盖；校准中英文 `API_GUIDE` 与 `mcp-server/README` 中的自签名证书 `ARL_CA_BUNDLE` 配置说明、Nuclei 协议阻断边界及 RFC 5737 占位示例地址，并保持双副本 `mcp-server/server.py` 与 `frontend/public/mcp/server.py` 一致。

---

## [v1.5.0] - 2026-11-19

### 🚀 新增功能
- **统一多协议代理池与三域分流调度**：新增 `proxy_service.py`、`osint_service/proxy_router.py` 与 `ProxyManagePanel.vue`，支持 `http`/`https`/`socks5`/`socks5h` 节点池管理及 `scan`（扫描探针）、`osint`（企业测绘）、`intel`（威胁情报与模板同步）三域独立策略（`direct_only`、`fixed_proxy`、`failover`、`round_robin`）、内网 CIDR/国内 Webhook/自定义 `NO_PROXY` 旁路白名单与行内多预设探针测活；抽取 `proxyStatus.js` 统一全站 5 态出口运行态展示。
- **Nuclei 漏洞独立推送、自建模板 ASM 多协议分流与在线单目标调试**：新增 `nuclei_vuln` 独立推送开关与 `nuclei_push_severities` 严重级别过滤，统一收口于任务终态落库后分发；自建模板接入 ASM 多协议分桶（`web` / `network` / `dns`），支持纯自建模板策略（`include_community=False`）、社区与自建通道隔离执行及 `template_source` 来源溯源；补齐在线单目标即时调试（`/api/nuclei/template/test/`）与任务列表独立 Nuclei 漏洞统计胶囊。
- **端口扫描存活探测策略与任务/策略级站点截图开关（`site_capture`）**：端口扫描新增 `host_discovery_mode`（`auto` 自适应决策矩阵 / `skip` 强制 `-Pn` / `probe` 强制存活探测）；新增任务与策略级 `site_capture` 站点截图开关（缺省默认开启，关闭时跳过无头浏览器截图，开启时自动剔除 `catch_all_sites` 默认后端），并在 `SyncAsset`、`monitor_diff` 与 `DeleteTask` 中实现存量站点截图防降级与物理截图引用保护。
- **企业 OSINT 测绘批量停止、断点续跑、原位详情补全与快应用维度**：新增 `/api/icp/batch_stop/`、`/api/icp/resume/` 与 `/api/icp/backfill_details/` 接口及前端工作流；支持快应用（`kapp`）维度采集、跨源（`tyc+icp`）合并去重与自适应动态列展示。
- **GitHub 监控研判去重链路与 MCP 全链路工具治理升级**：新增 `github_triage.py`、`/api/github_result/*` 研判状态流转、噪音仓库屏蔽列表、CSV 导出、周期策略手动触发及内置正则阅读器 `GithubCodeReader.vue`；MCP 中心统一 `/api/mcp/tools`、`search_assets`、`task_status`、`create_scan_task`、`stop_scan_task` 五项工具治理接口、Scope 权限开关与双副本 Stdio 桥接脚本。

### 🛠️ 性能与重构
- **系统设置五域胶囊架构与离开防护重构**：重构 `SystemSettings.vue` 为五大渗透工作流分区，建立 `SECTION_SPECS` / `dirtySections` 脏状态单一事实源与三选一路由离开确认弹窗（留在本页 / 放弃修改并离开 / 保存全部并离开）；移除冗余凭据状态条、高级扫描页代理占位卡与废弃 `/merged_general` 接口；统一多列表页右上角「新建」主按钮位置与三语动词口径。
- **企业测绘分页进度心跳、逐页落库与有界详情补全**：`job_runner.py` 与 `ymicp.py` 实现分页采集进度心跳日志、逐页增量落库与单批有界详情补全（`detail_max_items=100`），降低长耗时任务中断导致的数据丢失风险并支持事后原位全量补全。

### 🐛 问题修复与加固
- **OSINT 多出口隔离、断点续跑清理与崩溃自愈加固**：`run_tyc_job` 为天眼查与工信部拆分独立 `service_scope` 冷却路由器并共享进程级物理出口限速锁；`blocked_exits` 改为 MongoDB 点路径原子更新；`run_icp_job` 续跑前自动清理未完成维度半成品记录并在完成时标记 `recon_checkpoint.completed=True`；`reconcile_orphan_tasks` 与 `_schedule_abort` 同步清理残留 `detail_backfill_running` 锁并恢复原终态；加固 `ymicp` 无验证码分支、详情 WAF 冷却计算、并发 `detail_context` 快照隔离、天眼查 `403/429` 切备及 `_stop_single_icp_task` 停止失败重试；隔离资产组主体资产更新状态（`updating_icp_task_id` / `last_update_error`）。
- **生产部署脚本 systemd 219 兼容与系统更新日志缓存修复**：修复 `start-prod.sh` 在 CentOS 7 `systemd 219` 下 `systemctl show` 不支持 `--value` 导致 `MainPID` 提取失败及 8888 端口自更新服务误杀问题；修复 `SystemUpdatePanel.vue` 与 `/api/system_config/check_update` 空更新日志框、跨 Worker 共享缓存及双语回退。
- **前端 KeepAlive 生命周期与通知完整性修复**：修复 `SystemSettings.vue`、`ProxyManagePanel.vue`、`McpCenter.vue`、`GithubManage.vue` 在 KeepAlive 切页下的全局监听/定时器清理、放弃修改表单重置与后台轮询恢复；对齐 `CdnRulePanel.vue` 删除确认文案与即时持久化行为；`sync_asset` 自动回填 `task_name` 并在 `nuclei_only_fallback` 路径兜底发送任务完成汇总。

### 🛡️ 安全与配置
- **Nuclei 参数白名单、多协议模板校验与在线调试 SSRF 防护**：在 `/api/task/`、`/api/policy/*` 与 `NucleiScan` 中强制校验 `nuclei_config.severity` 白名单；自建模板静态校验与 ASM 分桶遍历全部协议块以拦截包含 `code`/`headless`/`file`/`workflows` 的复合模板；在线单目标调试默认阻断本机回环、云元数据（`169.254.169.254`）、容器内部服务名并复用 `BLACK_IPS`/`FORBIDDEN_DOMAINS`；含认证代理改经 `0o600` 临时文件下发并在 `CalledProcessError` 中脱敏；社区模板目录边界校验改用 `os.path.commonpath` 并启用 ZIP 同步 TLS 证书校验。
- **代理凭据脱敏、GitHub 雷达参数校验与 MCP 边界加固**：`GET /api/system_config/general` 与 `run_recon_job` 日志全面脱敏代理口令与天眼查 Token；OSINT 域 `fixed_proxy` 无启用节点时严格 Fail-Closed 拒绝回退直连；`github_threat` 删除与配置接口补充字符串类型及 `interval` 范围校验；MCP `MCPTaskDetailExport` 钳制分页参数、SSE 优先采信 `X-Real-IP` 且忽略 `Basic` 认证头遮蔽、Stdio 桥接在拉取工具清单异常时安全降级为只读工具集；同步更新中英文 `README`、`docs/QUICKSTART*.md`、`docs/API_GUIDE*.md` 与 `mcp-server` 文档。

---

## [v1.4.6] - 2026-11-14

### 🚀 新增功能
- **全链路资产画像抽屉重构与任务同步增量摘要**：`ChainDrawer.vue` 改用 `rootClassName` 对齐主题边距与背景，上线吸顶主头部与滚动联动锚点条、空记录维度默认折叠开关、加载骨架屏、10 行分页及中/英/俄三语适配；`GroupAssetsDetail.vue` 画像入口升级为常驻轻量胶囊按钮；后端 `sync_asset` 完成同步后记录 `sync_summary`（按资产分类及 `total_new`/`total_update` 汇总），并在 `TaskList.vue` 展示增量徽章与分级阶段异常提示（`phase_errors`、`error_msg`）。

### 🛠️ 性能与重构
- **发包阶段并发租约与 DNS 并发解析容错**：新增 `packet_lease.py`，结合 MongoDB 原子租约与本地 `flock` 兜底，在 `massdns` 与 `port_scan` 等发包阶段按槽位限制并发（默认沿用 `system_config` 或 1 槽位，支持内部环境变量 `ARL_PACKET_PHASE_SLOTS` 在 `1–16` 范围内覆写），并在启动清理与异常回收路径释放残留租约；抽离公共 `dns_client`，支持公共 DNS 轮询、区分 `NXDOMAIN` 与瞬态超时重试、递归 CNAME 解析及复用 `massdns` 预解析记录，缓解高并发解析丢结果风险。
- **并发双态收敛与空闲缩容机制修复**：`/api/system_config/performance` 与 `SystemSettings.vue` 新增 `pending_convergence` / `pending_nodes` 待收敛态展示；`scheduler.reconcile_worker_concurrency()` 在节点空闲时自动补齐扩缩容对齐；修复 `celerytask.run_task()` 退出未恢复原 `SIGTERM` 处理器导致空闲 Worker 无法响应 `pool_shrink` 的问题。
- **全局前端视觉令牌、空状态组件与多语言布局统一**：在 `App.vue` 与 `style.css` 中统一卡片、边框、背景、终端及吸顶 CSS 变量（并移除 `App.vue` 中重复覆写 `--arl-text-secondary` 为旧透明度 `0.45` 的赋值）；抽离公共 `ArlEmpty.vue` 空状态组件并统一 `.arl-pagination-bar` 与中/英/俄三语响应式布局。

### 🐛 问题修复与加固
- **Worker 启动代际跟踪与滞留任务快速收敛**：Worker 就绪与任务执行阶段记录 `WORKER_BOOT_ID` 与 `worker_instances` 快照，结合心跳识别容器重启或已离线节点的滞留任务并收敛状态；引入分级 `safe_phase` 容错，关键发现阶段失败显式阻断并保留局部可用资产，辅助阶段降级记录阶段异常。
- **指纹删除保护与跨 Worker 缓存失效**：新增 `fingerprint_deleted` 墓碑集合与 `fingerprint_initialized_v1` 初始化标记，避免已删除指纹在缓存刷新、扫描执行或服务重启后被重新回填；`fingerprint_cache.py` 引入基于 `system_config` 的 `_fingerprint_cache_version` 跨 Worker 缓存版本号与 `RLock` 保护；`arlupdate.py` 基于聚合管道去重后为 `fingerprint.name` 与 `fingerprint_deleted.name` 建立唯一索引；`Fingerprint.vue` 补充删除加载锁、`-update_date,-_id` 稳定排序、翻页勾选隔离与 `human_rule` 筛选对齐。
- **KeepAlive 状态刷新与任务重同步/重启清理**：策略列表页增加 `onActivated` 与 `firstActivation` 防重，同步加固 `PolicyDetail.vue` 提交空值兜底；修复 `AssetScope.vue` 在 KeepAlive 离屏切换下的侧栏偏移；任务重新同步（`SyncTask.post`、`sync_task_to_scope`）及任务重启（`restart_task`）同步清理历史 `sync_summary`（以及 `restart_task` 中的 `phase_errors`），并在 `hasSyncSummary` 中屏蔽 `waiting`/`running`/`error` 同步态下的旧徽章展示。

### 🛡️ 安全与配置
- **首次部署管理员密码前置校验与引导文档完善**：`start-prod.sh` 在 Python 环境检查后校验环境变量与 `.env` 中 `ARL_ADMIN_PASSWORD`（12–1024 字符），按首次随机密码、预设环境变量与既有账号三类情况输出对应登录与 `--reset` 引导，并明确区分 Nginx Basic Auth 与平台登录口令；`inject_user.py` 在未生成随机密码时清理遗留 `/tmp/arl_initial_admin_password`；`Login.vue` 移除过期 `"arlpass"` 占位符；同步更新中英文 README、快速启动与 API 接口文档。

---

## [v1.4.5] - 2026-11-05

### 🚀 新增功能
- **资产范围特征卡片选择器与天眼查交互优化**：`AssetScope.vue` 重构资产范围交互，上线卡片式模式选择器（支持域名、IP、资产组等多维度模式平滑切换，卡片具备高对比度选中态、特征标签与描述说明）；优化 `TycTaskModal.vue` 天眼查企业任务弹窗，改进 ICP 查重与数据汇总展示布局，提升大批量企业组织输入时的交互反馈；同步补齐中、英、俄三语国际化字典（`assets.zh-CN.js`、`assets.en-US.js`、`assets.ru-RU.js`）。

### 🛠️ 性能与重构
- **策略配置海量 PoC 批量校验与分页分片渲染**：针对策略配置中包含数千个 PoC 插件时的页面卡顿问题，后端 `policy.py` 新增 `/api/policy/plugin/verify-batch` 批量校验接口，采用并发分片校验、熔断保护与超限保护机制，显著降低网络请求轮询开销；前端 `PolicyDetail.vue` 引入海量 PoC 分页分片异步渲染机制，解耦响应式大对象与深层监听，将深层查找优化为微秒级 `Set` 索引，消除批量选择与策略加载过程中的 UI 冻结与卡死；配套提供前后端自动化单元测试套件（`test_policy_plugin_batch.py` 与 `policyDetailPocPerformance.test.js`）。

### 🐛 问题修复与加固
- **系统设置首屏未保存状态防抖与推荐并发映射修复**：修复 `SystemSettings.vue` 在首屏数据异步加载过程中因默认响应式字段未对齐导致的“未保存更改”提示横条误报闪烁；重构 `applyRecommended` 性能推荐算法字段映射，修复滑块取值与并发数值映射偏差；增设未就绪状态门禁与子 Tab 脏状态精准导航，配套新增 `systemSettingsDirtyState.test.js` 全覆盖单元测试。
- **MCP 治理中心夜间模式与平台主题规范适配**：修复 `McpCenter.vue` 在暗色主题下的样式失真问题，重构顶部状态栏、指标统计卡片、操作说明容器与日志抽屉的 CSS 变量继承，严格对齐平台暗黑模式规范与高对比度文字排版。

### 🛡️ 安全与配置
- **部署流程分步单行执行引导与代码折叠收敛**：优化 `README.md`、`README_en.md`、`docs/QUICKSTART.md` 与 `docs/QUICKSTART_en.md` 中的生产部署指令说明，增加逐步单行执行提示，引入折叠式分步命令块，降低新手运维在容器部署与初始化阶段的误操作概率。

---

## [v1.4.4] - 2026-11-03

### 🚀 新增功能
- **原生异步 MCP 治理中心与 AI 赋能**：后端构建基于 Model Context Protocol 规范的异步服务端点，原生支持 SSE 直连 (`/mcp/sse`) 与 Stdio 桥接双模架构；注册 `get_asset_profile`（按资产类型两阶自适应下钻并具备令牌预算控制）与 `get_enterprise_profile`（企业生态资产画像分析）两大核心工具；前端上线独立「MCP 治理中心」视图，提供 API 密钥全生命周期管理、毫秒级调用日志流水、令牌预算消耗审计与白名单访问策略看板；配套引入 `tools/verify_mcp_pentest.py` 自动化测试套件与安全攻防验证用例。
- **集团全生命周期管理与资产组解散划转**：重构集团生命周期控制，支持集团注销删除，并提供下属资产组一键解散（剥离集团归属恢复为独立资产组）或划转至其他指定目标集团；配套更新资产组前端交互视图，强化层级隶属认知与危险操作二次确认防呆。
- **扫描器存活探测端口字典解耦**：将扫描引擎存活探测基准从硬编码逻辑彻底解耦为外部字典文件 `backend/app/dicts/port_alive.txt`；剔除高误报与冲突端口（如 843），扩充覆盖现代 Web/API 与微服务框架的常用基准端口，并在系统更新链路内置字典自动填充与格式规范化逻辑。

### 🛠️ 性能与重构
- **硬件网关 Web 探针韧性与双向服务反哺机制**：加固 `fetchSite` 与 `checkHTTP` 探针在遭遇硬件网关、反向代理（如 401/403 鉴权拦截、空正文、高延迟）场景下的容错韧性；实现站点探测元数据向底层资产服务的双向反哺闭环，避免因基础网络阻断导致资产服务记录丢失或状态失真。
- **资产检索紧凑布局与大盘单一事实源重构**：资产检索页面重构为紧凑栅格布局并支持多维高级筛选栏平滑收折，提升多屏与小尺寸终端显示密度；重构大盘全局任务指标聚合管道，解耦队列排队态与活动执行态计算口径，统一全生命周期状态流转事实源。
- **系统设置视图解耦与分包体积优化**：拆分庞大的 `SystemSettings.vue` 为多个独立模块组件（`BackupRestorePanel`、`CdnRulePanel`、`SystemUpdatePanel`），解耦超长路由并优化前端分包策略，缩短前端生产环境加载耗时。

### 🐛 问题修复与加固
- **WIH 信息泄露巡航监控心跳与详情渲染加固**：在长时间运行的 WIH 接口挖掘与监控任务执行期间引入周期性心跳写入机制，杜绝 Celery 调度器因静默超时导致的误判异常；新增接口请求与响应详情抽屉组件，强化敏感字段脱敏与三语国际化渲染。
- **任务管理筛选枚举与状态路由联动修复**：修复任务列表多状态组合筛选条件下的路由参数同步逻辑，收敛资产组与企业测绘联动跳转过程中的选项重置异常，确保筛选行为与分页状态保持强一致。
- **老旧 Linux 内核容器兼容性加固**：针对部分搭载老旧内核（< 4.19）的主机环境，优化前端 Nginx 容器的基础配置与启动探测逻辑，收敛容器假死与网络命名空间自愈失败问题。

### 🛡️ 安全与配置
- **数据备份还原暂存沙箱与路径穿越防护**：重构备份还原执行引擎，新增 `backup_archive.py` 与 `backup_workers.py` 严格校验归档包解压路径与文件名规范，强制在受控临时沙箱内完成解压与结构校验，彻底阻断利用特制压缩包进行目录穿越覆盖宿主机关键文件的安全风险；恢复任务执行期间建立全局防并发互斥锁。
- **会话 Token 优雅生命周期与敏感资源鉴权保护**：用户会话 Token 增设 `token_expire_at` 宽限淘汰机制与 MongoDB 原生 TTL 自动清理索引；引入 `AuthenticatedImage` 与签名下载凭据 (`download_ticket`)，对资产截图与系统升级包下载实施严格鉴权；加固 IP 黑名单解析器语法校验与容错异常捕获。
- **生产镜像工具链完善与 GeoIP 预填充机制收敛**：`Dockerfile.prod` 补充包含生产运维必备的 `tools/` 脚本套件与 `mongodump` 二进制依赖；优化 GeoIP 离线数据卷初始化机制，保障离线与弱网部署环境下的容器启动稳定性。

---

## [v1.4.3] - 2026-10-23

### 🚀 新增功能
- **系统全量数据一键备份与新机原样恢复**：后端实现跨多 Worker 进程状态同步的 `BackupProgressTracker`，覆盖 MongoDB 49 个核心数据集合、插件、字典及可选资产截图；支持 `--drop` 一致性全量覆盖恢复、自动触发索引重建与配置缓存失效；提供 `/api/backup/*` RESTful 端点流式上传下载；前端系统设置新增「数据备份与恢复」工作台，提供实时进度看板与高风险恢复前安全确认防呆；配套新增 `tools/arl_backup.py` CLI 运维工具，自动识别宿主机与容器环境执行无缝备份与迁移恢复。
- **Web 信息泄露巡航 (WIH) 接口候选挖掘与同源可达性探测**：静态分析能力增强，新增基于 JavaScript 语法特征的 fetch 和 axios 接口候选识别（支持模板字面量、相对路径与请求方法提取）；新增同源接口有限受控探测（`api_probe`），在保障源站安全的前提下采集可达状态码与正文摘要，敏感请求头与 Cookie 自动过滤脱敏；导出模块同步补齐接口请求路径与方法透出。
- **全链路多语言国际化体系 (中/英/俄)**：界面深度引入国际化体系 (`vue-i18n`)，支持简体中文 (zh-CN)、英语 (en-US)、俄语 (ru-RU) 三语一键切换，全面覆盖登录、监控大屏、任务管理、资产大库、策略配置、威胁情报与系统设置等核心视图及抽屉组件；状态词与阶段名解耦分表维护，语言切换不影响原始筛选参数与数据导出。

### 🛠️ 性能与重构
- **工信部 ICP 测绘纵深限流熔断体系**：构建工作区分级熔断体系，实现列表查询与详情获取熔断隔离、全局熔断感知健康代理、请求级物理消峰（主体间延时 8-15s）、拦截代理自动剔除与 KnownSec 创宇盾 WAF 客户端 IP 精确归因；熔断后自愈等待并在冷却后重试一次规避永久跳过。
- **快应用 (Kapp) 多维备案号检索与字段归一化**：企业任务详情快应用支持标准表格列渲染与默认按更新时间排序；解耦主体备案号与服务备案号的多路复合匹配查询逻辑；增强 openpyxl 导出流式兼容性。
- **任务详情数据集合作用域收敛**：详情查询与操作沿用资产组数据源，收敛删除接口报错并保持统一数据命名空间回退。

### 🐛 问题修复与加固
- **企业测绘自动建组与切页交互优化**：修复企业全景测绘自动建组后端调度异常，收敛资产组切页时的重复确认弹窗，优化天眼查地域围栏配置提示。
- **数据备份看板体验优化**：修复备份进度闪退 0% 及大体积资产数据长耗时打包时的前端等待卡顿，提升轮询与状态接管稳定性。
- **状态术语全局一致性规范**：修复部分国际化语言包异形状态词，严格收敛为全项目唯一基准词表（`running` 进行中 / `waiting` 排队中 / `done` 已完成 / `stop` 已停止 / `error` 异常失败）。

### 🛡️ 安全与配置
- **前端网关 Nginx 安全基线升级**：生产 Nginx 网关升级至 1.30.6，修复相关安全漏洞并强化反代安全；支持大文件备份包无缓冲流式传输。
- **数据备份专属持久化命名卷**：`docker-compose.prod.yml` 增设 `arl_backups` 命名卷用于备份归档隔离持久化，确保容器重建不丢失历史备份包；存量持久化卷 `mongo_data_v7` 结构保持完整兼容。
- **生产环境推荐硬件基线明确**：中英文快速入门与 README 明确标注 4 核 4G 及以上硬件规格推荐，保障多任务并发与海量资产测绘稳定性。

---

## [v1.4.2] - 2026-10-19

### 🚀 新增功能
- **企业全景测绘与自动建组下沉后端**：天眼查与工信部查询合并重构为企业全景测绘（全景双轨 / 官方备案），支持企业工商全称自动检索匹配天眼查 GID 并升级双轨穿透；自动建组意图（`auto_group`、`auto_group_scan`、探测策略与周期）由后端调度器消费，取代浏览器页面轮询，升级前在途任务经增量迁移补齐意图；在途与失联的 `updating_icp_task_id` 按任务终态自动晋升或清理。
- **普通扫描任务关联资产组**：新建资产侦查任务支持可选「关联资产组」，扫描完成后自动同步至该组；目标派生数量如实预告（域名逐个建任务，IP / CIDR 合并为一个任务）；任务列表新增资产组列与同步状态透出，同步入口统一经资产组选择器下发。
- **站点状态多选与 HTTP 状态码多选筛选**：资产站点支持多 HTTP 状态码组合筛选（`status__in` / `status_code__in`），非法输入直接报错以收敛查询范围；新旧单值条件并存时按交集收敛，结果不依赖参数顺序。
- **系统设置可搜索与凭据总览**：系统设置顶部新增关键词搜索直达目标 Tab 并高亮，跨 Tab 凭据配置状态收敛为一行摘要（默认折叠），未保存改动常驻提示并支持跳转；系统更新页新增开源仓库与版本发布动态入口。
- **任务聚合态筛选与统计口径对齐**：任务列表指标卡与筛选共用后端判定（`active` 为非终态、`abnormal` 为 `error + stop`），卡片数量与点击筛选结果数量保持一致；阶段状态统一标注为「进行中 · <阶段名>」。

### 🛠️ 性能与重构
- **系统设置信息架构重组与并发治理收口**：设置页收敛为资产测绘与情报、字典与规则库、扫描与并发、通知与回调、系统版本与更新；GitHub 监控队列纳入并发治理并改用峰值模型推导推荐值，三项队列并发语义限定为 Worker 进程数，与单任务内发包并发度分开表述；保存时未传递字段保留库中现值，规避静默覆盖，热扩缩容按运行态进程数重试并回报实际收敛结果。
- **GeoIP 库按需下载与命名卷剥离镜像**：`ip2region` / `GeoLite2` 库文件不再随镜像分发，部署时由 `tools/fetch_geoip.py` 按需获取并校验后装入命名卷 `arl_geoip`（无 `MAXMIND_LICENSE_KEY` 时 GeoLite2 跳过并降级运行）；配套新增内存换出观察工具与队列 OOM 牺牲优先级区分。
- **配置模板与运行时配置分离**：运行生效配置与入库模板分离，测试与验证脚本中的环境标识与凭据改由环境变量注入；构建上下文排除微服务源码副本与已入库构建产物，运行时截图目录停止跟踪。
- **Nuclei 引擎能力缓存与启动探测合并**：合并冗余启动探测并缓存引擎能力，降低重复探测开销。

### 🐛 问题修复与加固
- **Nuclei 结果归属与失败可观测**：Nuclei 结果保留目标端口，规避不同服务结果被合并；扫描进程失败时上报并清理异常后临时文件；测绘任务异常路径收敛终态判定与日志可观测性。
- **任务同步链路加固**：任务同步改用统一范围校验并支持域名与 IP 任务，派发前原子认领规避重复下发，下发失败时置为异常并保留错误原因；任务详情数据集合修正并支持全局数据源回退；任务 ID 非法格式直接返回未找到，避免退化为系统异常。
- **WIH 内置规则启用后生效**：补齐启用后未生效的内置信息提取规则；外部资产文本按文字写入 XLSX，规避公式注入。
- **OSINT 派发与取消语义收敛**：按任务类型区分派发入参校验并补齐天眼查派发目标字段，取消不再误报为崩溃；删除任务前补齐派发确认与取消语义。
- **MCP 自签部署可用性**：自签部署下默认证书校验导致客户端不可用的问题收敛，客户端仅在同机回环时自动信任本地证书并保留链校验，远程部署经 `ARL_CA_BUNDLE` 指定；双副本客户端保持一致。
- **前端交互收敛**：企业全景测绘高级参数改为常驻平铺；危险操作默认值、统计口径与状态术语统一；资产删除目标集合修正。

### 🛡️ 安全与配置
- **推送通道 TLS 校验启用**：Telegram、钉钉、飞书、企业微信推送启用 TLS 证书校验，收敛中间人风险。
- **MongoDB 文件描述符上限提升**：`docker-compose.prod.yml` 增设 `nofile` 上限至 65535，规避资产集合较多时并发查询触发官方警告；新增 `arl_geoip` 命名卷，存量持久化卷名保持不变。
- **数据库平滑演进**：增量迁移补齐并发配置缺失字段（仅补缺失、不覆盖已保存值）、企业测绘自动建组意图（仅在途任务）与失联建组状态自愈；资产范围索引增补 `updating_icp_task_id`；全部步骤经单步容错隔离，单项异常不阻断启动。
- **文档口径收敛**：API 调用约定下沉至 `docs/API_GUIDE.md`（中英双语），README 保留全局能力与快速入口；收敛与代码实现不符的能力宣称；资产组术语统一，社区协作模板补齐；证书与凭据忽略规则补齐并验证生效。

---

## [v1.4.1] - 2026-10-13

### 🚀 新增功能
- **Nuclei 漏洞探测与 PoC 资产治理引擎**：新增独立 Nuclei PoC 管理体系（`NucleiManage.vue`、`backend/app/routes/nuclei.py`），支持官方社区模板库定时/离线同步、自定义 PoC 上传与增删改查；建立模板误报黑名单拦截与自动排除机制（`nuclei_blacklist`），与底层扫描调度引擎（`nuclei_scan.py`）深度打通。
- **GitHub 威胁情报雷达异步解耦与并发治理**：威胁监控（CVE、安全工具、白帽子动态）任务执行全面解耦为 Celery 异步任务模型（`github_threat_monitor.py`），引入基于 MongoDB CAS 状态锁（`is_running`）的防重入并发控制；前端（`GithubManage.vue`）即时联动呈现运行态监控指标与交互式刷新。
- **资产任务完成推送纯净结构化重构**：资产任务完成消息推送服务全面重构（`backend/app/utils/push.py`），剥离混杂 Markdown 渲染语法并升级为标准结构化统计概要，提升各消息推送终端（飞书、钉钉、企业微信、Server酱等）的可读性与格式一致性；邮件通道保持响应式 HTML 卡片渲染。
- **全链路资产画像 IP 维度 CDN 属性增强**：在 `ChainDrawer.vue` 资产画像侧边抽屉中穿透识别并呈现 IP 级别的 CDN 标签与服务商属性，提升源站定位与网络资产辨识精度。
- **端点与插件服务批量运维与文本流导出**：新增端口开放服务与 Python NPoC 插件服务批量删除（`/service/batch_delete`、`/npoc_service/batch_delete`）与大批量数据文本流式导出（`/service/export`、`/npoc_service/export`）后端接口契约，打通跨任务与资产组的轻量运维闭环 (`service.py`、`npoc_service.py`)。
- **双语国际化技术文档体系全面交付**：交付全套原生英文技术文档体系（`README_en.md`、`mcp-server/README_en.md`），全面对齐系统架构、快速开始、MCP 协议集成规范与核心功能导览。

### 🛠️ 性能与重构
- **任务概览单 RPC 聚合指标优化与防重复加载**：重构资产任务与企业任务列表统计计数链路，合并为单 RPC 状态聚合请求（`task_statistics.py`、`taskStatistics.js`），消除任务新建与生命周期变更操作后的冗余重复请求，收敛页面初次挂载与 KeepAlive 激活时的重复打点与网络开销 (PR #60, Issue #55)。
- **计划与调度中心双轨重构与端到端生命周期治理**：彻底打破定时计划任务（`/task_schedule/`）与资产持续监控（`/scheduler/`）的割裂边界，整合为统一双轨工作台（`PlanningTasks.vue`），支持 Tab 状态与 URL 参数联动（`?tab=monitor`）及 KeepAlive 恢复；全面增强资产监控全生命周期运维能力，支持单项与批量停止、恢复、删除及批量立即下发（`/scheduler/run/batch`），支持穿透下钻至资产范围；路由层为历史 `/asset/monitor` 路径建立平滑自动重定向，物理清理废弃孤立视图（`AssetMonitor.vue`、`GitHubMonitorInfo.vue`、`GitHubTasksInfo.vue`）及冗余路由；底层打通与调度守护进程（`scheduler.py`）的任务生命周期协同与失联看门狗自愈闭环。
- **服务视图归一化与统一引擎切换**：在任务详情（`TaskDetail.vue`）、资产组详情（`GroupAssetsDetail.vue`）与全网资产检索（`AssetSearch.vue`）中合并原先割裂的双轨服务 Tab 为统一视图，支持 Nmap 端口服务与 Python NPoC 插件服务无缝切换与按需筛选。
- **GitHub 威胁情报抽屉化下钻与导航层级归并**：将 GitHub 威胁情报泄露详情从独立跳转页面重构为即时抽屉式展开（Drawer，`GithubManage.vue`），物理清理冗余路由；主导航将独立 CDN 字典整合下沉至【字典与规则库】，收敛侧边栏层级结构。
- **策略配置交互全流程重构与边界防御**：重构策略编辑与详情页面（`PolicyDetail.vue`），精简 Nuclei 策略面板并移除低效的手工标签与冗余输入；支持动态精准更新策略中的 `nuclei_config`；前端样式与交互规范全面对齐 Ant Design Vue 现代体系。
- **多 Tab 状态持久化与插件服务加载状态流转优化**：优化 `useTabStateCache.js` 多 Tab 状态记忆机制，修复 Python 插件服务在分页切换与多 Tab 复用时的加载死锁与状态脱节异常。
- **现代前端交互与视觉设计全流程规范化**：重构登录页卡片视觉流（`Login.vue`），统一指纹库（`Fingerprint.vue`）、PoC 管理（`PocList.vue`）与系统设置的交互规范，全面对齐 Ant Design Vue 现代设计与统一色系规范。

### 🐛 问题修复与加固
- **工信部 ICP 测绘任务删除拦截与风控熔断**：企业测绘任务删除增设活跃状态前置拦截保护；工信部接口发生频控或风控封禁时自动触发熔断降级与级联解绑保护，规避任务死锁与资产脏写 (`backend/app/routes/icp.py`)。
- **失联与 OOM 僵尸任务日志收敛诊断**：完善针对 Worker 进程因 OOM 或意外终止导致的任务状态失联诊断机制，系统日志收敛告警并更新任务状态 (`scheduler.py`)。
- **策略参数边界防御与安全归一化**：策略接口增加端口范围及排除端口合法性校验（`is_valid_exclude_ports`、`build_port_custom`），针对发包并发数、发包速率与主机超时实施数值边界防御；加固底层 Nmap 发包参数保底，收敛非法参数注入与端口扫描异常 (`helpers/policy.py`、`portScan.py`)。
- **资产表格分页切换与尺寸变更误判修复**：修复各资产视图在切换每页容量（pageSize）时由于 `v-model` 尺寸变更导致 `handleTableChange` 误判并拦截请求的问题，引入 `lastFetched` 基准追踪机制规避历史小分页切片残留 (`bbe700b`)。
- **FOFA 客户端运行时配置防污染修复**：修复运行时合并用户参数时就地修改全局插件配置字典的副作用缺陷，保障高并发多任务场景下的配置隔离与一致性 (PR #52, `fofaClient.py`)。
- **字典上传 TTL 自动清理生效**：修复历史整型时间戳无法触发 MongoDB 原生 TTL 索引清理的问题，平滑迁移至绝对 `expire_at` (BSON Date) 与 TTL=0 自动过期 (PR #53, `dict_upload.py`)。
- **策略动态更新缺陷修复**：修复 `policy/edit` 接口中 `nuclei_config` 字典无法被动态更新的问题。

### 🛡️ 安全与配置
- **数据库平滑演进与复合唯一索引防崩**：在 `arlupdate.py` 中为 `nuclei_template`、`nuclei_blacklist` 建立安全联合唯一索引并内置基于聚合管道的动态去重降级机制；增设 `normalize_threat_radar_configs` 自动初始化系统威胁雷达配置与自愈重启状态；增设 `update_policy_schema` 自动物理清理死字段（`scope_config`、`site_capture`）并双向对齐服务检测配置。
- **OpenAPI 规范与任务调用命名空间契约**：在核心技术文档中详尽规范 API 鉴权机制、任务查询与下发接口、以及各扫描结果命名空间（Result Namespaces）标准数据契约，消除外部集成与 AI Agent 编排二义性 (PR #54)。
- **部署容错与规范化技术文档校准**：更新 `README.md`、`README_en.md` 与 MCP 服务文档，客观严谨校准架构描述、MCP 能力规范与部署脚本容错，消除不可证伪断言。
- **全链路分层自动化测试矩阵与基准建设**：新增 11+ 个自动化测试套件与验证脚本，建立覆盖 Nuclei 治理（76 项全景测试）、任务聚合指标（前后端 27 项单测）、OOM 僵尸任务自愈诊断、威胁情报异步调度、字典 TTL 自动回收、FOFA 运行时配置隔离及纯文本推送脱敏的端到端质量保障基准。

---

## [v1.4.0] - 2026-09-24

### 🚀 新增功能
- **全维度企业测绘 (OSINT) 与资产管理 (ASM) 双视角统一**：企业测绘整合至统一任务管理，支持天眼查（TYC_id）与工信部（ICP）双视角主体绑定，实现全维度资产增量合并及主体全称解析；放开投资层级上限至 25 层，资产组详情页支持 OSINT 与 ASM 双视角一键分层切换。
- **13 维全链路资产画像抽屉**：资产画像收敛为轻量侧边抽屉（`ChainDrawer.vue`），统一聚合子域名、解析 IP、关联 C 段、开放服务、Web 站点、敏感文件、目录泄露、敏感 URL、漏洞情报及 Nuclei 探测等 13 项核心资产维度，集成平滑回顶交互与画像穿透。
- **集团分组与导航菜单拖拽排序与持久化**：集团资产组支持微动抓手与 FLIP 动效拖拽重排，后端新增 `sort_order` 字段实现服务端持久化；左侧边栏导航支持拖拽排序与本地状态记忆，规避虚拟 DOM 脱节导致的节点重复。
- **IP 视图 CDN 状态智能语义识别与独立源站过滤**：IP 资产列表支持 CDN 服务商语义标记识别（`cdn_type`），提供独立源站精准过滤与互斥防污染机制，优化资产组与任务层级的源站资产识别精度。
- **独立 MCP 客户端导出体系**：支持直接导出独立轻量 MCP Client，提供标准 JSON-RPC 2.0 资产画像接口契约，适配外部 AI 智能体编排生态。

### 🛠️ 性能与重构
- **长驻调度器守护解耦与生命周期收敛**：僵尸任务周期收敛逻辑从 Web 初始化（`arlupdate.py`）彻底解耦至调度器独立守护进程（`scheduler.py`），消除 Web 多 Worker 启动竞态误杀活跃扫描任务的风险；建立零延迟即时打卡心跳机制，保障周期监控时效性 (Issue #47)。
- **大文件并发流式字典与异步切片状态机**：重构字典并发读写模型，消除写覆盖竞态；引入 Celery 独立切片导入与高性能流式去重写入（`dict_import_celery_task`），收敛反向代理网关体积限制与任务调度吞吐瓶颈 (Issue #46)。
- **多级路由 Keep-Alive 状态持久化与现代仪表盘**：重构主菜单及详情下钻页面的 Keep-Alive 无感缓存与滚动位置恢复机制，收敛详情下钻数据复用异常；现代化重构仪表盘态势感知视觉流与安全事件卡片。
- **Gunicorn 生产预加载启动优化**：Web 服务启动脚本启用 `--preload` 机制，降低多进程内存开销并加速 Worker 启动分发。

### 🐛 问题修复与加固
- **资产范围核验 Fail-Open 穿透与防误删加固**：修复资产范围校验异常引发的无约束扫描穿透缺陷，支持 Celery 延时重试机制，加固调度端对存量资产的防误删防护 (Issue #48)。
- **泛解析多 A 记录动态治理与双探针对照闭环**：完善泛解析识别闭环，建立特赦状态记忆化与第二层绝对卫述，收敛默认反向代理后端误杀与误截断风险 (Issue #49)。
- **前端 401 拦截优先级与并发弹窗收敛**：优化认证失效拦截链优先级，收敛高并发网络请求触发的多重登出弹窗重叠。
- **任务详情日志传参解包与返回导航规范**：修复企业测绘任务详情页运行日志传参解包异常，统一对齐多级模块返回导航交互。

### 🛡️ 安全与配置
- **GitHub 威胁监控端点全量安全鉴权**：对 `github_threat` 模块全量 API 补充登录态校验防护，收敛越权访问风险 (Issue #45)。
- **数据库平滑迁移与索引防御**：`arlupdate.py` 增设 `asset_site`（`is_catch_all`）、`asset_scope`（`group_id`）、`asset_group`（`sort_order`）复合索引及唯一约束动态去重降级；新增 `backfill_icp_task_synced_scopes` 与 `migrate_asset_group_sort_order` 实现存量数据无感平滑迁移。
- **工程死资产与历史临时文件清理**：彻底清理历史误入库的临时扫描文件（`backend/app/tmp/*`），清理废弃单体脚本、孤儿模型与冗余二进制工具（`massdns`）。

---

## [v1.3.5] - 2026-09-16

### 🚀 新增功能
- **云原生基础设施深度探测与反哺闭环**：ARL-NPoC 引擎新增 Kubelet 未授权深度情报提取（`/pods`、`/runningpods` 资产画像，敏感环境变量掩码脱敏与 Pod 数量阈值截断防 OOM）、Konnectivity Proxy（TCP 隧道双向探测与 TLS 证书提取，防 FD 泄漏）以及 Milvus 向量数据库（未授权 REST/gRPC 指纹探测）安全插件；支持在资产发现与漏洞验证阶段将云原生特征实时反哺至站点资产画像。
- **SSL 证书标准结构化 JSON 导出引擎**：重构证书导出架构，突破原生 10 条分页截断限制，支持最多 50,000 条证书资产全字段元数据结构化 JSON 导出；优化前端导出契约与 MIME 类型自适应映射（`.json` / `application/json`），端到端适配资产搜索、资产分组与任务详情全场景。
- **CI 构建链路 Nuclei 规则动态穿透更新**：GitHub Actions 自动构建工作流引入动态 Run ID 穿透机制（`NUCLEI_CACHEBUST`），破坏 Docker 构建缓存强制拉取最新社区 Nuclei 模板与规则库，并内置 3 次重试防抖与自愈机制，确保护网发版时漏洞规则集绝对最新。

### 🛠️ 性能与重构
- **泛解析动态抗轮转过滤与 Web 反代聚类降权**：重构泛解析识别算法，通过多级动态随机探针识别泛解析轮转 IP 集合；引入 Web 默认反向代理（Default Proxy）特征聚类与动态降权机制，显著收敛虚假子域名与默认页脏数据对资产全景的干扰。
- **资产反哺消除 N+1 查询风暴与内存级哈希匹配**：重构 `syncAsset.py` 中的 `enrich_and_heal_site_assets` 链路，将 `fileleak`、`vuln`、`cert` 等关联表的逐条数据库查询全面升级为批量预加载，在内存中构建 O(1) 哈希索引，彻底消除资产同步阶段的 N+1 数据库读写风暴。
- **调度器防重入消费与孤儿任务自愈**：Celery 调度器增加二次防重消费校验（`running_tasks > 0`），隔离积压队列引发的并发竞态写冲突；OSINT 微服务启动时引入看门狗与孤儿任务自愈管线（`reconcile_orphan_tasks`），将历史僵尸任务优雅置为 `stop` 并重新入队 `waiting` 任务。
- **版本库极致瘦身与构建隔离**：彻底将 `backend/app/tools/node_modules` 移出版本库，精简 `.gitignore` 规则，利用 Dockerfile.prod 纯净 Python 多阶段运行时隔离编译依赖；清理 Final 镜像中无用的 `NODE_PATH` 环境变量。

### 🐛 问题修复与加固
- **前端标签交互防冒泡与空值解构崩溃防护**：
  - 修复 `GroupAssetsDetail.vue` 与 `TaskDetail.vue` 中点击标签移除按钮时的事件冒泡缺陷，追加 `@click.stop` 规避误触父级表格行或卡片展开；
  - 修复 `AssetSearch.vue` 与 `TaskDetail.vue` 在处理异常 `null` 标签数据时 `typeof null === 'object'` 导致 `t.name` 抛出 `TypeError` 引发的页面白屏风险，补充可选链与 `filter(Boolean)` 防御；
  - 修复 `TaskDetail.vue` 业务标签渲染 `closable` 却缺失 `@close` 拦截及后端 `/site/delete_tag/` 同步的假删除缺陷，补充 `handleDeleteTag` 与 Popconfirm 二次确认，彻底对齐前后端标签操作契约。
- **指纹求值引擎泛化风暴拦截**：`expr.py` 引入 `DANGEROUS_STOPWORDS` 与通用 Header（如 `content-length`）黑名单过滤，结合自动修复嵌套双引号与 AST 预处理，防御短路泛化条件导致的 MongoDB COLLSCAN 全表扫描风暴。
- **资产侦察详情页吸顶布局与跨 Tab 状态同步**：优化资产侦察详情页操作栏悬浮吸附样式，完善全链路画像与常规列表之间的标签就地同步（`syncTagState`）与失效缓存即时清理。

### 🛡️ 安全与配置
- **动态去重降级与 E11000 启动防崩保护**：`arlupdate.py` 增设 16 项核心集合唯一约束并内置基于 MongoDB 聚合管道（`allowDiskUse=True`）的动态去重降级处理，从根本上杜绝重复键冲突引发的服务启动中断。
- **存量指纹雪崩平滑自愈与防泛化 Header 加固**：`arlupdate.py` 优化存量指纹更新策略，尊重用户已删除标记（`fingerprint_deleted`）防止系统升级意外复活；更新 `webapp.json` 规则，采用精准 Key-Value 与严格正则取代模糊匹配，收敛通用 Header 误报。
- **敏感端点与集群信息合规脱敏**：Kubelet 插件解析 Pod Spec 时强制截断前 60 项并对环境变量密钥执行掩码脱敏，网络探测全面配置 `try...finally` 与安全连接超时，杜绝文件描述符（FD）泄漏与敏感数据暴露。

---

## [v1.3.4] - 2026-09-12

### 🚀 新增功能
- **全链路资产画像拓扑聚合与可视化下钻**：资产组详情页新增「全链路画像」专属板块，基于目标子域名与 IP 实现双向全链路资产拓扑并行聚合（子域名 ➔ 解析 IP ➔ 关联 C 段 ➔ 开放服务 ➔ Web 站点与截图 ➔ SSL 证书 ➔ 敏感文件泄露 ➔ 敏感 URL 与 WIH ➔ 风险漏洞与 Nuclei）；集成 7 大维度折叠面板、自适应域名联想搜索、一键展开折叠与跨 Tab 画像联动，并升级为 Blob 流式对象导出，杜绝大数据截断。
- **ip2region 与 GeoLite2 双轨高精地理定位融合**：引入纯 Python 离线 `xdb_searcher` 引擎并内置高精度 IP 库（`ip2region_v4.xdb`），单次检索微秒级响应；实现双轨融合决策，国内 IP 优先采用高精省市与 ISP 运营商，海外 IP 自动回退 MaxMind，配合 `geo_pinyin.py` 最长前缀倒序匹配与港澳台运营商归一化，提供省市区县级精准归属。
- **MCP 协议标准库零依赖重构与全链路低耗收敛**：`mcp-server` 全面重构为基于 Python 3.8+ 标准库的标准 JSON-RPC 2.0 Stdio 服务端，剥离全部三方依赖，实现秒启（<20ms）；收敛为单核心 `get_asset_profile` 工具，后端新增 `/asset_profile` 统一画像接口并引入 `_clean_empty` 递归剪枝器，压缩单资产 80% 以上 Token 开销并建立防爆截断与双轨容灾机制。
- **前端多 Tab 独立状态持久化与分层缓存治理**：封装 `useTabStateCache.js`，实现资产分组详情页内 10+ 独立 Tab 的滚动位置、分页页码、检索条件及当前激活 Tab 的独立持久化；支持多 Tab 跨板块穿透下钻与深层跳转参数收敛。
- **Worker 运行态并发感知与热扩缩容状态联动**：系统管理中集成 Celery 运行态动态并发感知，支持实时读取各 Worker 节点的实时并发数与负载状态，实现热扩缩容状态联动与优雅缩容调度，控制台提供直观状态反馈与二次确认机制。

### 🛠️ 性能与重构
- **资产服务端点多项折叠与弹窗分流**：针对海量开放端口资产，抽取 `ServiceDetailModal.vue` 弹窗分流组件，主表格收敛展示前 3 项端点，弹窗内提供独立检索、分页与一键快速复制，消除超长单元格对页面布局的撑爆破坏。
- **前端 GPU 离屏渲染优化与内存防雪崩**：彻底移除大表格单元格内深度递归的 `backdrop-filter` 高斯模糊滤镜，消除大数据量场景下的 GPU 离屏渲染掉帧瓶颈；将图片 Base64 编码机制升级为 `URL.createObjectURL` 临时对象，释放前端堆内存。
- **监控调度全链路溯源增强与搜索引擎挖掘**：`DomainExecutor.run` 在资产周期监控场景下补齐 `search_engines`（必应与 360）页面挖掘能力；预载存量资产真实发现渠道至映射表，保障周期扫描感知变动时技术来源真实留痕。
- **指纹求值引擎校准与 AC 自动机短路判定**：修正 `expr.py` 正则求值入参顺序倒置问题，对齐 AST 求值约定；引入伪正则自动提升与 `fingerprint_cache` 大小写预处理短路判断，并增量同步 `Byte-nginx`、`Nginx`、`ByteDance-TLB` 核心加固规则。

### 🐛 问题修复与加固
- **资产库同步 C 段网段合并覆盖缺陷修复**：修复 `syncAsset.py` 中 `asset_cip` 采用 `ReplaceOne` 暴力覆盖导致多主域名任务间 C 段相互冲刷的问题，改为 `ip_list` 与 `domain_list` 并集去重合并；`arlupdate.py` 新增 `migrate_asset_cip_merge` 迁移步骤自动修复存量冲刷数据。
- **资产监控技术溯源防降级保护**：在资产同步入库拦截逻辑中增加校验，若存量资产已有具体技术发现途径（字典爆破、证书提取、搜索引擎等），严禁被 `monitor` 周期监控弱标记降级覆盖。
- **SSL 证书导出功能对称性加固**：在 `routes/cert.py` 中补齐 `/export/` 导出接口实现，修复证书导出中端口空值回退（`port = item.get('port') or 443`）；在 `assetCert` 中补齐 `cert.extensions.subjectAltName` 检索映射。
- **站点资产检索收敛与幽灵过滤器拦截**：收敛站点检索无效冗余参数，增加参数白名单拦截幽灵字段；`App.vue` 引入 `reset_bg=1` 应急逃生机制联动 `dbHelper.clear()` 彻底清空前端脏缓存。

### 🛡️ 安全与配置
- **资产分组站点「待测试」标签全生命周期治理与防误复活**：存量资产站点日常监控扫描不再盲目复活「待测试」标签，仅在探测到新指纹、标题变更或 HTTP 状态码变动时触发打标；`arlupdate.py` 引入哨兵幂等自愈，单次平滑补齐存量数据并展平历史嵌套标签。
- **存量地理信息后台异步平滑自愈**：`arlupdate.py` 增设 `migrate_geo_ip_data` 后台守护线程，引入 `system_config` 全局哨兵标记与批量写入机制（每批 1000 条），在不阻塞系统启动锁前提下静默补齐存量 IP 资产的高精度地理数据。
- **MCP 服务端脱敏与配置防护**：全面脱敏 MCP 协议配置文件与使用文档中的真实测试公网 IP，收敛外网暴露风险；补齐 JSON-RPC 2.0 异常处理与连接断开自愈。

---

## [v1.3.3] - 2026-09-09

### 🚀 新增功能
- **工信部 ICP 移动端资产侦察与域名智能识别**：新建 ICP 任务表单引入企业名称与域名目标智能校验，当选择移动端（APP/小程序/快应用）查询却误填域名时实时预警并防御阻断，引导输入企业全称；资产详情页重构定制移动端专属资产列（`mobileIcpColumns`），全面展示应用名称、服务备案号、主办单位名称、主备案号、前置审批类型及审核日期，并兼容历史新旧接口字段；Excel 导出重构为通用抽象组件，支持各类资产一键流式导出。
- **PoC 弱口令插件标准模板与导出支持**：Web 源码编辑器新增独立 Python 弱口令爆破模板（`python_brute`），对齐 `check_app` 指纹预检与 `login` 验证规范契约，并显式提示内置字典依赖；重构模板下载逻辑，支持一键下载标准 Python PoC 插件代码框架。
- **WIH 敏感信息多维精确与排除筛选**：全局资产检索、资产分组详情与任务详情内的 WIH 模块全面对齐操作符映射，`record_type` 支持“等于”精确匹配与“不等于”排除匹配；后端新增 `record_type__eq` 语法糖，完善数据检索体验。

### 🛠️ 性能与重构
- **ICP 资产并发批量落盘与索引防超限优化**：重构 OSINT 任务入库链路，由逐条插入全面升级为 `insert_many(..., ordered=False)` 批量并行写入；`arlupdate.py` 增设 `icp_asset` 核心复合索引（`task_id` + `query_type` + `updateRecordTime/examineDate`），从根本上消除 COLLSCAN 全表扫描与 MongoDB 32MB 内存排序溢出崩溃。
- **系统增量迁移单步容错兜底机制 (`_run_step`)**：`arlupdate.py` 核心迁移流程引入单步容错隔离机制，内置字典检查、指纹增量同步、索引构建、PoC 更新及僵尸任务清理等单项异常均被独立隔离且全面留痕，彻底杜绝因个别插件或脏数据导致整机启动更新流程被阻断的问题。
- **生产部署端口转发全自动自愈与守护健康校验**：`start-prod.sh` 引入 `verify_and_heal_port_forwarding` 自愈探针，部署完毕后通过真实 TLS 握手连续探测 5173 前端网关，遇到因系统防火墙操作冲掉内核 NAT 转发链时全自动触发 Docker 联动重载恢复；系统更新服务（`arl-updater`）新增 8888 端口防冲突安全清理与 `systemctl is-active` 严格健康探测。

### 🐛 问题修复与加固
- **工信部 ICP 任务状态解耦与手动中止即时响应**：修复 ICP 深度查询中部分非关键接口受挫导致整个任务直接置为 `error` 且阻断资产同步的问题——优化为只要获取到资产即判定为 `done` 并畅通一键同步资产组；修复用户手动点击停止任务后后台仍在继续发包的问题，在每类查询循环前增加中止检测与安全退出。
- **PoC 插件解析与同步纵深防御**：`npoc.py` 解析插件列表时对 `scheme` 字段引入多类型兼容（list/tuple/set/str）与异常清洗，规避外部第三方非法插件因类型不合规引发 TypeError 导致服务启动或插件库同步整体中断；完善单个毒插件跳过与报错留痕机制。
- **部署脚本 Firewalld 联动重载与 CentOS 7 源兼容**：修复 CentOS / RHEL 环境下防火墙规则调整导致 Docker 容器网络瘫痪的问题，实现 `firewall-cmd --reload` 与 Docker 内核转发链联动重载；兼容 CentOS 7 官方归档源与 Docker CE 源稳定安装。

### 🛡️ 安全与配置
- **PoC 源码 AST 静态语法合规校验与沙箱防御**：新建与编辑 PoC 插件时，后端引入基于 Python AST 抽象语法树的多层静态校验，拦截 `exec`、`eval`、`subprocess`、`os.system` 等高危动态调用，强制要求继承 `BasePlugin`，校验必填属性与规范命名；强制限制仅允许新建 `.py` 格式插件。
- **全插件目录防重名冲突归类**：新建插件时自动遍历 `system_plugins` 全目录（poc、brute、sniffer、pocs）防重名遮蔽冲突；根据源码内容智能归类存放路径。
- **工信部查询反爬熔断与 Token 异步双检锁续期**：`ymicp.py` 引入创宇盾 WAF 熔断机制与并发安全标志位，一旦遭遇反爬拦截立即平滑降级并终止后续请求，避免无效轰炸导致 IP 被封禁；引入 Token 异步双检锁（DCL），并发获取详情时仅由首个协程安全换取新 Token 并保持会话凭据连续。

---

## [v1.3.2] - 2026-09-07

### 🚀 新增功能
- **正式确立 GNU GPL-3.0 开源协议与版权声明**：根目录正式引入 `LICENSE`（GNU General Public License v3.0）并完善 README 协议条款与权利义务说明，明确社区自由使用、修改定制、传染同协议开源与免责声明，规范二次开发衍生作品分发，促进社区合规共建。
- **平台管理员密码强制重置机制 (`--reset`)**：`inject_user.py` 补充 `--reset` 参数控制逻辑，生产容器冷启动或常规重启时自动保护存量管理员口令不被覆盖；运维人员在遗忘密码时可通过终端显式传参（`--reset`）一键强制重置为默认口令 (`arlpass`)。

### 🛠️ 性能与重构
- **脚本执行路径与虚拟环境隔离加固**：`backend/inject_user.py` 内部引入基于 `__file__` 的绝对路径解析并注入 `sys.path`，摆脱对当前工作目录的隐式依赖；重置指令与单行直更指令全面对齐容器内专属虚拟环境解释器（`/code/backend/.venv-docker/bin/python3`），规避外部环境污染与模块加载缺失。
- **更新守护进程全架构文件平滑同步**：`updater.py` 容器文件提取更新逻辑扩充同步 `version.txt`、`CHANGELOG.md` 及 Nginx 基础配置 `frontend/default.conf.prod`，确保存量宿主机在 Web 一键升级后版本元数据与网关规则即时生效，同时物理隔离保护宿主机现存 `frontend/.htpasswd` 凭据文件。

### 🐛 问题修复与加固
- **免 Git 一键部署与手动升级指令修复**：README 中 Ubuntu/CentOS 极速连缀安装指令补充 `docker cp` 提取 `frontend` 目录，规避 Nginx 网关启动时因缺失挂载目录引发的异常；手动升级指令同步补齐 `default.conf.prod` 平滑覆盖逻辑。
- **规范化代码格式与 Whitespace 严苛清洗**：全面清理代码与文档尾部冗余空白字符与文件末尾多余空行，严格通过 `git diff --check` 格式校验。

### 🛡️ 安全与配置
- **管理员重置权限模型与盐值风险警示**：在 README 运维 FAQ 中补充 `[!CAUTION]` 安全警示，详述 `--reset` 传参与 Python 直更指令对 Docker Exec 权限的依赖性与免二次认证特性，提醒生产环境收敛宿主机 Docker 用户组权限并规避匿名 docker.sock 暴露。

---

## [v1.3.1] - 2026-09-07

### 🚀 新增功能
- **资产监控任务重新运行链路闭环**：彻底打通资产监控任务（`task_tag: monitor`）手动重启能力，精准区分周期监控任务与一次性扫描任务（Oneshot）；创新引入“预建 WAITING 任务记录 + Celery 路由调度 + Worker 动态收养”机制，支持失败自动回滚删除，后端响应并透传新任务 ID，前端支持无感原地刷新与二次点击防重放。
- **云原生服务未授权访问 PoC 插件**：ARL-NPoC 引擎扩充新增 Etcd 未授权访问插件（`Etcd_noauth.py`，支持 HTTP REST 与 gRPC-Gateway 双探针精确验证）与 Kubelet API 未授权访问插件（`Kubelet_noauth.py`，覆盖 `/pods` 与 `/runningpods/` 并采用严格 PodList/容器 Spec 特征杜绝误报）。
- **开源社区矩阵与支持作者浮窗**：前端顶部导航栏集成支持作者浮窗组件（`SupportAuthorPopover.vue`），集成微信支付/支付宝打赏、官方微信公众号（「owl安全」）与作者微信交流群，支持暗黑模式自适应与无图矢量 SVG 优雅降级。
- **宿主机物理内存可观测与运行预检**：仪表盘（Dashboard）系统监控重构，新增宿主机物理内存已用/总计/可用容量、Swap 虚拟内存使用率与总量指标，并配备 `critical` (>=90%) / `warning` (>=80%) 实时双级告警 Tag 与智能悬浮气泡；部署脚本 `start-prod.sh` 新增 `check_host_memory()` 物理内存预检探针（全栈软保留约 1.8G，低内存只告警不阻断）。

### 🛠️ 性能与重构
- **全栈解除 Docker 容器内存硬限制**：从 `docker-compose.prod.yml` 中全面移除前端、Web、Puppeteer、Worker、MongoDB、RabbitMQ、OSINT、Autoheal 等微服务的 `mem_limit` 容器硬性限额，释放宿主机多核大内存性能潜力，规避高并发大规模扫描与复杂聚合时核心容器被内核 OOM-Killed 意外中断。
- **升级 Nmap 7.95 黄金 LTS 稳定版**：多阶段构建中将 Nmap 从旧版编译升级至 7.95 黄金 LTS 稳定版，扩充 2500+ 服务指纹与 336 种现代化 OS 指纹并修复核心内存泄漏；针对 ARM64 / QEMU 交叉编译裁剪剥离 `zenmap`、`ndiff`、`nping`、`ncat` 等臃肿 C++ 模板依赖，锁定编译并发数（`max 2`），彻底规避交叉编译段错误；优化 `/usr/share/nmap` 软链接布局消除冗余镜像层。
- **系统性能默认并发数收敛**：调整 `system_config.py`、`performance_config.py` 与 `start_worker_prod.sh` 默认并发基线，将 Heavy 与 Light 队列默认并发数从 2 收敛为 1，大幅降低单核/双核小内存 VPS 首次部署的负载压力，提供更稳健的开箱体验。
- **PoC 详情抽屉交互与安全加固**：重塑 PoC 管理详情抽屉交互，危险级别采用彩色语义 Tag（Critical/High/Medium/Low），修复建议配置高亮引用区块，参考链接支持带图标的外链安全跳转（`rel="noopener noreferrer"`），空值与未定义选填字段智能折叠隐藏。

### 🐛 问题修复与加固
- **资产分组死字段清理与 CRUD 边界防御**：彻底剔除资产分组文档中历史遗留且从未被扫描/监控链路消费的 `black_scope` 与 `black_scope_array` 冗余死字段，同步收敛前后端与 MCP Server 协议入参；新增组内至少保留一个资产范围的删除防御阻断；规范 PyMongo 异常捕获；子资产级联删除统一强制转换字符串 ObjectId；单项移除时同步清理 `domain_status` 字典规避幽灵状态残留。
- **在线更新器并发锁加固与阶段态势可视化**：`updater.py` 内部引入 `progress_lock` 互斥锁保障并发线程安全，分层传输进度每 3 秒聚合摘要输出至主日志，消除长时间下载无日志的卡死焦虑；前端系统更新 Modal 重构为 3 阶段态势追踪，集成动态心跳呼吸指示灯与 Docker 分层芯片滚动显示，完善组件卸载定时器销毁机制。
- **稳定版本镜像快照全面覆盖**：部署脚本 `start-prod.sh` 镜像备份由单一 Web/Worker/Frontend 扩充至全量微服务（新增 `arl-puppeteer` 与 `osint-service`），升级前全自动打标 `backup-stable`。
- **正则转义字符规范化**：修复 Python 3.12+ 环境下 `nmap.py` 中的无效反斜杠正则转义告警（使用 raw string `r'...'`）。

### 🛡️ 安全与配置
- **存量指纹与 PoC 增量平滑同步与防复活机制**：`arlupdate.py` 重构 `fingerprint_info_update()` 与 `npoc_info_update()`，确保存量升级仅增量补齐新增指纹与插件，避免覆盖用户自定义属性；引入 `fingerprint_deleted` 集合机制，用户在 UI 主动删除的内置指纹记录删除标记，不再因系统升级或重启而强制复活（重新手动添加或全量 JSON 重置时自动清除）；建立唯一索引时遇键冲突自动通过聚合管道无损去重降级，彻底杜绝 E11000 启动崩溃。
- **Nginx Basic Auth 网关策略优化**：`default.conf.prod` 中将 Basic Auth 前置网关默认状态调整为 `auth_basic off;`，消除首次安装双重账号密码的困惑与误解；保留 Web 顶部导航栏一键热开启/关闭与修改凭据功能，对齐 README 与全链路文档。
- **云原生高频端口与特征库扩充**：`webapp.json` 针对 Kubernetes、Kubelet、etcd、Nacos 等云原生资产进行深度指纹加固，清理并归并 `etcd-io` 冗余规则；在 `port_top100.txt` 与 `port_top1000.txt` 字典中扩充 2375、2376、2379、2380、8500、8848 等云原生服务核心端口。

---

## [v1.3.0] - 2026-09-01

### 🚀 新增功能
- **纯 Python WIH 敏感信息提取引擎**：彻底剥离 Go 编译外部二进制依赖，基于纯 Python 实现高精敏感特征提取与流式分块解析器，新增三级风险评估机制（CRITICAL / MEDIUM / LOW），全面覆盖主流云厂商 AK/SK、微信凭据、JWT、私钥及敏感 API。
- **首页立体态势大屏重塑**：重构全局仪表盘为 4 行立体态势大屏，集成实时资产核心指标软胶囊、双折线监控与资产增长趋势图、Top 10 指纹分布柱状图、漏洞威胁严重度立体环形图以及最新任务实时动态审计流。
- **超大字典异步分片上传**：字典管理新增异步超大文件上传管道与流式落盘处理，支持在线状态轮询、自动去重及 7 天 TTL 自动过期机制。
- **无感剪贴板与被动 DNS 扩充**：前端集成通用剪贴板工具（`clipboard.js`），支持资产一键复制；DNS 查询模块扩充 Anubis、HackerTarget 与 Wayback 被动解析插件。

### 🛠️ 性能与重构
- **仪表盘全链路聚合加速**：后端查询全量迁移至 MongoDB 聚合管道（Aggregation Pipeline），前端集成 Vue Keep-Alive 视图保活机制与骨架屏加载，彻底杜绝全表轮询带来的性能延迟。
- **资产分组探测状态持久化**：引入 `domain_status` 探测状态与覆盖度批量聚合与持久化回写机制，消除前端分组列表渲染时的全表正则扫描；`arlupdate.py` 内置存量资产分组静默预计算补齐。
- **字典管理安全加固与进程锁**：字典读写全面引入 `fcntl.flock` 跨进程/跨线程排他锁与共享锁，内置核心字典白名单防物理删除保护，严格限制目录穿越与 symlink 符号链接逃逸。
- **子域名与 CDN 规则库扩充**：新增 `domain_top300.txt` 递归高频子域名字典（引擎层内置内存兜底）；扩充并优化 `domain_2w.txt`、`altdnsdict.txt`、`cdn_info.json` 及 `webapp.json` 特征库。

### 🐛 问题修复与加固
- **僵尸任务自动收敛与调度自愈**：启动与更新时自动探测并收敛因系统重启中断的非终态任务至 `ERROR` 状态，并自动恢复周期监控调度器。
- **任务管理状态机与容错修复**：修复任务批量停止调用链容错机制与已停止任务的删除限制；企业资产侦查支持批量重启与状态机防御加固。
- **服务执行与插件调用修复**：修复 AltDNS 跨业务连字符生成返回值缺失问题，修复 FileLeak 执行方法缺失异常。
- **天眼查投资比例严格过滤**：优化天眼查股权穿透查询最低投资比例严格过滤与层数兜底逻辑。

### 🛡️ 安全与配置
- **存量数据平滑迁移与联合索引防崩**：`arlupdate.py` 内置历史 `wih` / `asset_wih` 数据的 `fnv_hash` 自动回填，并在建立 `(site, fnv_hash)` 联合唯一索引时内置聚合去重降级机制，彻底杜绝 E11000 启动崩溃。
- **Nginx 网关与更新器全链路自愈**：重构 Nginx Basic Auth 前置网关热切换与状态探测；修复 Nginx 正则匹配劫持截图 API 导致的图片加载异常；`updater.py` 增强 Docker 守护进程探测、自愈重连与 pty slave fd 泄漏规避。
- **容器资源精细化配额与内核调优**：`docker-compose.prod.yml` 保持持久化卷 100% 兼容，为所有微服务配置精细化内存限制 (`mem_limit` / `mem_reservation`) 与 `oom_score_adj` 降级保护；部署脚本固化宿主机内核参数自动调优。

---

## [v1.2.1] - 2026-08-17

### 🐛 问题修复与加固
- **字典与特征库多容器同步修复**：在 `docker-compose.prod.yml` 中为 `arl-web` 与 `arl-worker` 补充 `arl_app_dicts` 共享持久化数据卷，解决在系统设置中上传或修改字典、CDN 配置及指纹特征后，后台扫描 Worker 因跨容器隔离无法加载字典（报错字典文件不存在）的问题。
- **CI 构建与制品兼容性加固**：在 GitHub Actions 构建流程中禁用 buildx 的 `provenance` 与 `sbom` 附加层，规避阿里云 ACR 镜像推送时的兼容性报错。
- **自动更新器 Python 兼容性优化**：优化 `updater.py` 对 Python 3.6+ 环境的兼容性，并补充 `HEAD` 探针支持，提升热更新检测稳定性。

---

## [v1.2.0] - 2026-08-16

### 🚀 新增功能
- **资产监控调度双模演进**：资产分组全面支持一键下发「一次性扫描」与「周期监控」双模式，变动资产即时入库并反馈。
- **资产穿透与情报联动**：打通任务结果与资产底层全量集合（AssetSearch），天眼查（TYC）股权穿透结果支持一键直接转入资产任务。
- **字典管理现代化重构**：升级为现代三栏式交互视图，支持在线大文本预览、按行批量检索/追加/删除与 Emoji 语义化分类。
- **AI 原生 MCP 模块重塑**：将 MCP 模块全面迁移为轻量原生 Python 架构，支持向大模型与 Agent 直出 13 维全景资产大盘。
- **多通道告警与结构化排版**：重构 5 大推送通道（钉钉、企业微信、飞书、Server酱、Telegram），支持 13 维结构化资产排版，收敛防抖失效与重复推送。

### 🛠️ 性能与重构
- **操作吸附与全局状态记忆**：全站核心数据表格与顶部/底部操作栏支持悬浮吸附；全局表格分页支持最高 500 条并记忆用户偏好，页面返回自带无感静默刷新。
- **数据批量入库与阶段容错**：优化大规模 Nuclei 扫描并发写入（bulk_write）与阶段容错隔离机制，规避主键冲突与扫描中断。

### 🐛 问题修复与加固
- **任务状态约束修复**：修复任务在停止状态下的删除限制与状态对齐，完善后台扫描异常时的资源收敛。

---

## [v1.1.9] - 2026-08-14

### 🐛 问题修复
- **部署镜像兼容性修复**：补充一键部署所需的 frontend 静态资源目录至打包镜像，规避 `start-prod.sh` 在部分纯净宿主机环境下的初始化报错。

---

## [v1.1.8] - 2026-08-12

### 🚀 新增功能
- **系统级图形化安全加固**：系统配置新增 Nginx Basic Auth 安全防护图形化热切换，自动覆写并热重载网关。
- **C 段资产拓扑透视**：新增 `CidrDetailModal` 聚合弹窗组件，支持点击 C 段直观展示网段内 IP 与域名拓扑关系。
- **HTTP 响应异常探针**：新增基于 HTTP 响应体长度（`body_length`）异动的站点监控机制，结合有限状态机防抖策略降低误报。

### 🛠️ 性能与重构
- **运行时与数据库大版本升级**：
  - 核心运行环境升级至 Python 3.13 与 Celery 最新稳定版；修复 `urllib3` 废弃 `get_host` 的兼容性问题。
  - 核心数据库升级至 MongoDB 7.0，默认配置 `--wiredTigerCacheSizeGB 1` 精准约束底层引擎内存占用；提供 `upgrade-mongo.sh` 平滑迁移脚本。
- **多阶段 Docker 构建**：重构 `Dockerfile.prod` 为 Multi-stage Build，彻底隔离编译依赖与纯净运行时，大幅压缩生产镜像体积。
- **高并发上下文与索引优化**：引入 `contextvars` 与 `ContextAwareThreadPoolExecutor` 解决异步切换时任务 ID 丢失问题；为系统日志建立 TTL 与 task_id 复合索引。
- **WIH 敏感信息聚合**：重写 `AssetWihMonitor` 为微批次聚合（Micro-batching）并发写入，规避海量指纹落库时内存挤压。

### 🐛 问题修复与安全加固
- **WIH 去重算法修正**：将指纹去重粒度修正为 `(site, fnv_hash)` 联合维度，防止同一敏感文件在不同子域下被误判覆盖。
- **外部指令防注入**：修复 `infoHunter.py` 潜在的命令注入隐患，强制引入 `shlex.quote` 参数过滤。
- **初始化锁与唯一索引兜底**：`arlupdate.py` 引入分布式锁规避多 Worker 并行启动竞争条件，并增加唯一索引冲突（E11000）兜底容错。

---

## [v1.1.7] - 2026-08-05

### 🚀 新增功能
- **资产全量接口升级**：AssetSearch 重构为全新 `/asset_*` 专用接口，引入页面级资产标签管理弹窗。
- **威胁雷达精准时区计算**：GitHub 威胁情报雷达改用 UTC 24 小时绝对时间差与原子级 upsert 更新，防止漏报与重复跨线程推送。

### 🛠️ 性能与重构
- **数据库批量写入与联合唯一索引**：全面引入 `bulk_write` 与 `safe_insert_asset`，为 13 张核心资产表建立联合唯一索引，彻底杜绝极端高并发下的数据重复落库。
- **StatelessSession 网络连接池**：重构底层网络请求池，强制自适应连接回收，新增 10MB 响应体截断保护机制，规避大文件下载引发的内存泄漏。
- **浏览器微服务自愈机制**：重构 Puppeteer 截图服务，增加滚动重启（Rolling Restart）与防僵尸进程清理逻辑，修复高并发扫描下的 HTTP 503 异常。

---

## [v1.1.6] - 2026-07-28

### 🚀 新增功能
- **Puppeteer 架构微服务化**：剥离 Puppeteer 为独立常驻微服务（`arl-puppeteer`），彻底解决浏览器扫描时的 CPU 资源竞争瓶颈。
- **任务级联删除与资产关联**：任务列表删除操作新增二次确认弹窗，支持勾选“同时删除关联资产数据”。
- **爬虫反检测对抗**：Node.js 爬虫服务新增 `navigator.webdriver` 抹除和真实 UA 伪装，绕过基础 WAF 防爬策略。
- **站点截图即时预览**：资产分组详情页与资产检索页支持站点截图快速弹窗预览。

### 🛠️ 性能与重构
- **AC 自动机指纹加速**：引入 `pyahocorasick` 算法加速指纹特征匹配，并通过 `lru_cache` 预计算大幅提升正则与敏感文件泄漏比对性能。
- **启动检查动态就绪**：`start-prod.sh` 引入后端 API 动态就绪轮询探针，替代固定 sleep 时长。

---

## [v1.1.5] - 2026-07-25

### 🛠️ 性能与重构
- **部署脚本浅克隆优化**：优化生产环境自动化部署对 GitHub 浅拉取（Shallow Clone）源码的兼容性与构建容错。

---

## [v1.1.4] - 2026-07-24

### 🚀 新增功能与加固
- **一键部署底层健壮性重构**：新增并发防冲突锁、配置文件原子级写入与网络断连自动重试；自动清理幽灵容器与磁盘虚悬镜像；延长平滑停机时间至 60 秒。
- **Host 碰撞策略修复**：补齐策略中缺失的 Host 碰撞配置，确保后台任务联动与正常下发。
- **样式细节修复**：修复全局背景样式，解决长页面滚动到底部时出现的白边与背景闪烁问题。

---

## [v1.1.3] - 2026-07-20

### 🚀 新增功能
- **AI 原生架构 (MCP Server)**：首次引入独立 `mcp-server` 模块，原生支持 Model Context Protocol，赋能外部 AI 大模型穿透调度资产系统。
- **前端动态主题引擎**：引入 `theme.js` 动态引擎，支持自定义背景与全局动态配色，样式系统全面解耦。
- **实时更新终端渲染**：后台引入基于 PTY 的虚拟终端技术，解析 Docker 原生进度条与 ANSI 字符，在前端日志区实现 MB 级平滑下载进度呈现。

### 🛡️ 安全与配置
- **生产级安全网关加固**：首次部署自动生成强口令 `.htpasswd` (Basic Auth)，有效防御公网被动探测。

---

## [v1.1.2] - 2026-07-16

### 🛠️ 性能与重构
- **系统一键升级与 Nuclei 升级**：集成 Nuclei 最新扫描引擎，完善前端系统更新触发机制与 Auth 拦截器修复。

---

## [v1.1.1] - 2026-07-14

### 🚀 新增功能
- **PoC 深度管理体系**：支持在线查看、编辑与创建自定义 PoC（`ARLPoCCreate` / `ARLPoCSource`），并在删除时级联清理策略关联与本地插件文件。
- **字典可视化管理**：新增弱口令字典列表查询、内容预览、关键词检索与批量追加/删除功能。
- **IP 范围精准调度**：资产范围（Scope）与任务调度全面严格区分 `Domain` 与 `IP` 类型的校验规则。

---

## [v1.1.0] - 2026-07-12

### 🚀 新增功能
- **GitHub 威胁情报雷达**：引入 CVE 漏洞雷达、安全武器库追踪与黑客动态监测模块，支持按需启用与定时扫描。
- **告警推送生态拓展**：新增 Telegram 机器人推送支持，重构威胁告警推送链路。
- **HTTP/2 落地**：前端 Nginx 生产环境全面启用 HTTP/2 多路复用。

---

## [v1.0.8] - 2026-07-10

### 🚀 新增功能
- **PoC 批量导入**：支持 `.yml`、`.yaml`、`.py` 格式漏洞验证脚本批量上传、防目录穿越校验与数据库自动同步。
- **任务并发热扩缩容**：系统配置更新并发数时通过 Celery 控制广播（`pool_grow`/`pool_shrink`）实现即时热生效。

---

## [v1.0.6] - 2026-07-09

### 🚀 新增功能与优化
- **指纹库大幅扩充**：引入 1.6 万条增强指纹特征，优化指纹穿透查询逻辑。
- **Docker 镜像极速瘦身**：全面替换为 Headless Chromium，镜像减重 700MB+ 并接入阿里云源。

---

## [v1.0.0] - 2026-07-09

### 🎉 初始开源发布
- ARL-Next 全新资产侦察与漏洞治理平台初始版本正式开源发布。
