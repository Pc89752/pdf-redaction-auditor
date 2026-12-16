import io
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import db

st.set_page_config(page_title="PDF 遮蔽不良人工複核系統", layout="wide")
st.title("PDF 遮蔽不良人工複核與報告系統")

db.init_db()
stats = db.get_stats()

# --- Top KPI Metrics ---
c1, c2, c3, c4, c5, c6 = st.columns(6)
c1.metric("已掃描 PDF", stats.get("clean", 0) + stats.get("flagged", 0))
c2.metric("疑似遮蔽不良", stats.get("flagged", 0))
c3.metric("待人工複核", stats.get("review_pending", 0))
c4.metric("高風險外洩", stats.get("review_high_risk", 0))
c5.metric("一般確認外洩", stats.get("review_confirmed", 0))
c6.metric("錯誤 / 逾時", stats.get("error", 0) + stats.get("timeout", 0))

st.divider()

STATUS_LABELS = {
    "pending": "待複核",
    "high_risk": "高風險外洩",
    "confirmed": "一般確認外洩",
    "false_positive": "誤報",
}

# --- Sidebar Controls & Excel Export ---
with st.sidebar:
    st.header("篩選與匯出")
    filter_map = {
        "待複核 (pending)": "pending",
        "高風險外洩 (high_risk)": "high_risk",
        "一般確認外洩 (confirmed)": "confirmed",
        "誤報 (false_positive)": "false_positive",
        "全部疑似檔案": "all",
    }
    selected_label = st.selectbox("顯示狀態", list(filter_map.keys()))
    review_filter = filter_map[selected_label]

    if st.button("重新整理數據"):
        st.rerun()

    st.divider()
    st.subheader("產出 Excel 報告")
    if st.button("產生最新報告"):
        all_rows = db.get_all_records()
        flagged_rows = []
        error_rows = []
        for r in all_rows:
            if r["status"] == "flagged":
                findings = json.loads(r["findings_json"]) if r["findings_json"] else []
                pages_str = ", ".join(str(f["page"]) for f in findings)
                sample_text = " | ".join(
                    f"P.{f['page']}: {f['text'][:120]}" for f in findings if f.get("text")
                )
                flagged_rows.append(
                    {
                        "ID": r["id"],
                        "複核結果": STATUS_LABELS.get(r["review_status"], r["review_status"]),
                        "複核備註": r["review_note"],
                        "檔名": r["filename"],
                        "問題頁碼": pages_str,
                        "解析出之底層文字(節錄)": sample_text,
                        "來源網址": r["url"],
                        "檔案MD5": r["file_hash"],
                        "掃描時間": r["scanned_at"],
                    }
                )
            elif r["status"] in ("error", "timeout"):
                error_rows.append(
                    {
                        "ID": r["id"],
                        "狀態": r["status"],
                        "檔名": r["filename"],
                        "錯誤訊息": r["error_msg"],
                        "來源網址": r["url"],
                        "掃描時間": r["scanned_at"],
                    }
                )

        summary_df = pd.DataFrame(
            [
                {"項目": "已爬網頁數", "數量": stats.get("visited_urls", 0)},
                {"項目": "正常 PDF 數", "數量": stats.get("clean", 0)},
                {"項目": "疑似遮蔽不良總數", "數量": stats.get("flagged", 0)},
                {"項目": "高風險外洩（機密/個資）", "數量": stats.get("review_high_risk", 0)},
                {"項目": "一般確認外洩", "數量": stats.get("review_confirmed", 0)},
                {"項目": "人工判定誤報", "數量": stats.get("review_false_positive", 0)},
                {"項目": "尚未複核", "數量": stats.get("review_pending", 0)},
                {"項目": "掃描錯誤/逾時", "數量": stats.get("error", 0) + stats.get("timeout", 0)},
            ]
        )

        high_risk_rows = [r for r in flagged_rows if r["複核結果"] == "高風險外洩"]

        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            summary_df.to_excel(writer, sheet_name="總覽", index=False)
            pd.DataFrame(high_risk_rows).to_excel(writer, sheet_name="高風險外洩清單", index=False)
            pd.DataFrame(flagged_rows).to_excel(writer, sheet_name="疑似遮蔽不良清單", index=False)
            pd.DataFrame(error_rows).to_excel(writer, sheet_name="錯誤與逾時清單", index=False)
        buf.seek(0)

        ts = datetime.now().strftime("%Y%m%d_%H%M")
        st.download_button(
            label="下載 Excel 報告 (.xlsx)",
            data=buf,
            file_name=f"PDF遮蔽檢測報告_{ts}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

# --- Main Review Queue ---
records = db.get_flagged_records(review_filter)

if not records:
    st.info("目前此篩選條件下沒有需要複核的檔案。")
    st.stop()

st.write(f"共 **{len(records)}** 筆符合條件（每次顯示 1 筆以加速複核）：")

idx = st.number_input(
    "跳至第幾筆", min_value=1, max_value=len(records), value=1, step=1
)
rec = records[idx - 1]
findings = json.loads(rec["findings_json"]) if rec["findings_json"] else []

st.subheader(f"[{rec['id']}] {rec['filename']}")
st.caption(f"來源網址：{rec['url']}  |  目前狀態：`{rec['review_status']}`  |  掃描時間：{rec['scanned_at']}")

# Review action bar
note = st.text_input("複核備註（選填）", value=rec.get("review_note") or "", key=f"note_{rec['id']}")
b1, b2, b3, b4 = st.columns([1.2, 1.2, 1.2, 1.4])
with b1:
    if st.button("🚨 高風險外洩（機密/個資）", type="primary", use_container_width=True):
        db.update_review(rec["id"], "high_risk", note)
        st.rerun()
with b2:
    if st.button("⚠️ 一般確認外洩", use_container_width=True):
        db.update_review(rec["id"], "confirmed", note)
        st.rerun()
with b3:
    if st.button("❌ 誤報（正常文件）", use_container_width=True):
        db.update_review(rec["id"], "false_positive", note)
        st.rerun()

if rec.get("saved_pdf_path") and Path(rec["saved_pdf_path"]).exists():
    with b4:
        st.download_button(
            label="下載原始 PDF 檢查",
            data=Path(rec["saved_pdf_path"]).read_bytes(),
            file_name=rec["filename"] or "flagged.pdf",
            mime="application/pdf",
        )

st.divider()

# Show each flagged page side-by-side
for f in findings:
    st.markdown(f"#### 第 {f['page']} 頁（偵測到 {f.get('count', 1)} 處疑似黑框蓋字）")
    col_img, col_txt = st.columns([3, 2])
    with col_img:
        img_path = f.get("screenshot", "")
        if img_path and Path(img_path).exists():
            st.image(img_path, use_container_width=True)
        else:
            st.warning("無預覽截圖（請直接下載原始 PDF 檢視）。")
    with col_txt:
        st.markdown("**程式解析出的底層文字：**")
        st.code(f.get("text") or "(空白)", language="text")
