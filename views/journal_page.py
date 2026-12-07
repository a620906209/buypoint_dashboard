"""決策日誌：每次「今日判斷」的快照、紀律檢查（建議 vs 實際買進）、備註"""
import json

import altair as alt
import pandas as pd
import streamlit as st

import services

st.title("決策日誌")
st.caption("每次開「今日判斷」都會自動記錄（資料存在 data/journal.db）。判定沒變時只更新同一筆，"
           "判定、指標日期、已投入比例或規則設定有變才新增。用途：檢查有沒有照規則做，並留下不會被事後修正的實盤紀錄。")

c1, _ = st.columns([1, 3])
window = c1.number_input("執行寬限天數", min_value=1, max_value=30, value=7,
                         help="建議可買後幾天內有買進，算「已執行」；買進前幾天內沒有建議，算「規則外買進」")
J = services.load_journal(int(window))
rows = J["rows"]
if not rows:
    st.info("還沒有紀錄。開一次「今日判斷」就會寫入第一筆。")
    st.stop()

eps, outside = J["episodes"], J["outside"]
done = sum(e["result"] == "已執行" for e in eps)
miss = sum(e["result"] == "未執行" for e in eps)
m1, m2, m3, m4 = st.columns(4)
m1.metric("快照筆數", len(rows), help="累計查詢 %d 次" % sum(r["check_count"] for r in rows), border=True)
m2.metric("建議可買（段）", len(eps), border=True)
m3.metric("執行率", "%.0f%%" % (done / (done + miss) * 100) if done + miss else "—",
          help="已執行 %d、未執行 %d（不含進行中）" % (done, miss), border=True)
m4.metric("規則外買進", len(outside), border=True)

# ---------------------------------------------------------------- 走勢：目標 vs 已投入
df = pd.DataFrame([{"時間": r["first_seen"], "目標累計 %": r["target_pct"], "已投入 %": r["invested_pct"],
                    "命中": r["hits"]} for r in rows])
df["時間"] = pd.to_datetime(df["時間"])
long = df.melt("時間", ["目標累計 %", "已投入 %"], var_name="項目", value_name="%")
st.altair_chart(alt.Chart(long).mark_line(interpolate="step-after", point=True).encode(
    x=alt.X("時間:T", title=None), y=alt.Y("%:Q", scale=alt.Scale(domain=[0, 100])),
    color=alt.Color("項目:N", legend=alt.Legend(orient="bottom", title=None)),
    tooltip=[alt.Tooltip("時間:T", format="%Y-%m-%d %H:%M"), "項目:N", "%:Q"]).properties(height=220),
    width="stretch")

t_check, t_log, t_detail = st.tabs(["✅ 紀律檢查", "📓 快照與備註", "🔍 快照細節"])

with t_check:
    st.markdown("**建議可買的區段**（連續建議可買的快照併成一段）")
    if eps:
        st.dataframe(pd.DataFrame([{"開始": e["start"], "結束": e["end"], "建議": e["advice"],
                                    "建議批量 %": e["buy_pct"], "結果": e["result"], "實際買進": e["bought"] or "—"}
                                   for e in reversed(eps)]), hide_index=True, width="stretch")
    else:
        st.info("日誌期間內工具沒有建議過買進。")
    st.markdown("**規則外買進**（買進日前 %d 天內，工具沒有建議可買）" % window)
    if outside:
        st.dataframe(pd.DataFrame([{"日期": o["date"], "投入比例 %": o["pct"], "備註": o["note"]} for o in outside]),
                     hide_index=True, width="stretch")
        st.caption("不一定是錯：可能是定期定額底倉或刻意的判斷。建議在快照備註寫下理由。")
    else:
        st.caption("沒有。")
    st.caption("日誌開始前的買進不列入比對。")
    st.markdown("**每筆買進當時的政策狀態**")
    pc = J.get("policy_ctx") or []
    if pc:
        st.dataframe(pd.DataFrame([{"日期": x["date"], "投入比例 %": x["pct"], "國安基金": x["nsf"] or "未護盤",
                                    "限空令": "生效中" if x["short"] else "—", "備註": x["note"]} for x in reversed(pc)]),
                     hide_index=True, width="stretch")
        n_on = sum(1 for x in pc if x["nsf"])
        st.caption("%d 筆買進中有 %d 筆在國安基金護盤期間。累積幾次之後，可以比較護盤期間與其他時候買進的成本。"
                   % (len(pc), n_on))
    else:
        st.caption("還沒有買進紀錄。")

with t_log:
    st.caption("「備註」可以直接編輯，寫下當時為什麼買或不買，按儲存。")
    show = pd.DataFrame([{
        "id": r["id"], "第一次看到": r["first_seen"], "最後看到": r["last_seen"], "次數": r["check_count"],
        "命中": "%d/%d" % (r["hits"], r["n_ind"]), "目標 %": r["target_pct"], "已投入 %": r["invested_pct"],
        "建議可買": bool(r["buy_now"]), "慢速型": bool(r["slow"]), "下跌類型": r["drop_type"],
        "建議": r["advice"], "規則版本": r["settings_hash"], "備註": r["user_note"]} for r in reversed(rows)])
    edited = st.data_editor(show, hide_index=True, width="stretch", disabled=[c for c in show.columns if c != "備註"],
                            column_config={"id": None, "目標 %": st.column_config.NumberColumn(format="%.0f"),
                                           "已投入 %": st.column_config.NumberColumn(format="%.0f")})
    b1, b2 = st.columns([1, 5])
    if b1.button("儲存備註", type="primary", icon="💾"):
        old = {r["id"]: r["user_note"] for r in rows}
        changed = {int(i): n for i, n in zip(edited["id"], edited["備註"]) if (n or "") != old.get(int(i), "")}
        if changed:
            services.save_journal_notes(changed)
            st.success("已儲存 %d 筆備註。" % len(changed))
            st.rerun()
        else:
            st.info("沒有變更。")
    b2.download_button("匯出 CSV", show.drop(columns=["id"]).to_csv(index=False).encode("utf-8-sig"),
                       file_name="decision_journal.csv", icon="⬇️")

with t_detail:
    labels = {r["id"]: "%s｜命中 %d/%d｜%s" % (r["first_seen"], r["hits"], r["n_ind"], r["advice"][:30])
              for r in reversed(rows)}
    pick = st.selectbox("選擇快照", list(labels), format_func=labels.get)
    r = next(x for x in rows if x["id"] == pick)
    st.markdown("**建議**：%s" % r["advice"])
    st.caption("第一次看到 %s，最後看到 %s，共 %d 次；規則版本 %s" % (r["first_seen"], r["last_seen"],
                                                              r["check_count"], r["settings_hash"]))
    st.markdown("**判斷指標（當時看到的最新一筆）**")
    st.dataframe(pd.DataFrame([{"指標": x["label"], "日期": x["date"] or "—",
                                "數值": "—" if x["value"] is None else "{:.2f}".format(x["value"]),
                                "狀態": x["status"] or "—", "備註": x["error"] or x["note"]}
                               for x in r["indicators"].values()]), hide_index=True, width="stretch")
    st.markdown("**參考指標**")
    def _txt(v, fmt="{:.2f}"):
        """同一欄可能混有數字（距高點 %）與文字（Put/Call、融資的備註）；Arrow 要求單一型別，統一轉成文字。"""
        if v is None or v == "":
            return "—"
        return fmt.format(v) if isinstance(v, (int, float)) else str(v)

    st.dataframe(pd.DataFrame([{"指標": x["label"], "日期": x["date"] or "—", "數值": _txt(x["value"], "{:,.2f}"),
                                "日變動 %": _txt(x["chg"], "{:+.2f}%"), "距高點/備註": _txt(x["extra"], "{:.2f}%"),
                                "200 日均線乖離 %": _txt(x["ma"], "{:+.2f}%")}
                               for x in r["reference"].values()]), hide_index=True, width="stretch")
    with st.expander("當時的規則設定"):
        st.code(json.dumps(r["settings"], ensure_ascii=False, indent=2), language="json")
