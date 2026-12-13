# Nexora V1.0.2 更新檔

- 發布日期：2026-12-13
- 上一版本：V1.0.1

## 問題修復

- **絕區零 OneDragon 自動運行與自動關閉**：
  - 修正預設啟動參數為 `-o -c`（`--onedragon --close-game`），解決過去僅開啟 GUI 視窗、不會自行執行一條龍也不會自行關閉程式的問題。
  - 新增三種啟動模式：`直接跑一條龍並關閉遊戲 (CLI)`（預設）、`直接跑一條龍 (CLI)`、`開啟設定介面`（點選「開啟頁面設定」仍可開啟原工具 GUI 介面）。
  - 預設設定殘留進程清理清單（`ZenlessZoneZero.exe, OneDragon-RuntimeLauncher.exe, OneDragon-Launcher.exe`），避免任務結束或超時後進程殘留影響後續排程。
  - 修正外部日誌追蹤路徑為 `.log/log.txt`，確保即時日誌面板能正確擷取 OneDragon 輸出。
- **舊版任務自動升級**：
  - 啟動時自動偵測舊版未帶 CLI 參數的 `zzz_onedragon` 任務設定，無損升級啟動模式、預設參數、日誌追蹤路徑與進程清理清單，不需手動刪除重裝。

## 測試與品質

- 新增絕區零 OneDragon CLI 預設參數、模式切換與舊版任務自動升級單元測試。

## 檔案

- `Nexora_V1.0.2.exe`
- `change_V1.0.2.md`
