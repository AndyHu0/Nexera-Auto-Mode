# Nexora V1.2.0-beta.2 更新檔（Beta 測試版）

- 發布日期：2026-12-18
- 上一版本：V1.2.0-beta.1

## 遊戲圖示升級

- **全面換裝 7 款官方遊戲應用程式圖示**：
  - 內建來自官方 App Store 的高畫質應用程式圖示（`assets/icons/games_app/`）：**原神**、**崩壞：星穹鐵道**、**明日方舟**、**明日方舟：終末地**、**絕區零**、**鳴潮**與**異環 NTE**，並以 2x 超取樣圓角裁切自然融入 Flexoki 介面。
  - 隨主程式打包內建，即使換到尚未安裝該遊戲的電腦或模擬器遊戲（如明日方舟）皆能直覺辨識。
  - 同步套用於任務工作台左欄「遊戲實例清單」（26×26 全彩圓角圖示）、中欄遊戲標籤與設定頁「開源工具中心」。
- **自訂 `.exe` 工具原生圖示自動擷取**：
  - 於 `src/ui/icons.py` 新增純 Windows API（`PrivateExtractIconsW` / `ExtractIconExW`）原生圖示擷取與快取機制，使用者新增任意自訂 `.exe` 工具時自動顯示該應用程式原生圖標；無圖示時優雅退回線性通用徽章。

## 打包與測試

- 更新 `build_exe.bat` 內嵌 `assets\icons\games_app` 目錄至獨立執行檔。
- 擴充 `tests/test_icons.py` 驗證 7 款官方 App 圖示載入、圓角裁切與 Windows `.exe` 原生圖示擷取，全數自動化測試通過。

## 檔案

- `Nexora_V1.2.0-beta.2.exe`
- `change_V1.2.0-beta.2.md`
