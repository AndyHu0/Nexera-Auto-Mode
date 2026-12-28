"""子進程啟動、即時 stdout 擷取與完整進程樹強制中止模組。"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import psutil

from src.core.log_tailer import LogTailer, decode_bytes
from src.core.monitors import BaseToolMonitor, MonitorAction, create_tool_monitor
from src.models import LogLevel, TaskConfig, resolve_portable_path
from src.utils.win_admin import ElevatedProcess, is_admin, launch_elevated_process

logger = logging.getLogger(__name__)

# 主進程結束後，等待輸出讀取執行緒吐完管道殘餘資料的上限秒數。
_READER_DRAIN_TIMEOUT_SEC = 2.0


def split_arguments(arguments: str) -> list[str]:
    """安全切分 Windows 啟動參數，保留路徑中的反斜線。"""
    if not arguments or not arguments.strip():
        return []
    try:
        tokens = shlex.split(arguments.strip(), posix=False)
    except ValueError:
        tokens = arguments.strip().split()
    cleaned: list[str] = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
            cleaned.append(token[1:-1])
        else:
            cleaned.append(token)
    return cleaned


def build_command(
    task: TaskConfig,
    base_dir: Optional[Path] = None,
    mode_label: Optional[str] = None,
) -> list[str]:
    """依據任務類型與快捷模式組合成可執行的命令列清單。"""
    exe_path = task.resolved_executable_path(base_dir=base_dir, mode_label=mode_label)
    args = split_arguments(task.resolved_arguments(mode_label=mode_label))

    if task.tool_type == "python":
        interpreter = resolve_portable_path(task.python_interpreter, base_dir)
        if not interpreter:
            if getattr(sys, "frozen", False):
                interpreter = shutil.which("python") or "python"
            else:
                interpreter = sys.executable
        return [interpreter, "-u", exe_path, *args]

    if task.tool_type == "bat":
        return ["cmd.exe", "/c", exe_path, *args]

    if task.tool_type == "powershell":
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            exe_path,
            *args,
        ]

    # 預設 exe 或其他可執行檔
    return [exe_path, *args]


def terminate_process_tree(pid: int, timeout: float = 3.0) -> None:
    """遞迴中止指定 PID 及其所有子進程，避免自動化工具殘留子腳本。"""
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    except psutil.AccessDenied:
        _fallback_taskkill(pid)
        return

    children = []
    try:
        children = parent.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass

    targets = children + [parent]
    for proc in targets:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    _, alive = psutil.wait_procs(targets, timeout=timeout)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    if alive:
        _, still_alive = psutil.wait_procs(alive, timeout=1.0)
        if still_alive and os.name == "nt":
            _fallback_taskkill(pid)


def _fallback_taskkill(pid: int) -> None:
    if os.name != "nt":
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def _fallback_taskkill_by_image(image_name: str) -> None:
    if os.name != "nt" or not image_name:
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", image_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def find_pids_by_names(names: set[str]) -> list[tuple[int, str]]:
    """查詢系統中符合名稱集合（不分大小寫）的執行中進程（排除自身）。"""
    lowered = {n.strip().lower() for n in names if n and n.strip()}
    if not lowered:
        return []
    my_pid = os.getpid()
    found: list[tuple[int, str]] = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            pname = (proc.info["name"] or "").strip()
            if pid == my_pid or not pname:
                continue
            if pname.lower() in lowered:
                found.append((pid, pname))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def wait_processes_gone(
    names: set[str],
    attempts: int = 6,
    interval: float = 0.5,
) -> list[tuple[int, str]]:
    """輪詢復核目標進程已從系統完全退出；回傳仍存活的 (pid, name) 清單（空列表表示皆已退出）。"""
    checks = max(1, int(attempts))
    delay = max(0.0, float(interval))
    remaining: list[tuple[int, str]] = []
    for idx in range(checks):
        remaining = find_pids_by_names(names)
        if not remaining:
            return []
        if idx + 1 < checks and delay > 0:
            time.sleep(delay)
    return remaining


def _parse_process_names(process_names_csv: str, extra: tuple[str, ...] = ()) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    raw_items = list((process_names_csv or "").replace(";", ",").split(",")) + list(extra)
    for item in raw_items:
        cleaned = item.strip()
        low = cleaned.lower()
        if cleaned and low not in seen:
            seen.add(low)
            ordered.append(cleaned)
    return ordered


def cleanup_residual_processes(
    process_names_csv: str,
    on_log: Optional[Callable[[str, str, Optional[LogLevel]], None]] = None,
    verify_attempts: int = 6,
    verify_interval: float = 0.5,
) -> list[str]:
    """依逗號分隔之進程名稱主動清理殘留遊戲或輔助進程，並輪詢復核確實退出。"""
    target_list = _parse_process_names(process_names_csv)
    targets = {name.lower() for name in target_list}
    if not targets:
        return []

    my_pid = os.getpid()
    terminated_entries: list[tuple[int, str]] = []
    terminated_procs: list[psutil.Process] = []
    fallback_images: dict[str, str] = {}
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            pname = (proc.info["name"] or "").strip()
            if pid == my_pid or not pname:
                continue
            if pname.lower() in targets:
                try:
                    proc.terminate()
                    terminated_procs.append(proc)
                    terminated_entries.append((pid, pname))
                except psutil.AccessDenied:
                    fallback_images[pname.lower()] = pname
                except psutil.NoSuchProcess:
                    continue
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if terminated_procs:
        _, alive = psutil.wait_procs(terminated_procs, timeout=3.0)
        for proc in alive:
            try:
                pname = proc.name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pname = ""
            try:
                proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            if pname:
                fallback_images[pname.lower()] = pname

    taskkill_attempted: set[str] = set()
    if fallback_images and os.name == "nt":
        for low, img in fallback_images.items():
            _fallback_taskkill_by_image(img)
            taskkill_attempted.add(low)

    remaining = wait_processes_gone(targets, attempts=verify_attempts, interval=verify_interval)
    if remaining and os.name == "nt":
        untried = {pname.lower(): pname for _, pname in remaining if pname.lower() not in taskkill_attempted}
        if untried:
            for low, img in untried.items():
                _fallback_taskkill_by_image(img)
                taskkill_attempted.add(low)
            remaining = wait_processes_gone(targets, attempts=2, interval=verify_interval)

    remaining_pids = {pid for pid, _ in remaining}
    cleaned = [f"{pname} (PID:{pid})" for pid, pname in terminated_entries if pid not in remaining_pids]
    if on_log and cleaned:
        on_log(f"[Watchdog] 已清理殘留進程：{', '.join(cleaned)}", "system", LogLevel.SYSTEM)

    if remaining and on_log:
        rem_str = ", ".join(f"{pname} (PID:{pid})" for pid, pname in remaining)
        on_log(
            f"[Watchdog] 以下進程清理後仍存活（可能受權限或反作弊保護）：{rem_str}",
            "system",
            LogLevel.WARNING,
        )
    return cleaned


_ELEVATED_POLL_MS = 500


class ProcessRunner:
    """單一任務之執行控制單元，整合 stdout 串流、外部日誌追蹤、獨立工具監控與 Watchdog 超時保護。"""

    def __init__(
        self,
        task: TaskConfig,
        on_log: Callable[[str, str, Optional[LogLevel]], None],
        on_finish: Callable[[Optional[int], bool, bool, float], None],
        base_dir: Optional[Path] = None,
        mode_label: Optional[str] = None,
        timeout_seconds_override: Optional[float] = None,
        skip_post_kill: bool = False,
        stall_seconds_override: Optional[float] = None,
        monitor_poll_interval: float = 1.0,
        monitor: Optional[BaseToolMonitor] = None,
    ) -> None:
        self.task = task
        self.on_log = on_log
        self.on_finish = on_finish
        self.base_dir = base_dir
        self.mode_label = mode_label
        self.timeout_seconds_override = timeout_seconds_override
        self.skip_post_kill = skip_post_kill
        self.stall_seconds_override = stall_seconds_override
        self.monitor_poll_interval = max(0.05, float(monitor_poll_interval))
        self._injected_monitor = monitor
        self._active_mon: Optional[BaseToolMonitor] = None
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._tailer: Optional[LogTailer] = None
        self._watchdog_timer: Optional[threading.Timer] = None
        self._monitor_stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None
        self._stop_requested = False
        self._timed_out = False
        self._process_exited = False
        self._output_detached = False
        self._elevated: Optional[ElevatedProcess] = None
        self._last_activity_at: float = 0.0
        self._complete_deadline: Optional[float] = None
        self._grace_terminated = False
        self._termination_started = False
        self._finish_reason: str = ""
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._monitor_lock = threading.Lock()

    @property
    def pid(self) -> Optional[int]:
        with self._lock:
            return self._proc.pid if self._proc is not None else None

    @property
    def finish_reason(self) -> str:
        with self._lock:
            return self._finish_reason

    def _resolve_active_monitor(self) -> Optional[BaseToolMonitor]:
        if self.skip_post_kill:
            return None
        return self._injected_monitor if self._injected_monitor is not None else create_tool_monitor(self.task)

    def _terminate_once(self, pid: int) -> bool:
        """確保對同一個子進程樹只發起一次 terminate_process_tree，避免多執行緒併發重複終止。"""
        with self._lock:
            if self._termination_started or self._process_exited:
                return False
            self._termination_started = True
        terminate_process_tree(pid)
        return True

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run,
            name=f"Runner-{self.task.id}",
            daemon=True,
        )
        self._thread.start()

    def _handle_log(self, message: str, source: str, level: Optional[LogLevel]) -> None:
        self.on_log(message, source, level)
        if source not in {"stdout", "file"}:
            return
        now = time.monotonic()
        post_log: Optional[tuple[str, LogLevel]] = None
        kill_pid: Optional[int] = None

        with self._monitor_lock:
            with self._lock:
                self._last_activity_at = now
                mon = self._active_mon
                exited = self._process_exited
                stopped = self._stop_requested
            if mon is None or stopped:
                return
            try:
                decision = mon.on_log_line(message, source, now)
            except Exception as exc:
                logger.warning("監控器 on_log_line 執行失敗：%s", exc)
                return

            if decision.action == MonitorAction.COMPLETE:
                grace = max(0.0, float(decision.grace_seconds))
                with self._lock:
                    if self._complete_deadline is None:
                        self._complete_deadline = now + grace
                        post_log = (
                            f"[Monitor] {decision.reason}，等待工具自然收尾（最多 {grace:.0f} 秒）...",
                            LogLevel.SUCCESS,
                        )
            elif decision.action == MonitorAction.FATAL and not exited:
                with self._lock:
                    if self._stop_requested or self._process_exited:
                        return
                    if not self._finish_reason:
                        self._finish_reason = decision.reason
                    if self._proc is not None and self._proc.poll() is None:
                        kill_pid = self._proc.pid
                post_log = (
                    f"[Monitor] 偵測到致命錯誤：{decision.reason}，立即中止進程樹！",
                    LogLevel.ERROR,
                )

        if post_log is not None:
            self.on_log(post_log[0], "system", post_log[1])
        if kill_pid is not None:
            self._terminate_once(kill_pid)

    def _pump_stdout(self, stream) -> None:
        """獨立執行緒讀取子進程 stdout；EOF 即結束，不做忙迴圈，結束時必定關閉管道。"""
        try:
            for raw_line in iter(stream.readline, b""):
                if self._output_detached:
                    break
                decoded = decode_bytes(raw_line).rstrip("\r\n")
                if decoded:
                    self._handle_log(decoded, "stdout", None)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _start_monitor_loop(self, start_t: float) -> None:
        if self._active_mon is None:
            return
        self._monitor_stop_event.clear()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            args=(start_t,),
            name=f"Monitor-{self.task.id}",
            daemon=True,
        )
        self._monitor_thread.start()

    def _stop_monitor_loop(self) -> None:
        self._monitor_stop_event.set()
        thread = self._monitor_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _monitor_loop(self, start_t: float) -> None:
        while not self._monitor_stop_event.wait(self.monitor_poll_interval):
            kill_pid: Optional[int] = None
            log_msg: Optional[tuple[str, LogLevel]] = None

            with self._monitor_lock:
                with self._lock:
                    if self._stop_requested or self._process_exited:
                        return
                    proc = self._proc
                    mon = self._active_mon
                    last_act = self._last_activity_at
                    complete_deadline = self._complete_deadline
                    grace_done = self._grace_terminated
                if proc is None or proc.poll() is not None or mon is None:
                    return

                now = time.monotonic()
                if complete_deadline is not None:
                    if not grace_done and now >= complete_deadline:
                        with self._lock:
                            if self._stop_requested or self._process_exited or self._grace_terminated:
                                return
                            self._grace_terminated = True
                            kill_pid = proc.pid
                        log_msg = ("[Monitor] 工具已完成任務但逾時未自動退出，主動收尾進程樹...", LogLevel.SYSTEM)
                else:
                    try:
                        decision = mon.on_tick(
                            now=now,
                            started_at=start_t,
                            last_activity_at=last_act,
                            task=self.task,
                            stall_seconds_override=self.stall_seconds_override,
                        )
                    except Exception as exc:
                        logger.warning("監控器 on_tick 執行失敗：%s", exc)
                        continue

                    if decision.action == MonitorAction.STALL_TIMEOUT:
                        with self._lock:
                            if self._stop_requested or self._process_exited or self._complete_deadline is not None:
                                return
                            self._timed_out = True
                            self._finish_reason = decision.reason
                            kill_pid = proc.pid
                        log_msg = (
                            f"[Watchdog] {decision.reason}，強制中止進程樹以防止排程卡死！",
                            LogLevel.ERROR,
                        )

            if log_msg is not None:
                self.on_log(log_msg[0], "system", log_msg[1])
            if kill_pid is not None:
                self._terminate_once(kill_pid)
                return

    def join(self, timeout: Optional[float] = None) -> bool:
        """等待執行緒結束；回傳是否已結束（未啟動視為已結束）。"""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            pid = self._proc.pid if (self._proc is not None and not self._process_exited) else None
            tailer = self._tailer
            elevated = self._elevated
            terminated = True
            if elevated is not None:
                # 持鎖終止，避免與執行緒端的 close() 競爭已關閉的控制代碼
                terminated = elevated.terminate()
        # on_log 會取得 TaskManager 的鎖，而 TaskManager 持鎖時會讀取本物件（finish_reason），故須在鎖外記錄
        if elevated is not None:
            self.on_log("正在請求中止提權執行的進程...", "system", LogLevel.SYSTEM)
            if not terminated:
                self.on_log(
                    "無法直接中止提權執行的進程（權限不足），將持續等待其結束後才釋放佇列。",
                    "system",
                    LogLevel.WARNING,
                )
        self._cancel_watchdog()
        self._monitor_stop_event.set()
        if pid is not None:
            self.on_log(f"正在強制中止進程樹 (PID: {pid})...", "system", LogLevel.SYSTEM)
            self._terminate_once(pid)
        if tailer is not None:
            tailer.stop()

    def _run_elevated(self, executable: str, arguments: str, cwd: str, start_t: float) -> None:
        """以 UAC 提權執行目標程式，並等待其真正結束後才回報結果（佇列在此之前不會放行）。"""
        proc, msg = launch_elevated_process(executable, arguments, cwd)
        if proc is None:
            self.on_log(msg, "system", LogLevel.ERROR)
            self.on_finish(-1, self._stop_requested, False, time.monotonic() - start_t)
            return

        self.on_log(msg, "system", LogLevel.SYSTEM)
        with self._lock:
            self._elevated = proc
            stop_before_start = self._stop_requested
        if stop_before_start:
            self.on_log("偵測到啟動前已要求停止，請求中止提權行程...", "system", LogLevel.SYSTEM)
            proc.terminate()

        exit_code: Optional[int] = None
        try:
            while not proc.wait(_ELEVATED_POLL_MS):
                pass
            exit_code = proc.exit_code()
        except OSError as exc:
            self.on_log(f"無法追蹤提權行程的結束狀態：{exc}", "system", LogLevel.ERROR)
        finally:
            with self._lock:
                self._elevated = None
                self._process_exited = True
            proc.close()

        elapsed = time.monotonic() - start_t
        if self._stop_requested:
            self.on_log(f"提權行程已結束（退出碼：{exit_code}）。", "system", LogLevel.WARNING)
        elif exit_code == 0:
            self.on_log(f"提權任務已正常結束（退出碼：0，耗時 {elapsed:.1f} 秒）。", "system", LogLevel.SUCCESS)
        else:
            self.on_log(f"提權任務異常結束（退出碼：{exit_code}，耗時 {elapsed:.1f} 秒）。", "system", LogLevel.ERROR)
        self.on_finish(exit_code if exit_code is not None else -1, self._stop_requested, False, elapsed)

    def _cancel_watchdog(self) -> None:
        with self._lock:
            timer = self._watchdog_timer
            self._watchdog_timer = None
        if timer is not None:
            timer.cancel()

    def _on_watchdog_timeout(self, timeout_label: str) -> None:
        with self._lock:
            if self._stop_requested or self._process_exited:
                return
            # 已收到任務完成訊號並處於收尾寬限期時，交由 _monitor_loop 處理收尾，避免誤判 TIMEOUT
            if self._complete_deadline is not None:
                return
            if self._proc is None or self._proc.poll() is not None:
                return
            self._timed_out = True
            pid = self._proc.pid
            tailer = self._tailer
        self.on_log(
            f"[Watchdog] 任務已超過設定上限（{timeout_label}），強制中止進程樹以防止排程卡死！",
            "system",
            LogLevel.ERROR,
        )
        self._terminate_once(pid)
        if tailer is not None:
            tailer.stop()

    def _start_watchdog(self) -> None:
        if self.timeout_seconds_override is not None:
            timeout_sec = float(self.timeout_seconds_override)
            label = f"{timeout_sec:.1f} 秒"
        else:
            timeout_sec = float(max(0, self.task.timeout_minutes)) * 60.0
            label = f"{self.task.timeout_minutes} 分鐘"
        if timeout_sec <= 0:
            return
        timer = threading.Timer(timeout_sec, self._on_watchdog_timeout, args=(label,))
        timer.daemon = True
        with self._lock:
            if self._stop_requested or self._process_exited:
                return
            self._watchdog_timer = timer
            timer.start()
        self.on_log(f"[Watchdog] 已啟用超時保護：{label}", "system", LogLevel.SYSTEM)

    def _start_log_tailer(self, cwd: str) -> None:
        if not self.task.log_watch_pattern.strip():
            return
        tailer = LogTailer(
            base_dir=cwd,
            pattern=self.task.log_watch_pattern,
            on_line=lambda line: self._handle_log(line, "file", None),
        )
        with self._lock:
            self._tailer = tailer
        tailer.start()
        self.on_log(
            f"已啟用外部日誌追蹤：{self.task.log_watch_pattern}",
            "system",
            LogLevel.SYSTEM,
        )

    def _run(self) -> None:
        start_t = time.monotonic()
        with self._lock:
            self._last_activity_at = start_t
            self._active_mon = self._resolve_active_monitor()
            mon = self._active_mon

        exe_path = self.task.resolved_executable_path(base_dir=self.base_dir, mode_label=self.mode_label)
        if not exe_path:
            self.on_log("未設定執行檔或腳本路徑，無法啟動。", "system", LogLevel.ERROR)
            self.on_finish(-1, False, False, 0.0)
            return

        if not Path(exe_path).exists():
            self.on_log(f"找不到目標檔案：{exe_path}", "system", LogLevel.ERROR)
            self.on_finish(-1, False, False, 0.0)
            return

        cwd = self.task.resolved_working_dir(base_dir=self.base_dir) or str(Path(exe_path).parent)
        if not Path(cwd).is_dir():
            self.on_log(f"工作目錄不存在：{cwd}", "system", LogLevel.ERROR)
            self.on_finish(-1, False, False, 0.0)
            return

        # 啟動前檢查（位於非管理員 UAC 分支之前，避免舊單實例吞掉參數還誤報成功）
        if mon is not None:
            pre_err: Optional[str] = None
            try:
                pre_err = mon.pre_start_check(self.task, cwd, self.on_log)
            except Exception as exc:
                logger.warning("監控器 pre_start_check 執行失敗：%s", exc)
            if pre_err:
                with self._lock:
                    self._finish_reason = pre_err
                    self._process_exited = True
                self.on_log(f"[Monitor] 啟動前檢查未通過：{pre_err}", "system", LogLevel.ERROR)
                self.on_finish(-1, False, False, time.monotonic() - start_t)
                return

        # 處理需管理員權限但本整合器目前為一般權限的情況
        if self.task.run_as_admin and os.name == "nt" and not is_admin():
            self.on_log(
                "此任務標記為「需管理員權限」，但整合器目前以一般權限執行，嘗試單獨以 UAC 啟動...",
                "system",
                LogLevel.WARNING,
            )
            cmd = build_command(self.task, base_dir=self.base_dir, mode_label=self.mode_label)
            target_exe = cmd[0]
            arg_str = subprocess.list2cmdline(cmd[1:]) if len(cmd) > 1 else ""
            self._run_elevated(target_exe, arg_str, cwd, start_t)
            return

        cmd = build_command(self.task, base_dir=self.base_dir, mode_label=self.mode_label)
        env = os.environ.copy()
        # 隔離外部獨立 Python 工具的環境變數，避免與本啟動器 .venv 衝突
        if self.task.tool_type == "python" and self.task.python_interpreter.strip():
            for var in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX"):
                env.pop(var, None)
            env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        creationflags = 0
        if os.name == "nt" and self.task.tool_type in {"python", "bat", "powershell"}:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        with self._lock:
            if self._stop_requested:
                self._process_exited = True
                stopped_early = True
            else:
                stopped_early = False
        if stopped_early:
            self.on_log("任務在啟動前已由使用者停止。", "system", LogLevel.WARNING)
            self.on_finish(-1, True, False, time.monotonic() - start_t)
            return

        self.on_log(f"啟動指令：{subprocess.list2cmdline(cmd)}", "system", LogLevel.SYSTEM)
        self.on_log(f"工作目錄：{cwd}", "system", LogLevel.SYSTEM)

        proc: Optional[subprocess.Popen[bytes]] = None
        reader_started = False
        try:
            self._start_log_tailer(cwd)
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            with self._lock:
                self._proc = proc
                self._last_activity_at = time.monotonic()
                stop_before_start = self._stop_requested
            self.on_log(f"進程已啟動 (PID: {proc.pid})", "system", LogLevel.SYSTEM)
            if stop_before_start:
                # 使用者在 Popen 執行期間按下停止，stop() 當時找不到進程，這裡補上中止。
                self.on_log(f"偵測到啟動前已要求停止，立即中止進程樹 (PID: {proc.pid})...", "system", LogLevel.SYSTEM)
                terminate_process_tree(proc.pid)
            else:
                self._start_watchdog()
                self._start_monitor_loop(start_t)

            assert proc.stdout is not None
            reader = threading.Thread(
                target=self._pump_stdout,
                args=(proc.stdout,),
                name=f"Reader-{self.task.id}",
                daemon=True,
            )
            reader.start()
            reader_started = True

            exit_code = proc.wait()
            with self._lock:
                self._process_exited = True
            # 主進程已結束，立即取消 Watchdog 與監控迴圈，避免在排空管道期間誤觸超時
            self._cancel_watchdog()
            self._stop_monitor_loop()

            # 主進程結束後給 reader 一點時間吐完管道內剩餘輸出；
            # 若孫進程仍握著管道，不再等待，避免任務永遠卡在 RUNNING（管道由 _pump_stdout finally 關閉）。
            reader.join(timeout=_READER_DRAIN_TIMEOUT_SEC)
            if reader.is_alive():
                self._output_detached = True
                self.on_log(
                    "主進程已結束，但仍有子進程持有輸出管道，已停止擷取後續輸出。",
                    "system",
                    LogLevel.WARNING,
                )
        except OSError as exc:
            with self._lock:
                self._process_exited = True
            self._cancel_watchdog()
            self._stop_monitor_loop()
            if proc is not None and proc.stdout is not None and not reader_started:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            if getattr(exc, "winerror", None) == 740:
                self.on_log(
                    "Windows 拒絕啟動（WinError 740：目標程式需要系統管理員權限）。請點選左側「以管理員重啟」或勾選此任務的「需管理員權限」。",
                    "system",
                    LogLevel.ERROR,
                )
            else:
                self.on_log(f"啟動失敗：{exc}", "system", LogLevel.ERROR)
            if self._tailer is not None:
                self._tailer.stop()
            self.on_finish(-1, self._stop_requested, self._timed_out, time.monotonic() - start_t)
            return
        except Exception as exc:
            with self._lock:
                self._process_exited = True
            self._cancel_watchdog()
            self._stop_monitor_loop()
            if proc is not None and proc.stdout is not None and not reader_started:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            self.on_log(f"執行期間發生未預期錯誤：{exc}", "system", LogLevel.ERROR)
            if self._tailer is not None:
                self._tailer.stop()
            self.on_finish(-1, self._stop_requested, self._timed_out, time.monotonic() - start_t)
            return

        self._cancel_watchdog()
        self._stop_monitor_loop()
        if self._tailer is not None:
            self._tailer.stop()

        final_exit_code: Optional[int] = exit_code
        final_timed_out = self._timed_out
        if mon is not None:
            try:
                with self._monitor_lock:
                    final_exit_code, final_timed_out, resolved_reason = mon.resolve_final_outcome(
                        exit_code=exit_code,
                        stopped_by_user=self._stop_requested,
                        timed_out=self._timed_out,
                        task=self.task,
                    )
                with self._lock:
                    if resolved_reason:
                        self._finish_reason = resolved_reason
                    elif final_exit_code == 0 and not final_timed_out:
                        self._finish_reason = ""
            except Exception as exc:
                logger.warning("監控器 resolve_final_outcome 執行失敗：%s", exc)
        elif final_timed_out:
            with self._lock:
                if not self._finish_reason:
                    self._finish_reason = (
                        f"超過總時長 Watchdog 上限（{self.task.timeout_minutes} 分鐘）"
                        if self.task.timeout_minutes > 0
                        else "觸發 Watchdog 超時上限"
                    )

        if not self.skip_post_kill:
            extra_names: tuple[str, ...] = ()
            if mon is not None:
                try:
                    extra_names = mon.extra_post_kill_processes(self.task)
                except Exception as exc:
                    logger.warning("監控器 extra_post_kill_processes 執行失敗：%s", exc)
            merged_csv = ", ".join(_parse_process_names(self.task.post_kill_processes, extra=extra_names))
            if merged_csv:
                cleanup_residual_processes(merged_csv, on_log=self.on_log)

        elapsed = time.monotonic() - start_t
        reason_note = f"（{self.finish_reason}）" if self.finish_reason else ""
        if final_timed_out:
            self.on_log(
                f"任務因 Watchdog 超時已被終止{reason_note}（耗時 {elapsed:.1f} 秒）。",
                "system",
                LogLevel.ERROR,
            )
        elif self._stop_requested:
            self.on_log(f"任務已由使用者強制停止（退出碼：{final_exit_code}）。", "system", LogLevel.WARNING)
        elif final_exit_code == 0:
            self.on_log(f"任務已正常結束（退出碼：0，耗時 {elapsed:.1f} 秒）。", "system", LogLevel.SUCCESS)
        else:
            self.on_log(
                f"任務異常結束{reason_note}（退出碼：{final_exit_code}，耗時 {elapsed:.1f} 秒）。",
                "system",
                LogLevel.ERROR,
            )

        self.on_finish(final_exit_code, self._stop_requested, final_timed_out, elapsed)
