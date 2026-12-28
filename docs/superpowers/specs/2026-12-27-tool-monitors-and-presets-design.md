# Nexora 工具預設補強與獨立監控防卡死系統設計

- 日期：2026-12-27
- 狀態：待審閱
- 適用範圍：`src/catalog.py`、`src/presets.py`、`src/models.py`、`src/core/monitors/`、`src/core/log_tailer.py`、`src/core/process_runner.py`、`src/core/task_manager.py`、`src/core/tool_installer.py`、`src/core/notifier.py`、`src/ui/dialogs/task_dialog.py`、`src/ui/components/task_detail_panel.py`

## 1. 意圖與背景

Nexora 作為 Windows 桌面端的二遊自動化整合啟動器，目前僅以「固定總時長 Watchdog（`timeout_minutes`）」搭配「主進程結束即完成」判斷任務狀態。實際無人值守連跑常見四類痛點：

1. **預設參數與日誌路徑不一致**：部分內建目錄與手動範本缺少無人值守自動退出參數（例如 `MaaEnd` 缺少 `--quit-after-run`），或未同時涵蓋啟動殼與直連 Python 的日誌路徑（如 `ok-ww.exe` 解壓後的 `data/apps/ok-ww/working/logs/*.log`），導致外部日誌追蹤不到或跑完不退出。
2. **卡死偵測反應過慢或誤殺長任務**：固定總時長設短會誤殺正常長任務，設長則遇到工具卡在報錯畫面時得乾等 40 分鐘。
3. **工具異常未即時中止、或跑完不退出卡住佇列**：例如工具印出致命錯誤後掛著視窗不退出，或任務完成後進程未及時結束導致整條排程停滯。
4. **進程殘留影響跨遊戲連跑**：例如 BetterGI 為單實例程式，舊進程未關乾淨時帶參數啟動會被吞掉；遊戲本體進程剛被 `taskkill` 時尚未完全釋放，立刻啟動下一任務容易衝突。

本次設計獨立實作（不複製任何外部 AGPLv3 專案程式碼或素材），透過「工具預設補強」加上「各工具獨立監控轉接器（Per-Tool Monitor Adapter）」徹底解決上述問題，同時保留未來針對個別工具擴充深度邏輯（例如啟動前檢查、專屬日誌解析）的架構彈性。

## 2. 目標、非目標與反目標

### 目標
1. **工具預設與啟動補強**：補齊內建 8 款工具與手動範本的無人值守參數、多路徑日誌追蹤、預設靜默超時、殘留進程清單，並對既有舊任務執行無損遷移。
2. **各工具獨立監控轉接器套件（`src/core/monitors/`）**：以 `BaseToolMonitor` 為基礎，為 `BetterGI`、`ok-ww`、`MaaEnd`、`ZzzOd`、`March7th`、`ok-nte`、`ok-end-field`、`MAA` 建立獨立監控類別與統一工廠解析器。
3. **防卡死與異常攔截（不自動重試）**：
   - 新增「日誌靜默超時（`stall_timeout_minutes`）」：有新日誌行即續期，超過門檻立即中止並判 `TIMEOUT`。
   - 支援工具專屬的「完成訊號 + 收尾寬限期」、「致命錯誤即刻攔截」與「`[ERR]` 後加速卡死判定」。
   - 觸發異常或防卡死時直接中止、徹底清理並復核進程消失、推播附帶具體原因的通知，隨即交棒給排程下一個任務。
4. **進程清理後退出復核與單實例保護**：`cleanup_residual_processes` 輪詢確認目標進程消失；BetterGI 啟動前先處理殘留單實例，若無法終止則立即回報可操作錯誤。
5. **UI 與通知同步**：於任務對話框開放編輯日誌靜默超時、於任務詳情列顯示摘要、於 Discord / Telegram 通知帶入具體觸發原因。

### 非目標
- 不實作任務失敗／卡死後的自動重試機制（已確認採方案 B）。
- 不實作多帳號輪替、外部設定檔自動覆寫注入或模擬器管理。
- 不實作讀取個別工具私有執行紀錄檔做子任務 diff 對帳（保留於各專屬 Monitor 類別作為未來擴充空間）。

### 反目標（必須避免）
- **絕不可干擾「開啟設定介面」GUI 模式**：當 `skip_post_kill=True` 時，不得啟用靜默超時強殺、致命錯誤攔截、完成自動關閉、啟動前清舊實例或結束後清殘留進程。
- **絕不覆寫使用者已自訂的設定**：舊任務遷移只能補齊空缺欄位或已知舊預設，使用者明確設定的值（包含手動將靜默超時設為 `0`）必須保留。
- **絕不讓監控器例外拖垮執行緒或卡死佇列**：所有監控器回呼呼叫處須做好例外隔離與日誌記錄。
- **絕不引入外部 AGPLv3 原始碼或圖片素材**。

## 3. 方案比較與決策

### 3.1 異常與防卡死處置策略
- **方案 A（自動重試）**：觸發防卡死或可重試異常時清理進程並自動重跑 1～3 次；需區分可重試與不可重試錯誤。
- **方案 B（直接終止並推進佇列，已選定）**：觸發防卡死或致命異常時直接終止進程、徹底清理殘留並推播附原因通知，立即推進下一個排程任務。狀態機單純、不拉長整體排程時間。

### 3.2 監控系統架構
- **架構方案 1（資料驅動規則表）**：單一通用規則結構搭配 `ProcessRunner` 處理所有工具。程式碼量少，但未來若要加個別工具的啟動前檢查或專屬狀態機時擴充受限。
- **架構方案 2（各工具獨立監控轉接器，已選定）**：在 `src/core/monitors/` 下建立 `BaseToolMonitor` 與各工具獨立子類別，由 `ProcessRunner` 透過統一生命週期掛鉤呼叫。兼顧現在的清晰邊界與未來單獨擴充（如單實例檢查、專屬錯誤轉譯、未來紀錄檔對帳）的能力。

## 4. 詳細設計

### 4.1 資料模型與預設遷移（`models.py`、`catalog.py`、`presets.py`、`task_manager.py`、`tool_installer.py`）

1. **`TaskConfig`（`src/models.py`）**
   - 新增欄位：`stall_timeout_minutes: int = 0`（日誌靜默防卡死上限分鐘數，`0` 表示停用，合法範圍 `0..180`）。
   - `from_dict()` 向下相容：舊檔缺少 `stall_timeout_minutes` 鍵時預設為 `0`（由 `TaskManager` 遷移邏輯只在首次缺少該鍵時對內建目錄任務補齊預設值；明確存為 `0` 的任務不再覆蓋）。為能區分「舊檔缺鍵」與「使用者刻意設為 `0`」，`ConfigStorage` 或 `TaskManager` 在遷移時檢查原始 JSON 或採用一個已遷移標記策略：
     - **具體作法**：在 `TaskConfig` 新增內部相容判斷或於 `TaskManager._migrate_legacy_catalog_tasks_locked()` 讀回 `tasks.json` 原始欄位時檢查 `"stall_timeout_minutes" not in raw_item`（最乾淨，不污染 `TaskConfig` schema；實作上可讓 `ConfigStorage.load_tasks()` 維持不變，或提供 `load_raw_task_dicts()` 給遷移步驟判斷缺鍵）。
2. **`CatalogTool`（`src/catalog.py`）**
   - 新增欄位：`default_stall_timeout_minutes: int = 10`（預設 10 分鐘）。
   - 各工具更新明細：
     - `bettergi`：
       - `default_arguments="--startOneDragon"`（已驗證上游 `CommandLineOptions.cs` 採 `Contains("startOneDragon")`，完全相容）
       - `default_post_kill_processes="BetterGI.exe, YuanShen.exe, GenshinImpact.exe, Genshin Impact Cloud.exe, Genshin Impact Cloud Game.exe"`
       - `default_stall_timeout_minutes=10`
     - `march7th`：
       - 維持既有啟動模式與 `default_post_kill_processes`
       - `default_stall_timeout_minutes=10`
     - `maa`：
       - 維持既有啟動模式，補 `default_stall_timeout_minutes=10`
     - `maa_end`：
       - `default_arguments="--autostart --quit-after-run"`
       - `launch_modes`：
         1. `自動啟動日常並退出 (CLI)` (`--autostart --quit-after-run`) — 預設
         2. `自動啟動日常 (--autostart)` (`--autostart`)
         3. `開啟主介面` (`""`)
       - `default_post_kill_processes="MaaEnd.exe, MFAAvalonia.exe, Endfield.exe"`
       - `default_stall_timeout_minutes=10`
     - `ok_endfield`：
       - `default_arguments="-t 1 -e"`
       - `launch_modes`：`自動日常並退出 (-t 1 -e)`、`開啟設定介面`
       - `log_watch_pattern="logs/*.log;data/apps/ok-end-field/working/logs/*.log"`
       - `default_post_kill_processes="ok-ef.exe, ok-end-field.exe, Endfield.exe"`
       - `default_stall_timeout_minutes=10`
     - `zzz_onedragon`：
       - 維持 `-o -c`、`.log/log.txt`、`default_post_kill_processes`
       - `default_stall_timeout_minutes=10`
     - `ok_ww`：
       - 維持 `-t DailyTask -e` / `-t DailyTask -e -h` / 開啟設定介面
       - `log_watch_pattern="logs/*.log;data/apps/ok-ww/working/logs/*.log"`
       - `default_post_kill_processes="ok-ww.exe, Client-Win64-Shipping.exe"`
       - `default_stall_timeout_minutes=10`
     - `ok_nte`：
       - 維持 `-t 1 -e` / 開啟設定介面
       - `log_watch_pattern="logs/*.log;data/apps/ok-nte/working/logs/*.log"`
       - `default_post_kill_processes="ok-nte.exe"`
       - `default_stall_timeout_minutes=10`
3. **`ToolPreset`（`src/presets.py`）**
   - 新增選填欄位：`post_kill_processes: str = ""`、`stall_timeout_minutes: int = 0`。
   - 同步 8 款工具的參數、日誌多路徑、靜默超時與殘留進程清單，與 `catalog.py` 一致。
4. **`ToolInstaller._register_catalog_task()`（`src/core/tool_installer.py`）與 `TaskManager.upsert_catalog_task()`**
   - 建立全新任務時帶入 `stall_timeout_minutes=tool.default_stall_timeout_minutes` 與 `post_kill_processes=tool.default_post_kill_processes`。
   - `TaskManager.upsert_catalog_task()` 更新既有工具版本時，保留使用者既有任務的 `timeout_minutes`、`stall_timeout_minutes` 與 `post_kill_processes`（包含使用者刻意清空為 `""` 或設為 `0` 的狀態），避免升級工具覆寫個人偏好（設計決策：以使用者現有設定為準）。
5. **`TaskManager._migrate_legacy_catalog_tasks_locked()`（`src/core/task_manager.py`）**
   - 擴展遷移範圍至所有具備 `catalog_id` 的內建工具，並以原始 `tasks.json` 是否缺少 `"stall_timeout_minutes"` 鍵區分「尚未升級過的新欄位舊任務」與「已升級過的任務」，確保僅一次性補齊、絕不覆寫使用者刻意清空的值（設計決策）：
     - `zzz_onedragon`：完整保留既有遷移規則（無 CLI 模式與空參數時補 `-o -c` 與模式；`.log/*.log` 升 `.log/log.txt`）。
     - `ok_endfield`：同 `zzz_onedragon` 規則，若既有任務沒有任何帶參數模式且 `arguments` 為空，一併升級為 `-t 1 -e` 與雙模式（避免僅補上靜默超時卻啟動閒置 GUI 導致 10 分鐘後誤殺）。
     - `ok_ww` / `ok_nte` / `ok_endfield`：若 `log_watch_pattern.strip() == "logs/*.log"`，升級為含 `data/apps/...` 的多路徑模式。
     - `maa_end`：若 `arguments.strip() == "--autostart"` 且現有 `launch_modes` 中沒有包含 `--quit-after-run` 的模式，將新預設模式補入清單；若當時 `selected_mode` 正是舊預設 `"自動啟動日常 (--autostart)"`，一併更新為新預設模式。
     - **一次性舊任務補齊**（僅當原始 JSON 該筆任務缺少 `"stall_timeout_minutes"` 鍵時執行）：
       - 補上 `stall_timeout_minutes = tool.default_stall_timeout_minutes`。
       - 若 `post_kill_processes.strip() == ""` 且目錄有 `default_post_kill_processes`，補齊該預設值；升級存檔後，若使用者後續手動清空 `post_kill_processes`，重啟不再填回。

### 4.2 多路徑 `LogTailer`（`src/core/log_tailer.py`）

- 支援在 `pattern` 中以分號 `;`（或換行）分隔多組相對／絕對 glob pattern（例如 `"logs/*.log;data/apps/ok-ww/working/logs/*.log"`）。
- `_iter_glob_patterns()` 切分並去除空白；`_find_latest_file()` 與 `_snapshot_existing_files()` 遍歷全部 pattern 並去重合併結果，始終追蹤最新修改時間的日誌檔。
- 單一 pattern 的既有行為完全不變。

### 4.3 獨立監控轉接器架構（`src/core/monitors/`）

目錄結構：
```text
src/core/monitors/
├── __init__.py          # 公開介面與 create_tool_monitor() 工廠
├── base.py              # MonitorAction, MonitorDecision, BaseToolMonitor
├── bettergi.py          # BetterGIMonitor
├── ok_ww.py             # OkwwMonitor
├── maa_end.py           # MaaEndMonitor
├── zzz_onedragon.py     # ZzzOneDragonMonitor
└── common_tools.py      # March7thMonitor, OkNteMonitor, OkEndfieldMonitor, MaaMonitor
```

#### 核心介面（`base.py`）
- `MonitorAction(str, Enum)`：`CONTINUE`、`COMPLETE`、`FATAL`、`STALL_TIMEOUT`
- `MonitorDecision`（frozen dataclass）：
  - `action: MonitorAction = MonitorAction.CONTINUE`
  - `reason: str = ""`
  - `grace_seconds: float = 0.0`
- `BaseToolMonitor`：
  - 屬性：`tool_name: str`、`default_completion_grace_seconds: float = 20.0`
  - 內部狀態：`_completed_seen: bool`、`_completed_at: Optional[float]`、`_completed_reason: str`、`_fatal_reason: Optional[str]`、`_stall_reason: Optional[str]`
  - 掛鉤方法：
    1. `pre_start_check(task: TaskConfig, cwd: str, on_log: Callable) -> Optional[str]`
       - 預設回傳 `None`（通過）。若回傳非空字串，表示前置條件失敗（例如無法清除衝突單實例），`ProcessRunner` 直接回報錯誤並以失敗結束，不啟動子進程。
    2. `effective_stall_timeout_seconds(task: TaskConfig, stall_seconds_override: Optional[float] = None) -> float`
       - 若有 `stall_seconds_override`（測試或特例注入）則優先採用；否則取 `max(0, task.stall_timeout_minutes) * 60.0`。`<= 0` 表示停用。
    3. `on_log_line(line: str, source: str, now: float) -> MonitorDecision`
       - 僅處理 `source in {"stdout", "file"}` 的非空行。預設回傳 `CONTINUE`。
       - 若已標記 `_completed_seen`，子類別應注意避免收尾階段的正常斷線訊息誤判為 `FATAL`。
    4. `on_tick(now: float, started_at: float, last_activity_at: float, task: TaskConfig, stall_seconds_override: Optional[float] = None) -> MonitorDecision`
       - 若已收到完成訊號（`_completed_seen`），不觸發靜默超時（由 `ProcessRunner` 依 `grace_seconds` 控制收尾等待）。
       - 否則計算 `idle_sec = now - last_activity_at`：若 `stall_limit > 0` 且 `idle_sec >= stall_limit`，回傳 `MonitorDecision(STALL_TIMEOUT, reason=...)`。
    5. `resolve_final_outcome(exit_code: Optional[int], stopped_by_user: bool, timed_out: bool) -> tuple[Optional[int], bool, str]`
       - 回傳 `(final_exit_code, final_timed_out, reason)`：
         - 若 `stopped_by_user`：維持原狀、原因空字串。
         - 若 `_stall_reason` 存在：`(exit_code if exit_code not in (None, 0) else -1, True, _stall_reason)`。
         - 若 `timed_out`（總時長 Watchdog）：`(exit_code, True, f"超過總時長上限（{task.timeout_minutes} 分鐘）")`（交由 runner 填入實際上限文案）。
         - 若 `_fatal_reason` 存在：`(exit_code if exit_code not in (None, 0) else 1, False, _fatal_reason)`。
         - 若 `_completed_seen` 為真：即使是在完成寬限屆滿後由 Runner 主動結束進程（導致非 0 exit_code），仍判定為成功 `(0, False, "")`。
         - 否則維持原始 `(exit_code, False, "")`。
    6. `extra_post_kill_processes(task: TaskConfig) -> tuple[str, ...]`
       - 預設回傳 `()`；專屬 Monitor 可補充必要時一併清理的進程名。

#### 各專屬監控器規格
1. **`BetterGIMonitor`**（匹配 `catalog_id == "bettergi"` 或執行檔名含 `bettergi`）：
   - `pre_start_check`：檢查系統中是否已有執行中的 `BetterGI.exe`。若有，呼叫進程終止並輪詢復核消失（最多等待 3 秒）；若終止後依然存活，回傳明確提示：「偵測到執行中的 BetterGI.exe 且無法自動關閉（可能是權限不一致），請先手動關閉或以管理員權限啟動 Nexora 後再試」。
   - `on_log_line`：
     - 若偵測到 `一条龙和配置组任务结束`：標記完成並回傳 `COMPLETE(grace_seconds=15.0, reason="BetterGI 一條龍與配置組任務已完成")`。
     - 若行中含 `[ERR]`：記錄 `_last_err_at = now`（標記最近出現錯誤的時間點）。
     - 若收到非 `[ERR]` 的新日誌行，且 `_last_err_at` 存在並已持續正常推進超過 `err_stall_sec`（即 `now - _last_err_at >= err_stall_sec`），則清除 `_last_err_at = None`，視為已從前次偶發錯誤恢復（避免早期偶發錯誤在 20 分鐘後誤觸加速卡死；同時若 `[ERR]` 後只印了一兩行資訊就卡死仍能準確攔截）。
   - `on_tick`：
     - 先計算一般靜默上限 `general_stall_sec = effective_stall_timeout_seconds(...)`。若 `general_stall_sec <= 0`（使用者明確停用靜默防卡死），一併停用 `[ERR]` 加速靜默（設計決策：尊重使用者設為 `0` 的設定）。
     - 若 `general_stall_sec > 0` 且 `_last_err_at is not None`：加速門檻為 `threshold = min(err_stall_sec, general_stall_sec)`（預設 `err_stall_sec = 300.0` 秒，測試可覆寫）；當 `now - last_activity_at >= threshold` 時回傳 `STALL_TIMEOUT("BetterGI 出現 [ERR] 後長時間無新日誌輸出（疑似卡死）")`。
     - 否則套用一般靜默超時檢查（`now - last_activity_at >= general_stall_sec`）。
2. **`OkwwMonitor`**（匹配 `catalog_id == "ok_ww"` 或執行檔名含 `ok-ww`）：
   - `on_log_line`：
     - 若偵測到 `Daily Task Completed`：標記完成並回傳 `COMPLETE(grace_seconds=30.0, reason="ok-ww 日常任務已完成")`。
     - 若尚未完成，檢查致命關鍵字：
       - `游戏更新成功, 游戏即将重启` → `FATAL("ok-ww 偵測到遊戲更新並重啟，本次任務中止")`
       - `info_set 错误` → `FATAL("ok-ww 流程發生錯誤（info_set 錯誤），請檢查遊戲狀態")`
       - `connected:False` 或 `connected:0` → `FATAL("ok-ww 未連線至遊戲視窗")`（因已先判斷 `_completed_seen`，不會誤傷 `-e` 正常關閉遊戲後印出的 `connected:0`）。
3. **`MaaEndMonitor`**（匹配 `catalog_id == "maa_end"` 或執行檔名含 `maaend` / `mfaavalonia`）：
   - `on_log_line`：
     - 若偵測到 `kind: tasks-completed`（正規比對 `kind:\s*tasks-completed`）：標記完成並回傳 `COMPLETE(grace_seconds=15.0, reason="MaaEnd 任務佇列已完成")`。
     - 若尚未完成，檢查致命關鍵字並轉譯為繁中可操作原因：
       - `资源加载失败` → `FATAL("MaaEnd 資源載入失敗，請檢查安裝檔是否完整")`
       - `没有可以启动的任务` / `没有启用的任务` / `没有可执行任务` / `没有可执行的任务` → `FATAL("MaaEnd 沒有可執行的任務，請先於原工具介面勾選日常項目")`
       - `resolution check failed`（不分大小寫）→ `FATAL("遊戲解析度檢查失敗，請將遊戲解析度調整為 16:9")`
       - `快捷键开始任务：失败` / `任务启动失败` → `FATAL("MaaEnd 任務啟動失敗，請檢查遊戲視窗與權限狀態")`
4. **`ZzzOneDragonMonitor`**（匹配 `catalog_id == "zzz_onedragon"` 或執行檔名含 `onedragon`）：
   - `on_log_line`：
     - 若偵測到 `指令[ 一条龙 ] 执行成功`：標記完成並回傳 `COMPLETE(grace_seconds=20.0, reason="絕區零 OneDragon 一條龍已完成")`。
     - 若尚未完成，檢查致命關鍵字：
       - `未找到有效的实例` → `FATAL("OneDragon 找不到有效的帳號實例，請檢查配置")`
       - `请先结束其他运行中的功能 再启动` → `FATAL("OneDragon 偵測到前次殘留功能未結束，無法啟動")`
       - `运行应用 one_dragon 失败` → `FATAL("OneDragon 一條龍執行發生未預期異常")`
       - `指令[ 一条龙 ] 执行失败` → `FATAL("OneDragon 一條龍執行失敗")`
5. **`March7thMonitor`、`OkNteMonitor`、`OkEndfieldMonitor`、`MaaMonitor`**（`common_tools.py`）：
   - 各自對應 `march7th`、`ok_nte`、`ok_endfield`、`maa`（及檔名兜底匹配）。
   - 繼承 `BaseToolMonitor`，預設具備日誌靜默防卡死與退出復核，並保留專屬類別結構以便日後針對各工具新增日誌解析。
6. **工廠函式 `create_tool_monitor(task: TaskConfig) -> BaseToolMonitor`**：
   - 先查 `task.catalog_id` 對應表；若無，再依 `Path(task.executable_path).name.lower()` 關鍵字比對；都未命中則回傳 `BaseToolMonitor`。

### 4.4 `ProcessRunner` 整合與進程退出復核（`src/core/process_runner.py`）

1. **進程退出復核（`wait_processes_gone` 與強化 `cleanup_residual_processes`）**
   - 新增輔助函式 `find_pids_by_names(names: set[str]) -> list[tuple[int, str]]`（排除自身 PID）與 `wait_processes_gone(names: set[str], attempts: int = 6, interval: float = 0.5) -> list[tuple[int, str]]`。
   - `cleanup_residual_processes(process_names_csv, on_log=None, verify_attempts=6, verify_interval=0.5)`：
     - `terminate()` → `wait_procs(timeout=3.0)` → `kill()`；若在 Windows 上仍有存活，額外呼叫 `taskkill /F /IM <name>` 備援。
     - 接著呼叫 `wait_processes_gone` 輪詢復核。若完全消失，記錄已清理進程；若仍有殘留無法關閉，輸出明確的 `WARNING` 提示（例如權限不足或反作弊保護），絕不阻塞或拋錯。
2. **`ProcessRunner` 執行生命週期**
   - 建構子新增選填參數（全部向後相容）：
     - `stall_seconds_override: Optional[float] = None`
     - `monitor_poll_interval: float = 1.0`
     - `monitor: Optional[BaseToolMonitor] = None`
   - 新增公開唯讀屬性：`finish_reason: str`（預設 `""`）。
   - **GUI 模式保護**：當 `self.skip_post_kill` 為 `True` 時，不啟用 Monitor 的前置清理、日誌攔截、完成強制收尾與靜默超時（等同純啟動模式）。
   - **執行步驟**：
     1. 若啟用 Monitor（`not self.skip_post_kill`），於檢查執行檔／工作目錄存在後、**且在非管理員 UAC 分離啟動分支之前**執行 `monitor.pre_start_check(self.task, cwd, self.on_log)`（設計決策：即使在未提權開發環境啟動 `run_as_admin=True` 的 BetterGI，也能在送出 UAC 前攔截權限不足而無法關閉的舊單實例並給出明確錯誤，避免被吞參數還誤報 `exit_code=0`）；若回傳錯誤原因，將其寫入 `self.finish_reason`、記錄 `LogLevel.ERROR` 並直接 `on_finish(-1, False, False, elapsed)` 結束。
     2. 啟動 `LogTailer` 與子進程 `Popen`，記錄 `start_t` 與初始 `last_activity_at = start_t`，並啟動總時長 Watchdog（`timeout_minutes`）與監控輪詢執行緒（間隔 `monitor_poll_interval`）。
     3. 統一的日誌接收入口 `_handle_log(message, source, level)`：
        - 轉交給 `self.on_log(message, source, level)`。
        - 若啟用 Monitor 且 `source in {"stdout", "file"}`：更新 `self._last_activity_at = time.monotonic()`，呼叫 `monitor.on_log_line(...)` 並處理回傳的 `MonitorDecision`：
          - `COMPLETE`：記錄系統提示，設定完成收尾截止時間 `now + grace_seconds`（只設定一次）。
          - `FATAL`：立即設定 `_fatal_reason`、記錄 `LogLevel.ERROR`、呼叫 `terminate_process_tree(pid)` 終止任務。
     4. 監控輪詢執行緒（每 `monitor_poll_interval` 秒醒來一次，直到進程結束或停止）：
        - 若已進入完成收尾寬限期且 `now >= complete_deadline` 且進程仍未退出：記錄「工具已完成任務但逾時未自動退出，主動收尾進程樹...」，標記 `_grace_terminated = True` 並呼叫 `terminate_process_tree(pid)`。
        - 否則呼叫 `monitor.on_tick(...)`：若回傳 `STALL_TIMEOUT`，設定 `_timed_out = True` 與 `_stall_reason`，記錄 `LogLevel.ERROR` 並呼叫 `terminate_process_tree(pid)`。
     5. 主進程退出後：
        - 取消總時長 Watchdog 與監控輪詢執行緒。
        - 排空 `stdout` reader（最多 2 秒）並停止 `LogTailer`（`LogTailer.stop()` 會先補讀最後殘餘日誌行，補讀期間仍會觸發 `_handle_log` 讓 Monitor 看到最後一行完成訊號）。
        - 呼叫 `monitor.resolve_final_outcome(...)` 得到 `(final_exit_code, final_timed_out, reason)` 並存入 `self.finish_reason`。
        - 若 `not self.skip_post_kill`，合併 `task.post_kill_processes` 與 `monitor.extra_post_kill_processes(task)` 並執行 `cleanup_residual_processes(...)`（含退出復核）。
        - 呼叫 `self.on_finish(final_exit_code, self._stop_requested, final_timed_out, elapsed)`。

### 4.5 `TaskManager`、`Notifier` 與 UI 調整

1. **`TaskManager`（`src/core/task_manager.py`）**
   - `_on_runner_finish()` 取出 `runner.finish_reason`（先於 pop 或保留參考），記錄至日誌並傳遞給 `self.notifier.notify_task_result_async(..., reason=finish_reason)`。
   - 觸發 `TIMEOUT` 或 `FAILED` 時依方案 B 不自動重試，直接照既有佇列／跨遊戲冷卻流程推進下一個待執行任務。
2. **`Notifier`（`src/core/notifier.py`）**
   - `notify_task_result_async(..., reason: str = "")`：
     - 若 `reason` 非空，於通知內文加入 `原因：{reason}`。
     - 若 `status == TaskStatus.TIMEOUT` 且無額外 `reason`，沿用原本的 `（觸發 {task.timeout_minutes} 分鐘 Watchdog 上限）`。
3. **UI（`src/ui/dialogs/task_dialog.py`、`src/ui/components/task_detail_panel.py`）**
   - `TaskDialog`：
     - 新增「日誌靜默超時 (分鐘)」欄位，預設 `0`（填 `0` 表示停用），驗證 `0..180` 整數。
     - 套用 `TOOL_PRESETS` 時同步填入 `stall_timeout_minutes` 與 `post_kill_processes`。
   - `TaskDetailPanel.format_meta_text()`：
     - 若 `task.stall_timeout_minutes > 0`，在總超時上限旁一併顯示 `靜默防卡死 {task.stall_timeout_minutes} 分鐘`。

## 5. 測試與驗證計畫

- **單元測試（Linux 環境直接執行 `unittest`，安裝 `requirements.txt` 依賴以覆蓋全部測試模組）**：
  1. `tests/test_tool_monitors.py`（新增）：
     - 測試 `create_tool_monitor` 依 `catalog_id` 與檔名正確匹配各工具監控器與預設兜底。
     - 測試 `BetterGIMonitor`：`pre_start_check` 偵測並清理既有 `BetterGI.exe`（與無法清理時回傳錯誤）、完成行判定、`[ERR]` 後加速靜默超時、持續有新日誌不誤觸。
     - 測試 `OkwwMonitor`：`Daily Task Completed` 完成後出現 `connected:0` 不誤判為致命錯誤；未完成前出現 `connected:False` / `info_set 错误` / `游戏更新成功, 游戏即将重启` 立即回傳 `FATAL`。
     - 測試 `MaaEndMonitor`：`kind: tasks-completed` 完成判定；`resolution check failed`、`资源加载失败`、`没有可执行的任务` 等致命錯誤轉譯。
     - 測試 `ZzzOneDragonMonitor`：`指令[ 一条龙 ] 执行成功` 完成判定；四類致命關鍵字立即攔截。
  2. `tests/test_process_runner.py` / `tests/test_watchdog_notifier.py`（擴充）：
     - 模擬工具輸出後進入靜默卡死 → 觸發 `STALL_TIMEOUT` 並終止進程、寫入 `finish_reason`、推播通知並推進下一個佇列任務。
     - 模擬工具印出致命錯誤後持續掛機 → 立即中止並判 `FAILED`（不需等到超時）。
     - 模擬工具印出完成訊號但遲遲不退出 → 寬限期屆滿主動收尾並判定為 `SUCCESS`（`exit_code == 0`）。
     - 模擬 GUI 設定模式（`skip_post_kill=True`）→ 不觸發靜默超時強殺與致命攔截。
     - 測試 `cleanup_residual_processes` 退出復核（正常消失與殘留警告情境）。
  3. `tests/test_log_tailer.py`（擴充）：
     - 測試分號分隔多組 glob pattern（例如同時監看 `logs/*.log;data/apps/ok-ww/working/logs/*.log`）能正確找到最新檔案並即時追蹤。
  4. `tests/test_tool_installer.py` / `tests/test_storage.py`（擴充）：
     - 驗證 `catalog.py`、`presets.py` 補強後的參數與預設值、舊版任務遷移不覆寫使用者自訂值，以及 `stall_timeout_minutes` 序列化與還原。

## 6. 留給實作者決定的細節
- `BetterGIMonitor` 的 `[ERR]` 加速靜默秒數可透過建構參數覆寫（預設 300 秒），方便單元測試快速驗證。
- `TaskDialog` 視窗高度可視新增欄位微調以維持整體捲動流暢與版面平衡。
- `ProcessRunner` 的監控輪詢與停止事件以 `threading.Event.wait(interval)` 實作，避免 `time.sleep` 拖慢進程結束後的清理速度。
