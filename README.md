# 光序 LumaSort

Windows 11 x64 的本機 iCloud 照片整理工具。繁體中文預設，左下角可切換 English。適用於從 [Apple 資料與隱私權](https://privacy.apple.com/) 取得的 iCloud 照片副本。此專案與 Apple 無隸屬關係。

## 第一次使用

1. 將 `LumaSort-Windows-x64.zip` **完整解壓縮**，保留 `LumaSort.exe` 和旁邊的 `app` 資料夾。執行 `LumaSort.exe`。需 Microsoft Edge WebView2 Runtime，移除過此元件的電腦可從 [Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/) 安裝。此測試版未簽署程式碼。
2. 選擇 Apple 匯出路徑，可選單一 ZIP、裝有多個獨立 ZIP 分包的資料夾，或已解壓縮的資料夾。保留每個分包的目錄與 CSV，避免將 ZIP 和同一批解壓副本放在一起。可直接輸入路徑。無須登入 iCloud。
3. 分析結束後，點「分析詳情」檢查數量及異常。選擇來源以外的儲存位置，程式會另建有日期時間的 LumaSort 子資料夾。先確認時區與分類選項，再點「開始整理」。
4. 可暫停，或用「停止並儲存進度」結束本次工作。等進度儲存完成後再拔除外接磁碟。重新開啟後可按「繼續」。目前保存一個工作，請勿在續作前移動、更名或修改來源和輸出。已更改來源時應重新分析。
5. 在「照片預覽」切換資料夾、翻頁及點選照片放大。在「統計資訊」開啟報告，或按「重新驗證副本」逐檔重新讀取並核對輸出 SHA-256。驗證僅涵蓋已成功寫出的媒體和相容 JPEG，仍需核對掃描異常、失敗檔案與預期數量。驗證中止後須從頭驗證。
6. 「重新開始」會清除目前的本機索引和工作進度，保留所有原始資料、輸出檔案及報告。**確認完整性前請保留 Apple 原始分包及圖庫備份。**

## 分類和日期

- 預設按年及月存放，如 `Photos/2024/05`。亦可只分年、平放、加上日期檔名前綴。無法確認日期的項目放在 `Unknown Date`，平放時保留在同一層。撞名用識別碼區分。
- 原檔唯讀。先取檔案內可信的拍攝時間，再用配對的 `originalCreationDate`，最後可借用原況照片另一半的時間。記錄時間衝突，保留既有拍攝時間。不用下載日或匯入日猜測。Apple 的圖庫日期可能經過人工調整，只有分鐘精度的資料不會還原丟失的秒數。
- 先比對已支援且可驗證的校驗值、檔名與分包範圍。無法辨識的 Apple 校驗值僅保留作記錄，配對不明時不套用 CSV 日期。Apple 原始英文欄名如 `imgName`、`originalCreationDate`、`favorite`、`hidden`、`deleted`。支援 UTF-8、帶 BOM 的 UTF-16、逗號、分號與 Tab。非標準欄名或日期格式可能無法識別。
- 初步分析與預設時區為 `Asia/Taipei`。整理時按選定時區換算 GMT / UTC 與 QuickTime 時間，保留相機指定的時差。無時區的當地時間採用指定時區。沒有用 GPS 自動推算跨國拍攝時區。
- 開啟「補齊拍攝時間」才會補寫副本內的 EXIF 或 QuickTime 標籤。支援 JPEG、HEIC、HEIF、AVIF、PNG、TIFF、WebP、MOV、MP4、M4V，實際依檔案及 ExifTool 判斷。寫入失敗會回復原始位元組並記錄警告。有日期的副本仍會依該日期設定檔案修改時間及 Windows 建立時間。
- 原況照片優先比對 Content Identifier，若識別碼缺漏，僅以同目錄唯一同名的照片、MOV 和相差不超過 60 秒的日期輔助配對。兩檔共用分類及主檔名，數量仍分開計算。獨立影片縮圖需 Windows 的格式解碼支援，亦可使用 PATH 已有的 FFmpeg。
- 相同內容用 SHA-256 比對。預設保留每份，可另存重複項目至 `Duplicates`。原況組合以完整配對為優先。可為 HEIC、HEIF、AVIF 另建 `Compatible` JPEG，不替換原檔。
- `Albums` 內的相簿、回憶、喜好項目為指向輸出相對路徑的 CSV 清單。同名相簿會合併。無法還原未匯出的編輯歷程、人物辨識、相簿階層或智慧型相簿規則。僅整理支援的媒體，未將 AAE、XMP 或其他非媒體檔案全部複製。
- 隱藏、刪除標記及關聯的原況或相同內容檔案，會保守分至 `Private`，排除於預覽及一般相簿清單。這是資料夾分類，沒有加密或設定存取權限。缺少隱藏標記的照片無法可靠隔離。分享前請檢查。

## 大型圖庫與續作

建議使用本機 NTFS 或 exFAT 磁碟。FAT32 無法寫入 4 GiB 以上的單一檔案。容量顯示採十進位 GB/TB。目標磁碟至少要能放下未壓縮的媒體，另須預留報告、檔案系統配置、最大單檔暫存、標籤變動與選用的 JPEG 空間。檢查原始總大小無法預測所有額外需求。

- 順序讀寫，1 MiB 緩衝區、單一 ExifTool 工作程序、每頁 24 個縮圖。一次開啟一份 ZIP 索引，單一壓縮檔含極大量項目時會用較多記憶體。大型照片解碼也需額外記憶體。支援 ZIP64，略過加密、危險路徑、重複成員名等異常項目。不支援需要拼接的跨檔 ZIP。
- 磁碟索引位於 `%LOCALAPPDATA%\LumaSort\library.sqlite`，包含來源、輸出路徑及 CSV 資訊。系統磁碟請為 SQLite 索引、日誌與暫存保留空間。掃描壓縮檔時一次暫存一個媒體，暫存不足會略過內嵌資訊分析並記錄警告。原始匯出資料不會上傳。
- 掃描與複製每 128 筆或約 30 秒在檔案邊界儲存進度。目錄搜尋、關聯比對與路徑規劃若中斷，會重新執行該階段。進度條為目前階段的項目數，非剩餘時間。單一超大影片處理中可能需要等候 ExifTool 完成。Windows 處理期間會請求防止系統自動睡眠，仍需保持供電與磁碟連線。
- 複製時核對來源 SHA-256，寫入暫存檔後重新讀取並計算輸出 SHA-256，補寫標籤後另驗證日期和原況識別碼。副本完成才發佈。續作可略過屬性未變的已完成檔案，屬性有變時重新比對內容。意外斷電可能留下 `.LumaSort-partial-*` 暫存檔，請對照報告，勿將其視為完整副本。缺少空間或磁碟離線時，請恢復原路徑及足夠空間再繼續。
- `Reports/Files.csv` 包含每個項目的來源與輸出對照、SHA-256、日期、配對、旗標、警告、錯誤。`Details.csv` 保存已解析的 Apple 資料，`Issues.csv` 列掃描及配對異常，`Summary.csv` 為統計。這些報告包含私人資訊。原始 CSV 仍應另外保存。檔案已補寫或轉檔時，其雜湊值會與來源不同。

## English quick start

Extract the entire portable ZIP on Windows 11 x64. Launch **LumaSort.exe** beside its app folder. Microsoft Edge WebView2 Runtime is required. This preview is unsigned. Select English at the bottom left. No Apple sign-in is needed.

1. Choose a single ZIP or the folder containing all independent Apple Data & Privacy ZIP parts or extracted parts. Avoid including both originals and extracted copies.
2. Review the scan, choose an existing destination outside the source, and check the time zone (default Asia/Taipei). Embedded capture dates take precedence. Missing dates can be filled on copies from Apple CSV or the paired Live Photo. Duplicates are kept. Albums are CSV lists.
3. Start organizing. Leave space for the uncompressed originals, reports, temporary files, local index and any JPEGs. For large videos use NTFS or exFAT. Stop and save before disconnecting storage. Resume with the same paths and unchanged originals. Only the latest job is tracked.
4. Browse folders, inspect Statistics and Reports, and optionally verify the finished copies again. Hidden and deleted flags are honored when available. Private and Reports contain sensitive data and are not encrypted. Keep originals until independently verified. Start over clears the local index and resume point only.

## 開發與驗證

原始碼使用 Python 3.12、SQLite、Pillow、pillow-heif、tzdata、ExifTool 及 Go WebView2 外殼。以 Python 3.12 和 Go 1.24.5 以上執行 `python build.py`，會下載並校驗相依套件及建立 Windows x64 可攜 ZIP。可於 Linux 交叉建置。發行包已含 Python 和 ExifTool，使用者不需另行安裝。

在開發環境安裝 `python -m pip install Pillow pillow-heif tzdata`，將 ExifTool 及 FFmpeg 加入 PATH，從專案根目錄執行以下測試。

```sh
python -Werror -m unittest discover -v
python -m tests.stress_scan --files 100000 --stream-mib 4100
python -m tests.stress_organize --files 100000
node tests/ui.cjs
```

介面測試使用 Playwright 和 Chromium，可由 CHROMIUM 指定瀏覽器執行檔，透過測試橋接器代替原生選檔。掃描壓測使用測試內容與模擬 metadata 讀取器，實際進行 ZIP64、SHA 與 SQLite 存取。輸出壓測以 1.25 TB 邏輯容量規劃，每筆實際複製 1 byte。這些測試不能取代 Windows 11 上 1 TB 以上的實體圖庫測試。

macOS 另有實驗性原始碼入口，需 Python 3.12、以上 Python 相依套件、ExifTool 及 `pywebview>=6`。執行 `python macos.py`，使用 WebKit。尚未在 macOS 驗證或提供簽章安裝包。

介面參考 [Apple HIG 進度指示器](https://developer.apple.com/design/human-interface-guidelines/progress-indicators) 和 [側邊欄](https://developer.apple.com/design/human-interface-guidelines/sidebars)。程式採自製圖示與插圖。第三方授權位於發行包 Licenses、app/LICENSE.txt、app 下套件授權檔及 app/tools/exiftool_files。

## Windows 自動測試與發布

[GitHub Actions 執行紀錄](https://github.com/carsjustin/iCloud-Photo-Organizer/actions) · [下載 Releases](https://github.com/carsjustin/iCloud-Photo-Organizer/releases)

推送分支時，`.github/workflows/windows.yml` 會列出 GitHub 推送事件中的各個提交及分支最新提交，依 SHA 去重，逐一執行 `windows-revision.yml`。本機尚未推送的提交不會觸發 GitHub Actions。分支刪除與標籤推送不會發布。每個版本分開驗收，某個版本失敗不會取消其他版本的測試。

1. 在 GitHub 的 `windows-2025` x64 執行器上建立可攜 ZIP。在新的中文路徑解壓縮，以其中的 Windows Python 及相依套件副本執行單元測試。
2. 啟動解壓出的 `LumaSort.exe`，以內建自測操作實際 WebView2。必須顯示繁體中文首頁，能切換英文、透過介面輸入測試資料夾路徑，並分析出一張合成照片。程式崩潰、空白視窗、傳訊失敗或逾時均會阻止該版本發布。測試不登入 iCloud。
3. 測試通過後，獨立發布工作核對 SHA-256，直接發布已測試的 ZIP 與 `SHA256SUMS.txt`。開發分支使用 `preview-win-<短 SHA>` 預覽版，`main` 使用 `win-<短 SHA>` 正式版。相同類型、相同提交重跑不會覆蓋既有發布。需要 GitHub Actions 的 `contents: write` 權限，使用內建的 `GITHUB_TOKEN`。
4. 若失敗，開啟 Actions 中該次執行的失敗步驟。暫時性錯誤可重跑，程式錯誤則修正後推送新提交。Windows Server 執行器無法涵蓋 Windows 11 實體裝置上的特定顯示、儲存與編解碼器問題。

在 Windows 上重跑原生介面測試，可從可攜版目錄執行 PowerShell 指令。自測使用獨立暫存圖庫，透過正式介面和背景程序傳訊。只有成功完成分析後才會回報 `WebView2: passed` 並以代碼 0 結束。

```powershell
$test = Start-Process .\LumaSort.exe -ArgumentList '--startup-test' -Wait -PassThru -RedirectStandardError startup.log
Get-Content startup.log
$test.ExitCode
```
