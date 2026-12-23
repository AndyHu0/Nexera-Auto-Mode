"""輕量級純 Python 定時排程引擎（支援每日／每週與多任務順序觸發）。

錯過排程的處理策略：僅提示、不自動補跑。若某規則的應觸發時間已過、但沒有對應的觸發紀錄
（Nexora 未運行、電腦睡眠等），會寫入日誌並透過 on_missed 通知 UI，不會自動執行任務。
"""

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
# 錯過判斷的寬限：應觸發時間過了整整一分鐘（evaluate_at 每秒輪詢，一分鐘內必定有機會觸發）才算錯過。
_MISSED_GRACE = timedelta(seconds=60)
# 錯過檢查的間隔（掛在排程迴圈上，睡眠喚醒後最遲一分鐘內會檢查）。
_MISSED_CHECK_INTERVAL = timedelta(seconds=60)
# 往回回溯的最大天數（每週規則最多需要 7 天即可找到上一個應觸發日）。
_LOOKBACK_DAYS = 8

MissedItem = tuple[ScheduleRule, datetime]


def parse_hhmm(time_hhmm: str) -> Optional[tuple[int, int]]:
    if not isinstance(time_hhmm, str):
        return None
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


def _parse_stamp(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except (TypeError, ValueError):
            continue
    return None


def latest_due_occurrence(rule: ScheduleRule, now: datetime) -> Optional[datetime]:
    """回傳 now 之前最近一次「已過寬限、應該觸發」的時間點；規則停用或無任務時回傳 None。"""
    if not rule.enabled or not rule.task_ids:
        return None
    parsed = parse_hhmm(rule.time_hhmm)
    if parsed is None:
        return None
    hour, minute = parsed
    allowed_days = set(rule.normalized_weekdays()) if rule.frequency == "weekly" else set(range(7))
    for offset in range(0, _LOOKBACK_DAYS + 1):
        day = (now - timedelta(days=offset)).date()
        if day.weekday() not in allowed_days:
            continue
        candidate = datetime(day.year, day.month, day.day, hour, minute)
        if candidate + _MISSED_GRACE <= now:
            return candidate
    return None


def find_missed_occurrences(rules: list[ScheduleRule], now: datetime) -> list[MissedItem]:
    """找出應觸發但沒有觸發紀錄、且尚未提示過的規則。

    判斷依據：應觸發時間晚於「規則啟用時間」與「上次觸發時間」中較晚者。
    沒有任何啟用／觸發紀錄的舊規則不判斷，避免對新建或從未觸發過的規則誤報。
    """
    missed: list[MissedItem] = []
    for rule in rules:
        due = latest_due_occurrence(rule, now)
        if due is None:
            continue
        stamps = [s for s in (_parse_stamp(rule.enabled_at), _parse_stamp(rule.last_triggered_at)) if s is not None]
        if not stamps:
            continue
        if due <= max(stamps):
            continue
        if rule.last_missed_notified == due.strftime("%Y-%m-%d %H:%M"):
            continue
        missed.append((rule, due))
    return missed


class SchedulerEngine:
    """背景每 1 秒輪詢排程規則，時間到達即依序派發任務至 TaskManager；每分鐘檢查錯過的排程。"""

    def __init__(
        self,
        storage: ConfigStorage,
        task_manager: TaskManager,
        on_triggered: Optional[Callable[[ScheduleRule, int], None]] = None,
        on_missed: Optional[Callable[[list[MissedItem]], None]] = None,
    ) -> None:
        self.storage = storage
        self.task_manager = task_manager
        self.on_triggered = on_triggered
        self.on_missed = on_missed
        self._lock = threading.RLock()
        self._rules: list[ScheduleRule] = self.storage.load_schedules()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_error_sig = ""
        self._last_error_at = 0.0
        self._rule_error_logged: dict[str, tuple[str, float]] = {}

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
            if rule.enabled:
                rule.enabled_at = now_str()
            self._rules.append(rule)
            self.storage.save_schedules(self._rules)
        return rule

    def update_rule(self, updated: ScheduleRule) -> None:
        with self._lock:
            for idx, existing in enumerate(self._rules):
                if existing.id == updated.id:
                    updated.last_triggered_key = existing.last_triggered_key
                    updated.last_triggered_at = existing.last_triggered_at
                    updated.last_missed_notified = existing.last_missed_notified
                    schedule_changed = (
                        existing.enabled != updated.enabled
                        or existing.frequency != updated.frequency
                        or existing.time_hhmm.strip() != updated.time_hhmm.strip()
                        or existing.normalized_weekdays() != updated.normalized_weekdays()
                    )
                    # 排程內容或啟用狀態變更時，從這一刻起才開始判斷錯過，避免把修改前的時段誤報為錯過。
                    if updated.enabled and schedule_changed:
                        updated.enabled_at = now_str()
                    else:
                        updated.enabled_at = existing.enabled_at
                    self._rules[idx] = updated
                    break
            else:
                if updated.enabled:
                    updated.enabled_at = now_str()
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
                    if enabled:
                        rule.enabled_at = now_str()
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
                # 每條規則獨立處理：單一規則資料異常只記錄並略過，不影響排在其後的其他規則。
                try:
                    if not rule.enabled or not rule.task_ids:
                        continue
                    if not isinstance(rule.time_hhmm, str) or rule.time_hhmm.strip() != current_hhmm:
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
                except Exception as exc:
                    self._log_rule_error(rule, exc)

            if dirty:
                self.storage.save_schedules(self._rules)

        for rule, task_ids in to_dispatch:
            count = self.task_manager.enqueue_tasks(task_ids, reason=f"定時排程：{rule.name}")
            logger.info("排程「%s」觸發：%d 個任務，實際加入佇列 %d 個。", rule.name, len(task_ids), count)
            if self.on_triggered is not None:
                self.on_triggered(rule, count)

        return triggered

    def check_missed(self, now: datetime) -> list[MissedItem]:
        """檢查錯過的排程：寫入日誌並通知 UI，但不自動補跑。同一次錯過只會提示一次。"""
        with self._lock:
            missed = find_missed_occurrences(self._rules, now)
            if not missed:
                return []
            for rule, due in missed:
                rule.last_missed_notified = due.strftime("%Y-%m-%d %H:%M")
            self.storage.save_schedules(self._rules)

        for rule, due in missed:
            logger.warning(
                "定時排程「%s」應於 %s 執行但未執行（Nexora 未運行或電腦睡眠），未自動補跑。",
                rule.name,
                due.strftime("%Y-%m-%d %H:%M"),
            )
        if self.on_missed is not None:
            self.on_missed(missed)
        return missed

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
        next_missed_check = datetime.min  # 啟動時立即檢查一次
        while not self._stop_event.is_set():
            now = datetime.now()
            try:
                self.evaluate_at(now)
            except Exception as exc:
                self._log_loop_error(exc)
            if now >= next_missed_check:
                # 以牆上時鐘計時：睡眠喚醒後時間跳躍，下一輪就會檢查。
                next_missed_check = now + _MISSED_CHECK_INTERVAL
                try:
                    self.check_missed(now)
                except Exception as exc:
                    self._log_loop_error(exc)
            self._stop_event.wait(1.0)

    def _log_rule_error(self, rule: ScheduleRule, exc: Exception) -> None:
        """單一規則評估失敗時記錄（同一規則、同一錯誤限流），不中斷其他規則。"""
        signature = f"{type(exc).__name__}:{exc}"
        now = time.monotonic()
        last_sig, last_at = self._rule_error_logged.get(rule.id, ("", 0.0))
        if signature == last_sig and now - last_at < _ERROR_LOG_INTERVAL_SEC:
            return
        self._rule_error_logged[rule.id] = (signature, now)
        logger.error("排程規則「%s」資料異常，已略過此規則（其他規則不受影響）：%s", rule.name, signature)

    def _log_loop_error(self, exc: Exception) -> None:
        """排程迴圈例外不可中斷迴圈，但必須留下紀錄（同類錯誤限流）。"""
        signature = f"{type(exc).__name__}:{exc}"
        now = time.monotonic()
        if signature == self._last_error_sig and now - self._last_error_at < _ERROR_LOG_INTERVAL_SEC:
            return
        self._last_error_sig = signature
        self._last_error_at = now
        logger.error("排程迴圈發生例外（將持續重試）：%s", signature, exc_info=exc)
