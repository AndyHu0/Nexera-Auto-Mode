# Nexora 工具預設補強與獨立監控防卡死系統 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 補強 Nexora 內建 8 款開源工具與手動範本的無人值守啟動參數、多路徑日誌追蹤與預設殘留進程清單，並以「各工具獨立監控轉接器（`src/core/monitors/`）」整合日誌靜默防卡死、完成寬限收尾、致命異常即時攔截與進程退出復核（不自動重試，直接終止清理並推進下一個任務）。

**Architecture:** 在 `src/core/monitors/` 下建立 `BaseToolMonitor` 及各工具獨立子類別，透過 `create_tool_monitor(task)` 依 `catalog_id` 與檔名解析；`ProcessRunner` 負責以單一背景監控迴圈驅動監控器生命週期（`pre_start_check`、`on_log_line`、`on_tick`、`resolve_final_outcome`、`extra_post_kill_processes`），並於 `skip_post_kill=True`（GUI 設定模式）時完全停用強殺與攔截。`LogTailer` 擴充支援分號分隔多路徑 glob；`TaskManager` 與 `Notifier` 透傳具體終止原因，並對舊版 `tasks.json` 執行一次性無損遷移。

**Tech Stack:** Python 3.11+（`unittest` 標準測試框架）、`psutil`、`customtkinter`、`py7zr`、`pillow`（皆為既有 `requirements.txt` 依賴，不新增任何外部套件）。

**Spec:** `docs/superpowers/specs/2026-12-27-tool-monitors-and-presets-design.md`

## Global Constraints

- 僅使用標準函式庫與既有 `requirements.txt` 依賴（`customtkinter`, `psutil`, `py7zr`, `pillow`），不得新增第三方套件。
- 絕不複製任何外部 AGPLv3 專案原始碼或圖片素材；所有類別與規則皆獨立實作。
- 絕不干擾「開啟設定介面」GUI 模式：當 `skip_post_kill=True` 時，不得啟用前置清理、日誌靜默強殺、致命錯誤攔截、完成強制收尾或結束後清理。
- 絕不覆寫使用者已手動修改或刻意清空的設定（含 `stall_timeout_minutes = 0` 與已升級任務的空 `post_kill_processes = ""`）。
- 保持 `TaskConfig` JSON 序列化與 `ProcessRunner` / `TaskManager` / `Notifier` 既有公開簽章向下相容（新參數皆具預設值）。
- 測試指令：於開發環境需確保 `requirements.txt` 已安裝，以 `python3 -m unittest discover -s tests -v`（單檔 `python3 -m unittest tests.<module> -v`）驗證；在 Linux 環境下 Windows 專屬測試若依賴 Windows 路徑語意需留意既有行為不被破壞。

## Review Focus

1. **`LogTailer` 多組 pattern 含空白、多餘分號或重疊匹配同一檔案**：輸入 `"logs/*.log; ; logs/ok-*.log"` 時不得拋錯，且同一檔案不得被重複註冊或重複吐出同一行（釘於 Task 1）。
2. **使用者刻意清空 `post_kill_processes=""` 或設 `stall_timeout_minutes=0` 的新版任務**：重啟 `TaskManager` 或透過 `upsert_catalog_task()` 升級工具後，必須維持空字串與 `0`，不可被預設值填回（釘於 Task 2）。
3. **監控器內部回呼拋出未預期例外**：`pre_start_check` / `on_log_line` / `on_tick` / `resolve_final_outcome` 若拋出例外，`ProcessRunner` 必須捕捉並記錄警告，確保任務仍正常呼叫 `on_finish` 而不卡死排程佇列（釘於 Task 4）。
4. **`OkwwMonitor` 完成後緊接出現 `connected:0` / `connected:False`**：命中 `Daily Task Completed` 後收到的視窗斷線行不得覆寫成功狀態為致命錯誤（釘於 Task 3）。
5. **完成寬限屆滿被主動收尾 vs. GUI 設定模式保護**：印出完成訊號但遲遲不退出而於寬限期滿被殺進程樹的任務必須判為 `SUCCESS`（`exit_code=0`）；而 `skip_post_kill=True` 下即使印出致命關鍵字或長時間靜默皆不得被強殺（釘於 Task 4）。

---

### Task 1: 多路徑 `LogTailer`

**Files:**
- Modify: `src/core/log_tailer.py:56-115`
- Test: `tests/test_log_tailer.py`

**Interfaces:**
- Consumes: 既有 `LogTailer(base_dir, pattern, on_line, poll_interval=0.4)`。
- Produces: `LogTailer` 支援以 `;` 或 `\n` 分隔多組 glob pattern（例如 `"logs/*.log;data/apps/ok-ww/working/logs/*.log"`），維持既有建構簽章與公開方法 `start()` / `stop()`。

- [ ] **Step 1: 在 `tests/test_log_tailer.py` 新增多路徑與重疊 pattern 失敗測試**

```python
    def test_multi_pattern_semicolon_tracks_newest_across_dirs_without_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dir_a = base / "logs"
            dir_b = base / "data" / "apps" / "ok-ww" / "working" / "logs"
            dir_a.mkdir(parents=True)
            dir_b.mkdir(parents=True)

            log_a = dir_a / "old.log"
            log_a.write_text("seed_a\n", encoding="utf-8")

            captured: list[str] = []
            # 刻意加入空白片段與重疊 pattern（logs/*.log 與 logs/old*.log）
            tailer = LogTailer(
                base_dir=str(base),
                pattern="logs/*.log; ; data/apps/ok-ww/working/logs/*.log; logs/old*.log",
                on_line=captured.append,
                poll_interval=0.1,
            )
            tailer.start()
            try:
                with open(log_a, "a", encoding="utf-8") as fp:
                    fp.write("LINE_FROM_A\n")
                self.assertTrue(_wait_until(lambda: captured == ["LINE_FROM_A"]))

                time.sleep(0.05)
                log_b = dir_b / "ok-script.log"
                log_b.write_text("LINE_FROM_B\n", encoding="utf-8")
                self.assertTrue(_wait_until(lambda: "LINE_FROM_B" in captured))
                self.assertEqual(captured.count("LINE_FROM_A"), 1)
                self.assertEqual(captured.count("LINE_FROM_B"), 1)
            finally:
                tailer.stop()
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_log_tailer -v`
Expected: FAIL（現行 `_resolve_glob_pattern()` 將整個含 `;` 字串當成單一路徑，找不到任何檔案）。

- [ ] **Step 3: 修改 `src/core/log_tailer.py` 支援分號／換行多路徑與去重**

在 `LogTailer` 新增 `_iter_glob_patterns(self) -> list[str]`：以 `;` 與 `\n` 切分 `self.pattern`，逐段 `.strip()` 並忽略空字串，將相對路徑與 `self.base_dir` 拼接。更新 `_find_latest_file()` 與 `_snapshot_existing_files()` 迭代所有 pattern，並以 `str(p.resolve())` 去重後再依 `(mtime, str(path))` 選最新檔。保留 `_resolve_glob_pattern()` 僅供相容或回傳首個 pattern。

- [ ] **Step 4: 執行測試確認通過**

Run: `python3 -m unittest tests.test_log_tailer -v`
Expected: 全部 PASS（包含既有 3 項與新增 1 項）。

- [ ] **Step 5: Commit**

```bash
git add src/core/log_tailer.py tests/test_log_tailer.py
git commit -m "feat(log-tailer): support multi-pattern semicolon log watching"
```

---

### Task 2: 資料模型、工具目錄、範本與一次性舊任務遷移

**Files:**
- Modify: `src/models.py:113-238`
- Modify: `src/storage.py:154-165`
- Modify: `src/catalog.py:10-250`
- Modify: `src/presets.py:8-132`
- Modify: `src/core/tool_installer.py:990-1032`
- Modify: `src/core/task_manager.py:69-98,152-209`
- Test: `tests/test_storage.py`, `tests/test_tool_installer.py`

**Interfaces:**
- Consumes: Task 1 的多路徑 `log_watch_pattern` 格式（`;` 分隔）。
- Produces:
  - `TaskConfig.stall_timeout_minutes: int = 0`（合法範圍 `0..180`）
  - `CatalogTool.default_stall_timeout_minutes: int = 10`
  - `ToolPreset.post_kill_processes: str = ""`、`ToolPreset.stall_timeout_minutes: int = 0`
  - `ConfigStorage.load_raw_task_dicts() -> list[dict[str, Any]]`
  - `TaskManager._migrate_legacy_catalog_tasks_locked()` 一次性遷移規則與 `upsert_catalog_task()` 保留使用者既有 `timeout_minutes` / `stall_timeout_minutes` / `post_kill_processes`。

- [ ] **Step 1: 在 `tests/test_storage.py` 與 `tests/test_tool_installer.py` 新增失敗測試**

在 `tests/test_storage.py` 新增測試驗證 `TaskConfig.stall_timeout_minutes` 的 roundtrip 與邊界夾限（`<0` → `0`、`>180` → `180`、非整數 → `0`）：
```python
    def test_stall_timeout_minutes_roundtrip_and_clamping(self) -> None:
        self.assertEqual(TaskConfig.from_dict({"name": "A", "stall_timeout_minutes": 15}).stall_timeout_minutes, 15)
        self.assertEqual(TaskConfig.from_dict({"name": "B", "stall_timeout_minutes": -5}).stall_timeout_minutes, 0)
        self.assertEqual(TaskConfig.from_dict({"name": "C", "stall_timeout_minutes": 999}).stall_timeout_minutes, 180)
        self.assertEqual(TaskConfig.from_dict({"name": "D", "stall_timeout_minutes": "bad"}).stall_timeout_minutes, 0)
```

在 `tests/test_tool_installer.py` 新增三個測試：
1. `test_catalog_and_presets_enhanced_defaults`：檢查 `bettergi`、`maa_end`、`ok_ww`、`ok_nte`、`ok_endfield`、`zzz_onedragon`、`march7th`、`maa` 的 `default_arguments`、`launch_modes`、`log_watch_pattern`、`default_post_kill_processes`、`default_stall_timeout_minutes == 10`，以及 `TOOL_PRESETS` 對應欄位同步。
2. `test_legacy_catalog_migration_for_all_tools_and_preserves_explicit_user_clears`：
   - 建立不含 `"stall_timeout_minutes"` 鍵的舊版 `tasks.json`（含 `bettergi`、`maa_end`、`ok_ww`、`ok_endfield`），初始化 `TaskManager` 後驗證：
     - `bettergi` 補上 `YuanShen.exe` 等 `post_kill_processes` 與 `stall_timeout_minutes=10`。
     - `maa_end`（舊 `--autostart`）補上 `--autostart --quit-after-run` 預設模式、`Endfield.exe` 與 `stall_timeout_minutes=10`。
     - `ok_ww`（舊 `logs/*.log`）升級為 `logs/*.log;data/apps/ok-ww/working/logs/*.log`，補上 `Client-Win64-Shipping.exe` 與 `stall_timeout_minutes=10`。
     - `ok_endfield`（舊空參數無 CLI 模式）升級為 `-t 1 -e` 雙模式、`logs/*.log;data/apps/ok-end-field/working/logs/*.log`、`Endfield.exe` 與 `stall_timeout_minutes=10`。
   - 接著模擬使用者刻意將 `bettergi` 的 `post_kill_processes` 清空為 `""`、將 `stall_timeout_minutes` 設為 `0` 並呼叫 `mgr.update_task(...)`，重新建構新的 `TaskManager` 後驗證兩者仍維持 `""` 與 `0`（絕不被填回）。
3. `test_upsert_catalog_task_preserves_user_timeout_stall_and_empty_post_kill`：
   - 既有任務手動將 `timeout_minutes=60`、`stall_timeout_minutes=0`、`post_kill_processes=""`；呼叫 `upsert_catalog_task()` 模擬升級工具後，三項皆維持使用者設定不被覆寫。

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_storage tests.test_tool_installer -v`
Expected: FAIL（`TaskConfig` 無 `stall_timeout_minutes`、`CatalogTool` 無 `default_stall_timeout_minutes` 等）。

- [ ] **Step 3: 實作資料模型、目錄、範本、安裝器與一次性遷移**

1. `src/models.py`：`TaskConfig` 新增 `stall_timeout_minutes: int = 0`；`from_dict()` 夾限 `0..180`（無效值回退 `0`）。
2. `src/storage.py`：`ConfigStorage` 新增 `load_raw_task_dicts(self) -> list[dict[str, Any]]`，回傳 `tasks.json` 中有效的 dict 項目列表。
3. `src/catalog.py`：`CatalogTool` 新增 `default_stall_timeout_minutes: int = 10`；依 Spec §4.1 第 2 項精確更新 8 款工具的 `default_arguments`、`launch_modes`、`default_mode`、`log_watch_pattern`、`default_post_kill_processes` 與 `default_stall_timeout_minutes`。
4. `src/presets.py`：`ToolPreset` 新增 `post_kill_processes: str = ""`、`stall_timeout_minutes: int = 0`；同步更新各範本參數、多路徑日誌、`post_kill_processes` 與 `stall_timeout_minutes`。
5. `src/core/tool_installer.py`：`_register_catalog_task()` 建立 `TaskConfig` 時傳入 `stall_timeout_minutes=tool.default_stall_timeout_minutes`。
6. `src/core/task_manager.py`：
   - `__init__` 讀取 `raw_dicts = self.storage.load_raw_task_dicts()`，記錄缺少 `"stall_timeout_minutes"` 鍵的任務 ID 集合 `legacy_missing_stall_ids`，傳入 `_migrate_legacy_catalog_tasks_locked(legacy_missing_stall_ids)`。
   - `_migrate_legacy_catalog_tasks_locked()` 依 Spec §4.1 第 5 項精確遷移 `zzz_onedragon`、`ok_endfield`、`ok_ww`、`ok_nte`、`maa_end` 及所有 `tid in legacy_missing_stall_ids` 的內建目錄任務。
   - `upsert_catalog_task()` 當 `existing is not None` 時保留 `existing.timeout_minutes`、`existing.stall_timeout_minutes` 與 `existing.post_kill_processes`（不論是否為空字串或 0）。

- [ ] **Step 4: 執行測試確認通過**

Run: `python3 -m unittest tests.test_storage tests.test_tool_installer -v`
Expected: 全部 PASS（註：在 Linux 環境下僅 `test_storage.test_tasks_schedules_settings_roundtrip` 有既有 Windows 反斜線路徑測試差異，本 Task 新增與既有其他測試須全數 PASS）。

- [ ] **Step 5: Commit**

```bash
git add src/models.py src/storage.py src/catalog.py src/presets.py src/core/tool_installer.py src/core/task_manager.py tests/test_storage.py tests/test_tool_installer.py
git commit -m "feat(presets): enhance tool defaults, stall timeout field, and one-time legacy migration"
```

---

### Task 3: 各工具獨立監控轉接器套件（`src/core/monitors/`）

**Files:**
- Create: `src/core/monitors/__init__.py`
- Create: `src/core/monitors/base.py`
- Create: `src/core/monitors/bettergi.py`
- Create: `src/core/monitors/ok_ww.py`
- Create: `src/core/monitors/maa_end.py`
- Create: `src/core/monitors/zzz_onedragon.py`
- Create: `src/core/monitors/common_tools.py`
- Test: `tests/test_tool_monitors.py`

**Interfaces:**
- Consumes: `TaskConfig`, `LogLevel`（from `src.models`）。
- Produces:
  - `MonitorAction` (`CONTINUE`, `COMPLETE`, `FATAL`, `STALL_TIMEOUT`)
  - `MonitorDecision(action: MonitorAction = MonitorAction.CONTINUE, reason: str = "", grace_seconds: float = 0.0)`
  - `BaseToolMonitor`：
    - `pre_start_check(self, task: TaskConfig, cwd: str, on_log: Callable[[str, str, Optional[LogLevel]], None]) -> Optional[str]`
    - `effective_stall_timeout_seconds(self, task: TaskConfig, stall_seconds_override: Optional[float] = None) -> float`
    - `on_log_line(self, line: str, source: str, now: float) -> MonitorDecision`
    - `on_tick(self, now: float, started_at: float, last_activity_at: float, task: TaskConfig, stall_seconds_override: Optional[float] = None) -> MonitorDecision`
    - `resolve_final_outcome(self, exit_code: Optional[int], stopped_by_user: bool, timed_out: bool, task: TaskConfig) -> tuple[Optional[int], bool, str]`
    - `extra_post_kill_processes(self, task: TaskConfig) -> tuple[str, ...]`
  - 子類別：`BetterGIMonitor(err_stall_seconds: float = 300.0)`、`OkwwMonitor`、`MaaEndMonitor`、`ZzzOneDragonMonitor`、`March7thMonitor`、`OkNteMonitor`、`OkEndfieldMonitor`、`MaaMonitor`
  - 工廠：`create_tool_monitor(task: TaskConfig) -> BaseToolMonitor`

- [ ] **Step 1: 建立 `tests/test_tool_monitors.py` 覆蓋所有監控器與邊界條件**

涵蓋以下測試用例：
1. `test_factory_matches_by_catalog_id_and_executable_name_fallback`：8 種 `catalog_id`、手動新增依檔名（`BetterGI.exe`, `ok-ww.exe`, `MaaEnd.exe`, `MFAAvalonia.exe`, `OneDragon-RuntimeLauncher.exe`, `March7th Assistant.exe`, `ok-nte.exe`, `ok-ef.exe`, `MAA.exe`）與未知工具回傳 `BaseToolMonitor`。
2. `test_base_monitor_general_stall_and_disabled_when_zero`：`stall_timeout_minutes=0` 不觸發；`stall_timeout_minutes=1` 超過 60s 回傳 `STALL_TIMEOUT`；`source="system"` 行不影響邏輯；完成標記後不再觸發靜默超時。
3. `test_bettergi_completion_and_err_accelerated_stall_and_recovery`：
   - 偵測 `一条龙和配置组任务结束` 回傳 `COMPLETE(grace_seconds=15.0)`，且 `resolve_final_outcome(exit_code=1, stopped_by_user=False, timed_out=False, task=...)` 回傳 `(0, False, "")`。
   - 收到 `[ERR]` 後於 `err_stall_seconds`（測試注入 5s、一般 60s）無新行 → 回傳 `STALL_TIMEOUT` 且原因含 `[ERR]`。
   - 若 `stall_timeout_minutes=0`（停用），即使出現 `[ERR]` 也不觸發 `STALL_TIMEOUT`。
   - 若 `[ERR]` 後持續收到非 `[ERR]` 行超過 `err_stall_seconds`，錯誤標記被清除，回到一般靜默門檻，不會誤觸 `[ERR]` 加速卡死。
4. `test_bettergi_pre_start_check_kills_existing_or_fails_if_unkillable`：
   - mock 找不到既有 `BetterGI.exe` → 回傳 `None`。
   - mock 找到既有 `BetterGI.exe` 且清理後消失 → 記錄提示並回傳 `None`。
   - mock 找到既有 `BetterGI.exe` 但清理後仍存活 → 回傳含權限／手動關閉提示之錯誤字串。
5. `test_okww_completion_shields_subsequent_disconnect_and_catches_fatals`：
   - 未完成前收到 `connected:0`、`connected:False`、`info_set 错误`、`游戏更新成功, 游戏即将重启` 皆回傳 `FATAL` 與對應繁中原因。
   - 先收到 `Daily Task Completed` 回傳 `COMPLETE(grace_seconds=30.0)`，緊接著收到 `connected:0` 與 `connected:False` 皆回傳 `CONTINUE`（絕不覆蓋成功）。
6. `test_maaend_completion_and_fatal_translations`：
   - `kind: tasks-completed` 回傳 `COMPLETE(grace_seconds=15.0)`。
   - `资源加载失败`、`没有可执行的任务`、`resolution check failed`（混合大小寫 `Resolution Check Failed`）、`任务启动失败` 皆回傳 `FATAL` 與對應繁中可操作原因。
7. `test_zzzod_completion_and_four_fatal_markers`：
   - `指令[ 一条龙 ] 执行成功` 回傳 `COMPLETE(grace_seconds=20.0)`。
   - `未找到有效的实例`、`请先结束其他运行中的功能 再启动`、`运行应用 one_dragon 失败`、`指令[ 一条龙 ] 执行失败` 皆回傳 `FATAL`。

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_tool_monitors -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'src.core.monitors'`）。

- [ ] **Step 3: 建立 `src/core/monitors/` 套件與各工具監控器實作**

依 Spec §4.3 建立 7 個模組：
- `base.py`：實作 `MonitorAction`、`MonitorDecision`、`BaseToolMonitor`（含 `_mark_completed`、`_mark_fatal`、`_mark_stall` 輔助方法與完整 `resolve_final_outcome` 判定邏輯）。
- `bettergi.py`：`BetterGIMonitor`，在 `pre_start_check` 呼叫進程清理／復核（使用 `psutil` 偵測 `bettergi.exe`、嘗試中止並輪詢等待最多 3 秒，可透過輔助函式注入以便單元測試 mock）；實作完成行、`[ERR]` 加速靜默與恢復邏輯。
- `ok_ww.py`：`OkwwMonitor`，嚴格先檢查 `Daily Task Completed`，再於 `not self._completed_seen` 時判定致命錯誤與斷線標記。
- `maa_end.py`：`MaaEndMonitor`，以正規 `re.compile(r"kind:\s*tasks-completed")` 判完成，並實作 4 組致命關鍵字轉譯。
- `zzz_onedragon.py`：`ZzzOneDragonMonitor`，實作完成行與 4 組致命關鍵字。
- `common_tools.py`：`March7thMonitor`、`OkNteMonitor`、`OkEndfieldMonitor`、`MaaMonitor`。
- `__init__.py`：匯出全部公開符號與 `create_tool_monitor(task: TaskConfig) -> BaseToolMonitor`。

- [ ] **Step 4: 執行測試確認通過**

Run: `python3 -m unittest tests.test_tool_monitors -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add src/core/monitors/ tests/test_tool_monitors.py
git commit -m "feat(monitors): add per-tool monitor adapters for BetterGI, ok-ww, MaaEnd, ZzzOd, and common tools"
```

---

### Task 4: `ProcessRunner` 整合監控生命週期與進程退出復核

**Files:**
- Modify: `src/core/process_runner.py:130-483`
- Test: `tests/test_process_runner.py`

**Interfaces:**
- Consumes: Task 3 的 `BaseToolMonitor`, `MonitorAction`, `MonitorDecision`, `create_tool_monitor`。
- Produces:
  - `find_pids_by_names(names: set[str]) -> list[tuple[int, str]]`
  - `wait_processes_gone(names: set[str], attempts: int = 6, interval: float = 0.5) -> list[tuple[int, str]]`
  - `cleanup_residual_processes(process_names_csv: str, on_log=None, verify_attempts: int = 6, verify_interval: float = 0.5) -> list[str]`
  - `ProcessRunner(..., stall_seconds_override: Optional[float] = None, monitor_poll_interval: float = 1.0, monitor: Optional[BaseToolMonitor] = None)`
  - `ProcessRunner.finish_reason: str`（唯讀屬性）

- [ ] **Step 1: 在 `tests/test_process_runner.py` 新增失敗測試**

新增以下 6 項整合測試（均以短秒數 Python 子腳本快速執行，每項 < 2 秒）：
1. `test_stall_timeout_kills_silent_process_and_sets_finish_reason`：子腳本印一行 `STARTED` 後 `sleep(30)`，`stall_seconds_override=0.5`、`monitor_poll_interval=0.1` → 觸發 `timed_out=True`、`runner.finish_reason` 非空且含靜默提示。
2. `test_active_log_output_resets_stall_timer_until_normal_exit`：子腳本每 0.25s 印一行共 4 次（總時長 1.0s）後退出，`stall_seconds_override=0.6`、`monitor_poll_interval=0.1` → 正常 `exit_code=0`、`timed_out=False`。
3. `test_fatal_log_line_immediately_terminates_and_marks_failed`：以 `catalog_id="zzz_onedragon"` 啟動子腳本印出 `未找到有效的实例` 後 `sleep(30)` → 立即被終止，`exit_code != 0`、`timed_out=False`、`runner.finish_reason` 含「找不到有效的帳號實例」。
4. `test_completion_marker_grace_timeout_forces_clean_exit_as_success`：以 `OkwwMonitor`（覆寫較短寬限期或子類設 `grace_seconds=0.4`）啟動子腳本印出 `Daily Task Completed` 後 `sleep(30)` → 寬限期屆滿後進程被收尾，最終 `exit_code == 0`、`timed_out=False`。
5. `test_skip_post_kill_disables_monitor_precheck_stall_and_fatal`：同上致命／靜默子腳本加上 `skip_post_kill=True` 與自訂會失敗的 `pre_start_check` / 短靜默超時 → 不呼叫 `pre_start_check`、不觸發靜默強殺與致命攔截，進程自然完成。
6. `test_monitor_callback_exception_is_isolated_and_cleanup_verifies_exit`：
   - 注入一個在 `on_log_line` 與 `on_tick` 都拋 `RuntimeError` 的壞掉 Monitor → 任務仍能正常走完並呼叫 `on_finish`（絕不卡死）。
   - 測試 `cleanup_residual_processes` 在 mock 進程第一次存活、第二次消失時完成復核，以及始終存活時輸出警告而不拋錯。

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_process_runner -v`
Expected: FAIL（`ProcessRunner` 尚不接受 `stall_seconds_override` / `monitor` 參數，無 `finish_reason` 屬性）。

- [ ] **Step 3: 實作 `src/core/process_runner.py` 退出復核與監控生命週期整合**

1. 新增 `find_pids_by_names` 與 `wait_processes_gone`；更新 `cleanup_residual_processes`：結束後在 Windows 上對仍存活的目標執行 `taskkill /F /IM <name>` 備援，並透過 `wait_processes_gone(targets, attempts=verify_attempts, interval=verify_interval)` 輪詢復核，若仍有無法關閉的進程則輸出 `LogLevel.WARNING`。同時讓 `BetterGIMonitor.pre_start_check` 可共用此清理／復核邏輯（避免重複實作）。
2. 在 `ProcessRunner.__init__` 加入選填參數 `stall_seconds_override`、`monitor_poll_interval`、`monitor` 與內部狀態（`_last_activity_at`、`_complete_deadline`、`_grace_terminated`、`_finish_reason`、`_monitor_stop_event`）。
3. 實作 `_active_monitor()`：當 `self.skip_post_kill` 為 `True` 時回傳 `None`；否則回傳注入的 `self._monitor` 或 `create_tool_monitor(self.task)`。
4. 在 `_run()` 中：
   - 檔案／工作目錄檢查之後、**非管理員 UAC 分離啟動分支之前**，若啟用 Monitor，於 `try/except` 保護下執行 `pre_start_check`；失敗時設定 `_finish_reason`、記錄 `ERROR` 並直接 `on_finish(-1, False, False, elapsed)`。
   - 建立統一 `_handle_log(message, source, level)` 給 `_pump_stdout` 與 `LogTailer`，於 `try/except` 內呼叫 `monitor.on_log_line`，處理 `COMPLETE`（設完成寬限截止點，只設一次）與 `FATAL`（記錄錯誤並立即中止進程樹）。
   - 啟動背景監控執行緒 `_monitor_loop(start_t, monitor)`（以 `_monitor_stop_event.wait(interval)` 驅動），負責檢查完成寬限屆滿主動收尾，以及於 `try/except` 內呼叫 `monitor.on_tick` 處理 `STALL_TIMEOUT`。
   - 主進程退出後，先取消 Watchdog 與停止 `_monitor_loop`，排空 `stdout` reader 並 `tailer.stop()`（確保最後尾行進入 `_handle_log`），再於 `try/except` 內呼叫 `monitor.resolve_final_outcome(...)` 寫入 `_finish_reason`（若總時長 Watchdog 觸發且 `reason` 為空則補上總時長上限文案）。
   - 若 `not self.skip_post_kill`，合併 `task.post_kill_processes` 與 `monitor.extra_post_kill_processes(task)` 呼叫 `cleanup_residual_processes(...)`。

- [ ] **Step 4: 執行測試確認通過**

Run: `python3 -m unittest tests.test_process_runner -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add src/core/process_runner.py src/core/monitors/bettergi.py tests/test_process_runner.py
git commit -m "feat(runner): integrate tool monitor lifecycle, stall watchdog, and exit verification"
```

---

### Task 5: `TaskManager` 與 `Notifier` 原因透傳與不重試推進驗證

**Files:**
- Modify: `src/core/task_manager.py:614-698`
- Modify: `src/core/notifier.py:162-204`
- Test: `tests/test_watchdog_notifier.py`

**Interfaces:**
- Consumes: Task 4 的 `ProcessRunner.finish_reason`。
- Produces:
  - `Notifier.notify_task_result_async(task, status, exit_code, elapsed_seconds, reason: str = "") -> None`
  - `TaskManager._on_runner_finish(...)` 自動讀取並透傳 `runner.finish_reason` 至日誌與通知，且異常／超時後不重試，直接推進佇列下一個任務。

- [ ] **Step 1: 在 `tests/test_watchdog_notifier.py` 新增失敗測試**

新增兩項測試：
1. `test_notifier_includes_custom_reason_in_payload`：驗證 `notify_task_result_async(..., status=TaskStatus.FAILED, reason="OneDragon 找不到有效的帳號實例")` 與 `status=TaskStatus.TIMEOUT, reason="任務連續 10 分鐘無新日誌輸出（疑似卡死）"` 時，送出的 Discord embed `description` 與 Telegram `text` 都包含對應「原因：...」文字，且未傳 `reason` 時 `TIMEOUT` 維持原本的 Watchdog 上限提示。
2. `test_fatal_or_stall_advances_queue_without_retry_and_notifies_reason`：
   - 透過 `TaskManager.enqueue_tasks([t1.id, t2.id])`，`t1` 為 `catalog_id="zzz_onedragon"` 且印出 `未找到有效的实例` 後 `sleep(30)`，`t2` 印出 `OK` 正常退出；
   - 驗證 `t1` 迅速被中止為 `TaskStatus.FAILED`（不會重試第二次），`t2` 隨即自動啟動並完成為 `TaskStatus.SUCCESS`，且 `notifier.notify_task_result_async` 收到 `t1` 的非空 `reason`。

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_watchdog_notifier -v`
Expected: FAIL（`notify_task_result_async` 尚未接受 `reason` 參數）。

- [ ] **Step 3: 更新 `src/core/notifier.py` 與 `src/core/task_manager.py`**

1. `src/core/notifier.py`：`notify_task_result_async` 新增選填參數 `reason: str = ""`；若有 `reason.strip()`，於 `description` 加入 `原因：{reason.strip()}\n`（並於 `TIMEOUT` 時優先顯示具體 `reason` 而非重複的籠統上限提示）。
2. `src/core/task_manager.py`：在 `_on_runner_finish` 中 `runner = self._runners.pop(task_id, None)` 取得 `finish_reason = runner.finish_reason if runner is not None else ""`；寫入 `logger.info` 摘要，並傳入 `self.notifier.notify_task_result_async(notify_task, final_status, exit_code, elapsed_seconds, reason=finish_reason)`。

- [ ] **Step 4: 執行測試確認通過**

Run: `python3 -m unittest tests.test_watchdog_notifier -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add src/core/notifier.py src/core/task_manager.py tests/test_watchdog_notifier.py
git commit -m "feat(notifier): propagate monitor failure/stall reason to logs and notifications"
```

---

### Task 6: UI 欄位與詳情摘要同步（`TaskDialog`、`TaskDetailPanel`）

**Files:**
- Modify: `src/ui/dialogs/task_dialog.py:209-325,390-440`
- Modify: `src/ui/components/task_detail_panel.py:435-449`
- Test: `tests/test_ui_smoke.py`

**Interfaces:**
- Consumes: Task 2 的 `TaskConfig.stall_timeout_minutes` 與 `ToolPreset.stall_timeout_minutes` / `post_kill_processes`。
- Produces:
  - `TaskDialog` 支援編輯與驗證「日誌靜默超時 (分鐘)」（0～180），選取範本時同步帶入 `stall_timeout_minutes` 與 `post_kill_processes`。
  - `TaskDetailPanel.format_meta_text(task, last_exit_code)` 在 `task.stall_timeout_minutes > 0` 時顯示 `靜默防卡死 {n} 分鐘`。

- [ ] **Step 1: 在 `tests/test_ui_smoke.py` 新增失敗測試**

新增測試驗證 `TaskDetailPanel.format_meta_text()`：
- `stall_timeout_minutes=10` 時回傳文字包含 `"靜默防卡死 10 分鐘"` 與 `"超時上限 40 分鐘"`。
- `stall_timeout_minutes=0` 時不包含 `"靜默防卡死"`。
（不依賴 X11 顯示伺服器，直接呼叫靜態方法 `TaskDetailPanel.format_meta_text`，確保無頭環境可測。）

- [ ] **Step 2: 執行測試確認失敗**

Run: `python3 -m unittest tests.test_ui_smoke -v`
Expected: FAIL（`format_meta_text` 尚未輸出「靜默防卡死」）。

- [ ] **Step 3: 修改 `src/ui/dialogs/task_dialog.py` 與 `src/ui/components/task_detail_panel.py`**

1. `src/ui/components/task_detail_panel.py`：更新 `format_meta_text()`，若 `task.stall_timeout_minutes > 0`，於 `wd` 後方加入 `f"靜默防卡死 {task.stall_timeout_minutes} 分鐘"`。
2. `src/ui/dialogs/task_dialog.py`：
   - 在「超時上限 (分鐘)」列下方新增「靜默超時 (分鐘)」列（`self.stall_timeout_entry`，預設 `"0"`，placeholder `"預設 0（填 0 停用；建議 10 分鐘防卡死）"`）。
   - `_populate()` 寫入 `str(task.stall_timeout_minutes)`。
   - `_apply_preset()` 同步填入 `preset.stall_timeout_minutes` 與 `preset.post_kill_processes`。
   - `_submit()` 驗證 `0 <= stall_min <= 180`，錯誤時顯示提示視窗，通過後傳入 `TaskConfig(..., stall_timeout_minutes=stall_min)`。

- [ ] **Step 4: 執行完整測試套件驗證全部模組**

Run: `python3 -m unittest discover -s tests -v`
Expected: 所有新增與相關測試全數 PASS，無任何回歸錯誤。

- [ ] **Step 5: Commit**

```bash
git add src/ui/dialogs/task_dialog.py src/ui/components/task_detail_panel.py tests/test_ui_smoke.py
git commit -m "feat(ui): expose stall timeout setting in TaskDialog and summary in TaskDetailPanel"
```
