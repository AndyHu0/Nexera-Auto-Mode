# vendor/

## 7zr.exe（內建 7-Zip 獨立主控台解壓工具）

| 項目 | 內容 |
|---|---|
| 檔案 | `7zr.exe`（600064 bytes） |
| SHA-256 | `E80DB2DAD715A6C5ADABE292D31ED54E11F4E9B99CA349827B50573B175891BC`（同值記錄於 `7zr.exe.sha256`） |
| 版本 | 7-Zip 26.06（檔案內版本資訊 `ProductVersion` 為 26.06，原始檔名 `7zr.exe`，公司名稱 Igor Pavlov） |
| 來源 | 官方下載頁 https://www.7-zip.org/download.html 所列的 `7zr.exe` 連結：https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe |
| 來源核實 | 已核實：2026-12-23 自上述官方 GitHub 發行頁下載同名檔案，SHA-256 與本目錄檔案完全一致。 |
| 數位簽章 | 未核實：本檔未附 Authenticode 數位簽章（`Get-AuthenticodeSignature` 狀態為 NotSigned）；官方頁面亦未公布此檔的獨立簽章或雜湊值，完整性依上述雜湊比對。 |

更新此檔時，請重新從官方來源下載、比對 SHA-256，並同步更新 `7zr.exe.sha256` 與本表。
測試 `tests/test_vendor_integrity.py` 會檢查目前的 `7zr.exe` 與 `7zr.exe.sha256` 是否相符。
