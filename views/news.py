"""財經新聞：台灣 / 國際（美國、歐洲・亞洲・商品）分開列出標題與來源"""
import streamlit as st

import ui_cache as C


def esc(s):
    """避免標題裡的符號被 Markdown 解讀（$ 會變成數學式、[] 會變成連結）。"""
    for ch in "\\`*_[]<>#|$~":
        s = s.replace(ch, "\\" + ch)
    return s


head, btn = st.columns([5, 1], vertical_alignment="bottom")
head.title("財經新聞")
if btn.button("重新抓取", icon="🔄", width="stretch"):
    C.news.clear()
    st.rerun()

with st.spinner("抓取新聞中…"):
    data = C.news()
total = sum(len(items) for _, items, _ in data["sections"])
st.caption("近 2 天、共 %d 篇｜查詢時間 %s｜來源：Google News 彙整，點標題開啟原文｜"
           "國際新聞標題為 Google 機器翻譯｜結果快取 30 分鐘" % (total, data["time"]))
show_orig = st.toggle("國際新聞顯示英文原文", value=False)


def show(name, items, err):
    st.subheader("%s（%d）" % (name, len(items)))
    if err:
        st.error("取得失敗：%s" % err)
        return
    if not items:
        st.caption("沒有符合的新聞。")
        return
    for x in items:
        title = esc(x["title"])
        line = "[%s](%s)" % (title, x["link"]) if x["link"] else title
        meta = esc(x["source"]) + ("　" + x["time"] if x["time"] else "")
        if x.get("title_orig") and not x.get("translated"):
            meta += "　（翻譯失敗，顯示原文）"
        elif x.get("title_orig") and show_orig:
            meta += "  \n" + esc(x["title_orig"])
        st.markdown("%s  \n:gray[%s]" % (line, meta))


secs = data["sections"]
tw = [s for s in secs if not s[0].startswith("國際")]
intl = [s for s in secs if s[0].startswith("國際")]
t_tw, t_intl = st.tabs(["🇹🇼 台灣", "🌐 國際"])
with t_tw:
    for s in tw:
        show(*s)
# 好壞方向：上升是好消息 → normal；上升是壞消息 → inverse；沒有好壞 → off
MACRO_DELTA = {"PAYEMS": "normal", "UNRATE": "inverse", "ICSA": "inverse", "CES0500000003": "off",
               "CPIAUCSL": "inverse", "CPILFESL": "inverse", "PCEPILFE": "inverse",
               "DFEDTARU": "off", "DGS10": "off", "T10Y2Y": "off"}


def _fmt(item, v):
    if v is None:
        return "—"
    if item["id"] == "PAYEMS":
        return "{:+,.0f} 千人".format(v)
    if item["id"] == "ICSA":
        return "{:,.0f}".format(v)
    return "%.2f%s" % (v, "%" if item["unit"] == "%" else "")


def _period(item):
    d = item["date"] or ""
    if item["id"] in ("PAYEMS", "UNRATE", "CES0500000003", "CPIAUCSL", "CPILFESL", "PCEPILFE"):
        return d[:7] + " 月"
    if item["id"] == "ICSA":
        return "週末 " + d
    return d


def macro_section():
    with st.container(border=True):
        h1, h2 = st.columns([4, 1], vertical_alignment="bottom")
        h1.subheader("🇺🇸 美國經濟數據")
        if h2.button("更新數據", icon="🔄", key="macro_refresh", width="stretch"):
            C.macro.clear()
            st.rerun()
        try:
            m = C.macro()
        except Exception as e:  # noqa: BLE001
            st.error("取得失敗：%s: %s" % (type(e).__name__, e))
            return
        st.caption("資料：FRED（原始發布：勞工統計局 BLS、經濟分析局 BEA、勞動部、聯準會）｜查詢 %s｜"
                   "參考資訊，不計入買點規則。和你的規則的關係：就業轉弱 → 衰退風險升高 → 通常反映在 HY OAS 擴大。"
                   % m["time"])
        for cat in m["categories"]:
            items = [x for x in m["items"] if x["cat"] == cat]
            st.markdown("**%s**" % cat)
            cols = st.columns(len(items))
            for col, it in zip(cols, items):
                with col:
                    if it["error"]:
                        st.metric(it["name"], "—", border=True)
                        st.caption("取得失敗：%s" % it["error"])
                        continue
                    helps = [it["note"], "%s（%s）：%s" % ("1 個月前" if it.get("daily") else "前期", it["prev_date"],
                                                         _fmt(it, it["prev"]))]
                    if it.get("avg4") is not None:
                        helps.append("近 4 週平均：{:,.0f}".format(it["avg4"]))
                    if it.get("vs_low12") is not None:
                        helps.append("比近 12 個月低點高 %.1f 個百分點" % it["vs_low12"])
                    if it["id"] == "PAYEMS":
                        helps.append("每次公布會修正前兩個月，前期數字可能和當初公布的不同")
                    delta = None
                    if it["change"] is not None:
                        delta = ("{:+,.0f} 千人".format(it["change"])) if it["id"] == "PAYEMS" else (
                            "{:+,.0f}".format(it["change"]) if it["id"] == "ICSA" else "%+.2f" % it["change"])
                        delta += "（%s）" % it.get("change_label", "較前期")
                    st.metric(it["name"], _fmt(it, it["value"]), delta=delta, border=True,
                              delta_color=MACRO_DELTA.get(it["id"], "off") if abs(it["change"] or 0) > 1e-9 else "off",
                              help="\n\n".join(helps),
                              chart_data=[v for _, v in it["history"][-24:]],
                              chart_type="bar" if it["id"] == "PAYEMS" else "line")
                    stale = it.get("stale_days") or 0
                    limit = 14 if it["id"] in ("DFEDTARU", "DGS10", "T10Y2Y", "ICSA") else 75
                    st.caption("%s%s" % (_period(it), "　⚠️ 資料較舊（%d 天前）" % stale if stale > limit else ""))


with t_intl:
    macro_section()
    cols = st.columns(len(intl) or 1)
    for col, s in zip(cols, intl):
        with col:
            show(s[0].replace("國際｜", ""), s[1], s[2])
