# ARL-Next 快速入门（5 分钟基线）

> 目标：5 分钟走通「登录 → 建组 → 下发首个任务 → 查看结果」最小闭环。
> 本页仅保留最小路径，细节下沉至 `README.md`、`docs/API_GUIDE.md` 与 `CHANGELOG.md`。

---

## 核心能力速览

- **攻击面测绘与漏洞探测**：覆盖子域爆破、端口扫描（支持自适应主机存活策略）、站点指纹/可选截图、WIH JS 接口提取与同源可达性探测、Nuclei 社区/自建多协议模板及在线单目标调试。
- **企业全景测绘与资产组治理**：联动天眼查与工信部备案多源数据（网站、APP、小程序、快应用），支持自动建组、断点续跑、原位详情补全及资产组增量监控。
- **多协议代理池与三语国际化**：提供 HTTP/HTTPS/SOCKS5 代理节点池与 `scan` / `osint` / `intel` 三域分流；内置简体中文 / English / Русский 三语切换、MCP 治理中心与全量数据备份恢复。
- 各版本完整变更见 [`CHANGELOG.md`](../CHANGELOG.md)。

---

## 前置条件

- 一台可访问的服务器，已放行 **5173** TCP 端口（安全组与本机防火墙均需放行）。
- 服务器具备 root 权限；推荐配置 **4 核 4G 及以上**；脚本会自动补齐 Docker、Swap、内核连接表参数与低内存自适应档位，无需预装。

<details>
<summary><b>可选：4G 低内存档位参数（.env）与 earlyoom 防换页死锁护栏说明</b></summary>
<br/>

- **低内存自适应档位**：当宿主机物理内存 `≤ 4608MB`（4G 档位）时，`start-prod.sh` 仅在部署目录 `.env` 缺失对应键时自动补齐轻量默认值（不覆盖既有手工配置）；内存充裕（`> 4G`）则维持标准默认参数：

  | `.env` 参数 | 4G 档位默认 | 标准默认（`> 4G`） | 作用说明 |
  | :--- | :--- | :--- | :--- |
  | `ARL_WEB_WORKERS` | `2` | `4` | Gunicorn Web 进程数 |
  | `MONGO_WT_CACHE_GB` | `0.5` | `1` | MongoDB WiredTiger 缓存上限（GB） |
  | `PUPPETEER_MAX_REQUESTS` | `100` | `200` | 无头浏览器单实例请求轮转阈值 |

- **内核与 `earlyoom` 护栏**：脚本会同步调优 `vm.*` 与 `nf_conntrack`（连接表上限仅向上扩容至至少 `262144`，收敛 `established=600s` / `time_wait=30s`），并在检测到 `systemd` 时按 best-effort 尝试安装启用 `earlyoom`（优先回收 Chromium 渲染进程、保护 `sshd`/`mongod`/`rabbitmq`，离线或无源环境自动跳过不阻断部署）。如需保留手工修改的 `earlyoom` 配置，请在 `/etc/default/earlyoom` 或 `/etc/sysconfig/earlyoom` 中添加 `ARL_EARLYOOM_CUSTOM=1`。

</details>

---

## 步骤 1：部署并登录（约 1 分钟）

在服务器终端执行（按服务器所在网络二选一）：

- **国内服务器（阿里云 ACR，默认）**：

```bash
mkdir -p ~/ARL-Next && cd ~/ARL-Next && \
docker pull crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod/arl-web:latest && \
docker rm -f arl-temp 2>/dev/null || true && \
docker create --name arl-temp crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod/arl-web:latest && \
docker cp arl-temp:/code/start-prod.sh ./ && \
docker cp arl-temp:/code/docker-compose.prod.yml ./ && \
docker cp arl-temp:/code/updater ./ && \
docker cp arl-temp:/code/tools ./ && \
docker cp arl-temp:/code/version.txt ./ && \
docker cp arl-temp:/code/CHANGELOG.md ./ && \
docker cp arl-temp:/code/CHANGELOG_en.md ./ && \
mkdir -p ./frontend && docker cp arl-temp:/code/frontend/default.conf.prod ./frontend/ && \
docker rm -f arl-temp && \
chmod +x start-prod.sh && bash start-prod.sh
```

- **海外服务器（Docker Hub：`docker.io/owl234`）**：

```bash
mkdir -p ~/ARL-Next && cd ~/ARL-Next && \
docker pull docker.io/owl234/arl-web:latest && \
docker rm -f arl-temp 2>/dev/null || true && \
docker create --name arl-temp docker.io/owl234/arl-web:latest && \
docker cp arl-temp:/code/start-prod.sh ./ && \
docker cp arl-temp:/code/docker-compose.prod.yml ./ && \
docker cp arl-temp:/code/updater ./ && \
docker cp arl-temp:/code/tools ./ && \
docker cp arl-temp:/code/version.txt ./ && \
docker cp arl-temp:/code/CHANGELOG.md ./ && \
docker cp arl-temp:/code/CHANGELOG_en.md ./ && \
mkdir -p ./frontend && docker cp arl-temp:/code/frontend/default.conf.prod ./frontend/ && \
docker rm -f arl-temp && \
chmod +x start-prod.sh && bash start-prod.sh --source dockerhub
```

> [!TIP]
> - **镜像源持久化**：传入 `--source dockerhub` 后配置会自动写入 `.env`，后续 Web 一键更新自动沿用 Docker Hub；若遇到匿名拉取限流（`429`），请先执行 `docker login` 后重试。
> - **单行执行提示**：部分云厂商网页终端（如 Web SSH、VNC）多行粘贴时可能因吞换行导致报错（如 `No such container: arl-temp`）。若遇到此类问题，可点击展开下方「单行逐步执行版」，逐行复制执行。

<details>
<summary><b>🛠️ 若多行粘贴报错，点击展开【单行逐步执行版】</b></summary>
<br/>

```bash
# 1. 创建并进入目录
mkdir -p ~/ARL-Next && cd ~/ARL-Next

# 2. 拉取最新生产镜像
docker pull crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod/arl-web:latest

# 3. 提取编排文件
docker rm -f arl-temp 2>/dev/null || true
docker create --name arl-temp crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod/arl-web:latest
docker cp arl-temp:/code/start-prod.sh ./
docker cp arl-temp:/code/docker-compose.prod.yml ./
docker cp arl-temp:/code/updater ./
docker cp arl-temp:/code/tools ./
docker cp arl-temp:/code/version.txt ./
docker cp arl-temp:/code/CHANGELOG.md ./
docker cp arl-temp:/code/CHANGELOG_en.md ./
mkdir -p ./frontend && docker cp arl-temp:/code/frontend/default.conf.prod ./frontend/
docker rm -f arl-temp

# 4. 启动服务
chmod +x start-prod.sh && bash start-prod.sh
```

</details>

部署完成后访问 `https://<你的服务器IP>:5173`（首次自签名证书按浏览器提示继续前往）。

<p align="center"><img src="../img/quickstart-login.png" alt="登录页" width="520"></p>

| 验证层级 | 默认账号 | 默认密码 | 说明 |
| :--- | :--- | :--- | :--- |
| ARL-Next 系统登录 | `admin` | 首次启动随机生成 | 在受信宿主机执行下方命令读取；既有账号密码不变 |

```bash
docker exec arl-web-prod cat /tmp/arl_initial_admin_password
```

可在首次启动前设置 `ARL_ADMIN_PASSWORD`（至少 12 个字符）；设置后不会生成上述密码文件（注意 `sudo` 默认会清空环境变量，请使用 `sudo ARL_ADMIN_PASSWORD=... bash start-prod.sh`、`sudo -E bash start-prod.sh` 或写入部署目录 `.env`）。初始密码不写入启动日志。修改密码并确认登录成功后可删除该文件（`docker exec arl-web-prod rm -f /tmp/arl_initial_admin_password`）；若容器重建前未读取该文件，请按 `README.md` 常见问题 Q2 执行 `--reset` 重置。登录会话有效期为 24 小时。

> 说明：Nginx Basic Auth 前置网关默认关闭，如需开启请在顶部导航栏安全开关处操作。

---

## 步骤 2：建组（约 1 分钟）

> **新手默认走「手工录入资产」**：零凭据、零等待，填完即有组可用。
> 「企业全景测绘建组」是进阶路线——天眼查 GID 穿透需要商业凭据（无凭据会被弹窗引导去配），且测绘是异步后台任务。

进入左侧菜单「资产组」→ 点击「新建资产组」→ 选择「✍️ 手工录入资产」：

<p align="center"><img src="../img/quickstart-group.png" alt="资产组列表" width="850"></p>

在「资产范围」直接填写目标，支持混填 IP、CIDR 与域名（如 `1.1.1.1, baidu.com, 192.168.1.0/24`），多个以逗号或换行分隔。

<p align="center"><img src="../img/quickstart-group-manual.png" alt="手工录入资产" width="420"></p>

<details>
<summary><b>进阶：企业全景测绘建组（需天眼查凭据 / 异步等待）</b></summary>
<br/>

选择「🏢 企业全景测绘建组」，在「企业目标」粘贴天眼查链接（如 `company/25174642`）、GID 或企业工商全称：

<p align="center"><img src="../img/quickstart-group-wizard.png" alt="企业全景测绘建组" width="420"></p>

- 输入 **GID / 天眼查链接**：需要先在「系统设置 → 情报凭据」配置天眼查商业凭据，否则弹窗提示去配置。
- 输入 **企业工商全称**：走工信部官方备案检索，无需商业凭据；后端若匹配到天眼查主体会自动升级为全景双轨测绘。
- 「资产组名称」留空则按企业工商全称自动命名；保持「测绘完成后自动纳管建组」开启即可关闭页面等待后端建组。

</details>

---

## 步骤 3：下发首个任务（约 1 分钟）

> **新手默认选「快速侦查」预设**：耗时最短，先跑通闭环；按需再试常规/深度。

进入「任务管理」→ 先点击「资产侦查任务」切换视图 → 点击「新建侦查任务」（弹窗标题「新建资产侦查任务」）：

<p align="center"><img src="../img/quickstart-task-list.png" alt="任务管理" width="850"></p>

1. 「任务名称」填写可辨识的名称（如 `某集团边界资产探测_2026Q3`）。
2. 「关联资产组（可选）」如已建组可直接选择；选择后扫描完成会自动同步到该组，且全部目标必须属于该组范围。
3. 「探测目标」填写域名（`example.com`）、IP（`1.1.1.1`）或网段（`192.168.1.0/24`），多个目标换行输入。
4. 快捷预设直接点「快速侦查」。
5. 点击「下发任务」。

<p align="center"><img src="../img/quickstart-task-new.png" alt="新建任务弹窗" width="380"></p>

<details>
<summary><b>进阶：常规探测 / 深度全量怎么选</b></summary>
<br/>

- 「常规探测」：在快速侦查基础上追加服务识别、SSL 证书获取、文件泄露；覆盖较全面，耗时中等。
- 「深度全量」：启用全部插件，并关闭「跳过 CDN」（将对 CDN 节点 IP 一并扫描）；覆盖面最大、耗时与资源占用最高，套用前会二次确认。

> 提示：域名目标逐个建任务，IP / CIDR 合并为一个任务；弹窗内会如实预告派生数量。

</details>

---

## 步骤 4：查看结果（约 2 分钟）

<p align="center"><img src="../img/quickstart-dashboard.png" alt="仪表盘" width="850"></p>

- 在「任务管理」按状态筛选跟进：`进行中`、`排队中`、`已完成`、`已停止`、`异常失败`；运行阶段会显示为「进行中 · <阶段名>」（如「进行中 · 端口扫描」）。
- 任务完成后进入任务详情查看域名、站点、服务、漏洞分布；已关联资产组的任务会透出资产组标签，点击可穿透至资产组。
- 在「资产搜索」或资产组详情中使用画像抽屉下钻站点、证书、泄露与漏洞维度。

---

## 步骤 5：下一步

- 需要周期执行：进入「计划与调度」，区分「扫描计划任务」与「资产持续监控」。
- 需要调并发：进入「系统设置 → 扫描与武器库 → 并发与默认参数」，上方「进程级队列并发」为 Worker 进程数，下方「单任务内发包并发与默认扫描参数」为单任务发包并发度，二者不是同一量级。
- 需要对接自动化：访问 `https://<你的服务器IP>:5173/api/doc` 并参阅 `docs/API_GUIDE.md`；AI 协同见 `mcp-server/README.md`。

---

## 升级提示

- 建议在任务空闲时段升级：在「系统设置 → 系统运维 → 版本与系统更新」页触发更新（界面按钮标签为「一键系统更新」）会重启后台 Worker，正在运行的扫描任务将被中断。
- 数据兼容：升级时自动执行增量迁移并补齐缺失字段，不覆盖已保存配置；持久化卷名保持不变。
- 排队任务与 RabbitMQ 节点名：`docker-compose.prod.yml` 已为 RabbitMQ 固定主机名 `arl-rabbitmq`，之后容器因镜像或配置变化被重建时，排队消息不再丢失。存量部署第一次升级到包含该配置的版本时，RabbitMQ 节点名还会再变一次，升级时仍在排队的任务消息会丢失，建议先等排队中的任务执行完或手动停止。调度器会定期核对排队任务，确认消息已不存在的任务会被标记为「异常失败」，失败原因为「排队消息丢失」，一般在 Worker 启动后 10 分钟左右完成，之后在任务列表中重新运行即可；这类任务从未开始执行，不会重复扫描。

---

## 排错速查

- 浏览器报证书不安全：自签名证书属预期行为，按页面提示继续前往，或按 `README.md` 替换商业证书。
- 忘记密码：见 `README.md` 常见问题 Q2（平台密码与 Basic Auth 分开处理）。
- 更新失败提示触发更新失败：见 `README.md` 常见问题 Q3（终端手动升级或重启 `arl-updater.service`）。

---

## 相关链接

- [部署与运维（README）](../README.md) · [API 调用约定](API_GUIDE.md) · [MCP 配置](../mcp-server/README.md) · [更新日志](../CHANGELOG.md)
