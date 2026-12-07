"""買進紀錄：直接在表格裡新增 / 修改 / 刪除，按儲存寫回 data/purchases.csv"""
import pandas as pd
import streamlit as st

import services
import ui_cache as C

st.title("買進紀錄")
st.caption("每次買進後記一筆。投入比例可寫 `33.3` 或 `1/3`；選取列後按鍵盤 Delete 可刪除。")

summary = services.ledger_summary()
a, b, c = st.columns(3)
a.metric("已投入", "%.1f%%" % summary["invested_pct"], border=True)
b.metric("上次買進", summary["last_buy"] or "—", border=True)
c.metric("距上次買進", "%d 天" % summary["days_since"] if summary["days_since"] is not None else "—",
         help="批次間隔至少 %d 天" % summary["min_gap_days"], border=True)

df = pd.DataFrame(services.read_ledger_rows(), columns=services.LEDGER_COLS)
df["日期"] = pd.to_datetime(df["日期"], errors="coerce").dt.date
edited = st.data_editor(
    df, num_rows="dynamic", hide_index=True, width="stretch", key="ledger_editor_%d" % st.session_state.get("ledger_ver", 0),
    column_config={
        "日期": st.column_config.DateColumn("日期", format="YYYY-MM-DD", required=True),
        "投入比例%": st.column_config.TextColumn("投入比例%", help="例如 33.3 或 1/3", required=True),
        "備註": st.column_config.TextColumn("備註"),
    })

if st.button("儲存", type="primary", icon="💾"):
    recs = []
    for r in edited.to_dict("records"):
        d, p, note = r.get("日期"), r.get("投入比例%"), r.get("備註")
        if (d is None or pd.isna(d)) and not (p or "").strip():
            continue  # 空白列
        if d is None or pd.isna(d):
            d_str = ""
        else:
            d_str = d.isoformat()[:10] if hasattr(d, "isoformat") else str(d)
        recs.append({"日期": d_str,
                     "投入比例%": (p or "").strip(), "備註": "" if note is None or pd.isna(note) else note})
    errs = services.save_ledger(recs)
    if errs:
        st.error("未儲存：\n\n" + "\n".join("- " + e for e in errs))
    else:
        C.clear_live()  # 今日判斷的部位要重算
        st.session_state["ledger_saved"] = len(recs)
        # 編輯器會保留「相對原資料的修改」，資料寫回後要換新 key，否則新增的列會重複套用
        st.session_state["ledger_ver"] = st.session_state.get("ledger_ver", 0) + 1
        st.rerun()

if "ledger_saved" in st.session_state:
    st.success("已儲存 %d 筆" % st.session_state.pop("ledger_saved"), icon="✅")

st.caption("檔案位置：%s" % services.ledger_path())
