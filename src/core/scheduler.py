"""輕量級純 Python 定時排程引擎（支援每日／每週與多任務順序觸發）。"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import threading
import time
from typing import Callable, Optional

from src.core.task_manager import TaskManager
from src.models import ScheduleRule, now_str
from src.storage import ConfigStorage

logger = logging.getLogger(__name__)

# 排程迴圈每秒執行一次；同一種錯誤持續發生時，每隔這麼久才再記一次，避免日誌被洗版。
_ERROR_LOG_INTERVAL_SEC = 300.0


def parse_hhmm(time_hhmm: str) -> Optional[tuple[int, int]]:
    try:
        parts = time_hhmm.strip().split(":")
        if len(parts) != 2:
            return None
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (TypeError, ValueError):
        return None
    return None


def compute_next_run(rule: ScheduleRule, now: Optional[datetime] = None) -> Optional[datetime]:
    """計算排程規則的下一次預計觸發時間。"""
    if not rule.enabled:
        return None
    parsed = parse_hhmm(rule.time_hhmm)
    if parsed is None:
        return None
    hour, minute = parsed
    ref = now or datetime.now()
    allowed_days = set(rule.normalized_weekdays()) if rule.frequency == "weekly" else set(range(7))

    for day_offset in range(0, 8):
        candidate_date = (ref + timedelta(days=day_offset)).date()
        if candidate_date.weekday() not in allowed_days:
            continue
        candidate = datetime(
            candidate_date.year,
            candidate_date.month,
            candidate_date.day,
            hour,
            minute,
            0,
        )
        if candidate > ref:
            return candidate
    return None


class SchedulerEngine:
    """背景每 1 秒輪詢排程規則，時間到達即依序派發任務至 TaskManager。"""

    def __init__(
        self,
        storage: ConfigStorage,
        task_manager: TaskManager,
        on_triggered: Optional[Callable[[ScheduleRule, int], None]] = None,
    ) -> None:
        self.storage = storage
        self.task_manager = task_manager
        self.on_triggered = on_triggered
        self._lock = threading.RLock()
        self._rules: list[ScheduleRule] = self.storage.load_schedules()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_error_sig = ""
        self._last_error_at = 0.0

    def list_rules(self) -> list[ScheduleRule]:
        with self._lock:
            return list(self._rules)

    def get_rule(self, rule_id: str) -> Optional[ScheduleRule]:
        with self._lock:
            for rule in self._rules:
                if rule.id == rule_id:
                    return rule
            return None

    def add_rule(self, rule: ScheduleRule) -> ScheduleRule:
        with self._lock:
            self._rules.append(rule)
            self.storage.save_schedules(self._rules)
        return rule

    def update_rule(self, updated: ScheduleRule) -> None:
        with self._lock:
            for idx, existing in enumerate(self._rules):
                if existing.id == updated.id:
                    updated.last_triggered_key = existing.last_triggered_key
                    updated.last_triggered_at = existing.last_triggered_at
                    self._rules[idx] = updated
                    break
            else:
                self._rules.append(updated)
            self.storage.save_schedules(self._rules)

    def delete_rule(self, rule_id: str) -> None:
        with self._lock:
            self._rules = [r for r in self._rules if r.id != rule_id]
            self.storage.save_schedules(self._rules)

    def toggle_rule(self, rule_id: str, enabled: bool) -> None:
        with self._lock:
            for rule in self._rules:
                if rule.id == rule_id:
                    rule.enabled = enabled
                    self.storage.save_schedules(self._rules)
                    break

    def prune_deleted_task(self, task_id: str) -> None:
        """刪除任務時同步從排程規則中移除失效的任務 ID。"""
        changed = False
        with self._lock:
            for rule in self._rules:
                if task_id in rule.task_ids:
                    rule.task_ids = [tid for tid in rule.task_ids if tid != task_id]
                    changed = True
            if changed:
                self.storage.save_schedules(self._rules)

    def trigger_now(self, rule_id: str) -> int:
        with self._lock:
            rule = self.get_rule(rule_id)
            if rule is None:
                return 0
            task_ids = list(rule.task_ids)
            name = rule.name or "手動觸發排程"
        return self.task_manager.enqueue_tasks(task_ids, reason=f"排程測試：{name}")

    def evaluate_at(self, now: datetime) -> list[ScheduleRule]:
        """檢查並觸發符合指定時間點的排程規則（可獨立進行單元測試）。"""
        triggered: list[ScheduleRule] = []
        current_key = now.strftime("%Y-%m-%d %H:%M")
        current_hhmm = now.strftime("%H:%M")
        current_weekday = now.weekday()

        to_dispatch: list[tuple[ScheduleRule, list[str]]] = []

        with self._lock:
            dirty = False
            for rule in self._rules:
                if not rule.enabled or not rule.task_ids:
                    continue
                if rule.time_hhmm.strip() != current_hhmm:
                    continue
                if rule.frequency == "weekly" and current_weekday not in rule.normalized_weekdays():
                    continue
                if rule.last_triggered_key == current_key:
                    continue

                rule.last_triggered_key = current_key
                rule.last_triggered_at = now.strftime("%Y-%m-%d %H:%M:%S")
                dirty = True
                triggered.append(rule)
                to_dispatch.append((rule, list(rule.task_ids)))

            if dirty:
                self.storage.save_schedules(self._rules)

        for rule, task_ids in to_dispatch:
            count = self.task_manager.enqueue_tasks(task_ids, reason=f"定時排程：{rule.name}")
            logger.info("排程「%s」觸發：%d 個任務，實際加入佇列 %d 個。", rule.name, len(task_ids), count)
            if self.on_triggered is not None:
                self.on_triggered(rule, count)

        return triggered

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="SchedulerEngine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.evaluate_at(datetime.now())
            except Exception as exc:
                self._log_loop_error(exc)
            self._stop_event.wait(1.0)

    def _log_loop_error(self, exc: Exception) -> None:
        """排程迴圈例外不可中斷迴圈，但必須留下紀錄（同類錯誤限流）。"""
        signature = f"{type(exc).__name__}:{exc}"
        now = time.monotonic()
        if signature == self._last_error_sig and now - self._last_error_at < _ERROR_LOG_INTERVAL_SEC:
            return
        self._last_error_sig = signature
        self._last_error_at = now
        logger.error("排程迴圈發生例外（將持續重試）：%s", signature, exc_info=exc)
