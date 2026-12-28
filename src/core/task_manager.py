"""任務狀態管理、防衝突串行佇列與日誌緩衝核心。"""

from __future__ import annotations

from collections import deque
import copy
from datetime import datetime
import logging
from pathlib import Path
import queue
import re
import threading
import time
from typing import Optional

from src.catalog import CATALOG_BY_ID
from src.core.log_tailer import classify_log_level
from src.core.notifier import Notifier
from src.core.process_runner import ProcessRunner
from src.models import (
    AppSettings,
    LaunchMode,
    LogEntry,
    LogLevel,
    TaskConfig,
    TaskStatus,
    UIEvent,
    now_str,
    to_portable_path,
)
from src.storage import ConfigStorage

logger = logging.getLogger(__name__)


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", text.strip())
    return cleaned.strip("_") or "task"


class TaskManager:
    """協調所有遊戲自動化任務的啟動、佇列排隊、中止與日誌派發。"""

    def __init__(
        self,
        storage: ConfigStorage,
        settings: AppSettings,
        project_root: Optional[Path] = None,
    ) -> None:
        self.storage = storage
        self.settings = settings
        self.project_root = (project_root or storage.config_dir.parent).resolve()
        self.notifier = Notifier(settings)
        self._lock = threading.RLock()
        self._tasks: dict[str, TaskConfig] = {}
        self._task_order: list[str] = []
        self._statuses: dict[str, TaskStatus] = {}
        self._logs: dict[str, deque[LogEntry]] = {}
        self._runners: dict[str, ProcessRunner] = {}
        self._pending_queue: deque[str] = deque()
        self._queued_mode_overrides: dict[str, LaunchMode] = {}
        self._queued_skip_post_kill: set[str] = set()
        self._run_started_at: dict[str, float] = {}
        self._cooldown_until: float = 0.0
        self._cooldown_gen: int = 0
        self._active_cooldown_cancel: Optional[threading.Event] = None
        self.event_queue: queue.Queue[UIEvent] = queue.Queue()

        raw_task_dicts = self.storage.load_raw_task_dicts()
        legacy_missing_stall_ids: set[str] = set()
        for raw_item in raw_task_dicts:
            task = TaskConfig.from_dict(raw_item)
            self._register_task_locked(task)
            if "stall_timeout_minutes" not in raw_item:
                legacy_missing_stall_ids.add(task.id)
        self._migrate_legacy_catalog_tasks_locked(legacy_missing_stall_ids)

    def _migrate_legacy_catalog_tasks_locked(self, legacy_missing_stall_ids: Optional[set[str]] = None) -> None:
        """一次性無損升級舊版內建目錄任務設定，絕不覆寫使用者已自訂或刻意清空的欄位。"""
        missing_stall = legacy_missing_stall_ids or set()
        changed = False
        for tid in self._task_order:
            task = self._tasks.get(tid)
            if task is None or not task.catalog_id:
                continue
            tool = CATALOG_BY_ID.get(task.catalog_id)
            if tool is None:
                continue

            is_legacy_record = tid in missing_stall
            upgraded_cli = False

            if task.catalog_id in {"zzz_onedragon", "ok_endfield"}:
                modes = task.get_modes()
                has_cli_mode = any(m.arguments.strip() for m in modes)
                if not has_cli_mode and not task.arguments.strip():
                    task.arguments = tool.default_arguments
                    task.launch_modes = [m.to_dict() for m in tool.launch_modes]
                    task.selected_mode = tool.default_mode
                    upgraded_cli = True
                    changed = True

            if task.catalog_id == "zzz_onedragon" and task.log_watch_pattern.strip() == ".log/*.log":
                task.log_watch_pattern = tool.log_watch_pattern
                changed = True

            if task.catalog_id in {"ok_ww", "ok_nte", "ok_endfield"} and task.log_watch_pattern.strip() == "logs/*.log":
                task.log_watch_pattern = tool.log_watch_pattern
                changed = True

            if task.catalog_id == "maa_end":
                modes = task.get_modes()
                has_quit_mode = any("--quit-after-run" in m.arguments for m in modes)
                if task.arguments.strip() == "--autostart" and not has_quit_mode:
                    task.arguments = tool.default_arguments
                    new_mode_dict = tool.launch_modes[0].to_dict()
                    task.launch_modes = [new_mode_dict, *task.launch_modes]
                    if task.selected_mode == "自動啟動日常 (--autostart)":
                        task.selected_mode = tool.default_mode
                    changed = True

            if is_legacy_record and tool.default_stall_timeout_minutes > 0:
                task.stall_timeout_minutes = tool.default_stall_timeout_minutes
                changed = True

            if (is_legacy_record or upgraded_cli) and not task.post_kill_processes.strip() and tool.default_post_kill_processes:
                task.post_kill_processes = tool.default_post_kill_processes
                changed = True

        if changed:
            self._persist_tasks_locked()

    def _register_task_locked(self, task: TaskConfig) -> None:
        self._tasks[task.id] = task
        if task.id not in self._task_order:
            self._task_order.append(task.id)
        self._statuses.setdefault(task.id, TaskStatus.IDLE)
        self._logs.setdefault(task.id, deque(maxlen=self.settings.max_log_lines))

    def _emit(self, kind: str, **payload: object) -> None:
        self.event_queue.put(UIEvent(kind=kind, payload=dict(payload)))

    def drain_events(self, max_items: int = 200) -> list[UIEvent]:
        events: list[UIEvent] = []
        for _ in range(max_items):
            try:
                events.append(self.event_queue.get_nowait())
            except queue.Empty:
                break
        return events

    # ------------------------------------------------------------------
    # CRUD 操作
    # ------------------------------------------------------------------
    def list_tasks(self) -> list[TaskConfig]:
        with self._lock:
            return [self._tasks[tid] for tid in self._task_order if tid in self._tasks]

    def get_task(self, task_id: str) -> Optional[TaskConfig]:
        with self._lock:
            return self._tasks.get(task_id)

    def get_games(self) -> list[str]:
        with self._lock:
            seen: list[str] = []
            for tid in self._task_order:
                task = self._tasks.get(tid)
                if task and task.game not in seen:
                    seen.append(task.game)
            return seen

    def _normalize_portable_paths(self, task: TaskConfig) -> None:
        task.executable_path = to_portable_path(task.executable_path, self.project_root)
        task.working_dir = to_portable_path(task.working_dir, self.project_root)
        if task.python_interpreter:
            task.python_interpreter = to_portable_path(task.python_interpreter, self.project_root)

    def add_task(self, task: TaskConfig) -> TaskConfig:
        with self._lock:
            self._normalize_portable_paths(task)
            self._register_task_locked(task)
            self._persist_tasks_locked()
        self._emit("tasks_changed", task_id=task.id)
        return task

    def update_task(self, task: TaskConfig) -> None:
        with self._lock:
            self._normalize_portable_paths(task)
            if task.id not in self._tasks:
                self._register_task_locked(task)
            else:
                existing = self._tasks[task.id]
                task.last_run_at = existing.last_run_at
                task.last_exit_code = existing.last_exit_code
                task.created_at = existing.created_at
                if not task.catalog_id and existing.catalog_id:
                    task.catalog_id = existing.catalog_id
                if not task.launch_modes and existing.launch_modes:
                    task.launch_modes = existing.launch_modes
                if not task.selected_mode and existing.selected_mode:
                    task.selected_mode = existing.selected_mode
                self._tasks[task.id] = task
            self._persist_tasks_locked()
        self._emit("tasks_changed", task_id=task.id)

    def get_task_by_catalog_id(self, catalog_id: str) -> Optional[TaskConfig]:
        with self._lock:
            for tid in self._task_order:
                t = self._tasks.get(tid)
                if t and t.catalog_id == catalog_id:
                    return t
            return None

    def upsert_catalog_task(self, task: TaskConfig) -> TaskConfig:
        """依 catalog_id 新增或更新任務卡片，升級時保留原有任務 ID 讓既有排程不失效。"""
        with self._lock:
            self._normalize_portable_paths(task)
            existing = None
            if task.catalog_id:
                for tid in self._task_order:
                    candidate = self._tasks.get(tid)
                    if candidate and candidate.catalog_id == task.catalog_id:
                        existing = candidate
                        break

            if existing is not None:
                task.id = existing.id
                task.last_run_at = existing.last_run_at
                task.last_exit_code = existing.last_exit_code
                task.created_at = existing.created_at
                task.timeout_minutes = existing.timeout_minutes
                task.stall_timeout_minutes = existing.stall_timeout_minutes
                task.post_kill_processes = existing.post_kill_processes
                if existing.selected_mode and any(
                    m.get("label") == existing.selected_mode for m in task.launch_modes
                ):
                    task.selected_mode = existing.selected_mode
                self._tasks[existing.id] = task
            else:
                self._register_task_locked(task)
            self._persist_tasks_locked()
        self._emit("tasks_changed", task_id=task.id)
        return task

    def set_task_mode(self, task_id: str, mode_label: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return
            task.selected_mode = mode_label
            self._persist_tasks_locked()

    def move_task(self, task_id: str, delta: int) -> bool:
        """上下移動任務順序（delta=-1 上移、+1 下移），並同步持久化至 tasks.json。"""
        if delta == 0:
            return False
        with self._lock:
            if task_id not in self._task_order:
                return False
            idx = self._task_order.index(task_id)
            target = idx + delta
            if not (0 <= target < len(self._task_order)):
                return False
            self._task_order[idx], self._task_order[target] = (
                self._task_order[target],
                self._task_order[idx],
            )
            self._persist_tasks_locked()
        self._emit("tasks_changed", task_id=task_id)
        return True

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            if task_id in self._runners:
                return False
            self._remove_from_queue_locked(task_id)
            if not self._pending_queue and not self._runners:
                self._cancel_cooldown_locked()
            self._tasks.pop(task_id, None)
            if task_id in self._task_order:
                self._task_order.remove(task_id)
            self._statuses.pop(task_id, None)
            self._logs.pop(task_id, None)
            self._run_started_at.pop(task_id, None)
            self._persist_tasks_locked()
        self._emit("tasks_changed", task_id=task_id)
        return True

    def _persist_tasks_locked(self) -> None:
        ordered = [self._tasks[tid] for tid in self._task_order if tid in self._tasks]
        self.storage.save_tasks(ordered)

    def _persist_tasks_best_effort_locked(self) -> None:
        """執行流程中的寫檔（啟動、結束）不得因檔案被鎖而中斷狀態更新與佇列派發；失敗只記錄，下次寫入會再存整份清單。"""
        try:
            self._persist_tasks_locked()
        except Exception as exc:
            logger.error("任務清單寫檔失敗，執行流程照常進行（下次變更時會重新寫入）：%s", exc)

    # ------------------------------------------------------------------
    # 狀態與日誌查詢
    # ------------------------------------------------------------------
    def get_status(self, task_id: str) -> TaskStatus:
        with self._lock:
            return self._statuses.get(task_id, TaskStatus.IDLE)

    def get_logs(self, task_id: str) -> list[LogEntry]:
        with self._lock:
            buf = self._logs.get(task_id)
            return list(buf) if buf else []

    def clear_logs(self, task_id: str) -> None:
        with self._lock:
            buf = self._logs.get(task_id)
            if buf is not None:
                buf.clear()

    def has_active_tasks(self) -> bool:
        with self._lock:
            return bool(self._runners or self._pending_queue)

    def get_running_count(self) -> int:
        with self._lock:
            return len(self._runners)

    def is_dir_or_catalog_running(self, install_dir: Path, catalog_id: Optional[str] = None) -> bool:
        """檢查是否有執行中的任務屬於指定的 catalog_id 或位於 install_dir 之下（含 .py/.bat）。"""
        try:
            root = install_dir.resolve()
        except OSError:
            root = install_dir
        with self._lock:
            running_ids = list(self._runners.keys())
            tasks = [self._tasks.get(tid) for tid in running_ids]
        for task in tasks:
            if task is None:
                continue
            if catalog_id and task.catalog_id == catalog_id:
                return True
            for raw in (
                task.resolved_executable_path(base_dir=self.project_root),
                task.resolved_working_dir(base_dir=self.project_root),
            ):
                if not raw:
                    continue
                try:
                    p = Path(raw).resolve()
                    if p == root or p.is_relative_to(root):
                        return True
                except (OSError, ValueError):
                    continue
        return False

    def get_queue_snapshot(self) -> list[str]:
        with self._lock:
            return list(self._pending_queue)

    def get_runtime_snapshot(self) -> dict[str, object]:
        now_mono = time.monotonic()
        with self._lock:
            running_elapsed = {
                tid: max(0.0, now_mono - started)
                for tid, started in self._run_started_at.items()
                if tid in self._runners
            }
            queue_ids = list(self._pending_queue)
            cooldown_rem = max(0.0, self._cooldown_until - now_mono) if self._cooldown_until > now_mono else 0.0
        return {
            "running_elapsed": running_elapsed,
            "queue_ids": queue_ids,
            "cooldown_remaining": cooldown_rem,
        }

    def set_serialize_execution(self, enabled: bool) -> None:
        with self._lock:
            self.settings.serialize_execution = enabled
            self.storage.save_settings(self.settings)

    def export_logs(self, task_id: str, output_dir: Path | str) -> Path:
        with self._lock:
            task = self._tasks.get(task_id)
            name = task.name if task else task_id
            entries = list(self._logs.get(task_id, []))

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_path = out_dir / f"{_safe_filename(name)}_{stamp}.log"
        lines = [entry.format_line() for entry in entries]
        file_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return file_path

    # ------------------------------------------------------------------
    # 任務執行與佇列控制
    # ------------------------------------------------------------------
    def start_task(
        self,
        task_id: str,
        force_parallel: bool = False,
        mode_override: Optional[LaunchMode] = None,
        skip_post_kill: bool = False,
    ) -> tuple[bool, str]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return False, "找不到指定任務。"

            current = self._statuses.get(task_id, TaskStatus.IDLE)
            if current in {TaskStatus.RUNNING, TaskStatus.STOPPING}:
                return False, f"任務「{task.name}」目前正在執行中。"
            if current == TaskStatus.QUEUED:
                return False, f"任務「{task.name}」已在排隊佇列中。"

            if self.settings.serialize_execution and not force_parallel and self._must_queue_locked():
                self._pending_queue.append(task_id)
                if mode_override is not None:
                    self._queued_mode_overrides[task_id] = mode_override
                else:
                    self._queued_mode_overrides.pop(task_id, None)
                if skip_post_kill:
                    self._queued_skip_post_kill.add(task_id)
                else:
                    self._queued_skip_post_kill.discard(task_id)
                self._set_status_locked(task_id, TaskStatus.QUEUED)
                self._append_log_locked(
                    task_id,
                    "目前有其他任務執行或等待中（含跨遊戲冷卻），已自動加入防衝突排隊佇列。",
                    source="system",
                    level=LogLevel.SYSTEM,
                )
                self._emit("queue", queue=list(self._pending_queue))
                return True, f"已將「{task.name}」加入排隊佇列。"

            self._launch_now_locked(task, mode_override=mode_override, skip_post_kill=skip_post_kill)
            return True, f"已啟動「{task.name}」。"

    def enqueue_tasks(self, task_ids: list[str], reason: str = "排程") -> int:
        """批次啟動多個任務（排程觸發與「全部執行」共用，行為與手動啟動一致地受 serialize_execution 控制）。

        - 開啟防衝突排隊：第一個可直接啟動，其餘依序排入佇列，沿用冷卻與先進先出順序。
        - 關閉防衝突排隊：每個任務各自立即啟動（與 start_task 手動啟動相同），不進入佇列。
        """
        enqueued = 0
        with self._lock:
            serialize = self.settings.serialize_execution
            for tid in task_ids:
                task = self._tasks.get(tid)
                if task is None:
                    continue
                current = self._statuses.get(tid, TaskStatus.IDLE)
                if current in {TaskStatus.RUNNING, TaskStatus.STOPPING, TaskStatus.QUEUED}:
                    continue

                if not serialize:
                    self._append_log_locked(
                        tid,
                        f"由「{reason}」觸發啟動（已關閉防衝突排隊，與其他任務並行）。",
                        source="system",
                        level=LogLevel.SYSTEM,
                    )
                    self._launch_now_locked(task)
                    enqueued += 1
                    continue

                if enqueued == 0 and not self._must_queue_locked():
                    self._append_log_locked(
                        tid,
                        f"由「{reason}」觸發啟動。",
                        source="system",
                        level=LogLevel.SYSTEM,
                    )
                    self._launch_now_locked(task)
                else:
                    self._pending_queue.append(tid)
                    self._set_status_locked(tid, TaskStatus.QUEUED)
                    self._append_log_locked(
                        tid,
                        f"由「{reason}」排入順序佇列，等待前一個任務完成。",
                        source="system",
                        level=LogLevel.SYSTEM,
                    )
                enqueued += 1

            self._emit("queue", queue=list(self._pending_queue))
        return enqueued

    def stop_task(self, task_id: str) -> bool:
        runner: Optional[ProcessRunner] = None
        with self._lock:
            if task_id in self._pending_queue:
                self._remove_from_queue_locked(task_id)
                if not self._pending_queue and not self._runners:
                    self._cancel_cooldown_locked()
                self._set_status_locked(task_id, TaskStatus.STOPPED)
                self._append_log_locked(
                    task_id,
                    "已從排隊佇列移除。",
                    source="system",
                    level=LogLevel.WARNING,
                )
                self._emit("queue", queue=list(self._pending_queue))
                return True

            runner = self._runners.get(task_id)
            if runner is None:
                return False
            self._set_status_locked(task_id, TaskStatus.STOPPING)

        threading.Thread(target=runner.stop, name=f"Stop-{task_id}", daemon=True).start()
        return True

    def stop_all(self, wait_timeout: float = 0.0) -> bool:
        """停止所有排隊與執行中的任務。

        wait_timeout > 0 時會阻塞等待進程樹確實結束（含收尾清理），供關閉程式前使用；
        回傳是否在期限內全部結束（不等待時恆為 True）。
        """
        with self._lock:
            self._cancel_cooldown_locked()
            queued_ids = list(self._pending_queue)
            self._pending_queue.clear()
            self._queued_mode_overrides.clear()
            self._queued_skip_post_kill.clear()
            for qid in queued_ids:
                self._set_status_locked(qid, TaskStatus.STOPPED)
                self._append_log_locked(
                    qid,
                    "已因「全部停止」取消排隊。",
                    source="system",
                    level=LogLevel.WARNING,
                )
            runners = list(self._runners.items())
            for tid, _ in runners:
                self._set_status_locked(tid, TaskStatus.STOPPING)
            self._emit("queue", queue=[])

        stop_threads: list[threading.Thread] = []
        for tid, runner in runners:
            t = threading.Thread(target=runner.stop, name=f"StopAll-{tid}", daemon=True)
            t.start()
            stop_threads.append(t)

        if wait_timeout <= 0:
            return True

        deadline = time.monotonic() + wait_timeout
        for t in stop_threads:
            t.join(max(0.0, deadline - time.monotonic()))
        all_done = not any(t.is_alive() for t in stop_threads)
        for _, runner in runners:
            if not runner.join(max(0.0, deadline - time.monotonic())):
                all_done = False
        return all_done

    # ------------------------------------------------------------------
    # 內部狀態機與回呼
    # ------------------------------------------------------------------
    def _cancel_cooldown_locked(self) -> None:
        """取消目前進行中的跨遊戲冷卻並遞增世代號，防止舊冷卻執行緒污染後續狀態。"""
        self._cooldown_gen += 1
        self._cooldown_until = 0.0
        if self._active_cooldown_cancel is not None:
            self._active_cooldown_cancel.set()
            self._active_cooldown_cancel = None

    def _must_queue_locked(self) -> bool:
        """已有任務執行中、佇列非空或仍在跨遊戲冷卻中時，新任務一律排入佇列尾端（先進先出）。"""
        return bool(self._runners or self._pending_queue or self._cooldown_until > time.monotonic())

    def _remove_from_queue_locked(self, task_id: str) -> None:
        self._queued_mode_overrides.pop(task_id, None)
        self._queued_skip_post_kill.discard(task_id)
        if task_id in self._pending_queue:
            self._pending_queue = deque(tid for tid in self._pending_queue if tid != task_id)

    def _set_status_locked(self, task_id: str, status: TaskStatus) -> None:
        self._statuses[task_id] = status
        task = self._tasks.get(task_id)
        self._emit(
            "status",
            task_id=task_id,
            status=status,
            last_run_at=task.last_run_at if task else None,
            last_exit_code=task.last_exit_code if task else None,
        )

    def _append_log_locked(
        self,
        task_id: str,
        message: str,
        source: str = "stdout",
        level: Optional[LogLevel] = None,
    ) -> None:
        resolved_level = level if level is not None else classify_log_level(message)
        entry = LogEntry(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            task_id=task_id,
            level=resolved_level,
            message=message,
            source=source,
        )
        buf = self._logs.setdefault(task_id, deque(maxlen=self.settings.max_log_lines))
        buf.append(entry)
        self._emit("log", entry=entry)

    def _launch_now_locked(
        self,
        task: TaskConfig,
        timeout_seconds_override: Optional[float] = None,
        mode_override: Optional[LaunchMode] = None,
        skip_post_kill: bool = False,
    ) -> None:
        self._cancel_cooldown_locked()
        self._run_started_at[task.id] = time.monotonic()
        task.last_run_at = now_str()
        self._persist_tasks_best_effort_locked()
        self._set_status_locked(task.id, TaskStatus.RUNNING)

        launch_task = task
        if mode_override is not None:
            launch_task = copy.copy(task)
            launch_task.launch_modes = [mode_override.to_dict()]
            launch_task.selected_mode = mode_override.label
            launch_task.arguments = mode_override.arguments

        runner = ProcessRunner(
            task=launch_task,
            on_log=lambda msg, src, lvl, tid=task.id: self._on_runner_log(tid, msg, src, lvl),
            on_finish=lambda code, stopped, timed_out, elapsed, tid=task.id: self._on_runner_finish(
                tid, code, stopped, timed_out, elapsed
            ),
            base_dir=self.project_root,
            timeout_seconds_override=timeout_seconds_override,
            skip_post_kill=skip_post_kill,
        )
        self._runners[task.id] = runner
        runner.start()

    def _on_runner_log(
        self,
        task_id: str,
        message: str,
        source: str,
        level: Optional[LogLevel],
    ) -> None:
        with self._lock:
            self._append_log_locked(task_id, message, source=source, level=level)

    def _dispatch_next_from_queue_locked(self) -> None:
        if self._runners or not self._pending_queue:
            return
        while self._pending_queue:
            next_id = self._pending_queue.popleft()
            mode_override = self._queued_mode_overrides.pop(next_id, None)
            skip_post_kill = next_id in self._queued_skip_post_kill
            self._queued_skip_post_kill.discard(next_id)
            next_task = self._tasks.get(next_id)
            if next_task is not None:
                self._emit("queue", queue=list(self._pending_queue))
                self._launch_now_locked(next_task, mode_override=mode_override, skip_post_kill=skip_post_kill)
                break
        else:
            self._emit("queue", queue=[])

    def _on_runner_finish(
        self,
        task_id: str,
        exit_code: Optional[int],
        stopped_by_user: bool,
        timed_out: bool,
        elapsed_seconds: float,
    ) -> None:
        notify_task: Optional[TaskConfig] = None
        should_cooldown = False
        cooldown_sec = 0
        cooldown_gen = 0
        cooldown_cancel: Optional[threading.Event] = None
        next_preview_id: Optional[str] = None

        finish_reason = ""

        with self._lock:
            runner = self._runners.pop(task_id, None)
            if runner is not None:
                finish_reason = runner.finish_reason
            self._run_started_at.pop(task_id, None)
            task = self._tasks.get(task_id)
            if task is not None:
                task.last_exit_code = exit_code
                self._persist_tasks_best_effort_locked()
                notify_task = task

            if timed_out:
                final_status = TaskStatus.TIMEOUT
            elif stopped_by_user:
                final_status = TaskStatus.STOPPED
            elif exit_code == 0:
                final_status = TaskStatus.SUCCESS
            else:
                final_status = TaskStatus.FAILED
            self._set_status_locked(task_id, final_status)
            reason_suffix = f"，原因：{finish_reason}" if finish_reason else ""
            logger.info(
                "任務「%s」結束：%s（退出碼 %s，耗時 %.0f 秒%s）",
                task.name if task is not None else task_id,
                final_status.label,
                exit_code,
                elapsed_seconds,
                reason_suffix,
            )

            # 若沒有執行中的任務且佇列尚有等待項目，依設定進行跨遊戲冷卻後再啟動下一個
            if not self._runners and self._pending_queue:
                cooldown_sec = max(0, int(self.settings.cooldown_seconds))
                if cooldown_sec > 0 and not stopped_by_user:
                    self._cancel_cooldown_locked()
                    should_cooldown = True
                    cooldown_gen = self._cooldown_gen
                    cooldown_cancel = threading.Event()
                    self._active_cooldown_cancel = cooldown_cancel
                    self._cooldown_until = time.monotonic() + cooldown_sec
                    next_preview_id = self._pending_queue[0]
                    self._append_log_locked(
                        next_preview_id,
                        f"跨遊戲冷卻等待 {cooldown_sec} 秒後自動啟動（避免視窗焦點與反作弊衝突）...",
                        source="system",
                        level=LogLevel.SYSTEM,
                    )
                else:
                    self._dispatch_next_from_queue_locked()

        if notify_task is not None:
            self.notifier.notify_task_result_async(
                notify_task,
                final_status,
                exit_code,
                elapsed_seconds,
                reason=finish_reason,
            )

        if should_cooldown and cooldown_cancel is not None:
            def _after_cooldown(
                gen: int = cooldown_gen,
                ev: threading.Event = cooldown_cancel,
                wait_sec: int = cooldown_sec,
            ) -> None:
                if ev.wait(wait_sec):
                    with self._lock:
                        if self._cooldown_gen == gen:
                            self._cooldown_until = 0.0
                            self._active_cooldown_cancel = None
                    return
                with self._lock:
                    if self._cooldown_gen != gen:
                        return
                    self._cooldown_until = 0.0
                    self._active_cooldown_cancel = None
                    self._dispatch_next_from_queue_locked()

            threading.Thread(target=_after_cooldown, name="QueueCooldown", daemon=True).start()
