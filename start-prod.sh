#!/bin/bash
# ARL-Next 极简生产一键自动部署与调优脚本

set -e

CLI_REGISTRY_SOURCE=""
CLI_IMAGE_TAG=""

print_usage() {
    cat <<'EOF'
用法: sudo bash start-prod.sh [选项]

选项:
  --source <aliyun|dockerhub>   指定并持久化镜像源至 .env（默认 aliyun）
  --tag <version-tag>           指定并持久化自研镜像标签至 .env（如 latest 或 v1.4.6）
  -h, --help                    显示此帮助信息

环境变量:
  ARL_REGISTRY_SOURCE           镜像源预设（aliyun / dockerhub）
  ARL_IMAGE_REGISTRY            自定义自研镜像仓库前缀（如企业私有 Harbor）
  ARL_IMAGE_TAG                 自研镜像标签（默认 latest）
  ARL_ADMIN_PASSWORD            首次初始化管理员密码（12-1024 字符）
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --source|--registry-source)
            if [ -z "${2:-}" ]; then
                echo "❌ 错误：$1 需要指定参数值（aliyun 或 dockerhub）。" >&2
                exit 2
            fi
            CLI_REGISTRY_SOURCE="$2"
            shift 2
            ;;
        --source=*|--registry-source=*)
            CLI_REGISTRY_SOURCE="${1#*=}"
            shift
            ;;
        --tag)
            if [ -z "${2:-}" ]; then
                echo "❌ 错误：--tag 需要指定版本标签（如 latest 或 v1.4.6）。" >&2
                exit 2
            fi
            CLI_IMAGE_TAG="$2"
            shift 2
            ;;
        --tag=*)
            CLI_IMAGE_TAG="${1#*=}"
            shift
            ;;
        -h|--help)
            print_usage
            exit 0
            ;;
        *)
            echo "❌ 错误：未知参数 $1（使用 --help 查看帮助）。" >&2
            exit 2
            ;;
    esac
done

# 确保以 root 权限运行
if [ "$EUID" -ne 0 ]; then
    echo "❌ 错误：修改系统 Docker 配置和重启服务需要 root 权限，请使用 sudo 运行此脚本："
    echo "👉 sudo bash start-prod.sh"
    exit 1
fi

# 强制切换到脚本所在目录，防止因外部调用导致的相对路径报错
cd "$(dirname "$0")"

# ==================== 并发执行锁机制 ====================
LOCK_FILE="/tmp/arl_deploy.lock"
exec 9> "$LOCK_FILE"
if ! flock -n 9; then
    echo "❌ 错误：检测到另一个部署或更新任务正在运行中，请稍后再试。"
    exit 1
fi

# 出口清理临时日志文件（无痕执行）
cleanup_temp_files() {
    # 注意：/tmp/arl_dockerd.log 是长期运行 daemon 的排障依据，保留不清理；
    # 仅清理本脚本一次性命令的临时输出。
    rm -f /tmp/arl_pull_step.log /tmp/arl_deploy_step.log 2>/dev/null || true
}
trap cleanup_temp_files EXIT
# INT/TERM 时清理后显式退出，exit 会自然触发 EXIT 信号完成 cleanup_temp_files
trap 'exit 130' INT TERM

# ==================== 通用加载动画指示器 ====================
run_with_spinner() {
    local msg="$1"
    shift
    # 执行命令并在后台静默运行（强制 </dev/null 切断交互式 stdin，防止 apt/dpkg/needrestart 触碰终端）
    "$@" </dev/null > /tmp/arl_deploy_step.log 2>&1 &
    local pid=$!
    
    local spin='-\|/'
    local i=0
    
    printf "  ⚙️  %-60s" "$msg"
    while kill -0 $pid 2>/dev/null; do
        i=$(( (i+1) % 4 ))
        printf "\r  ⚙️  %-60s [%c]" "$msg" "${spin:$i:1}"
        sleep 0.1
    done
    
    local status=0
    wait "$pid" || status=$?
    if [ $status -eq 0 ]; then
        printf "\r  ✅ %-60s [完成]\n" "$msg"
    else
        printf "\r  ⚠️  %-60s [失败]\n" "$msg"
        echo "==================== ❌ 详细报错信息 ===================="
        cat /tmp/arl_deploy_step.log
        echo "========================================================="
    fi
    return $status
}

# ==================== 通用超时执行适配器 ====================
# 兼容 GNU coreutils (CentOS 7+)、rust-coreutils/uutils (Ubuntu 26.04+) 与 BusyBox：
# 1. 强制 </dev/null 切断交互式 stdin，避免 apt-get 等命令探测或修改控制终端；
# 2. 优先使用 --foreground 与 -k 5：保持子进程位于前台进程组，规避 Ubuntu 26.04
#    rust-coreutils timeout 未忽略 SIGTTOU 导致 apt-get 与 timeout 整组挂起 (T) 死锁，
#    同时确保 Ctrl+C 可直达子进程释放 dpkg 锁。
run_cmd_with_timeout() {
    local sec="$1"
    shift
    local timeout_bin=""
    timeout_bin=$(command -v timeout 2>/dev/null || true)
    if [ -n "$timeout_bin" ]; then
        if [ "${_ARL_TIMEOUT_BIN_CACHED:-}" != "$timeout_bin" ]; then
            _ARL_TIMEOUT_BIN_CACHED="$timeout_bin"
            if "$timeout_bin" --foreground -k 1 1 sh -c ':' </dev/null &>/dev/null; then
                _ARL_TIMEOUT_MODE="fg_k"
            elif "$timeout_bin" --foreground 1 sh -c ':' </dev/null &>/dev/null; then
                _ARL_TIMEOUT_MODE="fg"
            elif "$timeout_bin" -k 1 1 sh -c ':' </dev/null &>/dev/null; then
                _ARL_TIMEOUT_MODE="k"
            else
                _ARL_TIMEOUT_MODE="basic"
            fi
        fi
        case "${_ARL_TIMEOUT_MODE:-basic}" in
            fg_k)  "$timeout_bin" --foreground -k 5 "$sec" "$@" </dev/null ;;
            fg)    "$timeout_bin" --foreground "$sec" "$@" </dev/null ;;
            k)     "$timeout_bin" -k 5 "$sec" "$@" </dev/null ;;
            *)     "$timeout_bin" "$sec" "$@" </dev/null ;;
        esac
    else
        "$@" </dev/null
    fi
}

# ==================== 依赖检查与自动安装函数 ====================

# 1. 识别操作系统与包管理器
detect_os_and_pkg_manager() {
    if [ -f /etc/os-release ]; then
        . /etc/os-release
        OS_NAME=$ID
        OS_LIKE=$ID_LIKE
    else
        OS_NAME="unknown"
        OS_LIKE="unknown"
    fi

    if command -v apt-get &>/dev/null; then
        PKG_MANAGER="apt-get"
        UPDATE_CMD="apt-get -o DPkg::Lock::Timeout=60 update -y"
        INSTALL_CMD="apt-get -o DPkg::Lock::Timeout=60 install -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
    elif command -v yum &>/dev/null; then
        PKG_MANAGER="yum"
        UPDATE_CMD="yum makecache"
        INSTALL_CMD="yum install -y"
    elif command -v dnf &>/dev/null; then
        PKG_MANAGER="dnf"
        UPDATE_CMD="dnf makecache"
        INSTALL_CMD="dnf install -y"
    else
        PKG_MANAGER="unknown"
    fi
}

# 2. 检查并安装 Python 3 (最低要求 Python 3.6+)
check_and_install_python3() {
    if command -v python3 &>/dev/null; then
        local py_ver
        py_ver=$(python3 --version 2>&1 | head -n 1)
        if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' 2>/dev/null; then
            echo "❌ 错误：检测到宿主机 ${py_ver}，但部署脚本与更新服务 (arl-updater) 至少需要 Python 3.6+。"
            echo "👉 请升级宿主机 python3 至 3.6 及以上版本后重试。"
            exit 1
        fi
        echo "✅ 检测到 Python 3 已安装：${py_ver}"
        return 0
    fi

    echo "⚠️ 未检测到 Python 3，尝试自动安装..."
    detect_os_and_pkg_manager

    if [ "$PKG_MANAGER" = "unknown" ]; then
        echo "❌ 错误：未识别的包管理器，请手动安装 python3 后重试。"
        exit 1
    fi

    echo "📦 正在使用 $PKG_MANAGER 安装 python3..."
    ( export DEBIAN_FRONTEND=noninteractive; run_with_spinner "更新系统软件包列表" $UPDATE_CMD )
    ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "自动安装 Python 3" $INSTALL_CMD python3 )

    if command -v python3 &>/dev/null; then
        echo "✅ Python 3 安装成功！"
    else
        # 若安装失败且系统为 CentOS 7，尝试自动切换至阿里云 Vault 归档源后重试
        if [ "$PKG_MANAGER" = "yum" ] && grep -qi "CentOS Linux release 7" /etc/redhat-release 2>/dev/null; then
            echo "⚠️ 检测到 CentOS 7 官方源可能已停更 (EOL)，正在自动切换至阿里云 Vault 归档源重试..."
            # 健壮性防抖：原子下载机制，确认文件非空合法后再覆盖，避免断网导致原生 yum 源永久损坏
            if curl -s -f -o /tmp/CentOS-Base.repo https://mirrors.aliyun.com/repo/Centos-7.repo && [ -s /tmp/CentOS-Base.repo ]; then
                mv -f /tmp/CentOS-Base.repo /etc/yum.repos.d/CentOS-Base.repo
                sed -i -e '/aliyuncs.com/d' -e '/mirrorlist.centos.org/d' /etc/yum.repos.d/CentOS-Base.repo 2>/dev/null || true
                sed -i -e 's/mirror.centos.org\/centos\/$releasever/mirrors.aliyun.com\/centos-vault\/7.9.2009/g' /etc/yum.repos.d/CentOS-Base.repo 2>/dev/null || true
                yum makecache >/dev/null 2>&1 || true
                yum install -y python3 >/dev/null 2>&1 || true
            else
                echo "⚠️ 无法下载阿里云 Vault 归档源配置，跳过自动替换。"
            fi
        fi

        if command -v python3 &>/dev/null; then
            echo "✅ Python 3 安装成功！"
        else
            echo "❌ 错误：Python 3 自动安装失败，请手动安装后重试。"
            exit 1
        fi
    fi
}

# 3. 检查并安装 Docker Engine
check_and_install_docker() {
    if command -v docker &>/dev/null; then
        echo "✅ 检测到 Docker 已安装：$(docker --version | head -n 1)"
        return 0
    fi

    echo "⚠️ 未检测到 Docker Engine，尝试自动安装..."
    
    # 尝试使用官方 get.docker.com 脚本一键安装（海外 Docker Hub 模式跳过国内 --mirror Aliyun）
    if command -v curl &>/dev/null || command -v wget &>/dev/null; then
        echo "🌐 正在通过 Docker 官方脚本下载并安装 Docker..."
        local docker_install_args="docker --mirror Aliyun"
        if [ "${ARL_REGISTRY_SOURCE:-aliyun}" = "dockerhub" ]; then
            docker_install_args="docker"
        fi
        if command -v curl &>/dev/null; then
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "下载并运行 Docker 安装脚本" bash -c "curl -fsSL https://get.docker.com | bash -s ${docker_install_args}" ) || true
        else
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "下载并运行 Docker 安装脚本" bash -c "wget -qO- https://get.docker.com | bash -s ${docker_install_args}" ) || true
        fi
        
        # 启动并使能 Docker 服务（兼容 systemd 219：未引入 enable --now，拆分为 enable + start）
        if (command -v systemctl &>/dev/null && { run_cmd_with_timeout 30 systemctl enable docker &>/dev/null || true; run_cmd_with_timeout 30 systemctl start docker &>/dev/null; }) || run_cmd_with_timeout 30 service docker start &>/dev/null; then
            echo "✅ Docker 服务已启动！"
        fi
    else
        # 尝试通过系统包管理器安装
        detect_os_and_pkg_manager
        if [ "$PKG_MANAGER" = "unknown" ]; then
            echo "❌ 错误：无法自动安装 Docker。请参考官方文档手动安装：https://docs.docker.com/engine/install/"
            exit 1
        fi
        
        echo "📦 正在通过 $PKG_MANAGER 尝试安装 docker..."
        if [ "$PKG_MANAGER" = "apt-get" ]; then
            ( export DEBIAN_FRONTEND=noninteractive; run_with_spinner "更新系统软件包列表" $UPDATE_CMD )
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "安装 Docker" $INSTALL_CMD docker.io )
        else
            run_with_spinner "更新系统软件包列表" $UPDATE_CMD
            run_with_spinner "安装 Docker" $INSTALL_CMD docker
        fi
    fi

    if command -v docker &>/dev/null; then
        echo "✅ Docker Engine 安装成功！"
    else
        echo "❌ 错误：Docker 自动安装失败。请参考官方文档手动安装：https://docs.docker.com/engine/install/"
        exit 1
    fi
}

# 4. 检查并安装 Docker Compose 插件
check_and_install_compose() {
    # 检查 docker compose 插件是否可用
    if docker compose version &>/dev/null; then
        echo "✅ 检测到 Docker Compose 插件已安装：$(docker compose version | head -n 1)"
        return 0
    fi

    echo "⚠️ 未检测到 Docker Compose v2 插件，尝试自动安装..."
    detect_os_and_pkg_manager

    if [ "$PKG_MANAGER" = "apt-get" ]; then
        local has_plugin=0
        local has_v2=0
        if command -v apt-cache &>/dev/null; then
            local cand=""
            cand=$(LC_ALL=C apt-cache policy docker-compose-plugin 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)
            [ -n "$cand" ] && [ "$cand" != "(none)" ] && has_plugin=1 || true
            cand=$(LC_ALL=C apt-cache policy docker-compose-v2 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)
            [ -n "$cand" ] && [ "$cand" != "(none)" ] && has_v2=1 || true
            if [ "$has_plugin" -eq 0 ] && [ "$has_v2" -eq 0 ]; then
                ( export DEBIAN_FRONTEND=noninteractive; run_with_spinner "更新系统软件包列表" $UPDATE_CMD ) || true
                cand=$(LC_ALL=C apt-cache policy docker-compose-plugin 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)
                [ -n "$cand" ] && [ "$cand" != "(none)" ] && has_plugin=1 || true
                cand=$(LC_ALL=C apt-cache policy docker-compose-v2 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)
                [ -n "$cand" ] && [ "$cand" != "(none)" ] && has_v2=1 || true
            fi
        fi

        if [ "$has_plugin" -eq 1 ]; then
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "通过 apt-get 安装 docker-compose-plugin" $INSTALL_CMD docker-compose-plugin ) || true
        fi
        if ! docker compose version &>/dev/null && [ "$has_v2" -eq 1 ]; then
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "通过 apt-get 安装 docker-compose-v2" $INSTALL_CMD docker-compose-v2 ) || true
        fi
        if ! docker compose version &>/dev/null && [ "$has_plugin" -eq 0 ] && [ "$has_v2" -eq 0 ]; then
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "通过 apt-get 安装 docker-compose-plugin" $INSTALL_CMD docker-compose-plugin ) || true
            if ! docker compose version &>/dev/null; then
                ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_with_spinner "通过 apt-get 安装 docker-compose-v2" $INSTALL_CMD docker-compose-v2 ) || true
            fi
        fi
    elif [ "$PKG_MANAGER" = "yum" ] || [ "$PKG_MANAGER" = "dnf" ]; then
        run_with_spinner "通过 $PKG_MANAGER 安装 docker-compose-plugin" $INSTALL_CMD docker-compose-plugin || true
    fi

    # 统一兜底：若包管理器未能完成安装（例如未配置 Docker CE 官方源或离线环境），尝试下载独立二进制插件
    if ! docker compose version &>/dev/null; then
        echo "🌐 包管理器未能安装 Compose 插件，尝试下载 docker-compose 独立二进制包..."
        local arch os compose_url compose_tmp
        arch=$(uname -m)
        os=$(uname -s | tr '[:upper:]' '[:lower:]')
        if [ "${ARL_REGISTRY_SOURCE:-aliyun}" = "dockerhub" ]; then
            compose_url="https://github.com/docker/compose/releases/download/v2.20.2/docker-compose-${os}-${arch}"
        else
            compose_url="https://ghproxy.cn/https://github.com/docker/compose/releases/download/v2.20.2/docker-compose-${os}-${arch}"
        fi

        local plugin_dir="${ARL_DOCKER_CLI_PLUGINS_DIR:-/usr/local/lib/docker/cli-plugins}"
        local bin_link_dir="${ARL_COMPOSE_BIN_DIR:-/usr/local/bin}"
        mkdir -p "$plugin_dir"
        compose_tmp="${plugin_dir}/docker-compose.tmp"
        rm -f "$compose_tmp"
        if command -v curl &>/dev/null; then
            run_with_spinner "下载 docker-compose 二进制包" curl -fsSL --connect-timeout 15 --max-time 120 "$compose_url" -o "$compose_tmp" || true
        elif command -v wget &>/dev/null; then
            run_with_spinner "下载 docker-compose 二进制包" wget --timeout=15 -qO "$compose_tmp" "$compose_url" || true
        fi
        if [ -s "$compose_tmp" ]; then
            chmod +x "$compose_tmp"
            mv -f "$compose_tmp" "${plugin_dir}/docker-compose"
            if [ -d "$bin_link_dir" ]; then
                ln -sf "${plugin_dir}/docker-compose" "${bin_link_dir}/docker-compose" 2>/dev/null || true
            fi
        else
            rm -f "$compose_tmp"
        fi
    fi

    # 验证安装
    if docker compose version &>/dev/null; then
        echo "✅ Docker Compose 插件安装成功！"
    elif command -v docker-compose &>/dev/null; then
        echo "✅ 检测到独立版 docker-compose 已安装。配置别名兼容..."
        if [ ! -f /usr/local/lib/docker/cli-plugins/docker-compose ] && command -v docker-compose &>/dev/null; then
            mkdir -p /usr/local/lib/docker/cli-plugins
            ln -sf "$(which docker-compose)" /usr/local/lib/docker/cli-plugins/docker-compose
        fi
    else
        echo "❌ 错误：Docker Compose 自动安装失败，请手动安装后重试。"
        exit 1
    fi
}

# ==================== 极简生产化不再需要民间镜像代理 ====================
# 由于所有的镜像（包含 mongo、rabbitmq）现均由 GitHub Actions 自动推送到阿里云高可用个人私有库
# 因此直接让 docker-compose 从国内的阿里云仓库 pull，规避跨国网络超时。

# 5. 检查并配置 2G Swap 以防 OOM
check_and_configure_swap() {
    echo "⚙️ 正在检查宿主机 Swap 虚拟内存..."
    local swap_size_mb=$(free -m | awk '/^Swap:/ {print $2}')
    if [ -n "$swap_size_mb" ] && [ "$swap_size_mb" -ge 1024 ] 2>/dev/null; then
        local swap_size_gb=$(awk "BEGIN {printf \"%.1f\", $swap_size_mb/1024}")
        echo "✅ 检测到系统已有 Swap (${swap_size_gb}G)，跳过创建。"
        return 0
    fi
    
    echo "⚠️ 检测到系统未配置 Swap，正在自动划分 2G Swap 空间防止高并发扫描 OOM..."
    if run_with_spinner "创建 2G Swap 分区文件" dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none; then
        chmod 600 /swapfile
        mkswap /swapfile &>/dev/null
        swapon /swapfile &>/dev/null
        
        # 写入 fstab 开机自动挂载
        if ! grep -q "/swapfile" /etc/fstab; then
            echo "/swapfile none swap sw 0 0" >> /etc/fstab
        fi
        
        echo "✅ 2G Swap 空间自动分配并挂载成功！"
    else
        echo "❌ 错误：Swap 分配失败，可能是磁盘空间不足，跳过此步骤。"
    fi
}

# 5.5 宿主机内存预检 (已移除 mem_limit 硬限制后的部署侧补偿：只告警不阻断)
check_host_memory() {
    echo "⚙️ 正在检查宿主机物理内存..."
    local total_mb="${ARL_HOST_MEM_MB:-$(free -m 2>/dev/null | awk '/^Mem:/ {print $2}')}"
    if [ -z "$total_mb" ]; then
        echo "⚠️ 无法读取宿主机内存信息，跳过预检（首页内存占用卡片可实时查看）。"
        return 0
    fi
    # 全栈软保留约 1.8G，低于 2G 的机器去掉硬限制后 burst 风险较高
    if [ "$total_mb" -lt 2048 ] 2>/dev/null; then
        echo "⚠️ 宿主机内存仅 ${total_mb}MB（全栈软保留约 1.8G）：已移除容器硬限制，大扫描时请盯紧首页「内存占用」卡片，超 90% 请降并发或加内存。"
    else
        echo "✅ 宿主机内存 ${total_mb}MB，满足去硬限制后的运行基线！"
    fi
}

# 辅助：安全读取 .env 中指定键的值（不执行 source，避免密码中特殊字符展开）
read_env_value() {
    local env_file="$1"
    local key="$2"
    [ -f "$env_file" ] || return 1
    local line=""
    line=$(grep -E "^[[:space:]]*(export[[:space:]]+)?${key}=" "$env_file" 2>/dev/null | tail -n 1 || true)
    [ -n "$line" ] || return 1
    local val="${line#*=}"
    val="${val%$'\r'}"
    val="$(printf '%s' "$val" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    if [ "${#val}" -ge 2 ]; then
        if { [ "${val:0:1}" = '"' ] && [ "${val: -1}" = '"' ]; } || { [ "${val:0:1}" = "'" ] && [ "${val: -1}" = "'" ]; }; then
            val="${val:1:${#val}-2}"
        fi
    fi
    printf '%s' "$val"
    return 0
}

# 辅助：原子更新或追加 .env 中的键值（保持 0600 权限，保留其他无关配置行）
upsert_env_value() {
    local env_file="$1"
    local key="$2"
    local value="$3"

    if [ ! -f "$env_file" ]; then
        (umask 077 && : > "$env_file")
    fi

    local env_dir tmp_file
    env_dir="$(dirname "$env_file")"
    tmp_file="$(umask 077 && mktemp "${env_dir}/.arl_env_tmp.XXXXXX")"

    awk -v k="$key" -v v="$value" '
        BEGIN { updated = 0 }
        $0 ~ "^[[:space:]]*(export[[:space:]]+)?" k "=" {
            if (!updated) {
                print k "=" v
                updated = 1
            }
            next
        }
        { print }
        END {
            if (!updated) {
                print k "=" v
            }
        }
    ' "$env_file" > "$tmp_file"

    chmod 600 "$tmp_file" 2>/dev/null || true
    mv -f "$tmp_file" "$env_file"
}

# 镜像源解析与持久化（优先级：CLI --source > 环境变量 ARL_REGISTRY_SOURCE > .env 既有配置 > 默认 aliyun）
configure_registry_source() {
    local env_file="${ARL_ENV_FILE:-.env}"
    local default_aliyun_reg="crpi-laul1izptqrf0tkf.cn-beijing.personal.cr.aliyuncs.com/owl234-arl-prod"
    local default_dockerhub_reg="docker.io/owl234"

    local env_source="" env_registry="" env_tag="" env_mongo="" env_rabbit="" env_autoheal=""
    env_source="$(read_env_value "$env_file" "ARL_REGISTRY_SOURCE" || true)"
    env_registry="$(read_env_value "$env_file" "ARL_IMAGE_REGISTRY" || true)"
    env_tag="$(read_env_value "$env_file" "ARL_IMAGE_TAG" || true)"
    env_mongo="$(read_env_value "$env_file" "ARL_MONGO_IMAGE" || true)"
    env_rabbit="$(read_env_value "$env_file" "ARL_RABBITMQ_IMAGE" || true)"
    env_autoheal="$(read_env_value "$env_file" "ARL_AUTOHEAL_IMAGE" || true)"

    local explicit_source=""
    if [ -n "${CLI_REGISTRY_SOURCE:-}" ]; then
        explicit_source="$(printf '%s' "$CLI_REGISTRY_SOURCE" | tr '[:upper:]' '[:lower:]')"
    elif [ -n "${ARL_REGISTRY_SOURCE:-}" ]; then
        explicit_source="$(printf '%s' "$ARL_REGISTRY_SOURCE" | tr '[:upper:]' '[:lower:]')"
    fi

    if [ -n "$explicit_source" ] && [ "$explicit_source" != "aliyun" ] && [ "$explicit_source" != "dockerhub" ]; then
        echo "❌ 错误：不支持的镜像源 '${explicit_source}'，仅支持 'aliyun' 或 'dockerhub'。" >&2
        return 1
    fi

    local effective_tag="${CLI_IMAGE_TAG:-${ARL_IMAGE_TAG:-${env_tag:-latest}}}"
    if [[ ! "$effective_tag" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ ]]; then
        echo "❌ 错误：非法的镜像标签 '${effective_tag}'。" >&2
        return 1
    fi

    local effective_source="" effective_registry="" effective_mongo="" effective_rabbit="" effective_autoheal=""

    if [ -n "$explicit_source" ]; then
        effective_source="$explicit_source"
        if [ "$effective_source" = "dockerhub" ]; then
            effective_registry="$default_dockerhub_reg"
            effective_mongo="mongo:7.0"
            effective_rabbit="rabbitmq:3-alpine"
            effective_autoheal="willfarrell/autoheal:latest"
        else
            effective_registry="$default_aliyun_reg"
            effective_mongo="${default_aliyun_reg}/mongo:7.0"
            effective_rabbit="${default_aliyun_reg}/rabbitmq:3-alpine"
            effective_autoheal="${default_aliyun_reg}/autoheal:latest"
        fi
        # 显式指定源时持久化写入 .env（仅在有 CLI 指定，或目标源与 .env 既有值不一致时写入）
        if [ -n "${CLI_REGISTRY_SOURCE:-}" ] || [ "$effective_source" != "$env_source" ] || [ "$effective_registry" != "$env_registry" ]; then
            upsert_env_value "$env_file" "ARL_REGISTRY_SOURCE" "$effective_source"
            upsert_env_value "$env_file" "ARL_IMAGE_REGISTRY" "$effective_registry"
            upsert_env_value "$env_file" "ARL_MONGO_IMAGE" "$effective_mongo"
            upsert_env_value "$env_file" "ARL_RABBITMQ_IMAGE" "$effective_rabbit"
            upsert_env_value "$env_file" "ARL_AUTOHEAL_IMAGE" "$effective_autoheal"
            echo "✅ 已将镜像源持久化至 ${env_file}：${effective_source} (${effective_registry})"
        fi
    else
        # 未显式传 --source/环境变量：尊重 .env 既有配置（含自定义私有仓库），否则回落默认阿里云 ACR
        local norm_env_source
        norm_env_source="$(printf '%s' "$env_source" | tr '[:upper:]' '[:lower:]')"
        if [ -n "${ARL_IMAGE_REGISTRY:-}" ]; then
            effective_registry="${ARL_IMAGE_REGISTRY%/}"
            effective_source="${norm_env_source:-custom}"
        elif [ -n "$env_registry" ]; then
            effective_registry="${env_registry%/}"
            if [ "$effective_registry" = "$default_dockerhub_reg" ]; then
                effective_source="dockerhub"
            elif [ "$effective_registry" = "$default_aliyun_reg" ]; then
                effective_source="aliyun"
            else
                effective_source="${norm_env_source:-custom}"
            fi
        elif [ "$norm_env_source" = "dockerhub" ]; then
            effective_source="dockerhub"
            effective_registry="$default_dockerhub_reg"
        else
            effective_source="aliyun"
            effective_registry="$default_aliyun_reg"
        fi

        if [ "$effective_source" = "dockerhub" ]; then
            effective_mongo="${ARL_MONGO_IMAGE:-${env_mongo:-mongo:7.0}}"
            effective_rabbit="${ARL_RABBITMQ_IMAGE:-${env_rabbit:-rabbitmq:3-alpine}}"
            effective_autoheal="${ARL_AUTOHEAL_IMAGE:-${env_autoheal:-willfarrell/autoheal:latest}}"
        else
            effective_mongo="${ARL_MONGO_IMAGE:-${env_mongo:-${default_aliyun_reg}/mongo:7.0}}"
            effective_rabbit="${ARL_RABBITMQ_IMAGE:-${env_rabbit:-${default_aliyun_reg}/rabbitmq:3-alpine}}"
            effective_autoheal="${ARL_AUTOHEAL_IMAGE:-${env_autoheal:-${default_aliyun_reg}/autoheal:latest}}"
        fi
    fi

    if [ -n "${CLI_IMAGE_TAG:-}" ]; then
        upsert_env_value "$env_file" "ARL_IMAGE_TAG" "$effective_tag"
        echo "✅ 已将镜像版本标签持久化至 ${env_file}：ARL_IMAGE_TAG=${effective_tag}"
    fi

    export ARL_REGISTRY_SOURCE="$effective_source"
    export ARL_IMAGE_REGISTRY="$effective_registry"
    export ARL_IMAGE_TAG="$effective_tag"
    export ARL_MONGO_IMAGE="$effective_mongo"
    export ARL_RABBITMQ_IMAGE="$effective_rabbit"
    export ARL_AUTOHEAL_IMAGE="$effective_autoheal"

    echo "🌐 当前生效镜像源：${ARL_REGISTRY_SOURCE} (${ARL_IMAGE_REGISTRY}, 标签: ${ARL_IMAGE_TAG})"
}

# 辅助：仅在 .env 中缺失某键时写入默认值，严禁覆盖用户手工配置
ensure_env_default() {
    local env_file="$1"
    local key="$2"
    local value="$3"

    if [ ! -f "$env_file" ]; then
        (umask 077 && : > "$env_file")
    fi

    if grep -Eq "^[[:space:]]*(export[[:space:]]+)?${key}=" "$env_file" 2>/dev/null; then
        return 1
    fi

    printf '%s=%s\n' "$key" "$value" >> "$env_file"
    return 0
}

# 5.6 按宿主机物理内存自适应配置低内存档位（仅补缺写入 .env，不覆盖用户自定义值）
configure_memory_profile() {
    local total_mb="${ARL_HOST_MEM_MB:-$(free -m 2>/dev/null | awk '/^Mem:/ {print $2}')}"
    local env_file="${ARL_ENV_FILE:-.env}"
    local low_mem_threshold_mb=4608

    if ! [[ "$total_mb" =~ ^[0-9]+$ ]]; then
        echo "⚠️ 无法读取宿主机物理内存，跳过自适应内存档位配置。"
        return 0
    fi

    if [ "$total_mb" -le "$low_mem_threshold_mb" ] 2>/dev/null; then
        echo "⚙️ 检测到低内存宿主机 (${total_mb}MB ≤ 4G 档位)，正在向 ${env_file} 补齐轻量运行参数（已有配置保持不变）..."
        local updated=()
        if ensure_env_default "$env_file" "ARL_WEB_WORKERS" "2"; then
            updated+=("ARL_WEB_WORKERS=2")
        fi
        if ensure_env_default "$env_file" "MONGO_WT_CACHE_GB" "0.5"; then
            updated+=("MONGO_WT_CACHE_GB=0.5")
        fi
        if ensure_env_default "$env_file" "PUPPETEER_MAX_REQUESTS" "100"; then
            updated+=("PUPPETEER_MAX_REQUESTS=100")
        fi

        if [ "${#updated[@]}" -gt 0 ]; then
            echo "✅ 已写入 4G 轻量档位参数：${updated[*]}（如需调整可直接编辑 ${env_file}）"
        else
            echo "✅ ${env_file} 已包含自定义内存档位参数，保留既有配置。"
        fi
    else
        echo "✅ 宿主机内存充裕 (${total_mb}MB > 4G 档位)，保持标准全速默认配置 (ARL_WEB_WORKERS=4, MONGO_WT_CACHE_GB=1, PUPPETEER_MAX_REQUESTS=200)。"
    fi
}

# 6. 宿主机内核防假死与扫描性能调优 (vm + nf_conntrack)
tune_system_kernel_parameters() {
    echo "⚙️ 正在配置宿主机内核性能与防假死参数 (vm.* & nf_conntrack)..."

    local sysctl_dir="${ARL_SYSCTL_DIR:-/etc/sysctl.d}"
    local sysctl_conf="${ARL_SYSCTL_CONF:-/etc/sysctl.conf}"
    local nf_dir="${ARL_PROC_NETFILTER_DIR:-/proc/sys/net/netfilter}"
    local target_ct_max=262144
    local apply_conntrack=0

    # 动态应用内存参数
    sysctl -w vm.swappiness=10 &>/dev/null || true
    sysctl -w vm.vfs_cache_pressure=50 &>/dev/null || true
    sysctl -w vm.overcommit_memory=1 &>/dev/null || true

    # 探测 nf_conntrack（仅在默认路径下按需加载内核模块）
    if [ ! -d "$nf_dir" ] && [ "$nf_dir" = "/proc/sys/net/netfilter" ]; then
        modprobe nf_conntrack &>/dev/null || true
    fi

    if [ -d "$nf_dir" ]; then
        apply_conntrack=1
        local cur_ct_max=""
        if [ -r "${nf_dir}/nf_conntrack_max" ]; then
            cur_ct_max=$(cat "${nf_dir}/nf_conntrack_max" 2>/dev/null | tr -d '[:space:]' || true)
        fi
        if ! [[ "$cur_ct_max" =~ ^[0-9]+$ ]]; then
            cur_ct_max=$(sysctl -n net.netfilter.nf_conntrack_max 2>/dev/null | tr -d '[:space:]' || true)
        fi
        # 仅向上扩容，绝不把高配主机已有更大上限调小
        if [[ "$cur_ct_max" =~ ^[0-9]+$ ]] && [ "$cur_ct_max" -gt "$target_ct_max" ] 2>/dev/null; then
            target_ct_max="$cur_ct_max"
        fi
        sysctl -w "net.netfilter.nf_conntrack_max=${target_ct_max}" &>/dev/null || true
        sysctl -w net.netfilter.nf_conntrack_tcp_timeout_established=600 &>/dev/null || true
        sysctl -w net.netfilter.nf_conntrack_tcp_timeout_time_wait=30 &>/dev/null || true
    fi

    # 优先写入独立 /etc/sysctl.d/99-arl-tuning.conf，否则回退 /etc/sysctl.conf
    if [ -d "$sysctl_dir" ]; then
        local tuning_file="${sysctl_dir}/99-arl-tuning.conf"
        {
            echo "# ARL-Next managed kernel tuning"
            echo "vm.swappiness = 10"
            echo "vm.vfs_cache_pressure = 50"
            echo "vm.overcommit_memory = 1"
            if [ "$apply_conntrack" -eq 1 ]; then
                echo "net.netfilter.nf_conntrack_max = ${target_ct_max}"
                echo "net.netfilter.nf_conntrack_tcp_timeout_established = 600"
                echo "net.netfilter.nf_conntrack_tcp_timeout_time_wait = 30"
            fi
        } > "$tuning_file"
        if [ "$apply_conntrack" -eq 1 ]; then
            echo "✅ 宿主机内核参数调优完成（vm.* + nf_conntrack_max=${target_ct_max}，已持久化至 ${tuning_file}）！"
        else
            echo "✅ 宿主机内核内存参数调优完成（未检测到 nf_conntrack 接口已跳过连接表调优，已持久化至 ${tuning_file}）！"
        fi
    elif [ -f "$sysctl_conf" ]; then
        sed -i '/^vm\.swappiness[[:space:]]*=/d' "$sysctl_conf"
        sed -i '/^vm\.vfs_cache_pressure[[:space:]]*=/d' "$sysctl_conf"
        sed -i '/^vm\.overcommit_memory[[:space:]]*=/d' "$sysctl_conf"
        echo "vm.swappiness = 10" >> "$sysctl_conf"
        echo "vm.vfs_cache_pressure = 50" >> "$sysctl_conf"
        echo "vm.overcommit_memory = 1" >> "$sysctl_conf"
        if [ "$apply_conntrack" -eq 1 ]; then
            sed -i '/^net\.netfilter\.nf_conntrack_max[[:space:]]*=/d' "$sysctl_conf"
            sed -i '/^net\.netfilter\.nf_conntrack_tcp_timeout_established[[:space:]]*=/d' "$sysctl_conf"
            sed -i '/^net\.netfilter\.nf_conntrack_tcp_timeout_time_wait[[:space:]]*=/d' "$sysctl_conf"
            echo "net.netfilter.nf_conntrack_max = ${target_ct_max}" >> "$sysctl_conf"
            echo "net.netfilter.nf_conntrack_tcp_timeout_established = 600" >> "$sysctl_conf"
            echo "net.netfilter.nf_conntrack_tcp_timeout_time_wait = 30" >> "$sysctl_conf"
        fi
        echo "✅ 宿主机内核参数调优完成（已持久化至 ${sysctl_conf}）！"
    fi
}

# 6.5 宿主机用户态防换页死锁护栏 (earlyoom，best-effort 绝不阻断部署，兼容 systemd 219)
configure_earlyoom_guard() {
    echo "⚙️ 正在检查宿主机防内存换页死锁护栏 (earlyoom)..."

    local systemd_run_dir="${ARL_SYSTEMD_RUN_DIR:-/run/systemd/system}"
    if ! command -v systemctl &>/dev/null || [ ! -d "$systemd_run_dir" ]; then
        echo "ℹ️  当前宿主机未启用 systemd，跳过 earlyoom 自动配置。"
        return 0
    fi

    if ! command -v earlyoom &>/dev/null; then
        detect_os_and_pkg_manager
        if [ "$PKG_MANAGER" = "apt-get" ]; then
            echo "📦 正在尝试通过 apt-get 安装 earlyoom..."
            ( export DEBIAN_FRONTEND=noninteractive; run_cmd_with_timeout 60 apt-get -o DPkg::Lock::Timeout=30 update -qq &>/dev/null ) || true
            ( export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 NEEDRESTART_MODE=l; run_cmd_with_timeout 120 apt-get -o DPkg::Lock::Timeout=30 install -y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold earlyoom &>/dev/null ) || true
        elif [ "$PKG_MANAGER" = "dnf" ] || [ "$PKG_MANAGER" = "yum" ]; then
            echo "📦 正在尝试通过 ${PKG_MANAGER} 安装 earlyoom..."
            run_cmd_with_timeout 120 "$PKG_MANAGER" install -y -q earlyoom &>/dev/null || true
        fi
    fi

    if ! command -v earlyoom &>/dev/null; then
        echo "⚠️ 当前软件源未安装 earlyoom（常见于离线环境或未启用 EPEL 的 CentOS/RHEL），已优雅跳过。"
        echo "   建议在低内存宿主机按需手动安装 earlyoom 以降低 Swap 耗尽假死风险。"
        return 0
    fi

    local default_dir="${ARL_EARLYOOM_DEFAULT_DIR:-/etc/default}"
    local sysconfig_dir="${ARL_EARLYOOM_SYSCONFIG_DIR:-/etc/sysconfig}"
    local cfg_file=""
    if [ -d "$default_dir" ] && { [ -f "${default_dir}/earlyoom" ] || [ ! -d "$sysconfig_dir" ]; }; then
        cfg_file="${default_dir}/earlyoom"
    elif [ -d "$sysconfig_dir" ]; then
        cfg_file="${sysconfig_dir}/earlyoom"
    elif [ -d "$default_dir" ]; then
        cfg_file="${default_dir}/earlyoom"
    fi

    if [ -n "$cfg_file" ]; then
        if [ -f "$cfg_file" ] && grep -Eq '^[[:space:]]*ARL_EARLYOOM_CUSTOM=1' "$cfg_file" 2>/dev/null; then
            echo "ℹ️  检测到 ${cfg_file} 含 ARL_EARLYOOM_CUSTOM=1，保留自定义 earlyoom 参数。"
        else
            cat > "$cfg_file" <<'EOF'
# ARL-Next managed earlyoom configuration
# 如需保留手工修改，请在文件内添加 ARL_EARLYOOM_CUSTOM=1
EARLYOOM_ARGS="-r 60 -m 8 -s 15 --prefer '(chromium|chrome)' --avoid '(sshd|mongod|beam\.smp|dockerd|containerd|systemd)'"
EOF
        fi
    fi

    # 兼容 systemd 219：拆分 enable 与 restart，不使用 --now
    run_cmd_with_timeout 30 systemctl enable earlyoom &>/dev/null || true
    run_cmd_with_timeout 30 systemctl restart earlyoom &>/dev/null || true

    if systemctl is-active earlyoom &>/dev/null; then
        echo "✅ earlyoom 防换页死锁护栏已启用（优先回收 Chromium，保护 SSH/MongoDB/RabbitMQ）！"
    else
        echo "⚠️ earlyoom 服务未能启动（不阻断部署），请按需执行 'systemctl status earlyoom' 排查。"
    fi
    return 0
}

# 7. 检查宿主机磁盘剩余空间 (至少预留 2GB)
check_disk_space() {
    echo "⚙️ 正在检查宿主机磁盘剩余空间..."
    local free_kb=$(df -k . | awk 'NR==2 {print $4}')
    if [ -n "$free_kb" ] && [ "$free_kb" -lt 2097152 ] 2>/dev/null; then
        local free_mb=$((free_kb / 1024))
        echo "❌ 错误：当前目录所在磁盘剩余空间仅有 ${free_mb}MB，不足 2GB。更新可能因磁盘写满中断，请先清理磁盘后重试。"
        exit 1
    fi
    echo "✅ 宿主机磁盘空间充足！"
}

# ==================== 执行部署流程 ====================

echo "🚀 开始执行 ARL-Next 生产一键部署与调优..."

# 执行依赖检测与安装
check_and_install_python3

# 2.5 前置校验预设管理员密码 (兼容环境变量与当前目录 .env)，避免少于 12 字符导致容器启动崩溃超时
PRESET_ADMIN_PASSWORD=0
check_arl_admin_password() {
    local check_result
    if ! check_result=$(python3 -c "
import os, re, sys

pwd = os.environ.get('ARL_ADMIN_PASSWORD')
source = '环境变量'
if pwd is None and os.path.isfile('.env'):
    try:
        with open('.env', 'r', encoding='utf-8') as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith('#'):
                    continue
                if line.startswith('export '):
                    line = line[7:].lstrip()
                if '=' not in line:
                    continue
                k, v = line.split('=', 1)
                if k.strip() != 'ARL_ADMIN_PASSWORD':
                    continue
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ('\"', \"'\"):
                    v = v[1:-1]
                else:
                    v = re.split(r'\s+#', v, maxsplit=1)[0].rstrip()
                pwd = v
                source = '.env 文件'
    except OSError as exc:
        print(f'⚠️ 警告：读取 .env 失败: {exc}', file=sys.stderr)

if pwd:
    if not (12 <= len(pwd) <= 1024):
        print(f'❌ 错误：检测到 {source} 中的 ARL_ADMIN_PASSWORD 长度为 {len(pwd)} 个字符，不满足 12–1024 个字符要求。', file=sys.stderr)
        print('👉 请设置至少 12 个字符的密码，或取消该配置以由系统在首次启动时生成随机初始密码。', file=sys.stderr)
        sys.exit(2)
    print('PRESET')
else:
    print('AUTO')
"); then
        exit 1
    fi
    if [ "$check_result" = "PRESET" ]; then
        PRESET_ADMIN_PASSWORD=1
    fi
}
check_arl_admin_password
configure_registry_source

check_and_install_docker

# 4.5 统一探测 Docker 守护进程是否就绪；缺失 timeout 命令的极简环境直接探测（接受极小概率挂起风险）
docker_info_ok() {
    run_cmd_with_timeout 3 docker info &>/dev/null
}

# 4.5 轮询探测 Docker 守护进程就绪（最多 15 轮 × 每轮 ≤3 秒探测，避免慢启动误杀与卡死态无限阻塞）
wait_docker_daemon() {
    local i
    for i in {1..15}; do
        # 显式超时兜底：卡死态 daemon（socket 存在但无响应）会让 docker info 无限阻塞
        if docker_info_ok; then
            return 0
        fi
        sleep 1
    done
    return 1
}

# 4.6 检查 Docker 守护进程是否真正在运行，未运行则尝试启动
check_docker_daemon() {
    echo "⚙️ 正在检查 Docker 守护进程运行状态..."
    if docker_info_ok; then
        echo "✅ Docker 守护进程运行正常！"
        return 0
    fi

    echo "⚠️ Docker 二进制文件存在，但守护进程未运行，尝试启动..."

    # 方式一：systemd 服务托管
    if command -v systemctl &>/dev/null; then
        run_cmd_with_timeout 30 systemctl start docker 2>/dev/null || true
        if wait_docker_daemon; then
            echo "✅ Docker 守护进程启动成功！"
            return 0
        fi
    fi

    # 方式二：SysV init 服务（仅无 systemd 时使用，避免与托管实例竞争）
    if ! command -v systemctl &>/dev/null && command -v service &>/dev/null; then
        run_cmd_with_timeout 30 service docker start 2>/dev/null || true
        if wait_docker_daemon; then
            echo "✅ Docker 守护进程启动成功！"
            return 0
        fi
    fi

    # 兜底：仅在没有 systemd/service 托管的极简环境下直接启动 dockerd
    if ! command -v systemctl &>/dev/null && ! command -v service &>/dev/null && command -v dockerd &>/dev/null; then
        # 防竞争：若已有 dockerd 进程在运行（如 updater 侧刚拉起），直接等待其就绪，
        # 避免两个 dockerd 争抢 /var/run/docker.sock 与 /var/lib/docker 造成数据损坏
        if command -v pgrep &>/dev/null && pgrep -x dockerd &>/dev/null; then
            echo "⚠️ 检测到 dockerd 进程已在运行，等待其就绪..."
            if wait_docker_daemon; then
                return 0
            fi
            echo "❌ 错误：已检测到 dockerd 进程但无法就绪，可能存在异常状态，请手动排查。"
            return 1
        fi
        # 9>&- 关闭继承的部署锁 fd：flock 锁挂在打开文件描述上，子进程继承 fd 即持续持锁，
        # 否则 dockerd 长期存活会导致后续部署被误判为「另一个任务正在运行」
        # 追加模式 >> 与 updater.py 侧 dockerd 日志保持一致，避免相互截断
        nohup dockerd 9>&- >> /tmp/arl_dockerd.log 2>&1 &
        if wait_docker_daemon; then
            echo "✅ Docker 守护进程通过 dockerd 直接启动成功！"
            return 0
        fi
    fi

    echo "❌ 错误：Docker 守护进程无法启动。请手动排查："
    echo "   1. 执行 'journalctl -u docker' 或查看 dockerd 日志找出原因"
    echo "   2. 检查 'df -h' 确认磁盘未满"
    echo "   3. 检查 /var/lib/docker 目录权限"
    return 1
}

check_disk_space
check_docker_daemon || exit 1
check_and_install_compose
check_and_configure_swap
check_host_memory
configure_memory_profile
tune_system_kernel_parameters
configure_earlyoom_guard

# 1. 宿主机 Docker 守护进程性能调优 (userland-proxy)
DOCKER_CONFIG_DIR="/etc/docker"
DOCKER_CONFIG_FILE="$DOCKER_CONFIG_DIR/daemon.json"

mkdir -p "$DOCKER_CONFIG_DIR"

echo "⚙️ 正在检查并配置宿主机 Docker 性能调优参数..."

# 使用 Python 脚本安全读取/修改 JSON，防止格式损坏并保证原子写入
UPDATED=$(python3 -c "
import json, os
path = '$DOCKER_CONFIG_FILE'
tmp_path = path + '.tmp'
data = {}
if os.path.exists(path) and os.path.getsize(path) > 0:
    try:
        with open(path, 'r') as f:
            data = json.load(f)
    except Exception as e:
        print('ERROR')
        exit(0)
if data.get('userland-proxy') != False:
    data['userland-proxy'] = False
    try:
        with open(tmp_path, 'w') as f:
            json.dump(data, f, indent=4)
        os.replace(tmp_path, path)
        print('UPDATED')
    except Exception:
        print('ERROR')
else:
    print('NO_CHANGE')
")

if [ "$UPDATED" = "ERROR" ]; then
    echo "⚠️ 警告：无法解析已有的 $DOCKER_CONFIG_FILE，可能存在 JSON 语法错误，跳过自动性能配置。"
elif [ "$UPDATED" = "UPDATED" ]; then
    echo "✅ 已成功配置 'userland-proxy': false 参数。正在重启 Docker 服务使配置生效..."
    if (run_cmd_with_timeout 30 systemctl restart docker &>/dev/null || run_cmd_with_timeout 30 service docker restart &>/dev/null) && wait_docker_daemon; then
        echo "✅ Docker 服务重启并就绪成功！"
    else
        echo "⚠️ 警告：无法通过 systemctl 或 service 重启 Docker 服务，这可能是因为您运行在非 systemd 环境中。"
        echo "👉 请在部署完成后手动重启 Docker 服务以使性能调优生效。"
    fi
else
    echo "✅ 宿主机 Docker 性能参数已是最佳状态，无需修改。"
fi

# 2. 准备证书存放目录与配置权限
echo "📁 正在检查证书存放目录与权限..."
mkdir -p ./ssl-certs
chmod 755 ./ssl-certs

if [ ! -f "./ssl-certs/arl.crt" ] || [ ! -f "./ssl-certs/arl.key" ]; then
    echo "⚠️ 提示：未在 ./ssl-certs/ 目录下检测到 arl.crt 或 arl.key。"
    echo "⚙️ 正在自动生成临时自签名 SSL 证书以确保 Nginx 服务能正常启动..."
    if command -v openssl &>/dev/null; then
        openssl req -new -newkey rsa:2048 -days 365 -nodes -x509 \
            -subj "/C=CN/ST=GD/L=SZ/O=ARL/CN=localhost" \
            -keyout ./ssl-certs/arl.key \
            -out ./ssl-certs/arl.crt
    else
        echo "❌ 错误：未检测到 openssl，无法生成临时证书。请先安装 openssl，或自行将证书放入 ssl-certs 目录。"
        exit 1
    fi
fi

# 确保 Nginx 容器内的非 root 用户有权限读取证书
if [ -f "./ssl-certs/arl.key" ]; then
    chmod 644 ./ssl-certs/arl.key
fi
if [ -f "./ssl-certs/arl.crt" ]; then
    chmod 644 ./ssl-certs/arl.crt
fi
echo "✅ 证书目录与文件权限已配置完毕！"

# 2.1 同步自签证书到 MCP 客户端可自动发现的路径
# MCP 客户端默认校验证书链；首次启动自动签发的证书 CN=localhost 且不含 SAN 扩展，
# 无法覆盖局域网 IP。将同一证书放置于 ./certs/arl.crt，客户端在同机回环部署下
# 即可自动信任（链校验保留，仅跳过主机名匹配），无需手工分发证书文件。
# 注：./certs/arl.crt 与 MCP 客户端本机运行时的 <项目>/certs/arl.crt 是不同副本，
#     同机部署需在客户端侧另行放置；远程部署需设置 ARL_CA_BUNDLE。
if [ -f "./ssl-certs/arl.crt" ]; then
    mkdir -p ./certs
    chmod 755 ./certs
    if ! cmp -s ./ssl-certs/arl.crt ./certs/arl.crt; then
        cp -f ./ssl-certs/arl.crt ./certs/arl.crt
        echo "✅ 已将自签证书同步至 ./certs/arl.crt（供 MCP 客户端自动发现）"
    fi
    chmod 644 ./certs/arl.crt
fi

# 2.5 宿主机防火墙与 Docker 网桥互通加固 (针对 CentOS/RHEL/Firewalld 等环境)
configure_firewall_and_network() {
    if command -v firewall-cmd &>/dev/null && systemctl is-active firewalld &>/dev/null; then
        echo "⚙️ 检测到宿主机 Firewalld 运行中，正在自动加固网络与端口放行..."
        local need_reload=0
        local fw_ports
        fw_ports=$(firewall-cmd --list-ports 2>/dev/null || true)

        # 1. 自动放行 5173/tcp (前端 HTTPS 访问网关)
        if ! echo "$fw_ports" | grep -qw "5173/tcp"; then
            echo "  👉 正在永久放行前端核心端口 5173/tcp..."
            firewall-cmd --permanent --add-port=5173/tcp >/dev/null 2>&1 || true
            need_reload=1
        fi

        # 2. 自动放行 8888/tcp (更新守护服务探针)
        if ! echo "$fw_ports" | grep -qw "8888/tcp"; then
            echo "  👉 正在永久放行更新服务端口 8888/tcp..."
            firewall-cmd --permanent --add-port=8888/tcp >/dev/null 2>&1 || true
            need_reload=1
        fi

        # 3. 将 docker0 虚拟网桥加入 trusted 信任域，彻底杜绝防火墙拦截容器间通信与 DNS 出网
        local trusted_interfaces
        trusted_interfaces=$(firewall-cmd --zone=trusted --list-interfaces 2>/dev/null || true)
        if ! echo "$trusted_interfaces" | grep -qw "docker0"; then
            echo "  👉 正在将 docker0 网卡加入 Firewalld trusted 信任域..."
            firewall-cmd --permanent --zone=trusted --add-interface=docker0 >/dev/null 2>&1 || true
            need_reload=1
        fi

        # 若规则发生变更，重载防火墙并联动重启 Docker 恢复内核 iptables 转发链
        if [ $need_reload -eq 1 ]; then
            echo "⚙️ 正在重载 Firewalld 并联动恢复 Docker 内核转发链..."
            firewall-cmd --reload >/dev/null 2>&1 || true
            if (run_cmd_with_timeout 30 systemctl restart docker &>/dev/null || run_cmd_with_timeout 30 service docker restart &>/dev/null) && wait_docker_daemon; then
                echo "✅ Firewalld 规则与 Docker 转发链已同步加固就绪！"
            else
                echo "⚠️ 警告：重载防火墙后 Docker 重启延迟，将在部署末尾由自愈探针兜底校验。"
            fi
        else
            echo "✅ 宿主机 Firewalld 端口与网络配置已是最新状态。"
        fi
    fi
}

configure_firewall_and_network

# 3. 部署并启动系统更新服务 (updater)

# 兼容 systemd 219+ 获取指定服务的 MainPID（避免使用 systemd 230 才引入的 --value）
# 返回 0 表示成功输出纯数字 PID（未运行/未加载时为 0）；返回非 0 表示查询失败（fail-closed）
get_systemd_service_main_pid() {
    local service_name="$1"
    local show_out=""
    local main_pid=""
    if ! command -v systemctl &>/dev/null; then
        return 1
    fi
    if ! show_out=$(systemctl show -p MainPID "$service_name" 2>/dev/null); then
        return 1
    fi
    main_pid=$(printf '%s\n' "$show_out" | awk -F= '/^MainPID=/ {print $2; exit}')
    if [[ "$main_pid" =~ ^[0-9]+$ ]]; then
        printf '%s\n' "$main_pid"
        return 0
    fi
    return 1
}

# 判断目标 PID 是否为当前脚本自身或其祖先进程（防止误杀拉起脚本的父级 updater 进程）
is_ancestor_or_self_pid() {
    local target_pid="$1"
    local cur_pid="$$"
    local depth=0
    local parent_pid=""

    if ! [[ "$target_pid" =~ ^[0-9]+$ ]]; then
        return 1
    fi

    while [ -n "$cur_pid" ] && [ "$cur_pid" -gt 1 ] 2>/dev/null && [ "$depth" -lt 64 ]; do
        if [ "$cur_pid" = "$target_pid" ]; then
            return 0
        fi
        parent_pid=""
        if [ -r "/proc/$cur_pid/stat" ]; then
            # /proc/<pid>/stat 第 2 字段 (comm) 可能含空格或右括号，从最后一个 ')' 后取第 2 字段即 ppid
            parent_pid=$(awk '{sub(/^.*\) /, ""); print $2}' "/proc/$cur_pid/stat" 2>/dev/null || true)
        fi
        if ! [[ "$parent_pid" =~ ^[0-9]+$ ]]; then
            parent_pid=$(ps -o ppid= -p "$cur_pid" 2>/dev/null | tr -d '[:space:]' || true)
        fi
        if ! [[ "$parent_pid" =~ ^[0-9]+$ ]] || [ "$parent_pid" = "$cur_pid" ] || [ "$parent_pid" -le 1 ] 2>/dev/null; then
            break
        fi
        cur_pid="$parent_pid"
        depth=$((depth + 1))
    done
    return 1
}

# 收集监听 8888 端口的去重 PID 列表（兼容新版 iproute2 pid= 与旧版 CentOS 7 iproute2 3.10 格式，并支持 netstat 回退）
get_port_8888_listener_pids() {
    local ss_out=""
    local pids=""
    if command -v ss &>/dev/null && ss_out=$(ss -tlnp 2>/dev/null); then
        pids=$(printf '%s\n' "$ss_out" | awk '
            ($1 == "LISTEN" && $4 ~ /:8888$/) || ($1 ~ /^tcp/ && $2 == "LISTEN" && $5 ~ /:8888$/) {
                rest = $0
                found = 0
                while (match(rest, /pid=[0-9]+/)) {
                    pid = substr(rest, RSTART + 4, RLENGTH - 4)
                    if (!seen[pid]++) print pid
                    rest = substr(rest, RSTART + RLENGTH)
                    found = 1
                }
                if (!found) {
                    rest = $0
                    while (match(rest, /"[^"]*",[0-9]+,[0-9]+/)) {
                        seg = substr(rest, RSTART, RLENGTH)
                        sub(/^"[^"]*",/, "", seg)
                        sub(/,[0-9]+$/, "", seg)
                        if (!seen[seg]++) print seg
                        rest = substr(rest, RSTART + RLENGTH)
                    }
                }
            }
        ' || true)
        if [ -n "$pids" ]; then
            printf '%s\n' "$pids"
            return 0
        fi
    fi

    local netstat_out=""
    if command -v netstat &>/dev/null && netstat_out=$(netstat -tlnp 2>/dev/null); then
        printf '%s\n' "$netstat_out" | awk '
            $1 ~ /^tcp/ && $4 ~ /:8888$/ && $6 == "LISTEN" {
                if (match($7, /^[0-9]+\//)) {
                    pid = substr($7, 1, RLENGTH - 1)
                    if (!seen[pid]++) print pid
                }
            }
        ' || true
    fi
    return 0
}

# 清理占用 8888 端口的非 systemd 托管冲突进程（三层防误杀 + systemctl fail-closed）
cleanup_port_8888_conflicts() {
    # 护栏 1：由 updater 自身触发的在线更新不重启服务，直接跳过端口清理
    if [ "${ARL_UPDATER_SKIP_RESTART:-0}" = "1" ]; then
        return 0
    fi

    local pids=""
    pids=$(get_port_8888_listener_pids || true)
    if [ -z "$pids" ]; then
        return 0
    fi

    # 护栏 2：兼容 systemd 219 读取 MainPID；查询失败时 fail-closed，避免误杀
    local current_main_pid=""
    if ! current_main_pid=$(get_systemd_service_main_pid "arl-updater.service"); then
        echo "⚠️ 警告：检测到 8888 端口已被占用，但无法通过 systemctl 读取 arl-updater.service 的 MainPID，为防止误杀已跳过自动清理。"
        return 0
    fi

    local pid=""
    local proc_cmd=""
    while IFS= read -r pid; do
        [ -z "$pid" ] && continue
        if ! [[ "$pid" =~ ^[0-9]+$ ]] || [ "$pid" -le 10 ] 2>/dev/null; then
            continue
        fi

        # 属于当前 systemd 托管的 arl-updater 主进程，交由后续 systemctl restart 平滑接管
        if [ "$pid" = "$current_main_pid" ]; then
            continue
        fi

        # 护栏 3：禁止终止当前脚本自身或其任何祖先进程（防自杀兜底）
        if is_ancestor_or_self_pid "$pid"; then
            echo "ℹ️  检测到 8888 端口占用进程 (PID: $pid) 属于当前部署脚本的祖先进程，跳过清理。"
            continue
        fi

        proc_cmd=$(ps -p "$pid" -o args= 2>/dev/null || true)
        echo "⚠️ 警告：检测到 8888 端口被外部/遗留进程占用 (PID: $pid, 命令: $proc_cmd)，正在清理以解除端口冲突..."
        kill "$pid" 2>/dev/null || true
        sleep 1
        if kill -0 "$pid" 2>/dev/null; then
            kill -9 "$pid" 2>/dev/null || true
        fi
    done <<< "$pids"
}

deploy_and_start_updater() {
    echo "🔄 正在配置并启动系统底层更新服务 (arl-updater)..."
    local updater_dir="$(pwd)/updater"
    local updater_script="$updater_dir/updater.py"
    local systemd_dir="${ARL_SYSTEMD_DIR:-/etc/systemd/system}"
    local service_file="$systemd_dir/arl-updater.service"

    if [ ! -f "$updater_script" ]; then
        echo "⚠️ 警告：未找到更新服务脚本 $updater_script，将跳过更新服务的配置。"
        return 0
    fi

    # Firewalld 端口放行已在 configure_firewall_and_network 中统一管理与加固

    if [ -d "$systemd_dir" ] && command -v systemctl &>/dev/null; then
        cat > "$service_file" <<EOF
[Unit]
Description=ARL-Next Update Service
After=network.target docker.service

[Service]
Type=simple
User=root
WorkingDirectory=$updater_dir
ExecStart=/usr/bin/env python3 $updater_script
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

        systemctl daemon-reload
        if [ "${ARL_UPDATER_SKIP_RESTART:-0}" != "1" ]; then
            # 重启前用宿主机实际 python3 做编译与导入预检，提前暴露版本/依赖不兼容（如 Python 3.6 缺标准库类）
            if command -v python3 &>/dev/null; then
                if ! python3 -c "import importlib.util, py_compile, sys; p = sys.argv[1]; py_compile.compile(p, doraise=True); spec = importlib.util.spec_from_file_location('_arl_updater_preflight', p); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)" "$updater_script"; then
                    echo "❌ 错误：更新服务脚本 ($updater_script) 未通过宿主机 $(python3 --version 2>&1 | head -n 1) 预检！"
                    echo "👉 请检查宿主机 python3 版本（需 >= 3.6）及上述导入报错信息。"
                    exit 1
                fi
            fi

            # 仅在即将重启 systemd 托管服务前检查并清理非托管 8888 端口冲突
            cleanup_port_8888_conflicts
            systemctl enable arl-updater.service >/dev/null 2>&1
            systemctl restart arl-updater.service

            # 严格健康校验：等待并检测更新守护进程实际存活状态
            sleep 2
            if systemctl is-active arl-updater.service &>/dev/null; then
                echo "✅ 系统更新服务 (arl-updater) 启动成功且运行正常！"
            else
                echo "❌ 错误：系统更新服务 (arl-updater) 启动失败，处于异常状态！"
                echo "==================== ❌ 详细报错日志 (journalctl) ===================="
                journalctl -u arl-updater.service -n 15 --no-pager 2>/dev/null || true
                echo "====================================================================="
                if ! command -v python3 &>/dev/null; then
                    echo "👉 核心根因：宿主机未检测到 python3，请先安装 python3 (3.6+) 后重试。"
                else
                    echo "👉 当前宿主机 python3 版本：$(python3 --version 2>&1 | head -n 1)"
                fi
                exit 1
            fi
        else
            echo "✅ 跳过重启当前正在执行的更新服务..."
        fi
    else
        echo "⚠️ 警告：当前系统不支持 systemd，跳过系统更新服务的配置。"
    fi
}

deploy_and_start_updater

# （旧版镜像预拉取函数已废除，转为基于阿里云仓库全量拉取）

# 4. 从阿里云镜像仓库极速拉取并启动生产服务
ensure_frontend_htpasswd() {
    echo "🔒 正在检查基础防护机制 (Basic Auth)..."
    mkdir -p ./frontend
    chmod 755 ./frontend
    if [ -d "./frontend/.htpasswd" ]; then
        echo "⚠️ 提示：发现 ./frontend/.htpasswd 是一个目录（可能是由 Docker 错误创建），正在清理..."
        rm -rf "./frontend/.htpasswd"
    fi
    if [ ! -f "./frontend/.htpasswd" ] || [ ! -s "./frontend/.htpasswd" ]; then
        echo "⚠️ 提示：未检测到有效的 ./frontend/.htpasswd 文件，正在预置防扫描基础凭证..."
        echo 'admin:$apr1$i/Qqu0mp$6rhjb2tWaFFEqpeDcr4Su/' > ./frontend/.htpasswd
        echo "✅ 已预置 Nginx Basic Auth 网关凭证: 账号 admin / 密码 arl_next (网关默认关闭，可在 Web 顶部导航栏按需开启；注意：此非平台系统登录密码)"
    fi
    # 无论新建还是存量文件，均显式校正为 0644，确保容器内 nginx(uid 101) worker 进程跨系统可读
    chmod 644 ./frontend/.htpasswd
}

ensure_frontend_nginx_conf() {
    mkdir -p ./frontend
    chmod 755 ./frontend
    if [ -d "./frontend/default.conf.prod" ]; then
        echo "⚠️ 提示：发现 ./frontend/default.conf.prod 是一个目录（可能是由 Docker 错误创建），正在清理..."
        rm -rf "./frontend/default.conf.prod"
    fi
    if [ ! -f "./frontend/default.conf.prod" ] || [ ! -s "./frontend/default.conf.prod" ]; then
        echo "⚠️ 提示：未检测到有效的 ./frontend/default.conf.prod 文件，正在从镜像自动提取默认网关配置..."
        local fe_img="${ARL_IMAGE_REGISTRY}/arl-frontend:${ARL_IMAGE_TAG}"
        local web_img="${ARL_IMAGE_REGISTRY}/arl-web:${ARL_IMAGE_TAG}"
        local tmp_conf="./frontend/.default.conf.prod.tmp.$$"
        if docker run --rm --entrypoint cat "$fe_img" /etc/nginx/conf.d/default.conf > "$tmp_conf" 2>/dev/null && [ -s "$tmp_conf" ]; then
            cat "$tmp_conf" > ./frontend/default.conf.prod
            rm -f "$tmp_conf"
            echo "✅ 已从前端镜像恢复 ./frontend/default.conf.prod"
        elif docker run --rm --entrypoint cat "$web_img" /code/frontend/default.conf.prod > "$tmp_conf" 2>/dev/null && [ -s "$tmp_conf" ]; then
            cat "$tmp_conf" > ./frontend/default.conf.prod
            rm -f "$tmp_conf"
            echo "✅ 已从核心镜像恢复 ./frontend/default.conf.prod"
        else
            rm -f "$tmp_conf"
            echo "❌ 错误：未能自动提取 ./frontend/default.conf.prod，请确认前端或核心镜像已拉取后重试。"
            return 1
        fi
    fi
    chmod 644 ./frontend/default.conf.prod
}

verify_frontend_basic_auth_readability() {
    local conf_file="./frontend/default.conf.prod"
    [ -f "$conf_file" ] || return 0

    local auth_line
    auth_line=$(awk '
        /^[[:space:]]*location[[:space:]]/ { exit }
        /^[[:space:]]*auth_basic[[:space:]]+[^;]+;/ { print; exit }
    ' "$conf_file" 2>/dev/null || true)

    if [ -z "$auth_line" ] || echo "$auth_line" | grep -qiE '^[[:space:]]*auth_basic[[:space:]]+["'\'']?off["'\'']?[[:space:]]*;'; then
        return 0
    fi

    if ! docker exec -u nginx arl-frontend-prod sh -c 'test -f /etc/nginx/.htpasswd && test -r /etc/nginx/.htpasswd && test -s /etc/nginx/.htpasswd' >/dev/null 2>&1; then
        echo "⚠️ 警告：检测到 Nginx Basic Auth 已开启，但前端容器内 nginx(uid 101) 用户无法读取 /etc/nginx/.htpasswd！"
        echo "👉 页面可能返回 HTTP 500，请排查宿主机权限 (0644)、SELinux 策略，或执行："
        echo "   chmod 755 ./frontend && chmod 644 ./frontend/.htpasswd && docker compose -f docker-compose.prod.yml up -d --force-recreate arl-frontend"
        return 1
    fi
    return 0
}

ensure_frontend_htpasswd

if [ "${ARL_SKIP_PULL:-0}" = "1" ]; then
    echo "🐳 [1/3] 更新守护进程已在拉取新镜像前创建稳定快照，保留既有 backup-stable 快照。"
else
    echo "🐳 [1/3] 正在为当前运行版本创建稳定备份快照..."
    SNAPSHOT_SVCS=("arl-web" "arl-worker" "arl-frontend" "arl-puppeteer" "osint-service")
    for svc in "${SNAPSHOT_SVCS[@]}"; do
        img="${ARL_IMAGE_REGISTRY}/${svc}:${ARL_IMAGE_TAG}"
        if docker image inspect "$img" >/dev/null 2>&1; then
            docker tag "$img" "${svc}:backup-stable" 2>/dev/null || true
            echo "  📦 已为 ${svc} 创建稳定快照 (${svc}:backup-stable)"
        else
            echo "  ℹ️  未检测到本地 ${svc} 历史镜像，跳过快照"
        fi
    done
    echo "✅ 稳定版本镜像快照备份完毕！"
fi

pull_prod_images() {
    if [ "${ARL_SKIP_PULL:-0}" = "1" ]; then
        echo "ℹ️  更新守护进程已完成全量镜像预拉取 (ARL_SKIP_PULL=1)，跳过重复拉取以节省镜像仓配额。"
        return 0
    fi

    echo "🐳 [2/3] 正在拉取最新微服务镜像 (源: ${ARL_IMAGE_REGISTRY}, 标签: ${ARL_IMAGE_TAG})..."
    local max_retries="${ARL_PULL_MAX_RETRIES:-3}"
    local retry_sleep="${ARL_PULL_RETRY_SLEEP:-5}"
    local retry_count=0
    local daemon_retry=0
    local max_daemon_retry=2
    local pull_log="${ARL_PULL_LOG:-/tmp/arl_pull_step.log}"

    while [ "$retry_count" -lt "$max_retries" ]; do
        if (set -o pipefail; docker compose -f docker-compose.prod.yml pull 2>&1 | tee "$pull_log"); then
            echo "✅ 所有微服务镜像拉取完成！"
            return 0
        fi

        # 1. 优先识别 Docker Hub 匿名拉取限流 (429 / toomanyrequests)：立即中止，避免盲目重试耗尽配额
        if grep -qiE "toomanyrequests|pull rate limit|429 Too Many Requests" "$pull_log"; then
            echo "❌ 错误：触发 Docker Hub 匿名拉取频次限流 (429 Too Many Requests / toomanyrequests)！"
            echo "👉 解决方案（二选一）："
            echo "   1. 在宿主机执行 'docker login' 登录免费 Docker Hub 账号提升拉取配额后重试；"
            echo "   2. 切换至阿里云国内镜像源：sudo bash start-prod.sh --source aliyun"
            return 1
        fi

        # 2. 区分「Docker 守护进程未运行」与「网络波动」两类失败原因
        if grep -qiE "Cannot connect to the Docker daemon|Is the docker daemon running|docker.sock" "$pull_log"; then
            daemon_retry=$((daemon_retry+1))
            if [ "$daemon_retry" -gt "$max_daemon_retry" ]; then
                echo "❌ 错误：Docker 守护进程反复异常，已尝试重启 $max_daemon_retry 次仍失败。"
                echo "👉 请手动排查：执行 'journalctl -u docker' 查看日志，检查 'df -h' 磁盘空间。"
                cat "$pull_log"
                return 1
            fi
            echo "⚠️ Docker 守护进程未在运行，正在尝试自动启动 (第 $daemon_retry/$max_daemon_retry 次)..."
            if check_docker_daemon; then
                continue
            fi
            echo "❌ 错误：Docker 守护进程启动失败，请手动排查后再运行："
            echo "   - 执行 'journalctl -u docker' 查看系统日志"
            echo "   - 执行 'df -h' 确认磁盘空间充足"
            echo "   - 确认 /var/lib/docker 目录权限正常"
            cat "$pull_log"
            return 1
        fi

        retry_count=$((retry_count+1))
        if [ "$retry_count" -ge "$max_retries" ]; then
            echo "❌ 错误：多次拉取镜像失败，请检查服务器网络或稍后再试。"
            if [ "${ARL_REGISTRY_SOURCE:-aliyun}" = "dockerhub" ]; then
                echo "👉 若当前节点访问 Docker Hub 受限，可切换至阿里云源：sudo bash start-prod.sh --source aliyun"
            else
                echo "👉 若当前为海外服务器，可切换至 Docker Hub 镜像源：sudo bash start-prod.sh --source dockerhub"
            fi
            cat "$pull_log"
            return 1
        fi
        local wait_sec=$((retry_sleep * retry_count))
        echo "⚠️ 镜像拉取遇到网络波动，正在进行第 $retry_count 次重试 (等待 ${wait_sec} 秒)..."
        if [ "$wait_sec" -gt 0 ] 2>/dev/null; then
            sleep "$wait_sec"
        fi
    done
    return 1
}

pull_prod_images || exit 1
ensure_frontend_nginx_conf || exit 1

echo "🗺️ [2.5/3] 正在预填充 GeoIP 数据库命名卷 (arl-next-prod_arl_geoip)..."
GEOIP_VOL="arl-next-prod_arl_geoip"
docker volume create --label com.docker.compose.project=arl-next-prod --label com.docker.compose.volume=arl_geoip "$GEOIP_VOL" >/dev/null 2>&1 || true
GEOIP_MOUNT_ARGS=()
if [ -f "./tools/fetch_geoip.py" ]; then
    GEOIP_MOUNT_ARGS=(-v "$(pwd)/tools/fetch_geoip.py:/code/tools/fetch_geoip.py:ro")
fi
if ! docker run --rm -v "${GEOIP_VOL}:/geoip" "${GEOIP_MOUNT_ARGS[@]}" -e MAXMIND_LICENSE_KEY="${MAXMIND_LICENSE_KEY:-}" "${ARL_IMAGE_REGISTRY}/arl-web:${ARL_IMAGE_TAG}" /code/backend/.venv-docker/bin/python /code/tools/fetch_geoip.py --dir /geoip; then
    echo "⚠️ GeoIP 卷预填充失败（不阻断部署，服务以降级模式运行）"
fi

echo "🚀 [3/3] 正在启动生产多服务容器组并清理可能遗留的孤儿容器..."
docker compose -f docker-compose.prod.yml up -d --remove-orphans

# 若前端容器未因镜像变更而重建，主动校验并热重载 Nginx 以确保新版 default.conf.prod 生效
if docker exec arl-frontend-prod nginx -t >/dev/null 2>&1; then
    docker exec arl-frontend-prod nginx -s reload >/dev/null 2>&1 || true
fi
verify_frontend_basic_auth_readability || true

# 兜底自愈：若存量 arl-web-prod 镜像尚未内置 mongodump/mongorestore，自动从同架构 arl-mongodb-prod 注入
if ! docker exec arl-web-prod test -x /usr/local/bin/mongodump 2>/dev/null; then
    MTOOLS_TMP="$(mktemp -d)"
    if docker cp arl-mongodb-prod:/usr/bin/mongodump "$MTOOLS_TMP/mongodump" 2>/dev/null && \
       docker cp arl-mongodb-prod:/usr/bin/mongorestore "$MTOOLS_TMP/mongorestore" 2>/dev/null; then
        docker cp "$MTOOLS_TMP/mongodump" arl-web-prod:/usr/local/bin/mongodump 2>/dev/null || true
        docker cp "$MTOOLS_TMP/mongorestore" arl-web-prod:/usr/local/bin/mongorestore 2>/dev/null || true
    fi
    rm -rf "$MTOOLS_TMP"
fi

wait_backend_ready() {
    echo "⏳ 正在等待后端 API 就绪 (动态健康探针检测)..."
    local max_wait="${ARL_BACKEND_READY_TIMEOUT:-120}"
    local interval="${ARL_BACKEND_READY_INTERVAL:-2}"
    local wait_time=0

    while [ "$wait_time" -lt "$max_wait" ]; do
        if docker exec arl-web-prod curl -s http://127.0.0.1:5000/ > /dev/null 2>&1; then
            echo "✅ 后端服务已完全就绪 (耗时 ${wait_time} 秒)"
            return 0
        fi

        local web_status web_restarting web_restarts
        web_status=$(docker inspect --format '{{.State.Status}}' arl-web-prod 2>/dev/null || echo "")
        web_restarting=$(docker inspect --format '{{.State.Restarting}}' arl-web-prod 2>/dev/null || echo "false")
        web_restarts=$(docker inspect --format '{{.RestartCount}}' arl-web-prod 2>/dev/null || echo "0")

        if [ "$web_status" = "exited" ] || [ "$web_status" = "dead" ] || { [ "$web_restarting" = "true" ] && [ "${web_restarts:-0}" -ge 2 ] 2>/dev/null; }; then
            echo ""
            echo "❌ 致命错误：后端容器 (arl-web-prod) 启动崩溃 (状态: ${web_status}, 重启次数: ${web_restarts})！"
            echo "📋 后端容器最近 30 行日志："
            echo "------------------------------------------------------------"
            docker logs --tail=30 arl-web-prod 2>&1 || true
            echo "------------------------------------------------------------"
            echo "💡 如需回退至更新前的稳定快照，可在部署目录执行："
            echo "   for s in arl-web arl-worker arl-frontend arl-puppeteer osint-service; do docker image inspect \"\${s}:backup-stable\" >/dev/null 2>&1 && docker tag \"\${s}:backup-stable\" \"${ARL_IMAGE_REGISTRY}/\${s}:${ARL_IMAGE_TAG}\"; done && docker compose -f docker-compose.prod.yml up -d --no-build --pull never"
            return 1
        fi

        if [ "$interval" -gt 0 ] 2>/dev/null; then
            sleep "$interval"
        fi
        wait_time=$((wait_time + interval))
        echo "  ⏳ 健康探针探测中... (${wait_time} / ${max_wait} 秒)"
    done

    echo ""
    echo "❌ 错误：后端服务 (arl-web-prod) 在 ${max_wait} 秒内未就绪，已终止本次部署判定。"
    echo "📋 后端容器最近 30 行日志："
    echo "------------------------------------------------------------"
    docker logs --tail=30 arl-web-prod 2>&1 || true
    echo "------------------------------------------------------------"
    echo "💡 若日志显示仍在执行大表索引构建或数据迁移，请勿立即回滚，等待其自然完成即可；若确认启动异常，可执行回滚："
    echo "   for s in arl-web arl-worker arl-frontend arl-puppeteer osint-service; do docker image inspect \"\${s}:backup-stable\" >/dev/null 2>&1 && docker tag \"\${s}:backup-stable\" \"${ARL_IMAGE_REGISTRY}/\${s}:${ARL_IMAGE_TAG}\"; done && docker compose -f docker-compose.prod.yml up -d --no-build --pull never"
    return 1
}

wait_backend_ready || exit 1

wait_worker_ready() {
    echo "⏳ 正在等待扫描任务 Worker (arl-worker-prod) 消费者就绪..."
    local max_wait="${ARL_WORKER_READY_TIMEOUT:-60}"
    local interval="${ARL_WORKER_READY_INTERVAL:-3}"
    if ! [[ "$max_wait" =~ ^[0-9]+$ ]]; then
        max_wait=60
    fi
    local start_sec="$SECONDS"
    local elapsed=0

    while true; do
        if docker exec arl-worker-prod bash -c "cd /code/backend && /code/backend/.venv-docker/bin/celery -A app.celerytask.celery inspect -t 5 ping" > /dev/null 2>&1; then
            elapsed=$((SECONDS - start_sec))
            echo "✅ 扫描任务 Worker 消费者已就绪 (耗时 ${elapsed} 秒)"
            return 0
        fi

        local worker_status worker_restarting worker_restarts
        worker_status=$(docker inspect --format '{{.State.Status}}' arl-worker-prod 2>/dev/null || echo "")
        worker_restarting=$(docker inspect --format '{{.State.Restarting}}' arl-worker-prod 2>/dev/null || echo "false")
        worker_restarts=$(docker inspect --format '{{.RestartCount}}' arl-worker-prod 2>/dev/null || echo "0")

        if [ "$worker_status" = "exited" ] || [ "$worker_status" = "dead" ] || { [ "$worker_restarting" = "true" ] && [ "${worker_restarts:-0}" -ge 2 ] 2>/dev/null; }; then
            echo ""
            echo "❌ 致命错误：扫描任务 Worker 容器 (arl-worker-prod) 启动崩溃 (状态: ${worker_status}, 重启次数: ${worker_restarts})！"
            echo "📋 Worker 容器最近 30 行日志："
            echo "------------------------------------------------------------"
            docker logs --tail=30 arl-worker-prod 2>&1 || true
            echo "------------------------------------------------------------"
            echo "💡 如需回退至更新前的稳定快照，可在部署目录执行："
            echo "   for s in arl-web arl-worker arl-frontend arl-puppeteer osint-service; do docker image inspect \"\${s}:backup-stable\" >/dev/null 2>&1 && docker tag \"\${s}:backup-stable\" \"${ARL_IMAGE_REGISTRY}/\${s}:${ARL_IMAGE_TAG}\"; done && docker compose -f docker-compose.prod.yml up -d --no-build --pull never"
            return 1
        fi

        elapsed=$((SECONDS - start_sec))
        if [ "$elapsed" -ge "$max_wait" ]; then
            break
        fi

        if [ "$interval" -gt 0 ] 2>/dev/null; then
            local remain=$((max_wait - elapsed))
            local sleep_sec="$interval"
            if [ "$sleep_sec" -gt "$remain" ]; then
                sleep_sec="$remain"
            fi
            sleep "$sleep_sec"
        else
            sleep 0.1 2>/dev/null || sleep 1
        fi
        elapsed=$((SECONDS - start_sec))
        echo "  ⏳ Worker 消费者探活中... (${elapsed} / ${max_wait} 秒)"
    done

    echo ""
    echo "❌ 错误：扫描任务 Worker (arl-worker-prod) 在 ${max_wait} 秒内未响应 Celery ping，任务可能停留在排队中！"
    echo "📋 Worker 容器最近 30 行日志："
    echo "------------------------------------------------------------"
    docker logs --tail=30 arl-worker-prod 2>&1 || true
    echo "------------------------------------------------------------"
    echo "💡 排查建议：检查 RabbitMQ 连通性 ('docker logs --tail=30 arl-rabbitmq-prod') 或确认系统并发配置未全设为 0。"
    return 1
}

wait_worker_ready || exit 1

## 4.7 验证前端 5173 端口连通性，若内核转发异常则自动自愈
verify_and_heal_port_forwarding() {
    echo "🔍 正在对前端 5173 端口进行连通性探针测试..."
    local probe_ok=0
    local max_retries=5

    # 以真实的 TLS 握手测试作为唯一基准（Ground Truth），循环重试以消除容器慢启动竞态
    for ((i=1; i<=max_retries; i++)); do
        if curl -k -s -m 3 -o /dev/null https://127.0.0.1:5173/ 2>/dev/null; then
            probe_ok=1
            break
        fi
        sleep 2
    done

    # 若多次探测均失败，首先进行容器运行状态断言（排除自身崩溃死循环）
    if [ $probe_ok -eq 0 ]; then
        local fe_status fe_restarting
        fe_status=$(docker inspect --format '{{.State.Status}}' arl-frontend-prod 2>/dev/null || echo "unknown")
        [ -z "$fe_status" ] && fe_status="unknown"
        fe_restarting=$(docker inspect --format '{{.State.Restarting}}' arl-frontend-prod 2>/dev/null || echo "false")

        if [ "$fe_status" != "running" ] || [ "$fe_restarting" = "true" ]; then
            local kernel_ver
            kernel_ver=$(uname -r 2>/dev/null || echo "unknown")
            echo ""
            echo "❌ 致命错误：前端网关容器 (arl-frontend-prod) 启动异常 (状态: ${fe_status}, 宿主机内核: ${kernel_ver})！"
            echo "📋 容器最近 20 行运行日志如下："
            echo "------------------------------------------------------------"
            docker logs --tail=20 arl-frontend-prod 2>&1 || true
            echo "------------------------------------------------------------"
            echo "💡 诊断提示："
            echo "   1. 若日志包含 'pwrite() ... failed (1: Operation not permitted)'："
            echo "      说明宿主机内核 (当前: ${kernel_ver}，如 Linux 3.10) 的 Docker Seccomp 拦截了底层系统调用。"
            echo "      请确认 docker-compose.prod.yml 中已为 arl-frontend 配置 'security_opt: [seccomp:unconfined]'。"
            echo "   2. 检查 Nginx 配置文件语法是否合法: docker compose -f docker-compose.prod.yml run --rm arl-frontend nginx -t"
            echo "❌ 部署已终止，请排除前端容器异常后重新执行 start-prod.sh。"
            exit 1
        fi

        echo "⚠️ 警告：检测到前端 5173 端口握手失败（常见于防火墙操作清空了内核转发链）！"
        echo "🛠️ 正在执行网络链自愈修复 (重启 Docker 恢复内核转发规则)..."
        if (run_cmd_with_timeout 30 systemctl restart docker &>/dev/null || run_cmd_with_timeout 30 service docker restart &>/dev/null) && wait_docker_daemon; then
            sleep 3
            if curl -k -s -m 5 -o /dev/null https://127.0.0.1:5173/ 2>/dev/null; then
                echo "✅ 端口转发与 NAT 规则已自动修复，5173 端口连通已恢复。"
            else
                echo "❌ 端口连通性自愈失败：前端 5173 端口仍无法建立 TLS 握手。"
                echo "📋 前端网关最近 20 行运行日志如下："
                echo "------------------------------------------------------------"
                docker logs --tail=20 arl-frontend-prod 2>&1 || true
                echo "------------------------------------------------------------"
                echo "   请排查系统防火墙 (firewalld/iptables) 及端口监听情况 (netstat -tuln | grep 5173)。"
                exit 1
            fi
        else
            echo "❌ 自动重启 Docker 失败，若外部无法访问请手动执行 'systemctl restart docker'。"
            exit 1
        fi
    else
        echo "✅ 前端端口 (5173) 内核 NAT 转发与 TLS 握手链路健康！"
    fi
}
verify_and_heal_port_forwarding

# 4.8 综合断言全部微服务容器健康状态
FAILED_SERVICES=$(docker compose -f docker-compose.prod.yml ps --status exited --status restarting --services 2>/dev/null || true)

if [ -n "$FAILED_SERVICES" ]; then
    echo ""
    echo "❌ 致命错误：部分微服务启动失败或处于异常重启状态！"
    echo "异常服务列表："
    echo "$FAILED_SERVICES"
    echo "👉 建议通过终端进入服务器执行 'docker compose -f docker-compose.prod.yml logs <服务名>' 查看具体报错。"
    echo "❌ 部署已终止，请排除微服务异常后重新执行 start-prod.sh。"
    exit 1
fi

echo "✅ 所有微服务容器均已成功启动并稳定运行中！系统更新成功！"

echo "🧹 正在清理构建过程中产生的废弃镜像缓存以释放磁盘空间..."
docker image prune -f &>/dev/null || true
echo "✅ 磁盘空间清理完成！"

# 5. 获取本地与公网真实 IP 并展示
LOCAL_IP=$(hostname -I 2>/dev/null | awk '{print $1}')
if [ -z "$LOCAL_IP" ]; then
    LOCAL_IP=$(ip route get 1.1.1.1 2>/dev/null | awk '{print $7}')
fi
if [ -z "$LOCAL_IP" ]; then
    LOCAL_IP=$(ifconfig 2>/dev/null | awk '/inet / && !/127.0.0.1/ {print $2; exit}')
fi
if [ -z "$LOCAL_IP" ]; then
    LOCAL_IP="127.0.0.1"
fi
LOCAL_IP=$(echo "$LOCAL_IP" | xargs)

PUBLIC_IP=$(curl -s --max-time 1.5 ifconfig.me 2>/dev/null || echo "")
PUBLIC_IP=$(echo "$PUBLIC_IP" | xargs)

echo "🎉 部署完成！"
echo "🌟 所有组件均已在 Docker 私有网络内隔离启动，公网仅对外暴露前端 5173 端口。"
echo "👉 请通过浏览器访问以下地址之一登录系统："
echo "   - 本地/局域网访问: https://$LOCAL_IP:5173"
if [ -n "$PUBLIC_IP" ] && [ "$PUBLIC_IP" != "$LOCAL_IP" ]; then
    echo "   - 公网访问:        https://$PUBLIC_IP:5173"
fi

echo ""
if docker exec arl-web-prod test -f /tmp/arl_initial_admin_password 2>/dev/null; then
    echo "🔑 平台系统登录初始凭据："
    echo "   - 默认账号: admin"
    echo "   - 读取初始密码: docker exec arl-web-prod cat /tmp/arl_initial_admin_password"
    echo "   - 安全提示: 该文件权限为 0600，密码不会写入启动日志；首次登录后请修改密码并执行"
    echo "     docker exec arl-web-prod rm -f /tmp/arl_initial_admin_password"
    echo "   - 说明: Basic Auth (admin / arl_next) 仅用于默认关闭的 Nginx 前置网关，并非系统登录密码。"
elif [ "$PRESET_ADMIN_PASSWORD" = "1" ]; then
    echo "🔑 平台系统登录凭据提示："
    echo "   - 默认账号: admin"
    echo "   - 初始密码: 若为首次初始化，已使用配置的 ARL_ADMIN_PASSWORD（不生成 /tmp/arl_initial_admin_password）；"
    echo "     若库中已存在 admin 账号，则保留既有密码不变。"
    echo "   - 如忘记密码，可执行以下命令重置后从 /tmp/arl_initial_admin_password 读取新密码："
    echo "     docker exec -it arl-web-prod /code/backend/.venv-docker/bin/python3 /code/backend/inject_user.py --reset"
else
    echo "🔑 平台系统登录凭据提示："
    echo "   - 账号: admin（本次未生成新的随机密码文件，已保留既有管理员密码）"
    echo "   - 若为首次安装后容器已重建且尚未记录密码，或已忘记密码，可执行以下命令重置："
    echo "     docker exec -it arl-web-prod /code/backend/.venv-docker/bin/python3 /code/backend/inject_user.py --reset"
    echo "     随后读取新密码: docker exec arl-web-prod cat /tmp/arl_initial_admin_password"
fi

echo ""
echo "┌────────────────────────────────────────────────────────────┐"
echo "│ 💡 生产运维特别提示 (CentOS / RHEL / Firewalld 环境)：      │"
echo "│ 若后续您手动启动、重启或修改过宿主机防火墙 (firewalld/     │"
echo "│ iptables)，防火墙会自动清空内核中的 Docker 转发链，         │"
echo "│ 此时请务必紧接着执行一次：                                 │"
echo "│ 👉 systemctl restart docker                                │"
echo "│ 即可立即自动恢复所有容器的网络映射与正常访问！             │"
echo "└────────────────────────────────────────────────────────────┘"
