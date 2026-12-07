"""ui_table.py - 可在儲存格 hover 顯示說明的 HTML 表格

st.dataframe 不支援單一儲存格的 tooltip，所以公司名稱需要 hover 的表格改用 HTML 表格（title 屬性）。
取捨：失去點欄位排序，資料請先依需要排好。"""
import html

import streamlit as st

CSS = """<style>
.bt-wrap{overflow:auto;border:1px solid rgba(128,128,128,.25);border-radius:8px;margin:4px 0 12px}
.bt{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
.bt th{position:sticky;top:0;z-index:1;background:rgba(128,128,128,.14);backdrop-filter:blur(8px);
 text-align:left;padding:6px 10px;font-weight:600;white-space:nowrap}
.bt td{padding:5px 10px;border-top:1px solid rgba(128,128,128,.15);white-space:nowrap}
.bt td.n,.bt th.n{text-align:right}
.bt tr:hover td{background:rgba(128,128,128,.07)}
.bt .zh{text-decoration:underline dotted rgba(128,128,128,.8);text-underline-offset:3px;cursor:help}
.bt a{text-decoration:none}
</style>"""


def name_html(name, zh):
    """公司名稱加上 hover 中文（zh = {英文名: (中文, 來源)}）。"""
    e = html.escape(name or "—")
    if name in zh:
        z, src = zh[name]
        tip = z if src == "對照表" else "%s（機器翻譯）" % z
        return '<span class="zh" title="%s">%s</span>' % (html.escape(tip, quote=True), e)
    return e


def table(rows, cols, zh=None, height=440):
    """rows: [dict]；cols: [(標題, 欄位鍵, 類型)]
    類型："text" | "name"（hover 中文）| "link"（開啟連結）| 格式字串如 "{:,.0f}" | ("bar", 最大值, 格式)。"""
    zh = zh or {}
    head = "".join('<th class="%s">%s</th>' % ("n" if k not in ("text", "name", "link") else "", html.escape(h))
                   for h, _, k in cols)
    body = []
    for r in rows:
        tds = []
        for _, key, kind in cols:
            v = r.get(key)
            if kind == "name":
                tds.append("<td>%s</td>" % name_html(v, zh))
            elif kind == "link":
                tds.append('<td>%s</td>' % ('<a href="%s" target="_blank">開啟 ↗</a>' % html.escape(v, quote=True)
                                            if v else "—"))
            elif kind == "text":
                tds.append("<td>%s</td>" % html.escape("—" if v in (None, "") else str(v)))
            elif isinstance(kind, tuple) and kind[0] == "bar":
                _, mx, fmt = kind
                w = 0 if v is None else max(0.0, min(100.0, v / mx * 100.0))
                tds.append('<td class="n" style="background:linear-gradient(90deg,rgba(66,133,244,.28) %.1f%%,'
                           'transparent %.1f%%)">%s</td>' % (w, w, "—" if v is None else fmt.format(v)))
            else:
                tds.append('<td class="n">%s</td>' % ("—" if v is None else kind.format(v)))
        body.append("<tr>%s</tr>" % "".join(tds))
    st.html('%s<div class="bt-wrap" style="max-height:%dpx"><table class="bt"><thead><tr>%s</tr></thead>'
            '<tbody>%s</tbody></table></div>' % (CSS, height, head, "".join(body)))
