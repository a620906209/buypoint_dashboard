"""組合規則回測：規則多常出手、要等多久、與單筆 / 定期定額比較"""
import pandas as pd
import streamlit as st

import ui_cache as C

st.title("組合規則回測")
st.caption("用與「今日判斷」相同的規則回測歷史。樣本期間重疊、樣本少，僅供決定規則參考，非投資建議。")

with st.container(border=True):
    c1, c2 = st.columns([1, 3], vertical_alignment="bottom")
    cash = c1.number_input("等待中現金年化報酬（%）", min_value=0.0, max_value=10.0, value=0.0, step=0.5,
                           help="資金放定存或貨幣基金時可填 1.5 左右；對等待型策略比較公平。")
    run = c2.button("執行回測", type="primary", icon="▶️")

if run or st.session_state.get("combo_ran"):
    st.session_state["combo_ran"] = True
    with st.spinner("計算中…（約 1–2 分鐘，同一個參數結果快取 6 小時）"):
        try:
            res = C.combo(round(cash / 100.0, 4))
        except Exception as e:  # noqa: BLE001
            st.error("回測失敗：%s: %s" % (type(e).__name__, e))
            st.stop()
    for n in res["notes"]:
        st.caption(n)
    tabs = st.tabs([name for name, _ in res["samples"]])
    for tab, (name, secs) in zip(tabs, res["samples"]):
        with tab:
            for sec in secs:
                st.subheader(sec["title"].split("｜", 1)[-1])
                for p in sec["paras"]:
                    if p:
                        st.caption(p)
                for hdr, rows in sec["tables"]:
                    df = pd.DataFrame([[str(c) for c in r] for r in rows], columns=hdr)
                    st.dataframe(df, hide_index=True, width="stretch")
