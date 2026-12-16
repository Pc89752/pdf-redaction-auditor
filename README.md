# 內網 PDF 遮蔽不良高速掃描與複核工具

針對內網大量靜態網頁 PDF 設計：
- **高速全站爬蟲 + 多核心檢測 (`scanner.py`)**：自動遞迴同網域網頁、支援斷點續傳、自動擷取 `Content-Disposition` 正常檔名、沒問題的 PDF 掃完即丟不佔硬碟。
- **人工複核與報告 (`review_app.py`)**：以 Streamlit 顯示紅框標記截圖與解析出的底層文字，一鍵判定外洩/誤報並匯出 Excel 報告。

## 1. 安裝環境（Windows PowerShell）

```powershell
cd pdf-redaction-auditor
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 2. 先抽樣測試 100 份（強烈建議）

把網址換成你們內網的起始網址，先跑 100 份確認速度與誤報率：

```powershell
python scanner.py --url "http://你的內網網址/" --max-pdfs 100
```

## 3. 正式全站全速掃描

```powershell
python scanner.py --url "http://你的內網網址/" --download-threads 32 --timeout 30
```

- 隨時按 `Ctrl + C` 中斷，下次執行同一行指令會自動**斷點續傳**（跳過已掃描的網址與相同 MD5 的 PDF）。
- 掃描過程中就可以直接開另一個視窗啟動複核介面邊看。

## 4. 啟動人工複核與匯出 Excel 報告

```powershell
streamlit run review_app.py
```

瀏覽器會自動開啟複核介面，複核完點左側「產生最新報告」即可下載 `.xlsx`。

## 5. 內網實作與測試注意事項

### A. 離線環境安裝套件（內網連不到 PyPI 時）
1. 在**有外網、相同 Windows 架構與相同 Python 主版本**（例如同為 Python 3.11 64-bit）的電腦上，先打包所有相依套件：
   ```powershell
   pip download -r requirements.txt -d wheels
   ```
2. 將 `wheels/` 資料夾與專案一起帶進內網電腦，再離線安裝：
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --no-index --find-links=wheels -r requirements.txt
   ```

### B. PowerShell 禁止執行 `Activate.ps1`
若內網電腦鎖住 PowerShell 腳本執行原則，不需要修改系統權限，直接指定虛擬環境內的執行檔即可：
```powershell
.\.venv\Scripts\python.exe scanner.py --url "http://你的內網網址/" --max-pdfs 100
.\.venv\Scripts\streamlit.exe run review_app.py
```

### C. 抽樣測試（`--max-pdfs 100`）必查項目
1. **爬蟲是否正常找到 PDF**：確認沒有陷入無窮迴圈，且網頁連結沒有藏在特殊標籤或腳本中導致漏抓。
2. **中文檔名是否正常**：開啟複核介面確認 `Content-Disposition` 還原出的檔名沒有亂碼。
3. **掃描檔誤報率**：確認做過 OCR 的掃描檔是否有大量誤報（如黑邊或深色底圖壓到透明文字）。
4. **推算總耗時**：依 100 份的實際耗時推算全站所需時間，確認在可用時段內可跑完。

### D. 長時間全速掃描建議
- **關閉 Windows 自動休眠**：在電源設定中將「插電時睡眠」改為**永不**，避免掃到一半斷線。
- **依伺服器負荷調整併發數**：若終端機出現大量逾時或 `http_500`，將 `--download-threads` 調低（例如 `12` 或 `16`）。
- **善用斷點續傳**：時間到直接按 `Ctrl + C` 中斷，下次執行同一行指令會自動接著掃。
- **跨電腦續跑注意**：搬移整個資料夾（含 `output/`）到另一台電腦即可續跑或複核，但**不要讓兩台電腦同時讀寫網路磁碟上的同一個 `output/audit.db`**，以免 SQLite 鎖死。
