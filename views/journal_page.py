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

t_check, t_log, t_detail, t_shadow = st.tabs(["✅ 紀律檢查", "📓 快照與備註", "🔍 快照細節", "🧪 影子規則"])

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

with t_shadow:
    st.caption("過熱 / 減碼規則的「影子運行」：只記錄會不會觸發，不給建議、不影響今日判斷。"
               "連續觸發的日子併成一段，每段只取第一天當樣本，再和「所有日子」比較之後的 0050 含息報酬。"
               "觸發後的報酬若沒有明顯低於全部平均，代表這條規則沒有判斷力。")
    def _p(x):
        return "—" if x is None else "%+.1f%%" % x

    import shadow
    try:
        S = services.load_shadow()
        ALL = sorted((services.load_shadow(r["rule_id"], r["version"]) for r in S["rules"]),
                     key=lambda x: (shadow.rule_order(x["rule_id"]), x["version"]))
    except Exception as e:  # noqa: BLE001
        st.error(services._err(e, "影子規則頁"))
        S, ALL = None, []
    if S and S["n_days"]:
        st.markdown("**各規則比較**（觸發後 0050 的含息報酬；**越低於「全部交易日」，代表越能避開之後的下跌**）")
        b0 = ALL[0]["baseline"]
        st.dataframe(pd.DataFrame(
            [{"規則": "全部交易日（對照組）", "觸發幾次": "—", "60 日後": _p(b0["ret_60d"]), "一年後": _p(b0["ret_250d"]),
              "一年後虧損機率": _p(b0["neg_250d_rate"]).lstrip("+")}]
            + [{"規則": shadow.label_of(x["rule_id"], x["version"]), "觸發幾次": str(len(x["episodes"])),
                "60 日後": _p(x["trigger"]["ret_60d"]), "一年後": _p(x["trigger"]["ret_250d"]),
                "一年後虧損機率": _p(x["trigger"]["neg_250d_rate"]).lstrip("+")} for x in ALL]),
            hide_index=True, width="stretch")
        st.caption("「觸發幾次」：連續觸發的日子算一次。一年後的報酬要等一年才有，觸發次數少的規則先別下結論。")
        labels = [shadow.label_of(x["rule_id"], x["version"]) for x in ALL]
        pick_rule = st.radio("查看哪一條規則的細節", labels, index=len(labels) - 1, horizontal=True, key="shadow_rule")
        S = ALL[labels.index(pick_rule)]
    if not S or not S["n_days"]:
        st.info("還沒有紀錄。開一次「今日判斷」就會寫入（第一次會用歷史資料回補）。")
    else:
        rule = next(r for r in S["rules"] if r["rule_id"] == S["rule_id"] and r["version"] == S["version"])
        st.markdown("#### %s" % shadow.label_of(rule["rule_id"], rule["version"]))
        st.markdown(rule["note"])
        st.caption("程式代號：%s v%d（%s）" % (rule["rule_id"], rule["version"], "賣出側" if rule["side"] == "sell" else "買進側"))
        with st.expander("規則參數（原始設定）"):
            st.code(json.dumps(json.loads(rule["params_json"]), ensure_ascii=False, indent=2), language="json")
        b, t = S["baseline"], S["trigger"]
        SRC = {"live": "實盤", "backfill": "回補"}

        def _mark(h):
            return "—" if h is None else ("✅" if h else "·")

        def _v(c):
            v = c["value"]
            if v is None:
                return "—"
            if isinstance(v, bool):
                return "是" if v else "否"
            if c["col"] == "recent_overheat_days":
                return "%d 天前" % v
            if c["col"] == "pc_equity":
                return "%.2f" % v
            return ("%+.1f%%" if c["col"] in ("dev_ma200_pct", "dev_ma50_pct", "ret_250d_pct", "margin_chg_60d_pct")
                    else "%.0f") % v

        # ---------------------------------------------------------- ① 今天的狀態
        lt = S["latest"]
        n_hit = sum(1 for c in lt["conds"] if c["hit"])
        p_ = json.loads(rule["params_json"])
        need = {"overheat_fade": "近期曾過熱，且跌破 50 日均線或 VIX 回升，連續 %d 日",
                "overheat_greed": "過熱成立 + 至少 1 項貪婪確認 + 不在恐慌區，連續 %d 日"}.get(S["rule_id"])
        need = need % p_["confirm_days"] if need else "連續 %d 日命中 >= %d 個條件" % (p_["confirm_days"], p_["min_hits"])
        st.markdown("##### ① 今天的狀態")
        (st.warning if lt["triggered"] else st.success)(
            "%s（%s）：%s，命中 %d / %d 個條件。觸發條件：%s。" % (
                lt["date"], SRC.get(lt["source"], lt["source"]),
                "**觸發**（影子規則，只記錄、不是建議）" if lt["triggered"] else "**未觸發**",
                n_hit, len(lt["conds"]), need))
        st.dataframe(pd.DataFrame([{"達標": _mark(c["hit"]), "指標": c["label"], "現在": _v(c), "門檻": c["threshold"],
                                    "在問什麼": c["plain"]} for c in lt["conds"]]), hide_index=True, width="stretch")
        st.caption("✅ = 達到門檻；· = 沒達到；— = 資料不足。過熱 = 漲很多 + 離均線很遠 + 大家都很安心；很熱不代表快到頂。")

        # ---------------------------------------------------------- ② 走勢圖：0050 含息價 + 觸發段
        st.markdown("##### ② 走勢圖（紅色區塊 = 這條規則觸發的期間，黑點 = 今天）")
        ser = pd.DataFrame(S["series"])
        ser["date"] = pd.to_datetime(ser["date"])
        yrs = st.radio("顯示期間", ["1 年", "3 年", "5 年", "全部"], index=2, horizontal=True, key="shadow_span")
        if yrs != "全部":
            ser = ser[ser["date"] >= ser["date"].max() - pd.DateOffset(years=int(yrs.split()[0]))]
        lo = ser["date"].min()
        eps_df = pd.DataFrame([{"start": e["start"], "end": e["end"], "days": e["days"],
                                "一年後": _p(e["ret_250d"]), "60 日後": _p(e["ret_60d"])} for e in S["episodes"]])
        layers = []
        if not eps_df.empty:
            eps_df["start"], eps_df["end"] = pd.to_datetime(eps_df["start"]), pd.to_datetime(eps_df["end"])
            eps_df = eps_df[eps_df["end"] >= lo]
            # 只觸發 1 天的段落補一天寬度，否則圖上看不到
            eps_df["end"] = eps_df[["start", "end"]].max(axis=1) + pd.Timedelta(days=1)
            layers.append(alt.Chart(eps_df).mark_rect(color="#d62728", opacity=0.22).encode(
                x="start:T", x2="end:T",
                tooltip=[alt.Tooltip("start:T", title="開始", format="%Y-%m-%d"), alt.Tooltip("days:Q", title="持續天數"),
                         alt.Tooltip("60 日後:N", title="60 日後報酬"), alt.Tooltip("一年後:N", title="一年後報酬")]))
        layers.append(alt.Chart(ser).mark_line(color="#1f77b4").encode(
            x=alt.X("date:T", title=None), y=alt.Y("adj:Q", title="0050 含息價", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("date:T", title="日期", format="%Y-%m-%d"),
                     alt.Tooltip("adj:Q", title="含息價", format=".2f")]))
        layers.append(alt.Chart(ser.tail(1)).mark_point(color="black", size=60, filled=True).encode(
            x="date:T", y="adj:Q"))
        st.altair_chart(alt.layer(*layers).properties(height=280), width="stretch")

        # ---------------------------------------------------------- ③ 歷次觸發
        st.markdown("##### ③ 歷次觸發（共 %d 次，最新的在上面；各條件以觸發第一天的數值標記）" % len(S["episodes"]))
        if S["episodes"]:
            names = [c["label"] for c in S["episodes"][0]["conds"]]
            st.dataframe(pd.DataFrame([dict({"開始": e["start"], "結束": e["end"], "持續天數": e["days"],
                                             "資料來源": SRC.get(e["source"], e["source"])},
                                            **{n: "%s %s" % (_mark(c["hit"]), _v(c)) for n, c in zip(names, e["conds"])},
                                            **{"60 日後": _p(e["ret_60d"]), "一年後": _p(e["ret_250d"])})
                                       for e in reversed(S["episodes"])]), hide_index=True, width="stretch")
        else:
            st.caption("這條規則還沒觸發過。")

        # ---------------------------------------------------------- ④ 詳細報酬
        with st.expander("④ 詳細報酬比較（20 / 60 日、一年後、60 日內最大跌幅）"):
            st.dataframe(pd.DataFrame([
                {"樣本": "全部交易日", "筆數": str(S["n_days"]), "20 日後": _p(b["ret_20d"]), "60 日後": _p(b["ret_60d"]),
                 "一年後": _p(b["ret_250d"]), "一年後虧損機率": _p(b["neg_250d_rate"]).lstrip("+"),
                 "60 日內最大跌幅": _p(b["max_dd_60d"])},
                {"樣本": "觸發時（每次取第一天）", "筆數": str(len(S["episodes"])), "20 日後": _p(t["ret_20d"]),
                 "60 日後": _p(t["ret_60d"]), "一年後": _p(t["ret_250d"]),
                 "一年後虧損機率": _p(t["neg_250d_rate"]).lstrip("+"), "60 日內最大跌幅": _p(t["max_dd_60d"])},
            ]), hide_index=True, width="stretch")
            st.caption("「回補」的日子是用歷史資料算的，等同回測；「實盤」才是當下真的看到的紀錄。")
