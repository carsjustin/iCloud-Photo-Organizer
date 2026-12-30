# 測試紀錄及大型圖庫驗收

本次交付為 Windows 11 x64 可攜測試版。測試未接觸使用者的私人照片。以下結果涵蓋不同元件，不能合併推算整套軟體的記憶體峰值、處理時間或成功率。

## 已完成項目

| 情境 | 環境及結果 |
| --- | --- |
| 核心與控制器 | Linux Python 3.12 共 36 項，35 通過，略過 Windows GDI。 |
| Windows 可攜包 | 從 ZIP 解壓至含中文及空格的路徑，Wine 10 執行內附的 Windows Python，34 項通過。因環境限制略過符號連結和需 FFmpeg 的影片測試。 |
| 中文 ZIP | 另外以含 HEIC、JPEG、MOV 的合成匯出包在 Wine 測試。3 個檔案都成功補寫日期，1 個隱藏項目未進入預覽。 |
| 突然中止 | 子程序在雜湊、複製各處理至第 130 筆時直接退出，重啟後檢查資料庫進度，再續跑完成 135 個檔案，無重複輸出。 |
| 操作流程 | Linux Chromium + Playwright 串接實際本機處理程序。測試切換語言、選擇路徑、分析、整理、切換資料夾、翻頁、放大預覽、統計、重新驗證與清除進度。測試橋接取代 WebView2 與原生選檔視窗。 |
| 大檔案 | `python -m tests.stress_large_file` 以 4,294,979,641 位元組合成檔案經過控制器分析、輸出、讀回，SHA-256 相符。來源為稀疏檔，無影片解碼。 |
| 資料保護 | 測試同名碰撞、位元組重複、私密標記傳遞、來源或副本遭修改、損毀 ZIP、路徑穿越、磁碟離線、空間用盡及 FAT32 限制。 |

## Windows 啟動回歸測試

舊版的全域 `chrome()` 函式覆蓋了 `window.chrome`，導致首次呼叫 `window.chrome.webview.postMessage` 失敗。已改用區域作用域，將介面初始化函式改名為 `renderShell`。在 Chromium 模擬 WebView2 傳訊路徑可重現舊版錯誤，並確認新版保留原始物件且只送出一次初始化要求。缺少桌面橋接、初始回應逾時與重試亦有測試。

- `node tests/ui.cjs` 測試當前原始碼。可用 `UI_HTML` 指定打包後的 `app/index.html`。
- [GitHub Actions 原生啟動測試紀錄](https://github.com/carsjustin/iCloud-Photo-Organizer/actions/runs/52742798398/job/163240044474) 的「Launch the shipped EXE」步驟在 Windows Server 2025 實際執行解壓後的 `LumaSort.exe --startup-test`。已通過繁中首頁、切換英文、手動輸入中文路徑及透過 WebView2 和背景程序掃描一張測試照片。該次執行在後續寫入校驗檔時中止。最新完整驗證及發布結果可查看 [Actions](https://github.com/carsjustin/iCloud-Photo-Organizer/actions)。
- `UI_WINE_APP=/path/to/LumaSort/app node tests/ui.cjs` 會啟動該目錄內的 Windows Python 處理程序，需 Wine 64 與對應 Linux 根目錄的 Z 槽。以此方式將修補包的 `index.html` 覆蓋到舊版的 `app` 後，已通過完整介面流程。這項測試仍透過 Chromium 模擬橋接與選檔，沒有直接啟動 Windows 11 的原生 WebView2 視窗。

## 十萬筆壓力測試

兩項壓測在 Linux 同時執行。數值僅供說明測試條件，不代表實際可達的 Windows 效能。

- `python -m tests.stress_scan --files 100000 --stream-mib 4100` 掃描 100,001 個合成檔案，讀取解壓後共 4,300,850,490 位元組，含一個 4,100 MiB 的 ZIP64 項目。10 萬筆日期、10 萬筆相簿關聯全數配對，異常 0。索引 133.95 MiB，掃描程序記憶體峰值 56.68 MiB。使用模擬中繼資料讀取器，實際執行 ZIP 解壓、雜湊和資料庫讀寫。
- `python -m tests.stress_organize --files 100000` 以同名項目和 100 個相簿，先規劃 1.25 TB 的邏輯容量，再把每筆大小改成 1 位元組，實際寫出 10 萬個副本與報告。整理程序記憶體峰值 29.5 MiB。並未搬移 1.25 TB 實體資料。

## 尚待實機驗收

- 在 Windows 11 x64 確認原生 WebView2 視窗、系統選檔與取消、桌面縮放、影片縮圖、外接磁碟睡眠後重新連線。macOS 入口亦待實機驗證。
- 用已備份的真實 Apple 匯出分包進行 1 TB 以上完整整理。應在目標平台記錄全程記憶體、系統和目的磁碟空間，確認預覽頁數增加時沒有持續累積縮圖。分別於掃描、整理期間停止後續作。
- 核對下載分包清單、原始媒體數量、各分類數、掃描異常、失敗與警告。原況照片會分為兩個實體檔案。跨年、跨時區與人工修正日期的照片應另外抽查。
- 執行「統計資訊 → 重新驗證副本」核對媒體與額外 JPEG，確認成功數量、讀取位元組和不符數量。核對成功只代表與整理時的副本內容相同，無法證明 Apple 有提供所有原始資料、日期一定正確或每個檔案都能解碼。
