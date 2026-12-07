"""今日判斷：結論 → 判斷指標（框線顏色 = 計入規則的狀態）→ 走勢 / 參考 / Prompt"""
import altair as alt
import pandas as pd
import streamlit as st

import services
import ui_cache as C

BADGE = {"未觸發": "gray", "達標待確認": "orange", "觸發": "red", "極端": "violet"}
LINE_COLOR = {"觸發": "#e8590c", "極端": "#c2255c"}


def num(x, nd=2, suffix=""):
    return ("{:,.%df}%s" % (nd, suffix)).format(x) if isinstance(x, (int, float)) else (x if x else "—")


# ---------------------------------------------------------------- 標題列
head, ctrl = st.columns([5, 2], vertical_alignment="bottom")
with ctrl:
    c1, c2 = st.columns(2, vertical_alignment="bottom")
    days = c1.selectbox("顯示天數", [3, 5, 10], index=1)
    if c2.button("重新抓取", icon="🔄", width="stretch",
                 help="重新取得最新資料；已公布、不會變的歷史資料仍從本地快取讀取"):
        C.clear_live()
        st.rerun()

with st.spinner("抓取最新資料中…（第一次需整段下載，約 20–40 秒；之後只抓新增資料）"):
    try:
        s = C.signals(days)
    except Exception as e:  # noqa: BLE001
        st.error("資料抓取失敗：%s: %s" % (type(e).__name__, e))
        st.stop()

with head:
    st.title("今日判斷")
    st.caption("查詢時間 %s｜資料：Yahoo Finance、FRED、Cboe、證交所｜方法論輔助，非投資建議" % s["time"])
    if s.get("load"):
        L = s["load"]
        with st.popover("⏱ 載入 %.1f 秒｜%d 個請求" % (L["seconds"], L["requests"])):
            st.caption("歷史資料存在 data/cache/，每次只抓新增的部分；Yahoo 與 FRED 每 30 天整段重抓一次，"
                       "還原股價不一致（配息、分割）時也會立刻整段重抓。本次整段重抓 %d 檔。" % L["full"])
            if L["detail"]:
                st.dataframe(pd.DataFrame(L["detail"], columns=["來源", "代號 / 日期", "方式"]),
                             hide_index=True, width="stretch")
            if s.get("llm_export"):
                st.caption("📝 已寫入給 LLM 讀的紀錄：data/llm/daily/%s、runs/%s" % (
                    s["llm_export"]["daily"].replace("\\", "/").rsplit("/", 1)[-1],
                    s["llm_export"]["run"].replace("\\", "/").rsplit("/", 1)[-1]))
            elif s.get("llm_export_error"):
                st.caption("⚠️ LLM 紀錄寫入失敗：%s" % s["llm_export_error"])
            if st.button("清除本地快取", icon="🗑️", help="下次載入會整段重抓，用於懷疑資料有誤時"):
                n = services.clear_data_cache()
                C.clear_live()
                st.toast("已刪除 %d 個快取檔" % n)
                st.rerun()

v, dt, pos = s["verdict"], s["drop_type"], s["position"]

# 第一次使用的提示、自訂規則的狀態
_setup = services.setup_status()
if not (_setup["sec"] and _setup["profile"]):
    st.info("第一次使用？請到左側選單的「⚙️ 初始設定」填寫 SEC 聯絡 email 與投資人背景。", icon="👋")
if _setup["config_loaded"] and _setup["config_applied"]:
    st.caption("⚙️ 使用自訂規則（config.toml）：%s" % "、".join(_setup["config_applied"]))
for _w in _setup["config_warnings"]:
    st.warning("config.toml：%s" % _w, icon="⚙️")

# ---------------------------------------------------------------- 1. 結論
if dt.get("accelerate"):
    st.warning("**%s**" % pos["advice"], icon="⚡")
elif v["stage"]:
    st.success("**%s**" % pos["advice"], icon="🎯")
else:
    st.info("**%s**" % pos["advice"], icon="🎯")

m1, m2, m3, m4 = st.columns(4)
m1.metric("規則命中", "%d / %d" % (v["hits"], len(services.INDICATOR_ORDER)), help=v["action"], border=True)
m2.metric("目標累計", "%.0f%%" % pos["target_pct"], border=True,
          help=("慢速型：規則目標 %.0f%%，保留最後 1/3" % pos["rule_target_pct"])
          if pos.get("rule_target_pct", pos["target_pct"]) > pos["target_pct"] else None)
m3.metric("已投入", "%.0f%%" % pos["invested_pct"], border=True,
          help="上次買進：%s" % (pos["last_buy"] or "無紀錄"))
m4.metric("距上次買進", "%d 天" % pos["days_since_last"] if pos["days_since_last"] is not None else "—",
          help="批次間隔至少 %d 天" % pos["min_gap_days"], border=True)
if pos.get("warn"):
    st.warning(pos["warn"])
for _n in v.get("notes", []):
    st.caption("ℹ️ " + _n)
if s.get("journal_error"):
    st.caption("⚠️ 決策日誌寫入失敗：%s" % s["journal_error"])
elif s.get("journal"):
    st.caption("📓 已記入決策日誌（%s）" % ("新判定" if s["journal"][0] == "new" else "判定未變，更新同一筆"))

with st.container(border=True):
    if dt.get("error"):
        st.markdown("**下跌類型：無法判斷**")
        st.caption(dt["error"])
    else:
        st.markdown("**下跌類型：%s**　%s" % (dt["type"], dt["action"]))
        for f in dt["facts"] + dt["tags"]:
            st.caption("・" + f)

# ---------------------------------------------------------------- 政策狀態（參考，不計入命中）
pol = s.get("policy") or {}
with st.container(border=True):
    if pol.get("error"):
        st.markdown("**🏛 政策狀態：讀取失敗**")
        st.caption(pol["error"])
    else:
        on = bool(pol.get("nsf"))
        st.markdown("**🏛 政策狀態**　:%s-badge[國安基金%s]　:%s-badge[限空令%s]　<small>參考資訊，不計入命中數</small>" % (
            "blue" if on else "gray", "護盤中" if on else "未護盤",
            "blue" if pol.get("short") else "gray", "生效中" if pol.get("short") else "未實施"), unsafe_allow_html=True)
        for line in pol.get("lines", []):
            st.caption("・" + line)
        if pol.get("bad"):
            st.warning("policy_events.csv 第 %s 列格式錯誤，已略過" % "、".join(map(str, pol["bad"])))
        try:
            alerts = C.policy_news(pol.get("key", ""))
        except Exception as e:  # noqa: BLE001
            alerts = []
            st.caption("（新聞檢查失敗：%s: %s）" % (type(e).__name__, e))
        for msg, items in alerts:
            st.warning("📰 " + msg + "  \n" + "  \n".join(
                "[%s](%s)　%s %s" % (x["title"].replace("[", "(").replace("]", ")"), x["link"], x["source"], x["time"])
                for x in items))
        with st.expander("歷次護盤與台股表現、更新狀態"):
            st.caption("狀態以財政部（國安基金）與金管會（限空令）正式公告為準，手動維護在 data/policy_events.csv。"
                       "「授權」不等於已實際買進；八大行庫買超也不等於國安基金的錢。")
            try:
                ph = C.policy_history()
                hdf = pd.DataFrame([{
                    "次數": h["name"], "開始": h["start"], "結束": h["end"] or "進行中", "原因": h["note"],
                    "投入（億元）": h["amount"], "開始日加權": h["twii_start"],
                    "1 個月後 %": h["ret_1m"], "1 年後 %": h["ret_1y"],
                    "至退場 / 至今 %": h["ret_to_end"] if h["end"] else h["ret_since"]} for h in reversed(ph["history"])])
                st.dataframe(hdf, hide_index=True, width="stretch", column_config={
                    "投入（億元）": st.column_config.NumberColumn(format="%,.2f"),
                    "開始日加權": st.column_config.NumberColumn(format="%,.0f"),
                    "1 個月後 %": st.column_config.NumberColumn(format="%+.1f%%"),
                    "1 年後 %": st.column_config.NumberColumn(format="%+.1f%%"),
                    "至退場 / 至今 %": st.column_config.NumberColumn(format="%+.1f%%")})
                st.caption("漲跌以開始日（或之後第一個交易日）加權指數收盤為基準，價格報酬、不含股息。"
                           "樣本只有 10 次，僅供參考，不代表進場後必漲。")
            except Exception as e:  # noqa: BLE001
                st.caption("歷史表取得失敗：%s: %s" % (type(e).__name__, e))
            st.markdown("**更新狀態**（公告出來後在這裡改；退場就填結束日）")
            prow = pd.DataFrame(services.read_policy_rows())
            ped = st.data_editor(prow, num_rows="dynamic", hide_index=True, width="stretch", key="policy_editor",
                                 column_config={"類型": st.column_config.SelectboxColumn(options=["國安基金", "限空令"],
                                                                                         required=True),
                                                "開始": st.column_config.TextColumn(help="YYYY-MM-DD", required=True),
                                                "結束": st.column_config.TextColumn(help="YYYY-MM-DD；進行中請留白")})
            if st.button("儲存政策狀態", icon="💾"):
                errs = services.save_policy_rows(ped.fillna("").to_dict("records"))
                if errs:
                    for e in errs:
                        st.error(e)
                else:
                    C.clear_live()
                    C.policy_history.clear()
                    st.success("已儲存")
                    st.rerun()

# ---------------------------------------------------------------- 2. 判斷指標
# 框線顏色依「計入規則的狀態」（v["effective"]）：例如台股波動率原始為極端、但規則只算命中時，用命中的顏色
CARD_CLASS = {"未觸發": "n", "達標待確認": "p", "觸發": "h", "極端": "x"}
st.markdown("""<style>
[class*="st-key-ind_"]{border-radius:.6rem;padding:1rem 1rem .6rem}
[class*="st-key-ind_n_"]{border:1px solid rgba(128,128,128,.35)}
[class*="st-key-ind_e_"]{border:1px dashed rgba(128,128,128,.55)}
[class*="st-key-ind_p_"]{border:2px dashed #f59f00;background:rgba(245,159,0,.06)}
[class*="st-key-ind_h_"]{border:2px solid #e8590c;background:rgba(232,89,12,.08)}
[class*="st-key-ind_x_"]{border:2px solid #c2255c;background:rgba(194,37,92,.10);box-shadow:0 0 0 3px rgba(194,37,92,.15)}
.ind-legend span{display:inline-block;padding:1px 8px;margin-right:6px;border-radius:6px;font-size:12px}
</style>""", unsafe_allow_html=True)
hd, lg = st.columns([1, 3], vertical_alignment="bottom")
hd.subheader("判斷指標")
lg.markdown('<div class="ind-legend" style="text-align:right">'
            '<span style="border:1px solid rgba(128,128,128,.45)">未觸發</span>'
            '<span style="border:2px dashed #f59f00">達標待確認（不計入）</span>'
            '<span style="border:2px solid #e8590c">命中</span>'
            '<span style="border:2px solid #c2255c;background:rgba(194,37,92,.12)">極端</span></div>',
            unsafe_allow_html=True)
eff = v.get("effective") or {}
cols = st.columns(len(services.INDICATOR_ORDER))
for col, key in zip(cols, services.INDICATOR_ORDER):
    info, ser = s["indicators"][key], s["series"][key]
    raw = ser["rows"][-1][2] if ser.get("rows") else None
    shown = eff.get(key, raw)
    cls = CARD_CLASS.get(shown, "e") if raw else "e"
    with col.container(key="ind_%s_%s" % (cls, key)):
        if ser.get("error") or not ser["rows"]:
            st.metric(info["label"], "—")
            st.caption("取得失敗：%s" % (ser.get("error") or "無資料"))
            continue
        d, val, status = ser["rows"][-1]
        prev = ser["rows"][-2][1] if len(ser["rows"]) > 1 else None
        st.metric(info["label"], "%.2f%s" % (val, info["unit"]),
                  delta=("%+.2f" % (val - prev)) if prev is not None else None, delta_color="inverse")
        st.markdown(":%s-badge[%s]　%s" % (BADGE.get(status, "gray"), status, d))
        if shown != status:
            st.caption("⚖️ 計入規則：**%s**（%s）" % ("不計入" if shown == "未觸發" else shown,
                                                "0050 回檔未達門檻" if shown == "未觸發" else "極端只算命中"))
        st.caption(info["rule"])
        if ser.get("note"):
            st.caption(ser["note"])

# ---------------------------------------------------------------- 2b. 當日走勢
def _market_open_now():
    from datetime import datetime as _dt
    n = _dt.now()
    return n.weekday() < 5 and (9, 0) <= (n.hour, n.minute) <= (13, 35)


@st.fragment(run_every=60 if _market_open_now() else None)
def intraday_section():
    """只有這一塊每分鐘自動更新（盤中）；其他部分不重跑。"""
    from datetime import datetime as _dt
    hd2, sel = st.columns([3, 2], vertical_alignment="bottom")
    sym = sel.segmented_control("標的", ["0050.TW", "^TWII"], default="0050.TW",
                                format_func={"0050.TW": "0050", "^TWII": "加權指數"}.get, key="intraday_sym") or "0050.TW"
    hd2.subheader("當日走勢")
    try:
        it = C.intraday(sym, _dt.now().strftime("%Y%m%d%H%M"))
    except Exception as e:  # noqa: BLE001
        st.caption("當日走勢取得失敗：%s: %s" % (type(e).__name__, e))
        return
    if not it["rows"]:
        st.caption("今天還沒有盤中資料（%s）。" % it["state"])
        return
    a, b_, c_, d_ = st.columns(4)
    a.metric("現價" if it["state"] == "盤中" else "收盤", num(it["last"]),
             delta=("%+.2f（%+.2f%%）" % (it["chg"], it["chg_pct"])) if it.get("chg") is not None else None,
             delta_color="normal", border=True)
    b_.metric("盤中高 / 低", "%s / %s" % (num(it["high"]), num(it["low"])), border=True)
    c_.metric("昨收", num(it["prev_close"]), border=True)
    if it.get("dd_now") is not None:
        d_.metric("以現價估算的回檔", "%.2f%%" % it["dd_now"], border=True,
                  help="含息回檔（還原股價），用現價即時估算；正式判斷仍以收盤、連續 2 日達標為準")
    else:
        d_.metric("成交量（股）", "{:,.0f}".format(it["volume"]), border=True)
    df = pd.DataFrame(it["rows"], columns=["時間", "價格", "成交量"])
    df["時間"] = pd.to_datetime(df["時間"])
    up = (it["last"] or 0) >= (it["prev_close"] or 0)
    color = "#e03131" if up else "#2f9e44"   # 台股慣例：紅漲綠跌
    # X 軸固定為資料當天 09:00–13:30（台股交易時間），盤中也看得出今天走到哪
    xs = alt.Scale(domain=["%sT09:00:00" % it["day"], "%sT13:30:00" % it["day"]]) if it.get("day") else alt.Undefined
    x = alt.X("時間:T", title=None, axis=alt.Axis(format="%H:%M"), scale=xs)
    lo = min(it["low"], it["prev_close"] or it["low"])
    hi = max(it["high"], it["prev_close"] or it["high"])
    # 觸發價只在離現價 8% 以內時畫線，避免把 Y 軸拉得太開
    lv = [l for l in it.get("levels", []) if it["last"] and abs(l["price"] / it["last"] - 1) <= 0.08]
    for l in lv:
        lo, hi = min(lo, l["price"]), max(hi, l["price"])
    pad = (hi - lo) * 0.08 or hi * 0.005
    y = alt.Y("價格:Q", title=None, scale=alt.Scale(domain=[lo - pad, hi + pad], zero=False))
    line = alt.Chart(df).mark_line(color=color, strokeWidth=2).encode(
        x=x, y=y, tooltip=[alt.Tooltip("時間:T", format="%H:%M"), alt.Tooltip("價格:Q", format=",.2f"),
                           alt.Tooltip("成交量:Q", format=",.0f")])
    refs = [{"名稱": "昨收 %s" % num(it["prev_close"]), "價格": it["prev_close"], "色": "#868e96"}] if it["prev_close"] else []
    refs += [{"名稱": "%s %s" % (l["name"], num(l["price"])), "價格": l["price"],
              "色": "#e8590c" if "觸發" in l["name"] else "#c2255c"} for l in lv]
    chart = line
    if refs:
        rdf = pd.DataFrame(refs)
        chart = chart + alt.Chart(rdf).mark_rule(strokeDash=[4, 4]).encode(
            y="價格:Q", color=alt.Color("名稱:N", scale=alt.Scale(domain=list(rdf["名稱"]), range=list(rdf["色"])),
                                       legend=alt.Legend(orient="bottom", title=None)))
    vol = alt.Chart(df).mark_bar(color="#adb5bd", opacity=0.6).encode(
        x=alt.X("時間:T", title=None, axis=alt.Axis(format="%H:%M", labels=False),
                scale=xs),
        y=alt.Y("成交量:Q", title=None, axis=alt.Axis(format="~s")))
    st.altair_chart(alt.vconcat(chart.properties(height=240), vol.properties(height=60)).resolve_scale(x="shared"),
                    width="stretch")
    far = [l for l in it.get("levels", []) if l not in lv]
    notes = ["%s｜資料日 %s，最後更新 %s｜5 分鐘線，Yahoo Finance，可能有延遲" % (
        it["state"], it.get("day") or "—", it.get("as_of") or "—")]
    if far:
        notes.append("、".join("%s %s（距現價 %+.1f%%）" % (l["name"], num(l["price"]), (l["price"] / it["last"] - 1) * 100)
                              for l in far) + "：離現價超過 8%，未畫在圖上")
    if it.get("levels_error"):
        notes.append("觸發價計算失敗：%s" % it["levels_error"])
    if _market_open_now():
        notes.append("盤中每分鐘自動更新這一塊")
    st.caption("｜".join(notes))


intraday_section()

# ---------------------------------------------------------------- 3. 細節
t_chart, t_table, t_ref, t_prompt = st.tabs(["走勢", "近期數值", "參考指標", "給 Opus 的 Prompt"])

with t_chart:
    period = st.segmented_control("期間", ["3 個月", "6 個月", "1 年"], default="6 個月")
    n = {"3 個月": 65, "6 個月": 130, "1 年": 250}[period or "6 個月"]
    with st.spinner("載入走勢…"):
        hist = C.history(250)
    cols = st.columns(len(services.INDICATOR_ORDER))
    for col, key in zip(cols, services.INDICATOR_ORDER):
        info, h = s["indicators"][key], hist.get(key, {"rows": [], "error": "無資料"})
        with col:
            st.markdown("**%s**" % info["label"])
            if h["error"] or not h["rows"]:
                st.caption("取得失敗：%s" % (h["error"] or "無資料"))
                continue
            df = pd.DataFrame(h["rows"][-n:], columns=["日期", "值"])
            df["日期"] = pd.to_datetime(df["日期"])
            line = alt.Chart(df).mark_line().encode(
                x=alt.X("日期:T", title=None),
                y=alt.Y("值:Q", title=info["unit"] or None, scale=alt.Scale(zero=False)),
                tooltip=[alt.Tooltip("日期:T", format="%Y-%m-%d"), alt.Tooltip("值:Q", format=".2f")])
            if info["trigger"] is None:
                st.altair_chart(line.properties(height=240), width="stretch")
                continue
            th = pd.DataFrame({"門檻": ["觸發", "極端"], "y": [info["trigger"], info["extreme"]]})
            rules = alt.Chart(th).mark_rule(strokeDash=[4, 4]).encode(
                y="y:Q", color=alt.Color("門檻:N", scale=alt.Scale(domain=list(LINE_COLOR),
                                                                  range=list(LINE_COLOR.values())),
                                         legend=alt.Legend(orient="bottom", title=None)))
            st.altair_chart((line + rules).properties(height=240), width="stretch")
    st.caption("虛線為觸發 / 極端門檻。0050 回檔為含息（還原股價）。台股波動率的門檻為歷史分位數，圖中虛線是今天的門檻。")

with t_table:
    for key in services.INDICATOR_ORDER:
        info, ser = s["indicators"][key], s["series"][key]
        st.markdown("**%s**　<small>%s</small>" % (info["label"], info["rule"]), unsafe_allow_html=True)
        df = pd.DataFrame([(str(d), num(x, 2, info["unit"]), st_) for d, x, st_ in ser["rows"]],
                          columns=["日期", "數值", "狀態"])
        st.dataframe(df, hide_index=True, width="stretch")

with t_ref:
    st.caption("參考行情不計入命中數，只用來理解下跌。")
    for key, r in s["ref"].items():
        with st.expander(r["label"], expanded=key in ("TWII", "0050")):
            if r.get("error"):
                st.caption("取得失敗：%s" % r["error"])
                continue
            rows = []
            for d, val, chg, extra, ma in r["rows"]:
                rows.append({"日期": str(d), "數值": num(val), "日變動": num(chg, 2, "%"),
                             "距高點 / 備註": num(extra, 2, "%"), "200 日均線乖離": num(ma, 2, "%")})
            df = pd.DataFrame(rows)
            df = df[[c for c in df.columns if c in ("日期", "數值") or (df[c] != "—").any()]]
            st.dataframe(df, hide_index=True, width="stretch")
            if r.get("note"):
                st.caption(r["note"])

with t_prompt:
    st.caption("複製後貼給 Claude Opus，取得完整的文字建議。背景資料讀自 data/investor_profile.txt。")
    st.download_button("下載 prompt", s["prompt"], file_name="prompt_for_opus.md", icon="⬇️")
    st.code(s["prompt"], language="markdown", wrap_lines=True)
