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
