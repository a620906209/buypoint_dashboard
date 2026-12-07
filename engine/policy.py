#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
policy.py - 政策狀態（國安基金護盤、限空令）：參考資訊，不計入命中數

資料來源是 data/policy_events.csv（手動維護，依財政部 / 金管會正式公告更新）。
不用公股行庫買超推測：八大行庫買超 ≠ 國安基金授權 ≠ 國安基金實際動用資金。
新聞只用來「提醒你檢查並更新 CSV」，不會自動改變狀態。
"""
import csv
import os
from datetime import date, datetime

FILE = "policy_events.csv"
COLS = ["類型", "開始", "結束", "名稱", "投入億元", "說明", "來源"]

# 預設內容：第 1–8 次依公視新聞網整理（2023-04-13）；第 9 次依國安基金公告（2025-04-09 進場、2026-01-12 決議退場、
# 投入 122.49 億）；第 10 次依財政部公告（2026-11-06 第 131 次臨時委員會授權）；限空令依金管會 2026-11-06 公告、11-09 起實施。
# 各媒體記載的開始日可能差 1 天（委員會決議日 vs 實際進場日）。
DEFAULT_ROWS = [
    ["國安基金", "2000-03-16", "2000-03-20", "第1次", "542", "首次政黨輪替", "公視新聞網 2023-04-13"],
    ["國安基金", "2000-10-03", "2000-11-15", "第2次", "1227", "網路泡沫、以巴衝突、核四停建", "公視新聞網 2023-04-13"],
    ["國安基金", "2004-05-20", "2004-06-01", "第3次", "16", "總統大選 319 槍擊案", "公視新聞網 2023-04-13"],
    ["國安基金", "2008-09-18", "2008-12-17", "第4次", "600", "金融海嘯", "公視新聞網 2023-04-13"],
    ["國安基金", "2011-12-21", "2012-04-20", "第5次", "424", "歐債風暴", "公視新聞網 2023-04-13"],
    ["國安基金", "2015-08-25", "2016-04-12", "第6次", "196.58", "中國股災", "公視新聞網 2023-04-13"],
    ["國安基金", "2020-03-20", "2020-10-12", "第7次", "7.57", "新冠疫情", "公視新聞網 2023-04-13"],
    ["國安基金", "2022-07-13", "2023-04-13", "第8次", "545.08", "憂經濟衰退（俄烏戰爭、通膨）", "公視新聞網 2023-04-13"],
    ["國安基金", "2025-04-09", "2026-01-12", "第9次", "122.49", "美國對等關稅", "國安基金公告；聯合新聞網"],
    ["國安基金", "2026-11-06", "", "第10次", "", "台股 11/2–11/6 重挫，距今年高點跌逾 20%；第 131 次臨時委員會授權", "財政部公告；中央社 2026-11-06"],
    ["限空令", "2026-11-09", "", "金管會穩定市場措施", "", "金管會 2026-11-06 公布五項措施，11-09 起實施", "經理人月刊；金管會公告"],
]


def path(data_dir):
    return os.path.join(data_dir, FILE)


def read_events(data_dir):
    """回傳 ([{type, start, end, name, amount, note, source}], 錯誤列號)。檔案不存在時用預設內容建立。"""
    p = path(data_dir)
    if not os.path.exists(p):
        os.makedirs(data_dir, exist_ok=True)
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(COLS)
            w.writerows(DEFAULT_ROWS)
    out, bad = [], []
    with open(p, encoding="utf-8-sig", newline="") as f:
        for n, r in enumerate(csv.reader(f), 1):
            if n == 1 or not r or not r[0].strip() or r[0].strip().startswith("#"):
                continue
            r = (r + [""] * len(COLS))[:len(COLS)]
            try:
                st = datetime.strptime(r[1].strip(), "%Y-%m-%d").date()
                en = datetime.strptime(r[2].strip(), "%Y-%m-%d").date() if r[2].strip() else None
            except ValueError:
                bad.append(n)
                continue
            try:
                amt = float(r[4]) if r[4].strip() else None
            except ValueError:
                amt = None
            out.append({"type": r[0].strip(), "start": st, "end": en, "name": r[3].strip(), "amount": amt,
                        "note": r[5].strip(), "source": r[6].strip()})
    out.sort(key=lambda e: e["start"])
    return out, bad


def active(events, d=None):
    """d 當天生效中的事件（結束日空白 = 仍在進行；結束日當天視為已結束）。"""
    d = d or date.today()
    return [e for e in events if e["start"] <= d and (e["end"] is None or d < e["end"])]


def status(events, today=None):
    """回傳 {nsf: 事件或 None, short: 事件或 None, last_nsf_end, key, lines}。"""
    today = today or date.today()
    act = active(events, today)
    nsf = next((e for e in reversed(act) if e["type"] == "國安基金"), None)
    short = next((e for e in reversed(act) if e["type"] == "限空令"), None)
    past = [e for e in events if e["type"] == "國安基金" and e["end"] and e["end"] <= today]
    last_end = past[-1]["end"] if past else None
    lines = []
    if nsf:
        lines.append("國安基金：%s護盤授權中（自 %s，第 %d 天）" % (nsf["name"], nsf["start"], (today - nsf["start"]).days + 1))
    else:
        lines.append("國安基金：未護盤%s" % ("（上次 %s 退場）" % last_end if last_end else ""))
    lines.append("限空令：%s" % (("生效中（自 %s）" % short["start"]) if short else "未實施"))
    key = "%s|%s" % (nsf["name"] + str(nsf["start"]) if nsf else "-", str(short["start"]) if short else "-")
    return {"nsf": nsf, "short": short, "last_nsf_end": last_end, "key": key, "lines": lines}


def history_with_returns(events, twii):
    """國安基金各次護盤：開始日加權指數，及開始後 1 個月、1 年的漲跌（以開始日收盤為基準）。
    twii = [(date, close)]。進行中或資料不足者為 None。"""
    import bisect
    ds = [d for d, _ in twii]

    def close_on_or_after(d):
        i = bisect.bisect_left(ds, d)
        return twii[i] if i < len(twii) else None

    def close_on_or_before(d):
        i = bisect.bisect_right(ds, d) - 1
        return twii[i] if i >= 0 else None

    out = []
    for e in events:
        if e["type"] != "國安基金":
            continue
        s = close_on_or_after(e["start"])
        row = dict(e, twii_start=s[1] if s else None, ret_1m=None, ret_1y=None, ret_to_end=None, ret_since=None)
        if s:
            for k, days in (("ret_1m", 30), ("ret_1y", 365)):
                t = date.fromordinal(s[0].toordinal() + days)
                if t <= ds[-1]:
                    x = close_on_or_before(t)
                    row[k] = (x[1] / s[1] - 1) * 100.0
            if e["end"]:
                x = close_on_or_before(e["end"])
                row["ret_to_end"] = (x[1] / s[1] - 1) * 100.0 if x else None
            else:
                row["ret_since"] = (twii[-1][1] / s[1] - 1) * 100.0
        out.append(row)
    return out


def purchase_context(events, purchases):
    """每筆買進當時的政策狀態。purchases = [(date, pct, note)]。"""
    out = []
    for d, pct, note in purchases:
        st = status(events, d)
        out.append({"date": d.isoformat(), "pct": pct, "note": note,
                    "nsf": st["nsf"]["name"] if st["nsf"] else "", "short": bool(st["short"])})
    return out
