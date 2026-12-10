# Fiji Research MCP

讓支援本機 stdio 的 MCP 用戶端在 Windows 啟動專用 Fiji，檢視與量測影像、編修 ROI、執行受信任腳本，並將確認過的方法用於多張影像。第一個內建分析方法是 **Western blot 配對定量**。你也能建立新的 ImageJ 巨集方法，保留版本，逐批重跑。

本專案衍生自 [SteffenPL/fiji-mcp](https://github.com/SteffenPL/fiji-mcp)，沿用 [MIT 授權](LICENSE)。本分支已更換啟動方式、連線驗證、檔案介面及分析流程。舊的固定連接埠、手動 Start Bridge 與 `--save-trace` 設定不適用。

## 在 Windows 安裝

使用一般 Windows 帳號與現有 Miniconda。每台電腦各裝一份。預設需要 D 槽、可互動的桌面，以及安裝期間可連到 conda-forge、PyPI、Fiji 下載站。可指定現有 Fiji 來源以省去 Fiji 下載。無須 Git、Docker、VM、額外帳號或全域安裝 Java、Python、Maven。

1. [下載 main 原始碼 ZIP](https://github.com/PeetaW/fiji-mcp/archive/refs/heads/main.zip)，完整解壓至短路徑，例如 `D:\Tools\fiji-mcp-main`。勿把原始碼解壓到下方資料或環境目錄。
2. 雙擊 `Install-FijiMCP.cmd`。要讓本機 Codex 載入工具就選 **Y**。此入口使用隨附的研究版 JAR，先驗證 SHA-256。安裝時會開啟測試用 Fiji，請等它自行結束。
3. 確認看到 `PASS: stdio acceptance`、工具清單測試和成功註冊或既有設定相同的訊息。重新啟動支援本機 MCP 的 Codex 並新開對話。若選 **N**，可用安裝產生的 `codex-fiji-mcp.toml` 自行設定。一般雲端對話不會自動連上本機。
4. 第一次只要求「使用 fiji-research 呼叫 fiji_status 和 list_methods，列出版本和可用方法」。應看到 `protocol_version = research-1` 與 `western-blot`。需要影像時再把選定的檔案放入 `input`。

### 目錄與選項

| 項目 | 預設路徑或用途 |
| --- | --- |
| 安裝資料 | `D:\Fiji-MCP`，含安裝紀錄、設定片段和下載快取 |
| 專用環境 | `D:\miniconda env\fiji_mcp_env`，指定 Python 3.12、OpenJDK 21、Maven 3.9 |
| 專用 Fiji | 環境內的 `opt\Fiji.app`，安裝器只更新此副本中的橋接外掛 |
| 匯入 | `D:\Fiji-MCP\input`，以相對路徑指定檔案 |
| 研究紀錄 | `D:\Fiji-MCP\output`，保留方法、輸入快照、分析資料與執行紀錄 |
| 暫存 | `D:\Fiji-MCP\.session-scratch` 內每個工作階段各有資料夾，正常結束時清除 |

若 Miniconda 不在 `%USERPROFILE%\miniconda3`，請指定 `-CondaExe`。在解壓目錄的 PowerShell 執行以下命令，先檢視計畫或改用可信任的現有 Fiji 作為複製來源。

```powershell
.\Install-FijiMCP.cmd -Plan -RegisterCodex -SkipBuild
.\Install-FijiMCP.cmd -RegisterCodex -SkipBuild -FijiSource 'D:\Fiji imagej\Fiji.app'
```

另一台電腦沒有 D 槽時，可以改用下列方式。程式來源、資料、環境與 Miniconda base 必須分開。

```powershell
.\Install-FijiMCP.cmd -RegisterCodex -SkipBuild -InstallRoot "$env:LOCALAPPDATA\Fiji-Research" -CondaPrefix "$env:LOCALAPPDATA\Fiji-Research-Env" -CondaExe "$env:USERPROFILE\miniconda3\Scripts\conda.exe"
```

- 明確傳入命令列參數時，加上 `-SkipBuild` 才會使用隨附 JAR。省略此參數會在專用環境用 Maven 從原始碼編譯，另需 Maven 站台連線。未指定 `-FijiSource` 時，下載 [Fiji portable no-Java](https://downloads.imagej.net/fiji/latest/) 並核對官方 SHA-256。來源目錄中既有的 Java 不會複製到新環境。
- 雙擊安裝預設允許自訂腳本，執行仍須確認。若只使用內建流程，執行 `.\Install-FijiMCP.cmd -RegisterCodex -SkipBuild -DisableCustomScripts`。安裝驗收會在臨時測試程序中執行隨附的合成測試巨集。
- 如已有不相關環境或不同內容的同名 Codex 項目，安裝器會停止或拒絕覆蓋。註冊使用 `CODEX_HOME` 或使用者的 `.codex`，若既有 `config.toml` 需要變更則先備份。已成功安裝後重跑會沿用專案配對和專用 Fiji，請先關閉該專案的工作階段。
- 所有用戶端設定都應取自安裝產生的檔案。不要將機器的設定、密鑰或實驗資料推上 GitHub。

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

`tests/acceptance_research.py` 會產生合成影像、透過真的 MCP stdio 啟動專用 Fiji，檢查驗證失敗、越界、雙圖預覽、ROI、方法版本、自訂腳本開關、兩筆 WB 工作與重跑、輸出格式、原檔與既有成果不變、連接埠關閉和清理。預期三道比值為 0.5、1、1.5，fold 為 1、2、3。另一筆故意用零訊號內參，應抑制該道比值。

Windows 本機驗收涵蓋 8 位元、16 位元以及 WhiteIsZero 16 位元合成 TIFF。已在 Windows 暫存測試環境以 Fiji 2.16.0 / ImageJ 1.54p、JDK 8、Python 3.13 的 MCP 與 Python 3.12 的數值運算通過合成驗收。這是離線分開驗證的組合。新安裝的單一 Python 3.12 / OpenJDK 21 環境會在安裝當下重新跑驗收。尚未以真實研究樣本完成方法學驗證。

```powershell
# 在已安裝專用環境的電腦，於解壓的原始碼目錄執行
$cfg = Get-Content 'D:\Fiji-MCP\install.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$env:FIJI_HOME = $cfg.fiji_home
$env:FIJI_MCP_JAVA_HOME = $cfg.java_home
& $cfg.conda_exe run --no-capture-output --prefix $cfg.conda_prefix $cfg.python_exe -I -m unittest discover -s tests/unit
& $cfg.conda_exe run --no-capture-output --prefix $cfg.conda_prefix $cfg.python_exe -I tests/acceptance_research.py
# 額外驗證兩種 16 位元 TIFF
& $cfg.conda_exe run --no-capture-output --prefix $cfg.conda_prefix $cfg.python_exe -I tests/acceptance_research.py --fixture u16
& $cfg.conda_exe run --no-capture-output --prefix $cfg.conda_prefix $cfg.python_exe -I tests/acceptance_research.py --fixture u16-white
```

Java 原始碼在 `fiji-plugin`，握手測試在 `BridgeHandshakeSmoke.java`。隨附 JAR 使用 Java 8 編譯本分支程式，沿用上游 JAR 已重新封裝的 Java-WebSocket 依賴。使用 Maven 重新建置會產生自己的 JAR。測試在本機執行，無需 GitHub Actions。

**故障排除**　若工具清單空白，先確認註冊訊息、用戶端支援本機 stdio 且已重新載入。若 `fiji_status` 失敗，確認在有桌面的 Windows 工作階段，專用 Fiji 的 plugins 中只有一個研究版橋接 JAR。若下載或雜湊檢查失敗，檢查網路並從可信來源重試。若 WB 結果失敗，先看工作目錄 manifest 與比對檔，勿直接引用尚未通過的 CSV。
