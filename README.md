# 二遊自動化腳本整合啟動器 (Gacha Script Hub)

極簡輕量的 Windows 桌面管理工具（基於 Python 3.11 + CustomTkinter），專為開源二遊自動化工具（如 **MAA、BetterGI、三月七小助手、OneDragon、ok-ww、BAAS、ALAS** 等）與自訂腳本（`.exe` / `.py` / `.bat` / `.ps1`）設計。

## 快速啟動

- **一般模式**：雙擊 [`start.bat`](start.bat)
- **系統管理員模式（推薦）**：雙擊 [`start_admin.bat`](start_admin.bat)
  - 原神 BetterGI、星鐵三月七小助手、絕區零 OneDragon、鳴潮 ok-ww 等 PC 遊戲自動化工具多半需要系統管理員權限。使用管理員模式啟動整合器後，所有子工具皆會自動繼承管理員權限，且能完整擷取即時輸出日誌與強制中止整個進程樹。

## 核心功能

1. **開源工具中心（直接整合 7 款遊戲、8 大開源項目）**
   - 內建官方 GitHub Release 一鍵下載安裝（支援 `.zip` 與 `.7z` 自動解壓）、版本比對與一鍵升級（自動保留 `config` / `data` / `User` 等使用者設定檔）。
   - 整合清單：
     - **原神**：BetterGI (`babalae/better-genshin-impact`)
     - **崩壞：星穹鐵道**：三月七小助手 (`moesnow/March7thAssistant`)
     - **明日方舟**：MAA (`MaaAssistantArknights/MaaAssistantArknights`)
     - **明日方舟：終末地**：MaaEnd (`MaaEnd/MaaEnd`)、ok-end-field (`AliceJump/ok-end-field`)
     - **絕區零**：OneDragon (`OneDragon-Anything/ZenlessZoneZero-OneDragon`)
     - **鳴潮**：ok-ww (`ok-oldking/ok-wuthering-waves`，支援切換 Global / China 發行套件)
     - **異環 NTE**：ok-nte (`BnanZ0/ok-nte`)
   - 支援「**收納本機既有資料夾**」：將您電腦已設好的工具一鍵複製收納進 `tools/`，並自動轉為**可攜式相對路徑**，整個資料夾搬到其他電腦可直接執行。
2. **遊戲工具總覽**
   - 依遊戲分類標籤篩選與關鍵字搜尋，卡片支援**快捷啟動模式切換**（如 BetterGI 一條龍／設定介面、三月七 CLI／圖形介面）。
   - 每張卡片顯示即時狀態燈號（待機／排隊中／執行中／中止中／已完成／執行失敗），支援單鍵啟動、強制中止整個進程樹、一鍵跳轉日誌與開啟檔案所在資料夾。
   - 左側提供「防衝突依序執行」開關，避免兩個控制鍵鼠的遊戲腳本同時啟動互相干擾。
3. **即時日誌檢視器**
   - 同時支援擷取命令列 `stdout/stderr`（自動相容 UTF-8 / GB18030 / CP950 編碼）與**外部日誌檔即時追蹤（支援萬用字元如 `logs/*.log`、`debug/gui.log`）**，解決 GUI 工具不輸出 stdout 的問題。
   - 依層級自動色彩高亮（錯誤紅、警告黃、成功綠、系統紫），支援層級過濾、關鍵字搜尋與匯出 `.log` 至 `logs/` 目錄。
4. **定時排程管理**
   - 支援每日／每週指定星期與 24 小時制觸發時間（預設如 `04:05`）。
   - 單一排程可綁定多個任務並自由調整順序（上移／下移），時間到達時自動依序執行，前一個結束後才啟動下一個。

## 搬移至另一台電腦（免安裝 Python）

已使用 PyInstaller 打包為單一獨立執行檔：[`dist\Gaming_Hub.exe`](dist/Gaming_Hub.exe)（約 14.1 MB，含內建 `7zr.exe` 解壓引擎）。

1. 若想**整包帶走已預裝好的開源工具**，直接複製整個 `dist\` 資料夾（含 `Gaming_Hub.exe`、`Start_Admin.bat`、`config/`、`tools/`）到另一台 Windows 電腦即可雙擊使用；或只複製 `Gaming_Hub.exe` 到新電腦再開「開源工具中心」勾選批次下載。
2. 直接雙擊 `Start_Admin.bat`（以管理員權限啟動，推薦）或 `Gaming_Hub.exe` 即可使用（不需安裝 Python 或 7-Zip）；程式會自動在 `.exe` 同目錄維護 `config/` 與 `logs/`。
3. 可於左側「**通知與保護設定**」分頁設定跨遊戲冷卻秒數、Discord Webhook 與 Telegram Bot 通知（附一鍵測試按鈕），並於每張卡片「編輯」調整 Watchdog 超時上限與殘留進程清理清單。
4. 若您未來修改了原始碼並想重新打包，雙擊 [`build_exe.bat`](build_exe.bat) 即可重新產出 `dist\Gaming_Hub.exe`。

## 執行自動化測試

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
