# Fiji Research MCP 0.3.2

在 Windows 上用 Codex 操作專用的 Fiji / ImageJ，查看影像、調整 ROI、批次量測並保存可重跑的分析紀錄。內建 **Western blot 配對定量 v1**，也可擴充經審閱的 ImageJ 巨集方法。29 個 MCP 工具涵蓋影像處理、預覽與工作管理等操作，分析方法以 `list_methods` 的回傳為準。

**[下載 Windows 安裝包 ZIP](https://github.com/PeetaW/fiji-mcp/archive/refs/tags/v0.3.2.zip)** · [操作範例](#操作範例) · [升級與移除](#升級與移除) · [驗收與維護](#驗收與維護)

## 在另一台 Windows 電腦安裝

適用於 **Windows x64 互動式桌面**。請用日常登入的帳號執行。第一次安裝需網路與可寫入的本機磁碟。預設流程無須系統管理員權限、D 槽、Git、另設 Windows 帳號或預裝 Python、Java、Conda 和 Fiji。要讓對話使用本機工具，請在同一台電腦使用支援 stdio MCP 的 Codex 用戶端。

1. 下載上方 ZIP，按「全部解壓縮」，放在短路徑。不要在壓縮檔內執行，也不要將解壓目錄當作環境或資料目錄。
2. 雙擊 **`Install-FijiMCP.cmd`**。安裝器會準備專用環境、測試合成影像、檢查 Java 關閉，再自動註冊 `fiji-research`。測試期間若看到 Fiji 視窗，讓它自行關閉。
3. 等到顯示 **`PASS: fiji-research registered. Separate stdio test passed.`**。完全結束並重開 Codex，開一個新對話，貼上下方指令。

> 請實際使用 fiji-research 呼叫 fiji_status 與 list_methods，回報連線、Fiji 與 Java 版本，列出可用分析方法。

應看到 `connected=true`、`protocol_version=research-1`、`output_writable=true` 和 `western-blot` 第 1 版。一般雲端對話不會自動取得本機連線。請在每台電腦各跑一次安裝器，保留該機產生的設定，不要跨電腦複製整份 `config.toml` 或 Conda 環境。

### 安裝器如何選擇位置和軟體

| 項目 | 新安裝的預設行為 |
| --- | --- |
| 資料 | `%LOCALAPPDATA%\Fiji-MCP`。將要分析的影像放入 `input`，結果、歷史及方法放在 `output`。可在檔案總管網址列貼上這個路徑 |
| 專用環境 | `%LOCALAPPDATA%\Fiji-MCP-Env`，含 Python 3.12、OpenJDK 21 和 `opt\Fiji.app`。使用 `-Build` 時才安裝 Maven 3.9 |
| 套件管理 | 依 `CONDA_EXE`、常用安裝位置與 PATH 尋找 Conda。找不到時下載獨立的 [micromamba 2.10.0-0](https://github.com/mamba-org/micromamba-releases/releases/tag/2.10.0-0)，驗證固定的 SHA-256，再從 conda-forge 及 PyPI 安裝依賴 |
| Fiji | 優先沿用專用副本。首次建立時，檢查使用者目錄、LocalAppData、Program Files 與固定磁碟根目錄下的常見 Fiji 路徑。找到就複製，略過內附 Java 和舊橋接 JAR。找不到時下載 [官方 portable no-Java ZIP](https://downloads.imagej.net/fiji/latest/) 並核對 SHA-256 |
| JavaScript | 安裝及升級時檢查專用 Fiji 的引擎。若缺少引擎，從 Maven Central 下載 [OpenJDK Nashorn 15.7](https://central.sonatype.com/artifact/org.openjdk.nashorn/nashorn-core/15.7)，核對 SHA-256 並通過運算測試後才安裝。自訂腳本權限保持原設定。 |
| 註冊 | 讀取 `CODEX_HOME`，未設定時採用 `%USERPROFILE%\.codex`。更新既有 `config.toml` 前先備份，只替換能與安裝紀錄精確核對的 `fiji-research` 區塊。若有同名手改設定就停止 |
| 安全預設 | 使用已核對 SHA-256 的隨附橋接 JAR。新安裝關閉自訂腳本。驗收仍會在獨立測試程序執行隨附的合成測試巨集 |

### 進階選項

以下是獨立範例。在解壓縮後的資料夾開啟 PowerShell，依需求選一行。第一次使用共用電腦時，建議先用 `-Plan` 查看偵測到的可執行檔及 Fiji 來源，確認可信任。如果有需要，改用 `-PrivateManager -DownloadFiji` 建立全新的環境和官方 Fiji 副本。

```powershell
# 預覽路徑、來源與註冊選項，不寫入檔案
.\Install-FijiMCP.cmd -Plan
# 選擇一個上層資料夾，在裡面建立 Fiji-MCP 和 Fiji-MCP-Env
.\Install-FijiMCP.cmd -ChooseLocation
# 使用指定的本機 Fiji 作為複製來源
.\Install-FijiMCP.cmd -FijiSource 'E:\Apps\Fiji.app'
# 指定兩個分離的本機目錄及 Conda
.\Install-FijiMCP.cmd -InstallRoot 'E:\Fiji-MCP' -CondaPrefix 'E:\Fiji-MCP-Env' -CondaExe 'C:\Tools\miniforge3\Scripts\conda.exe'
# 不依賴既有 Conda 或一般 Fiji
.\Install-FijiMCP.cmd -PrivateManager -DownloadFiji
# 僅驗收並產生 codex-fiji-mcp.toml，不變更 Codex 設定
.\Install-FijiMCP.cmd -NoRegister
```

環境資料夾最後一層名稱請勿包含空格或 `#`。上層路徑可含空格。資料、環境與安裝原始碼須分開。若要在既有 Conda 下安裝，請使用 `envs` 下的獨立子目錄，資料目錄須在 Conda base 之外。請使用一般本機目錄，避開網路磁碟、連結、重解析點及同步資料夾。`-FijiSource` 和 `-DownloadFiji` 只用於建立專用副本，既有完整副本會沿用。

## 升級與移除

**升級**　先結束正在使用這個 MCP 的工作階段，下載並解壓新版 ZIP，再雙擊 `Install-FijiMCP.cmd`。安裝器優先讀取 `%LOCALAPPDATA%\FijiResearchMCP\location.txt`，亦可辨識 LocalAppData 或舊版 `D:\Fiji-MCP` 內的 `.install-prefix`。若曾自訂其他位置，請用 `-InstallRoot` 指回原資料夾。升級保留先前的腳本政策。`-EnableCustomScripts` 或 `-DisableCustomScripts` 可明確切換。舊版命令列的 `-RegisterCodex` 和 `-SkipBuild` 仍可使用，兩者均已是預設行為。

**重試**　下載中斷或驗收失敗時，先查看視窗裡第一則具體錯誤，修復後用原參數重跑。要重新檢查及安裝環境套件可執行 `.\Install-FijiMCP.cmd -Repair`。資料夾配對、來源雜湊或設定衝突請先查明原因，勿刪除研究資料、安裝標記或整份 Codex 設定。套件更新採原位置安裝，設定檔備份只涵蓋設定，請另外備份重要實驗資料。

**移除**　先關閉專用工作階段，再雙擊 `Uninstall-FijiMCP.cmd`。也可先執行 `.\Uninstall-FijiMCP.cmd -Plan` 確認目標路徑。

- 直接按 Enter 會取消。
- 輸入 `UNREGISTER` 只移除符合安裝紀錄的 Codex 註冊，保留環境。
- 輸入 `REMOVE` 會另外刪除已驗明歸屬的專用環境及其中的 Fiji 副本。缺少成對識別標記的舊版環境只開放解除註冊。請勿將個人檔案放在專用環境。
- 上述移除方式保留資料目錄、`input`、`output`、快取、安裝紀錄備份及使用者原本的 Fiji。

## 操作範例

在 `input` 放入你選定的資料。可使用子資料夾。工具不會主動列出整個磁碟或替你掃描所有實驗。

> 匯入 run01/target.tif 與 run01/control.tif，並排顯示。由左至右有 3 個泳道，黑帶亮底，第一道作 reference。請先回傳 target、內參和各自局部背景 ROI 的疊圖，等我確認，先不要送批次。

> 第二道背景碰到雜帶，請下移 5 px。更新 ROI 後再次顯示疊圖。其他泳道維持原設定。

> 我已確認這次預覽的三組影像和各自 ROI。請依序執行，單筆出錯時先繼續下一筆，最後列出每張的 QC、比值、fold、輸出資料夾與 batch ID。

可以同時匯入多張圖，各自有獨立 ID。每張圖可用不同條件。批次使用單一專用 Fiji 依序運行，以減少視窗、ROI 和結果表互相影響。執行中請保持 MCP 工作階段開啟，暫時不要手動操作該 Fiji。`cancel_batch` 在工作交界處停止後續工作。中斷時請檢視 manifest，確認輸入和方法後建立新批次。

## MCP 工具

| 用途 | 工具 |
| --- | --- |
| 啟動與診斷 | `fiji_status`、`fiji_events`、`fiji_logs` |
| 匯入與顯示 | `import_image`、`list_images`、`image_thumbnail`、`get_image_info`、`open_image_pair` |
| ROI 與疊圖 | `set_roi`、`get_roi`、`get_roi_manager`、`set_overlay`、`get_overlay` |
| 受信任程式碼 | `run_macro`、`run_script`、`run_command`、`wait_for_execution`、`kill_execution` |
| 方法庫 | `list_methods`、`get_method`、`validate_method`、`create_method`、`version_method` |
| WB 準備 | `prepare_wb`、`get_workflow_preview` |
| 執行與重跑 | `submit_batch`、`get_batch_status`、`cancel_batch`、`rerun_workflow` |

### WB 方法與確認

1. `import_image(relative_path=...)` 逐張匯入。一般匯入支援 TIFF、PNG、JPEG、BMP、GIF。內建 WB 方法限**單頁、單通道、無號 8 或 16 位元灰階 TIFF**，使用原始像素。請保留未經調色的來源檔。
2. 將 target 的 `image_id`、可選的 `control_image_id` 及參數交給 `prepare_wb`。自動提議時需要 `lane_count`。例如 `{"lane_count":3,"polarity":"dark","control_polarity":"dark","reference":1}`。`dark` 是螢幕顯示暗帶，`bright` 是亮帶。檢查反轉 LUT。單檔候選預設上半部為 target，下半部為內參，雙檔各自找帶。此步驟是基於灰階輪廓的候選估計。
3. 用返回的 `preview_id` 和 `artifacts` 鍵呼叫 `get_workflow_preview`。可改用明確的 `pairs` 再次提議。每個矩形為 `[x,y,width,height]`，左上原點、像素座標。同一測量項目的所有泳道和背景須等尺寸。同檔 ROI 不得重疊。每筆資料的結構如下。

```json
{
  "sample": "A",
  "target": [20, 44, 24, 12],
  "target_background": [20, 60, 24, 12],
  "control": [20, 44, 24, 12],
  "control_background": [20, 60, 24, 12]
}
```

   上例適用於兩個獨立檔案。單檔時請將內參移到不同區域。`reference` 可填從 1 起算的泳道序號或 sample 名稱，省略或設為 0 則不計算 fold。

4. 人工確認後，把每次 `prepare_wb` 返回的完整 `job` 加上 `"confirmed": true` 放入 `submit_batch(jobs=[...])`。保留原 `confirmation_token`。更改影像、樣品順序、ROI、參數或方法版本須重新準備。此雜湊用來檢查一致性，無法證明是由哪位人員核准。
5. 用 `get_batch_status` 追蹤。只採用成功工作且 Fiji 比對通過的資料。`rerun_workflow(batch_id=...)` 讀取留存快照與版本，檢查完整性並另建輸出。之前的批次不需覆蓋。自訂程式重跑需再次確認。

亮帶的淨訊號為帶區像素總和減去等面積背景總和，暗帶相反，並依反轉 LUT 校正方向。比值為 target 淨訊號除以內參淨訊號。Fold 為該道比值除以參考道比值。任一相關 ROI 出現 0、位深上限或淨值非正時，標示 QC 並省略該道比值。參考道無效則不輸出 fold。這些旗標採保守判定，無法單獨判定曝光是否在線性範圍，也不能證明抗體特異性。請先驗證曝光、負載量、樣品配對及背景合理性。

### 結果與再現性

- `output/workflows/batches/<batch_id>/` 包含整批 manifest 和每筆獨立目錄。保存時間、輸入檔名與 SHA-256、輸入快照、方法版本、執行環境版本、參數、ROI 與狀態。保留快照需要額外磁碟空間。
- WB 輸出含 `results.csv`、`results.xlsx`、`western-result.json`、ImageJ ROI ZIP、疊圖、實際執行的 IJM、`fiji-results.csv` 和 `fiji-comparison.json`。以 Python 與 Fiji 分別計算淨訊號、比值和 fold，比對相對與絕對容差均為 `1e-6`。不一致會標記失敗並保留診斷。
- `output/workflows/methods` 保存自訂方法版本。`output/history` 記錄 MCP 匯入、選定的 ROI 與疊圖操作、獲准的直接腳本和參數等。請勿在程式碼或引數中放入密碼。手動操作 Fiji 或任意外部程式不會完整錄製。正式研究請用版本化方法並保留輸入、輸出和環境紀錄。

### 新增其他分析

執行自訂腳本前，請先審閱程式碼與風險，並用 `-EnableCustomScripts` 啟用。內建 Western blot 流程不需要開啟此選項。

例如要分析螢光影像，先在代表性影像上驗證背景扣除、物件分割、校正尺度及品質條件，再建立新方法。`validate_method` 檢查基本欄位，不保證語法、安全性或科學正確性。`create_method` 建立第 1 版，`version_method` 需提供前一版號與變更理由。以下為可在測試影像上檢查匯入和回傳的 IJM 範例。

```javascript
open(fijiMcpTarget);
getRawStatistics(n, meanValue, minValue, maxValue);
close();
return d2s(meanValue, 6);
```

方法會收到 `fijiMcpTarget`、`fijiMcpControl`、`fijiMcpOutput` 和 `fijiMcpParameters`。後者為 JSON 字串。`getArgument()` 含完整輸入、輸出和參數。批次工作指定 `method_id`、`version`、`image_id`、`parameters` 與 `confirmed`。請將新檔寫到 `fijiMcpOutput`。方法庫目前以 IJM 為主，其他腳本語言透過 `run_script` 使用，需專用 Fiji 已安裝對應引擎。

## 安全與資料邊界

- MCP 使用 stdio。專用 JVM 只監聽 `127.0.0.1` 動態連接埠，每個工作階段重新產生 256 位元密鑰。WebSocket 要求 Bearer、核對 Host、拒絕帶 Origin 的請求、只接受一個已驗證用戶端，訊息限制 256 KiB。無須開放防火牆或手動設定固定 token。
- 標準工具以相對路徑和本次匯入的 ID 存取影像，操作副本，輸出採新目錄。正常退出會停止專用 JVM、關閉通訊並清除縮圖、候選預覽與暫存副本。異常終止後，後續啟動只清理具有效標記、已超過 24 小時且可確認原程序已結束的舊目錄。
- **同一 Windows 帳號執行任意腳本仍有該帳號的檔案與網路權限。** 自訂指令須設 `confirmed=true`，偵測到部分敏感操作還需 `confirm_sensitive_operations=true`。這些旗標及文字檢查只是操作提醒，無法阻止惡意程式繞過限制。只執行審閱過的程式碼，保留離線或具版本的備份。無法中止的腳本請結束專用工作階段。
- 本機連線範圍只涵蓋 MCP 與 Fiji。若搭配雲端模型，送回用戶端的縮圖、結果、參數或紀錄可能傳至服務端。敏感資料先去識別化並依研究單位規範使用。若要求資料完全不出機，需使用符合要求的本機模型、用戶端與網路管制。

## 驗收與維護

安裝器在註冊前執行 `tests/acceptance_research.py`，以合成 8 位元影像檢查驗證、ROI、兩筆工作、重跑、品質控制、原圖完整性及工作階段清理。`scripts/configure_codex.py` 再使用實際要註冊的啟動命令呼叫 `fiji_status` 和 `list_methods`，檢查連接埠與暫存資料夾已釋放。成功寫入後重新讀取設定核對。

**JavaScript 啟動檢查**　若看到 `JavaScript engine not found` 或 `JavaScriptScriptLanguage` 外掛錯誤，請關閉專用工作階段，用新版安裝器升級原環境。`[fiji-mcp] WebSocket listening` 是正常的本機連線訊息，仍會開啟 Log 視窗。

**Java 關閉修正**　部分 Windows Conda 環境的 `Library\bin\java.exe` 會另外啟動 JVM。只等候外層程序結束，可能留下仍在監聽的橋接器及鎖住的 `flatlaf*.dll`。安裝器及 Python 啟動器會找到含 `bin\server\jvm.dll` 的實際 JDK，優先使用 `Library\lib\jvm\bin\java.exe`。舊的 `FIJI_MCP_JAVA_HOME` 指向 `Library` 時也會解析到該 JDK。關閉時只處理這個工作階段啟動的 JVM，遇到短暫的 Windows 檔案鎖會有限度重試，持續失敗仍會報錯。請勿一次終止電腦上所有 Java 程序。

本版在 Windows 隔離環境使用 Python 3.12、OpenJDK 21、Fiji 2.16.0 / ImageJ 1.54p 與隨附 JAR 驗證。合成 TIFF 涵蓋 `u8`、`u16`、`u16-white`，預期比值 0.5、1、1.5，fold 為 1、2、3。測試使用本機可用套件和 Fiji 副本。全新電腦首次從網路取得全部依賴及 Maven 線上建置仍待驗證。合成影像通過不代表真實研究樣本已完成方法學驗證。

在解壓目錄執行下列指令可重跑本機測試。自訂或僅安裝未註冊的環境請把 `$root` 設為實際資料路徑。

```powershell
$root = (Get-Content -LiteralPath "$env:LOCALAPPDATA\FijiResearchMCP\location.txt" -Raw -Encoding UTF8).Trim()
$cfg = Get-Content -LiteralPath (Join-Path $root 'install.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$env:FIJI_HOME = $cfg.fiji_home
$env:FIJI_MCP_JAVA_HOME = $cfg.java_home
& $cfg.python_exe -I -B -X utf8 -m unittest discover -s tests/unit
foreach ($fixture in 'u8','u16','u16-white') {
    & $cfg.python_exe -I -B -X utf8 tests/acceptance_research.py --fixture $fixture
    if ($LASTEXITCODE) { throw "Acceptance failed ($fixture)" }
}
```

要從 `fiji-plugin` 的 Java 原始碼重建橋接器，使用 `.\Install-FijiMCP.cmd -Build`，另需連線至 Maven 及 SciJava 套件站。日常安裝採用隨附 JAR。測試在本機執行。若版本或 Java 關閉異常，請保留第一則錯誤和 `Direct JVM` 那一行，分享前遮去個人路徑及敏感資料。若工具未出現，先確認已在同一使用者的新工作階段載入正確的 Codex 設定。

## 專案來源

本專案衍生自 [SteffenPL/fiji-mcp](https://github.com/SteffenPL/fiji-mcp)，沿用 [MIT 授權](LICENSE)。舊版的固定連接埠、手動 Start Bridge 與 `--save-trace` 不適用。先前的上游文件、範例與開發紀錄集中於 [archive/upstream](https://github.com/PeetaW/fiji-mcp/tree/main/archive/upstream)，現行應用程式只使用 `src`、`fiji-plugin`、`scripts` 及 `tests` 內的對應檔案。
