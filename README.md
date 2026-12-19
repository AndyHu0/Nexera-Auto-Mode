# Nexora — 二遊自動化腳本整合啟動器

極簡輕量的 Windows 桌面管理工具（基於 Python 3.11 + CustomTkinter），專為開源二遊自動化工具（如 **MAA、BetterGI、三月七小助手、OneDragon、ok-ww、BAAS、ALAS** 等）與自訂腳本（`.exe` / `.py` / `.bat` / `.ps1`）設計。

## 快速啟動

- **一般啟動**：雙擊 [`start.bat`](start.bat)（Nexora 一律需要系統管理員權限，非管理員時會跳出 UAC 要求提權，拒絕則無法啟動）
- **直接以系統管理員啟動（推薦）**：雙擊 [`start_admin.bat`](start_admin.bat)，一開始就以管理員身分啟動，省去 UAC 重啟流程
  - 原神 BetterGI、星鐵三月七小助手、絕區零 OneDragon、鳴潮 ok-ww 等 PC 遊戲自動化工具多半需要系統管理員權限。使用管理員模式啟動整合器後，所有子工具皆會自動繼承管理員權限，且能完整擷取即時輸出日誌與強制中止整個進程樹。

## 核心功能

1. **開源工具中心（直接整合 7 款遊戲、8 大開源項目）**
   - 內建官方 GitHub Release 一鍵下載安裝（支援 `.zip` 與 `.7z` 自動解壓）、版本比對與一鍵升級（自動保留 `config` / `data` / `User` 等使用者設定檔）。升級採「先在暫存區驗證、通過才原子切換」，失敗會自動保留舊版；下載後會以 GitHub 提供的 SHA-256 驗證完整性，工具執行中或磁碟空間不足時會拒絕升級。
   - 整合清單：
     - **原神**：BetterGI (`babalae/better-genshin-impact`)
     - **崩壞：星穹鐵道**：三月七小助手 (`moesnow/March7thAssistant`)
     - **明日方舟**：MAA (`MaaAssistantArknights/MaaAssistantArknights`)
     - **明日方舟：終末地**：MaaEnd (`MaaEnd/MaaEnd`)、ok-end-field (`AliceJump/ok-end-field`)
     - **絕區零**：OneDragon (`OneDragon-Anything/ZenlessZoneZero-OneDragon`)
     - **鳴潮**：ok-ww (`ok-oldking/ok-wuthering-waves`，支援切換 Global / China 發行套件)
     - **異環 NTE**：ok-nte (`BnanZ0/ok-nte`)
   - 支援「**收納本機既有資料夾**」：將您電腦已設好的工具一鍵複製收納進 `tools/`，並自動轉為**可攜式相對路徑**，整個資料夾搬到其他電腦可直接執行。
2. **雙欄任務工作台**
   - 左欄提供遊戲實例清單即時搜尋篩選、清單末端「＋ 新增工具」入口、上下調整連跑順序（▲ / ▼）、完整名稱 Tooltip 與跨遊戲冷卻／佇列進度橫幅。
   - 右欄上方支援**快捷啟動模式下拉切換**（如 BetterGI 一條龍／設定介面、三月七完整／每日 CLI、絕區零 OneDragon 跑完關閉／不關閉）、即時運行耗時與 Watchdog 上限顯示，以及一鍵開啟原工具設定介面與檔案資料夾。
   - 右欄下方為可收合的即時日誌流（預設視窗 940×600），支援單鍵啟動、強制中止整個進程樹與防衝突依序執行。
3. **即時日誌檢視器**
   - 同時支援擷取命令列 `stdout/stderr`（自動相容 UTF-8 / GB18030 / CP950 編碼）與**外部日誌檔即時追蹤（支援萬用字元如 `logs/*.log`、`debug/gui.log`）**，解決 GUI 工具不輸出 stdout 的問題。
   - 依層級自動色彩高亮（錯誤紅、警告黃、成功綠、系統紫），支援層級過濾、關鍵字搜尋（`Ctrl+F`）、一鍵複製與匯出 `.log` 至 `logs/` 目錄。
4. **定時排程管理與分區系統設定**
   - 定時排程頁提供頂部總覽摘要（已啟用數與最近觸發倒數）、每日／每週多任務順序管線與缺漏執行檔路徑健檢警示。
   - 系統設定頁採三段式子分頁（**一般與外觀** / **開源工具中心** / **通知推播**）並支援設定修改自動防抖存檔。

## 搬移至另一台電腦（免安裝 Python）

已使用 PyInstaller 打包為單一獨立執行檔：[`dist\Nexora_V1.2.0-beta.9.exe`](dist/Nexora_V1.2.0-beta.9.exe)（含內建 `7zr.exe` 解壓引擎與 7 款遊戲官方應用程式圖示）。

1. 若想**整包帶走已預裝好的開源工具**，直接複製整個 `dist\` 資料夾（含 `Nexora_V1.2.0-beta.9.exe`、`config/`、`tools/`）到另一台 Windows 電腦即可雙擊使用；或只複製 `Nexora_V1.2.0-beta.9.exe` 到新電腦再開設定頁的「開源工具中心」勾選批次下載。
2. 直接雙擊 `Nexora_V1.2.0-beta.9.exe` 即可使用（已內建系統管理員權限請求，不需安裝 Python 或 7-Zip）；程式會自動在 `.exe` 同目錄維護 `config/` 與 `logs/`。
3. 回報問題時請附上 `logs/nexora.log`（診斷日誌，單檔 1 MB、保留最近 5 份；不含 webhook 網址與 token）。同一個資料夾只能開一個 Nexora，再次開啟會直接切回已開啟的視窗；放在不同資料夾的 Nexora 可以並存。
4. 可於左下角「**設定**」分頁調整外觀配色、跨遊戲冷卻秒數、開源工具更新與 Discord / Telegram 通知（皆支援自動存檔與一鍵測試），並於每張卡片「編輯」調整 Watchdog 超時上限與殘留進程清理清單。
5. 若您未來修改了原始碼並想重新打包，雙擊 [`build_exe.bat`](build_exe.bat) 即可重新產出對應版本的 `dist\Nexora_<版本號>.exe` 與 `dist\change_<版本號>.md`。

## 執行自動化測試

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
