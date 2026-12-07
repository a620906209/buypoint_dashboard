"""回檔事件研究：0050（含息 / 價格）與加權指數（同期 / 全期）"""
import streamlit as st

import ui_cache as C

st.title("回檔事件研究")
st.caption("歷史上回檔跨過 15% / 20% / 30% 之後，持有 20–250 個交易日的報酬與再下跌幅度。"
           "用來決定門檻，只在調整規則時需要看。樣本少、僅供參考，非投資建議。")

if st.button("執行回測", type="primary", icon="▶️") or st.session_state.get("dd_ran"):
    st.session_state["dd_ran"] = True
    with st.spinner("下載完整歷史並計算中…（約 10–30 秒，結果快取 6 小時）"):
        try:
            results = C.dd_backtest()
        except Exception as e:  # noqa: BLE001
            st.error("回測失敗：%s: %s" % (type(e).__name__, e))
            st.stop()
    st.info("看門檻時以「0050｜含息」為主，「加權指數｜與 0050 同期」對照；"
            "「加權指數｜全期」含 2000、2008 年，用來看最壞情況。", icon="💡")
    tabs = st.tabs([label for label, _, _ in results])
    for tab, (label, md, err) in zip(tabs, results):
        with tab:
            if err:
                st.error("資料取得失敗：%s" % err)
            else:
                st.markdown(md)
