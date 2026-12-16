import base64
import html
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


def build_html_report(all_rows: list, stats: dict) -> str:
    """Build a standalone, self-contained HTML visual report for high_risk & confirmed leaks."""
    confirmed_rows = [
        r for r in all_rows
        if r["status"] == "flagged" and r["review_status"] in ("high_risk", "confirmed")
    ]
    # Put high_risk first
    confirmed_rows.sort(key=lambda r: (0 if r["review_status"] == "high_risk" else 1, r["id"]))

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    high_cnt = sum(1 for r in confirmed_rows if r["review_status"] == "high_risk")
    norm_cnt = sum(1 for r in confirmed_rows if r["review_status"] == "confirmed")
    total_scanned = stats.get("clean", 0) + stats.get("flagged", 0)

    cards_html = []
    for idx, r in enumerate(confirmed_rows, start=1):
        is_high = r["review_status"] == "high_risk"
        badge_cls = "badge-high" if is_high else "badge-warn"
        badge_txt = "高風險外洩" if is_high else "一般確認外洩"
        fname = html.escape(r["filename"] or "unknown.pdf")
        src_page = html.escape(r.get("source_page_url") or "（直接起始網址）")
        url = html.escape(r["url"] or "")
        note = html.escape(r["review_note"] or "（無）")
        findings = json.loads(r["findings_json"]) if r["findings_json"] else []

        pages_html = []
        for f in findings:
            page_num = f.get("page", "?")
            cnt = f.get("count", 1)
            extracted = html.escape(f.get("text") or "（空白）")
            img_path = f.get("screenshot", "")
            img_tag = '<div class="no-img">無預覽截圖</div>'
            if img_path and Path(img_path).exists():
                b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
                img_tag = f'<img src="data:image/png;base64,{b64}" alt="第 {page_num} 頁紅框截圖" />'
            pages_html.append(
                f"""
                <div class="page-block">
                  <div class="page-title">第 {page_num} 頁（偵測到 {cnt} 處疑似遮蔽不良）</div>
                  <div class="page-grid">
                    <div class="img-col">{img_tag}</div>
                    <div class="txt-col">
                      <div class="txt-label">程式解析出之底層隱藏文字：</div>
                      <pre>{extracted}</pre>
                    </div>
                  </div>
                </div>
                """
            )

        cards_html.append(
            f"""
            <section class="card {'card-high' if is_high else ''}">
              <div class="card-header">
                <span class="badge {badge_cls}">{badge_txt}</span>
                <h2>#{idx} {fname}</h2>
              </div>
              <div class="meta">
                <div><strong>所屬網頁：</strong>{f'<a href="{src_page}" target="_blank" rel="noopener">{src_page}</a>' if src_page.startswith('http') else src_page}</div>
                <div><strong>PDF 網址：</strong><a href="{url}" target="_blank" rel="noopener">{url}</a></div>
                <div><strong>複核備註：</strong>{note}</div>
              </div>
              {''.join(pages_html)}
            </section>
            """
        )

    body_content = "".join(cards_html) if cards_html else '<p class="empty">目前尚無標記為「高風險外洩」或「一般確認外洩」的檔案。</p>'

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<title>PDF 遮蔽不良視覺化檢測報告</title>
<style>
  body {{ font-family: "Microsoft JhengHei", "Segoe UI", sans-serif; margin: 24px; background: #f5f6f8; color: #222; }}
  h1 {{ margin: 0 0 8px; font-size: 24px; }}
  .subtitle {{ color: #666; margin-bottom: 20px; font-size: 13px; }}
  .kpi-row {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 24px; }}
  .kpi {{ background: #fff; border: 1px solid #ddd; border-radius: 8px; padding: 12px 18px; min-width: 150px; }}
  .kpi .num {{ font-size: 26px; font-weight: 700; }}
  .kpi.high .num {{ color: #c62828; }}
  .kpi.warn .num {{ color: #ef6c00; }}
  .card {{ background: #fff; border: 1px solid #ddd; border-left: 5px solid #ef6c00; border-radius: 8px; padding: 16px 20px; margin-bottom: 20px; page-break-inside: avoid; }}
  .card.card-high {{ border-left-color: #c62828; }}
  .card-header {{ display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }}
  .card-header h2 {{ margin: 0; font-size: 18px; word-break: break-all; }}
  .badge {{ display: inline-block; padding: 3px 10px; border-radius: 999px; color: #fff; font-size: 12px; font-weight: 700; white-space: nowrap; }}
  .badge-high {{ background: #c62828; }}
  .badge-warn {{ background: #ef6c00; }}
  .meta {{ font-size: 13px; color: #444; background: #fafafa; padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; word-break: break-all; }}
  .page-block {{ margin-top: 12px; border-top: 1px dashed #e0e0e0; padding-top: 10px; }}
  .page-title {{ font-weight: 700; margin-bottom: 8px; font-size: 14px; }}
  .page-grid {{ display: grid; grid-template-columns: 3fr 2fr; gap: 16px; align-items: start; }}
  .img-col img {{ width: 100%; border: 1px solid #ccc; border-radius: 4px; }}
  .no-img {{ padding: 24px; background: #eee; text-align: center; color: #666; border-radius: 4px; }}
  .txt-label {{ font-size: 13px; font-weight: 700; margin-bottom: 6px; }}
  pre {{ margin: 0; padding: 10px; background: #1e1e1e; color: #f1f1f1; border-radius: 6px; white-space: pre-wrap; word-break: break-word; font-size: 13px; max-height: 500px; overflow: auto; }}
  .empty {{ background: #fff; padding: 24px; border-radius: 8px; text-align: center; color: #666; }}
  @media print {{
    body {{ background: #fff; margin: 0; }}
    .card {{ box-shadow: none; }}
    pre {{ background: #f4f4f4; color: #111; border: 1px solid #ccc; max-height: none; }}
  }}
</style>
</head>
<body>
  <h1>PDF 遮蔽不良視覺化檢測報告</h1>
  <div class="subtitle">產出時間：{generated_at}（僅收錄人工確認為「高風險外洩」與「一般確認外洩」之檔案）</div>
  <div class="kpi-row">
    <div class="kpi high"><div>高風險外洩</div><div class="num">{high_cnt}</div></div>
    <div class="kpi warn"><div>一般確認外洩</div><div class="num">{norm_cnt}</div></div>
    <div class="kpi"><div>已掃描 PDF 總數</div><div class="num">{total_scanned}</div></div>
  </div>
  {body_content}
</body>
</html>
"""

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
                        "所屬網頁": r.get("source_page_url") or "",
                        "PDF 網址": r["url"],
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
                        "所屬網頁": r.get("source_page_url") or "",
                        "PDF 網址": r["url"],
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

    st.divider()
    st.subheader("產出視覺化 HTML 報告")
    st.caption("內嵌紅框截圖與外洩文字，單一檔案可直接用瀏覽器開啟或列印成 PDF。")
    if st.button("產生 HTML 視覺報告"):
        all_rows = db.get_all_records()
        html_str = build_html_report(all_rows, stats)
        ts = datetime.now().strftime("%Y%m%d_%H%M")
        st.download_button(
            label="下載 HTML 視覺報告 (.html)",
            data=html_str.encode("utf-8"),
            file_name=f"PDF遮蔽視覺報告_{ts}.html",
            mime="text/html",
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
src_page_disp = rec.get("source_page_url") or "（無）"
st.caption(f"所屬網頁：{src_page_disp}  |  PDF 網址：{rec['url']}  |  目前狀態：`{rec['review_status']}`  |  掃描時間：{rec['scanned_at']}")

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
