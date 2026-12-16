#!/usr/bin/env python3
"""ARL-Next Worker 容器轻量级 PID-1 进程守护器（仅依赖 Python 标准库）。

职责：
1. 统一托管 arltask_light、arltask_heavy、arlgithub（按并发配置启用）、celery_beat 与 scheduler，
   保留既有 OOM 优先级分层（扫描队列 500，GitHub 队列 700）；
2. 任一托管子进程异常退出时执行指数退避自动拉起，并在短窗口内高频崩溃时触发熔断退出，
   交由 Docker restart: always 重建容器，规避单队列静默死亡而容器长期假绿；
3. 轮询本地控制目录，响应 scheduler 发出的带冷却限频的单队列定向重启指令，避免误伤健康队列；
4. 捕获 SIGTERM / SIGINT，有序向所有子进程转发优雅停机信号并在 stop_grace_period 内完成收尾。
"""

import os
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence


DEFAULT_OOM_ADJ_SCAN = "500"
DEFAULT_OOM_ADJ_GITHUB = "700"
DEFAULT_POLL_INTERVAL = 0.5
DEFAULT_SHUTDOWN_GRACE_SECONDS = 45.0
DEFAULT_TARGETED_STOP_GRACE_SECONDS = 15.0
DEFAULT_RESTART_COOLDOWN_SECONDS = 180.0
DEFAULT_BASE_BACKOFF_SECONDS = 2.0
DEFAULT_MAX_BACKOFF_SECONDS = 30.0
DEFAULT_STABLE_UPTIME_SECONDS = 60.0
DEFAULT_CRASH_WINDOW_SECONDS = 120.0
DEFAULT_MAX_CRASHES_IN_WINDOW = 5


@dataclass
class ProcessSpec:
    name: str
    command: List[str]
    cwd: Optional[str] = None
    critical: bool = True


@dataclass
class ProcessState:
    spec: ProcessSpec
    proc: Optional[subprocess.Popen] = None
    started_at: float = 0.0
    next_start_at: float = 0.0
    consecutive_crashes: int = 0
    crash_timestamps: List[float] = field(default_factory=list)
    last_targeted_restart_at: float = 0.0


def _parse_non_negative_int(raw, default=1):
    try:
        val = int(str(raw).strip())
        return max(0, val)
    except (TypeError, ValueError):
        return default


def resolve_concurrency_settings(env=None):
    """优先读取启动脚本传入的环境变量，缺失时回源 MongoDB 性能配置，失败回退保守默认值 1。"""
    source_env = os.environ if env is None else env
    keys = (
        ("heavy", "ARL_HEAVY_CONCURRENCY", "celery_heavy_concurrency"),
        ("light", "ARL_LIGHT_CONCURRENCY", "celery_light_concurrency"),
        ("github", "ARL_GITHUB_CONCURRENCY", "github_concurrency"),
    )
    resolved = {}
    db_cfg = None
    for short_key, env_key, cfg_key in keys:
        if env_key in source_env and str(source_env[env_key]).strip() != "":
            resolved[short_key] = _parse_non_negative_int(source_env[env_key], default=1)
            continue
        if db_cfg is None:
            try:
                from app.utils.performance_config import get_performance_config
                db_cfg = get_performance_config()
            except Exception:
                db_cfg = {}
        resolved[short_key] = _parse_non_negative_int(db_cfg.get(cfg_key, 1), default=1)
    return resolved


def build_default_specs(
    *,
    heavy: int,
    light: int,
    github: int,
    backend_dir: str = "/code/backend",
    celery_bin: str = "/code/backend/.venv-docker/bin/celery",
    python_bin: Optional[str] = None,
    env=None,
) -> List[ProcessSpec]:
    """按并发配置组装容器内托管子进程清单，与历史命令行参数和 OOM 分层保持一致。"""
    source_env = os.environ if env is None else env
    py = python_bin or sys.executable or "python3"
    oom_wrapper = os.path.join(backend_dir, "run_worker_with_oom_adj.py")
    specs: List[ProcessSpec] = []

    def _override_cmd(env_key, fallback_cmd):
        raw = str(source_env.get(env_key) or "").strip()
        if raw:
            return shlex.split(raw)
        return fallback_cmd

    if light > 0:
        specs.append(ProcessSpec(
            name="arltask_light",
            command=_override_cmd("ARL_CMD_LIGHT", [
                py, oom_wrapper, DEFAULT_OOM_ADJ_SCAN,
                py, celery_bin, "-A", "app.celerytask.celery", "worker",
                "-Q", "arltask_light", "-n", "arltask_light",
                "-c", str(light),
                "--max-tasks-per-child=50", "--max-memory-per-child=300000",
                "-l", "info",
            ]),
            cwd=backend_dir,
        ))

    if heavy > 0:
        specs.append(ProcessSpec(
            name="arltask_heavy",
            command=_override_cmd("ARL_CMD_HEAVY", [
                py, oom_wrapper, DEFAULT_OOM_ADJ_SCAN,
                py, celery_bin, "-A", "app.celerytask.celery", "worker",
                "-Q", "arltask,arltask_heavy", "-n", "arltask_heavy",
                "-c", str(heavy),
                "--max-tasks-per-child=5", "--max-memory-per-child=500000",
                "-l", "info",
            ]),
            cwd=backend_dir,
        ))

    if github > 0:
        specs.append(ProcessSpec(
            name="arlgithub",
            command=_override_cmd("ARL_CMD_GITHUB", [
                py, oom_wrapper, DEFAULT_OOM_ADJ_GITHUB,
                py, celery_bin, "-A", "app.celerytask.celery", "worker",
                "-Q", "arlgithub", "-n", "arlgithub",
                "-c", str(github),
                "--max-tasks-per-child=100", "--max-memory-per-child=300000",
                "-l", "info",
            ]),
            cwd=backend_dir,
        ))

    specs.append(ProcessSpec(
        name="celery_beat",
        command=_override_cmd("ARL_CMD_BEAT", [
            py, celery_bin, "-A", "app.celerytask.celery", "beat", "-l", "info",
        ]),
        cwd=backend_dir,
        critical=False,
    ))

    specs.append(ProcessSpec(
        name="scheduler",
        command=_override_cmd("ARL_CMD_SCHEDULER", [py, "-m", "app.scheduler"]),
        cwd=backend_dir,
        critical=True,
    ))

    return specs


class WorkerSupervisor:
    """无外部依赖的多进程托管器，负责自动拉起、限频定向重启与优雅停机。"""

    def __init__(
        self,
        specs: Sequence[ProcessSpec],
        *,
        control_dir: Optional[str] = None,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        shutdown_grace_seconds: float = DEFAULT_SHUTDOWN_GRACE_SECONDS,
        targeted_stop_grace_seconds: float = DEFAULT_TARGETED_STOP_GRACE_SECONDS,
        restart_cooldown_seconds: float = DEFAULT_RESTART_COOLDOWN_SECONDS,
        base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
        max_backoff_seconds: float = DEFAULT_MAX_BACKOFF_SECONDS,
        stable_uptime_seconds: float = DEFAULT_STABLE_UPTIME_SECONDS,
        crash_window_seconds: float = DEFAULT_CRASH_WINDOW_SECONDS,
        max_crashes_in_window: int = DEFAULT_MAX_CRASHES_IN_WINDOW,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        log_fn: Optional[Callable[[str], None]] = None,
    ):
        self.states: Dict[str, ProcessState] = {spec.name: ProcessState(spec=spec) for spec in specs}
        self.control_dir = control_dir
        self.poll_interval = max(0.05, float(poll_interval))
        self.shutdown_grace_seconds = max(1.0, float(shutdown_grace_seconds))
        self.targeted_stop_grace_seconds = max(1.0, float(targeted_stop_grace_seconds))
        self.restart_cooldown_seconds = max(0.0, float(restart_cooldown_seconds))
        self.base_backoff_seconds = max(0.05, float(base_backoff_seconds))
        self.max_backoff_seconds = max(self.base_backoff_seconds, float(max_backoff_seconds))
        self.stable_uptime_seconds = max(0.1, float(stable_uptime_seconds))
        self.crash_window_seconds = max(1.0, float(crash_window_seconds))
        self.max_crashes_in_window = max(1, int(max_crashes_in_window))
        self.clock = clock
        self.sleep_fn = sleep_fn
        self.log = log_fn or self._default_log
        self.shutdown_requested = False
        self.exit_code = 0

    @staticmethod
    def _default_log(msg: str):
        print(f"[worker-supervisor] {msg}", flush=True)

    def request_shutdown(self, signum=None, _frame=None):
        if not self.shutdown_requested:
            sig_label = str(signum) if signum is not None else "manual"
            self.log(f"收到退出信号 ({sig_label})，开始有序停止全部子进程...")
        self.shutdown_requested = True

    def _spawn(self, state: ProcessState):
        now = self.clock()
        self.log(f"正在启动子进程 {state.spec.name}...")
        proc = subprocess.Popen(
            state.spec.command,
            cwd=state.spec.cwd,
            start_new_session=True,
        )
        state.proc = proc
        state.started_at = now
        state.next_start_at = 0.0
        self.log(f"子进程 {state.spec.name} 已启动 (pid={proc.pid})")

    def _stop_single_process(self, state: ProcessState, grace_seconds: float):
        proc = state.proc
        if proc is None:
            return
        if proc.poll() is not None:
            state.proc = None
            return
        try:
            proc.terminate()
        except OSError:
            pass
        deadline = self.clock() + grace_seconds
        while self.clock() < deadline:
            if proc.poll() is not None:
                state.proc = None
                return
            self.sleep_fn(min(0.2, self.poll_interval))
        if proc.poll() is None:
            self.log(f"子进程 {state.spec.name} (pid={proc.pid}) 在 {grace_seconds:.1f}s 内未退出，发送 SIGKILL 清理进程组")
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                pass
        state.proc = None

    def _handle_child_exit(self, state: ProcessState, returncode: int) -> bool:
        """处理单个子进程意外退出；若触发高频崩溃熔断返回 True。"""
        now = self.clock()
        uptime = max(0.0, now - state.started_at)
        state.proc = None

        if uptime >= self.stable_uptime_seconds:
            state.consecutive_crashes = 0
            state.crash_timestamps.clear()

        state.consecutive_crashes += 1
        cutoff = now - self.crash_window_seconds
        state.crash_timestamps = [ts for ts in state.crash_timestamps if ts >= cutoff]
        state.crash_timestamps.append(now)

        if state.spec.critical and len(state.crash_timestamps) >= self.max_crashes_in_window:
            self.log(
                f"关键子进程 {state.spec.name} 在 {self.crash_window_seconds:.0f}s 内连续异常退出 "
                f"{len(state.crash_timestamps)} 次 (rc={returncode})，触发熔断退出交由容器引擎重建"
            )
            self.exit_code = 1
            self.shutdown_requested = True
            return True

        delay = min(self.max_backoff_seconds, self.base_backoff_seconds * (2 ** (state.consecutive_crashes - 1)))
        state.next_start_at = now + delay
        self.log(
            f"子进程 {state.spec.name} 异常退出 (rc={returncode}, uptime={uptime:.1f}s)，"
            f"将在 {delay:.1f}s 后自动拉起 (连续第 {state.consecutive_crashes} 次)"
        )
        return False

    def _consume_targeted_restarts(self):
        if not self.control_dir:
            return
        try:
            from app.utils.worker_health import consume_worker_restart_requests
            pending = consume_worker_restart_requests(control_dir=self.control_dir)
        except Exception as exc:
            self.log(f"读取定向重启控制目录异常: {exc}")
            return

        now = self.clock()
        for queue_name, payload in pending:
            state = self.states.get(queue_name)
            if state is None:
                continue
            reason = str(payload.get("reason") or "queue_anomaly")
            if (
                state.last_targeted_restart_at > 0
                and (now - state.last_targeted_restart_at) < self.restart_cooldown_seconds
            ):
                remaining = self.restart_cooldown_seconds - (now - state.last_targeted_restart_at)
                self.log(
                    f"忽略对 {queue_name} 的定向重启请求 (reason={reason})："
                    f"处于冷却窗口（剩余 {remaining:.0f}s）"
                )
                continue
            state.last_targeted_restart_at = now
            state.consecutive_crashes = 0
            self.log(f"收到定向重启请求：重启异常队列 Worker {queue_name} (reason={reason})")
            self._stop_single_process(state, self.targeted_stop_grace_seconds)
            if not self.shutdown_requested:
                self._spawn(state)

    def _reap_orphan_zombies(self):
        """作为容器 PID 1 时非阻塞回收意外过继的孤儿僵尸进程，避免 <defunct> 进程表耗尽。"""
        if os.getpid() != 1:
            return
        managed_by_pid = {
            st.proc.pid: st
            for st in self.states.values()
            if st.proc is not None and st.proc.returncode is None
        }
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            except OSError:
                return
            if pid <= 0:
                return
            st = managed_by_pid.pop(pid, None)
            if st is not None:
                rc = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)
                if st.proc is not None:
                    st.proc.returncode = rc
                if self._handle_child_exit(st, rc):
                    return

    def step(self):
        """执行单轮守护巡检：回收退出子进程、拉起到期进程并消费定向重启指令。"""
        now = self.clock()
        for state in self.states.values():
            if state.proc is not None:
                rc = state.proc.poll()
                if rc is not None:
                    if self._handle_child_exit(state, rc):
                        return
        self._reap_orphan_zombies()
        if self.shutdown_requested:
            return

        for state in self.states.values():
            if state.proc is None and now >= state.next_start_at:
                self._spawn(state)

        self._consume_targeted_restarts()

    def shutdown_all(self):
        """按顺序发送 SIGTERM，等待宽限窗后对残留进程组发 SIGKILL。"""
        # 优先通知 scheduler 与 beat 停止派发新任务，再向 Celery Worker 主进程发 SIGTERM 触发 warm shutdown
        ordered_names = [
            name for name in ("scheduler", "celery_beat", "arlgithub", "arltask_light", "arltask_heavy")
            if name in self.states
        ]
        for name in self.states:
            if name not in ordered_names:
                ordered_names.append(name)

        live_states = []
        for name in ordered_names:
            st = self.states[name]
            if st.proc is not None and st.proc.poll() is None:
                try:
                    st.proc.terminate()
                except OSError:
                    pass
                live_states.append(st)

        deadline = self.clock() + self.shutdown_grace_seconds
        while live_states and self.clock() < deadline:
            still_alive = []
            for st in live_states:
                if st.proc is not None and st.proc.poll() is None:
                    still_alive.append(st)
                else:
                    st.proc = None
            live_states = still_alive
            if live_states:
                self.sleep_fn(min(0.25, self.poll_interval))

        for st in live_states:
            proc = st.proc
            if proc is None or proc.poll() is not None:
                st.proc = None
                continue
            self.log(f"优雅停机超时，强制清理残留子进程组 {st.spec.name} (pid={proc.pid})")
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                pass
            st.proc = None

        self._reap_orphan_zombies()
        self.log("全部子进程已退出，守护器结束。")

    def run(self) -> int:
        if not self.states:
            self.log("未配置任何可启动进程，退出。")
            return 1
        for state in self.states.values():
            self._spawn(state)

        try:
            while not self.shutdown_requested:
                self.step()
                if not self.shutdown_requested:
                    self.sleep_fn(self.poll_interval)
        finally:
            self.shutdown_all()
        return self.exit_code


def _prepare_clean_boot(control_dir: str):
    """容器洁净重启时清除历史脏库锁定标记与残留定向重启请求。"""
    try:
        from app.utils.worker_health import (
            clear_restore_dirty_marker,
            clear_worker_restart_requests,
        )
        clear_worker_restart_requests(control_dir=control_dir)
        if os.environ.get("ARL_CLEAR_RESTORE_DIRTY_ON_BOOT", "1") != "0":
            if clear_restore_dirty_marker():
                print("[worker-supervisor] 已在洁净重启时清除历史恢复异常锁定标记。", flush=True)
    except Exception as exc:
        print(f"[worker-supervisor] 启动前状态清理跳过: {exc}", flush=True)


def main():
    backend_dir = os.path.dirname(os.path.abspath(__file__))
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    from app.utils.worker_health import get_worker_control_dir

    control_dir = get_worker_control_dir()
    _prepare_clean_boot(control_dir)

    conc = resolve_concurrency_settings()
    print(
        f"[worker-supervisor] 初始化并发配置: heavy={conc['heavy']}, "
        f"light={conc['light']}, github={conc['github']}",
        flush=True,
    )

    celery_bin = os.environ.get("ARL_CELERY_BIN", "/code/backend/.venv-docker/bin/celery")
    specs = build_default_specs(
        heavy=conc["heavy"],
        light=conc["light"],
        github=conc["github"],
        backend_dir=backend_dir,
        celery_bin=celery_bin,
    )

    cooldown = float(os.environ.get("ARL_WORKER_RESTART_COOLDOWN_SECONDS", DEFAULT_RESTART_COOLDOWN_SECONDS))
    grace = float(os.environ.get("ARL_WORKER_SHUTDOWN_GRACE_SECONDS", DEFAULT_SHUTDOWN_GRACE_SECONDS))
    supervisor = WorkerSupervisor(
        specs,
        control_dir=control_dir,
        shutdown_grace_seconds=grace,
        restart_cooldown_seconds=cooldown,
    )

    signal.signal(signal.SIGTERM, supervisor.request_shutdown)
    signal.signal(signal.SIGINT, supervisor.request_shutdown)
    return supervisor.run()


if __name__ == "__main__":
    sys.exit(main())
