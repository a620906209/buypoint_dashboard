"""波克夏動向：Berkshire Hathaway 的 13F 持股變化、即時申報（Form 4、13D/G、巴菲特遺產）、現金與庫藏股"""
import html

import altair as alt
import pandas as pd
import streamlit as st

import ui_cache as C
import ui_table as T

STATUS_ICON = {"新建倉": "🆕 新建倉", "出清": "❌ 出清", "加碼": "🔺 加碼", "減碼": "🔻 減碼", "不變": "　不變"}


def usd_b(x):
    return "—" if x is None else "%s%.2f 億" % ("-" if x < 0 else "", abs(x) / 1e8)


import berkshire as _bk  # noqa: E402
EVENTS = pd.DataFrame([{"日期": pd.to_datetime(d), "事件": e} for d, e in _bk.BRK_EVENTS])


def with_events(chart, start=None):
    """在時間軸圖表加上經營權交接事件的垂直虛線與文字（只畫圖表期間內的事件）。"""
    ev = EVENTS if start is None else EVENTS[EVENTS["日期"] >= pd.to_datetime(start)]
    if ev.empty:
        return chart
    rule = alt.Chart(ev).mark_rule(strokeDash=[4, 4], color="#868e96").encode(
        x="日期:T", tooltip=[alt.Tooltip("日期:T", format="%Y-%m-%d"), "事件:N"])
    text = alt.Chart(ev).mark_text(angle=270, align="left", baseline="bottom", dx=-4, dy=-2, fontSize=11,
                                   color="#868e96").encode(x="日期:T", y=alt.value(4), text="事件:N")
    return chart + rule + text


def link_cfg(label="原文"):
    return st.column_config.LinkColumn(label, display_text="開啟")


head, ctrl = st.columns([5, 2], vertical_alignment="bottom")
with ctrl:
    c1, c2 = st.columns(2, vertical_alignment="bottom")
    nq = c1.selectbox("13F 季數", [4, 8, 12], index=1)
    if c2.button("重新抓取", icon="🔄", width="stretch"):
        C.berkshire.clear()
        st.rerun()

with st.spinner("從 SEC EDGAR 抓資料中…（第一次約 30–60 秒；申報文件會快取在 data/sec_cache）"):
    try:
        b = C.berkshire(nq)
    except Exception as e:  # noqa: BLE001
        st.error("抓取失敗：%s: %s" % (type(e).__name__, e))
        st.stop()

with head:
    st.title("波克夏動向")
    st.caption("Berkshire Hathaway（CIK 0001067983）｜查詢時間 %s｜資料：SEC EDGAR｜方法論輔助，非投資建議" % b["time"])
    st.caption("人事時間線：2026-01-01 Greg Abel 接任執行長 → 2026-09 巴菲特卸任董事長（Howard Buffett 接任）"
               " → 2026-12-01 巴菲特逝世。2026 年起的 13F 反映 Abel 團隊的決策，與過去趨勢比較時請分開解讀。")

if b.get("ua_default"):
    st.warning("尚未設定 SEC 聯絡 email（SEC 規定），可能被拒絕存取。請到左側「⚙️ 初始設定」填寫。", icon="✉️")
if b.get("fatal"):
    st.error("無法取得申報清單：%s" % b["fatal"])
    st.stop()
for k, e in b["errors"].items():
    st.warning("%s 取得失敗：%s" % (k, e))

q, cash = b.get("q13f"), b.get("cash")

# 英文公司名 → 中文（hover 用）：對照表優先，其次機器翻譯（快取在 data/cache/company_zh.json）
_names = []
if q:
    _names += [r["name"] for r in q["diff"]] + [n for n, _ in q["history"][1]]
_names += [r["issuer"] for r in (b.get("form4") or [])] + [r["issuer"] for r in (b.get("schedules") or [])]
try:
    ZH = C.company_zh(tuple(sorted(set(n for n in _names if n))))
except Exception:  # noqa: BLE001
    ZH = {}

# ---------------------------------------------------------------- 巴菲特遺產申報提醒
_est = [r for r in (b.get("form4") or []) if r["kind"] == _bk.ESTATE_KIND and r["filed"] >= _bk.BUFFETT_DEATH]
_est_sc = [r for r in (b.get("schedules") or []) if r.get("kind") == _bk.ESTATE_KIND and r["filed"] >= _bk.BUFFETT_DEATH]
if _est or _est_sc:
    st.info("巴菲特逝世（%s）後有 **%d 筆** 遺產相關申報（Form 4：%d、13D/G：%d），見「⚡ 即時申報」。"
            "遺產處理的節奏（轉換、捐贈、出售）可能影響 BRK 股價與投票權結構。"
            % (_bk.BUFFETT_DEATH, len(_est) + len(_est_sc), len(_est), len(_est_sc)), icon="🕯️")
else:
    st.caption("🕯️ 巴菲特 %s 逝世；目前尚無遺產相關的 Form 4 / 13D 申報，出現時會在這裡提醒。" % _bk.BUFFETT_DEATH)

# ---------------------------------------------------------------- 概況
m1, m2, m3, m4 = st.columns(4)
if q:
    cur, prev = q["cur"], q["prev"]

    def zh_name(n):
        return ZH[n][0] if n in ZH else n.title()

    def delta_txt(x, fmt):
        """st.metric 的 delta 字串：正負號要放最前面，箭頭與顏色才會正確。"""
        return None if x is None else ("%s（較上季）" % fmt(x))

    dv = cur["total"] - prev["total"] if prev else None
    m1.metric("最新 13F 持股市值（美元）", usd_b(cur["total"]),
              delta=delta_txt(dv, lambda x: ("+" if x >= 0 else "") + usd_b(x)), border=True,
              delta_color="normal" if dv else "off",
              help="期間 %s，申報日 %s；市值變化含股價漲跌，不等於買賣金額" % (cur["period"], cur["filed"]))
    moved = [r for r in q["diff"] if r["status"] != "不變"]
    est = sum(r["est_trade"] for r in moved)
    tr = {t["end"]: t for t in ((cash or {}).get("trades") or [])}
    actual = tr.get(cur["period"])
    if actual and actual["net"] is not None:
        m2.metric("%s 股票淨買賣（實際）" % cur["period"][:7], usd_b(actual["net"]), border=True,
                  help="10-Q / 10-K 現金流量表：買進 %s − 賣出 %s（含非美股、不限 13F 範圍）。"
                       "13F 粗估為 %s（持股數變化 × 季末均價），兩者差異來自成交價、時間點與 13F 不含的部位。"
                       % (usd_b(actual["buy"]), usd_b(actual["sell"]), usd_b(est)))
    else:
        m2.metric("上季估計淨買賣（13F 粗估）", usd_b(est), border=True,
                  help="Σ(持股數變化 × 季末均價)。只是粗估；該季的 10-Q 現金流量表數字尚未取得")
    dc = (cur["count"] - prev["count"]) if prev else None
    new_names = [zh_name(r["name"]) for r in moved if r["status"] == "新建倉" and not r["put_call"]]
    out_names = [zh_name(r["name"]) for r in moved if r["status"] == "出清" and not r["put_call"]]
    detail = "；".join(x for x in ("新增 " + "、".join(new_names[:3]) + ("等" if len(new_names) > 3 else "") if new_names else "",
                                     "出清 " + "、".join(out_names[:3]) + ("等" if len(out_names) > 3 else "") if out_names else "") if x)
    m3.metric("持股檔數", cur["count"], border=True,
              delta=None if dc is None else "%+d（較上季%s）" % (dc, "：" + detail if detail else ""),
              delta_color="normal" if dc else "off",
              help=("新建倉：%s\n\n出清：%s" % ("、".join(new_names) or "無", "、".join(out_names) or "無")) if prev else None)
if cash and cash["rows"]:
    last = cash["rows"][-1]
    if last["total"] is not None:
        m4.metric("現金 + 短期國庫券", usd_b(last["total"]), border=True,
                  help="期末 %s：現金 %s、國庫券 %s%s" % (last["end"], usd_b(last["cash"]), usd_b(last["tbill"]),
                      "；另有未交割國庫券應付款 %s，扣除後 %s" % (usd_b(last["payable"]), usd_b(last["total"] - last["payable"]))
                      if last.get("payable") else ""))
    else:   # 沒抓到國庫券時，不能標成「現金 + 國庫券」
        m4.metric("現金（缺國庫券資料）", usd_b(last["cash"]), border=True,
                  help="期末 %s；沒有取得短期國庫券，Berkshire 大部分資金在國庫券，這個數字會嚴重低估" % last["end"])

t13f, tlive, tcash, thist = st.tabs(["📋 13F 持股變化", "⚡ 即時申報", "💵 現金與庫藏股", "📈 持股權重歷史"])

# ---------------------------------------------------------------- 13F
with t13f:
    if not q:
        st.info("沒有 13F 資料。")
    else:
        st.markdown("**%s → %s**（申報日 %s，[原文](%s)）" % (
            prev["period"] if prev else "—", cur["period"], cur["filed"], cur["link"]))
        st.caption("13F 在季末後 45 天內申報，看到時已是 1.5–4.5 個月前的部位；只含美國上市股票，不含現金、債券與非美股。"
                   "估計金額 = 持股數變化 × 本季季末均價，僅供排序參考。")
        for a, t, f, lk in cur["amendments"]:
            st.caption("・本季有修正申報 %s（%s，%s）：[%s](%s)" % (a, t, f, "開啟", lk))
        flt = st.segmented_control("篩選", ["有變動", "全部"], default="有變動")
        rows = [r for r in q["diff"] if flt == "全部" or r["status"] != "不變"]
        if not rows:
            st.info("兩季持股完全相同。")
        else:
            st.caption("滑鼠移到公司名稱上（虛線底線）可看中文名稱。")
            T.table([dict(r, status_icon=STATUS_ICON[r["status"]],
                          name_pc=r["name"] + ("（%s）" % r["put_call"] if r["put_call"] else ""),
                          est_b=r["est_trade"] / 1e8) for r in rows],
                    [("變動", "status_icon", "text"), ("公司", "name_pc", "name"), ("類別", "cls", "text"),
                     ("上季股數", "shares_prev", "{:,.0f}"), ("本季股數", "shares", "{:,.0f}"),
                     ("股數變化", "chg_pct", "{:+.1f}%"), ("估計買賣（億美元）", "est_b", "{:+.1f}"),
                     ("本季權重", "weight", ("bar", 50.0, "{:.1f}%")), ("上季權重", "weight_prev", "{:.1f}%"),
                     ("CUSIP", "cusip", "text")],
                    zh={dict(r, name_pc=r["name"] + ("（%s）" % r["put_call"] if r["put_call"] else ""))["name_pc"]: ZH[r["name"]]
                        for r in rows if r["name"] in ZH})
        sm = pd.DataFrame([{"期間": s["period"], "申報日": s["filed"], "市值（億美元）": s["total"] / 1e8,
                            "檔數": s["count"], "前 10 大占比 %": s["top10"], "修正申報": s["amendments"]}
                           for s in q["summary"]])
        st.markdown("**各季概況**")
        st.dataframe(sm, hide_index=True, width="stretch", column_config={
            "市值（億美元）": st.column_config.NumberColumn(format="%,.0f"),
            "前 10 大占比 %": st.column_config.NumberColumn(format="%.1f%%")})

# ---------------------------------------------------------------- 即時申報
with tlive:
    st.caption("Form 4：交易後 2 個營業日內申報，Berkshire 持股超過 10% 的公司（如西方石油）買賣會出現在這裡，比 13F 快很多。"
               "13D/G：持有他公司 5% 以上的申報與修正。")
    f4 = b.get("form4") or []
    st.subheader("Form 4 交易（近 180 天）")
    kinds = st.pills("類型", ["Berkshire 買賣", "巴菲特 / 遺產", "BRK 內部人"],
                     default=["Berkshire 買賣", "巴菲特 / 遺產"], selection_mode="multi")
    f4 = [r for r in f4 if r["kind"] in (kinds or [])]
    if not f4:
        st.info("近 180 天沒有符合的 Form 4。")
    else:
        T.table([dict(r, company="%s（%s）" % (r["issuer"], r["symbol"]) if r["symbol"] else r["issuer"],
                      amount_m=r["amount"] / 1e6 if r["amount"] else None) for r in f4],
                [("交易日", "date", "text"), ("申報日", "filed", "text"), ("類型", "kind", "text"),
                 ("公司", "company", "name"), ("動作", "action", "text"), ("取得/處分", "ad", "text"),
                 ("股數", "shares", "{:,.0f}"), ("價格", "price", "{:,.2f}"), ("金額（百萬美元）", "amount_m", "{:,.1f}"),
                 ("交易後持股", "after", "{:,.0f}"), ("申報人", "owner", "text"), ("原文", "link", "link")],
                zh={("%s（%s）" % (r["issuer"], r["symbol"]) if r["symbol"] else r["issuer"]): ZH[r["issuer"]]
                    for r in f4 if r["issuer"] in ZH}, height=380)
    for e in (b.get("form4_errors") or [])[:5]:
        st.caption("解析失敗：%s" % e)

    st.subheader("13D / 13G（近 1 年）")
    sc = b.get("schedules") or []
    if not sc:
        st.info("近 1 年沒有 13D/13G 申報。")
    else:
        T.table(sc, [("申報日", "filed", "text"), ("表單", "form", "text"), ("類型", "kind", "text"),
                     ("發行公司", "issuer", "name"), ("申報人", "reporter", "text"), ("持股比例", "pct", "{:.2f}%"),
                     ("持股數", "amount", "{:,.0f}"), ("事件日", "event", "text"), ("原文", "link", "link")],
                zh=ZH, height=360)
        st.caption("欄位為盡力解析（2024-12 起的結構化 XML）；舊格式或解析不到時顯示「—」，請點原文。")

    with st.expander("全部最新申報（40 筆）"):
        st.dataframe(pd.DataFrame([{"申報日": r["filed"], "表單": r["form"], "報告期間": r["report"] or "—",
                                    "原文": r["link"]} for r in b["recent"]]),
                     hide_index=True, width="stretch", column_config={"原文": link_cfg()})

# ---------------------------------------------------------------- 現金與庫藏股
with tcash:
    if not cash or not cash["rows"]:
        st.info("沒有現金資料。")
    else:
        st.caption("資料：最近 8 份 10-Q / 10-K 的 XBRL instance（含部門維度；SEC companyfacts API 不收錄部門數字），"
                   "更早的季度用 companyfacts。現金 = 各部門現金及約當現金加總（含 3 個月內到期的國庫券）；"
                   "短期國庫券 = 保險及其他部門持有的國庫券（含尚未交割的買進）。"
                   "採用的元素：現金 `%s`、國庫券 `%s`、未交割應付款 `%s`、庫藏股 `%s`。"
                   % (cash["tags"]["cash"], cash["tags"]["tbill"] or "無", cash["tags"].get("payable") or "無",
                      cash["tags"]["buyback"] or "無"))
        for n in [x for x in cash["notes"] if not x.startswith("⚠️")]:
            st.caption(n)
        lr = cash["rows"][-1]
        if lr.get("payable") and lr["total"] is not None:
            st.caption("最新一季（%s）有 %s 的國庫券買進尚未交割（列為負債）；扣除後的淨額為 %s。"
                       % (lr["end"], usd_b(lr["payable"]), usd_b(lr["total"] - lr["payable"])))
        for n in [x for x in cash["notes"] if x.startswith("⚠️")]:
            st.warning(n)
        cdf = pd.DataFrame([{"季末": r["end"], "現金": r["cash"] / 1e8,
                             "短期國庫券": (r["tbill"] or 0) / 1e8} for r in cash["rows"]])
        long = cdf.melt("季末", var_name="項目", value_name="億美元")
        long["季末"] = pd.to_datetime(long["季末"])
        st.markdown("**現金部位（億美元）**")
        st.altair_chart(with_events(alt.Chart(long).mark_bar(size=14).encode(
            x=alt.X("季末:T", title=None, axis=alt.Axis(format="%Y Q%q")), y=alt.Y("sum(億美元):Q", title="億美元"),
            color=alt.Color("項目:N", legend=alt.Legend(orient="bottom", title=None)),
            tooltip=[alt.Tooltip("季末:T", format="%Y-%m-%d"), "項目:N", alt.Tooltip("億美元:Q", format=",.0f")]
        ), long["季末"].min()).properties(height=280), width="stretch")
        trades = cash.get("trades") or []
        if trades:
            st.markdown("**股票買賣（單季，現金流量表）**")
            tdf = pd.DataFrame([{"季末": t["end"], "買進（億美元）": (t["buy"] or 0) / 1e8,
                                 "賣出（億美元）": -(t["sell"] or 0) / 1e8} for t in trades])
            tl = tdf.melt("季末", var_name="項目", value_name="億美元")
            tl["季末"] = pd.to_datetime(tl["季末"])
            st.altair_chart(with_events(alt.Chart(tl).mark_bar(size=14).encode(
                x=alt.X("季末:T", title=None, axis=alt.Axis(format="%Y Q%q")), y=alt.Y("億美元:Q", title="億美元"),
                color=alt.Color("項目:N", legend=alt.Legend(orient="bottom", title=None)),
                tooltip=[alt.Tooltip("季末:T", format="%Y-%m-%d"), "項目:N", alt.Tooltip("億美元:Q", format=",.1f")]
            ), tl["季末"].min()).properties(height=220), width="stretch")
            st.caption("賣出畫成負值。資料為合併現金流量表的股票買進 / 賣出（`%s` / `%s`），含非美股，比 13F 粗估準確。"
                       % (cash["tags"].get("equity_buy") or "無", cash["tags"].get("equity_sell") or "無"))
        if cash["buybacks"]:
            bdf = pd.DataFrame([{"季末": e, "單季庫藏股（億美元）": qv / 1e8,
                                 "年初至今（億美元）": None if ytd is None else ytd / 1e8, "備註": flag or "—"}
                                for e, qv, ytd, flag in cash["buybacks"]])
            st.markdown("**庫藏股買回（單季）**")
            bdf2 = bdf.copy()
            bdf2["季末"] = pd.to_datetime(bdf2["季末"])
            st.altair_chart(with_events(alt.Chart(bdf2).mark_bar(size=14).encode(
                x=alt.X("季末:T", title=None, axis=alt.Axis(format="%Y Q%q")), y=alt.Y("單季庫藏股（億美元）:Q", title="億美元"),
                tooltip=[alt.Tooltip("季末:T", format="%Y-%m-%d"),
                         alt.Tooltip("單季庫藏股（億美元）:Q", format=",.1f")]), bdf2["季末"].min()).properties(height=220),
                width="stretch")
            st.caption("波克夏的政策是只在股價低於內在價值時買回；2026 年起執行長為 Greg Abel。"
                       "「未揭露」= 該季 XBRL 沒有買回金額這個元素（波克夏沒有買回的季度常這樣），圖上以 0 表示。")
            with st.expander("數值"):
                st.dataframe(bdf, hide_index=True, width="stretch")

# ---------------------------------------------------------------- 權重歷史
with thist:
    if not q:
        st.info("沒有 13F 資料。")
    else:
        periods, series = q["history"]
        rows = [{"期間": p, "公司": n, "中文": ZH.get(n, ("—", ""))[0], "權重 %": w[i]}
                for n, w in series for i, p in enumerate(periods)]
        hdf = pd.DataFrame(rows)
        hdf["期間"] = pd.to_datetime(hdf["期間"])
        st.caption("目前前 15 大持股在各季 13F 的權重（同名的不同類別股合併；不含選擇權）。")
        st.altair_chart(with_events(alt.Chart(hdf).mark_line(point=True).encode(
            x=alt.X("期間:T", title=None), y=alt.Y("權重 %:Q"),
            color=alt.Color("公司:N", legend=alt.Legend(orient="right", title=None)),
            tooltip=[alt.Tooltip("期間:T", format="%Y-%m-%d"), "公司:N", "中文:N", alt.Tooltip("權重 %:Q", format=".1f")]
        ), hdf["期間"].min()).properties(height=380), width="stretch")
        st.caption("灰色虛線 = 經營權交接事件；13F 的期間是季末，事件後的第一個季末才開始反映新團隊的決策。")
        T.table([dict({"name": n}, **{p: w[i] for i, p in enumerate(periods)}) for n, w in series],
                [("公司", "name", "name")] + [(p, p, "{:.1f}%") for p in periods], zh=ZH, height=520)

# ---------------------------------------------------------------- 相關新聞
st.divider()
nh, nc = st.columns([3, 2], vertical_alignment="bottom")
nh.subheader("📰 相關新聞")
with nc:
    w1, w2 = st.columns([3, 2], vertical_alignment="bottom")
    nd = w1.segmented_control("期間", [2, 7, 30], default=7, format_func=lambda d: "近 %d 天" % d)
    if w2.button("更新新聞", icon="🔄", width="stretch"):
        C.berkshire_news.clear()
        st.rerun()

import services  # noqa: E402

with st.spinner("抓取新聞中…"):
    try:
        news = C.berkshire_news(nd or 7)
    except Exception as e:  # noqa: BLE001
        news = None
        st.error("新聞取得失敗：%s: %s" % (type(e).__name__, e))

if news:
    names = []
    if q:
        names += [r["name"] for r in sorted(q["diff"], key=lambda r: -r["weight"])[:10]]
        names += [r["name"] for r in q["diff"] if r["status"] != "不變"][:10]
    names += [r["issuer"] for r in (b.get("form4") or []) if r["kind"] == "Berkshire 買賣"]
    kws = services.holding_keywords(list(dict.fromkeys(names)))
    # 不用單獨的「estate」：會誤標波克夏的房地產（real estate）業務新聞
    kws.append(("遺產", ["Buffett estate", "Buffett's estate", "estate of Warren", "Buffett's will", "his will",
                         "charitable trust", "遺產", "遺囑"]))
    # 標籤（英文顯示名）→ 中文：取別名表裡的中文詞
    import re as _re
    TAG_ZH = {label: next((w for w in words if _re.search(r"[^\x00-\x7f]", w)), None) for label, words in kws}
    TAG_ZH = {k: v for k, v in TAG_ZH.items() if v and v != k}
    dups = sum(s[3] for s in news["sections"])
    st.caption("Google News 彙整｜查詢時間 %s｜國際 15 + 中文 10 篇（已去除 %d 則近似重複的轉載）｜"
               "🔗 = 標題提到目前前 10 大持股、本季有變動的持股或近期 Form 4 公司｜國際標題為機器翻譯"
               % (news["time"], dups))
    if news.get("translate_error"):
        st.warning("部分國際標題翻譯失敗（%s），已顯示原文。翻譯用的是 Google 的免費端點，偶爾會被限流；"
                   "過幾分鐘按「更新新聞」重試，已翻過的標題會存起來不再重翻。" % news["translate_error"], icon="🌐")
    only = st.toggle("只看與持股相關", value=False)

    def esc(s):
        for ch in "\\`*_[]<>#|$~":
            s = s.replace(ch, "\\" + ch)
        return s

    cols = st.columns(len(news["sections"]))
    for col, (name, items, err, _) in zip(cols, news["sections"]):
        with col:
            items = services.tag_news(items, kws)
            if only:
                items = [x for x in items if x["tags"]]
            st.markdown("**%s（%d）**" % (name, len(items)))
            if err:
                st.error("取得失敗：%s" % err)
                continue
            if not items:
                st.caption("沒有符合的新聞。")
            for x in items:
                tag = ""
                if x["tags"]:
                    tag = "🔗 " + "、".join(
                        '<span title="%s" style="text-decoration:underline dotted;cursor:help">%s</span>'
                        % (html.escape(TAG_ZH.get(t, t), quote=True), html.escape(t)) if t in TAG_ZH else html.escape(t)
                        for t in x["tags"]) + "　"
                title = html.escape(x["title"])
                line = '<a href="%s" target="_blank">%s</a>' % (html.escape(x["link"], quote=True), title) if x["link"] else title
                meta = html.escape(x["source"]) + ("　" + x["time"] if x["time"] else "")
                if x.get("title_orig") and not x.get("translated"):
                    meta += "　（翻譯失敗，顯示原文）"
                st.markdown('%s%s<br><span style="opacity:.6;font-size:.9em">%s</span>' % (tag, line, meta),
                            unsafe_allow_html=True)
