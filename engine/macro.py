#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
macro.py - 美國總經數據（FRED，免金鑰，沿用 market_signals.fetch_fred 的本地快取）

原始發布單位：非農、失業率、時薪、CPI 為勞工統計局（BLS）；核心 PCE 為經濟分析局（BEA）；
初領失業金為勞動部（DOL）；利率為聯準會（Fed）與財政部。FRED 通常在發布當天更新。
月資料會被修正（非農每次修正前兩個月），本地快取會重抓最近 120 天。
參考資訊，不計入買點規則的命中數。
"""
from datetime import date

import market_signals as ms

# (FRED 代號, 名稱, 分類, 單位, 轉換, 說明)
#   轉換：level = 原值；diff = 與前一期的差（非農就業人數 → 新增人數）；yoy = 與 12 期前比較的年增率 %
SERIES = [
    ("PAYEMS", "非農就業新增", "就業", "千人", "diff",
     "每月第一個週五公布（BLS）。新增人數持續轉弱、甚至轉負，是景氣衰退的早期訊號"),
    ("UNRATE", "失業率", "就業", "%", "level",
     "與非農同時公布（BLS）。從低點上升約 0.5 個百分點以上，歷史上常伴隨衰退（薩姆規則的概念）"),
    ("ICSA", "初領失業救濟金（週）", "就業", "人", "level",
     "每週四公布（勞動部），最即時的就業數據；單週波動大，看趨勢"),
    ("CES0500000003", "平均時薪年增", "就業", "%", "yoy",
     "與非農同時公布（BLS）。薪資成長太快會推升通膨，讓聯準會不敢降息"),
    ("CPIAUCSL", "CPI 年增", "通膨", "%", "yoy", "每月中公布（BLS）"),
    ("CPILFESL", "核心 CPI 年增", "通膨", "%", "yoy", "排除食品與能源（BLS）"),
    ("PCEPILFE", "核心 PCE 年增", "通膨", "%", "yoy", "聯準會的 2% 通膨目標用的就是這個（BEA，月底公布）"),
    ("DFEDTARU", "聯邦基金利率（目標上限）", "利率", "%", "level", "聯準會政策利率，FOMC 會議後調整"),
    ("DGS10", "10 年期公債殖利率", "利率", "%", "level", "長天期利率，影響房貸與股票估值"),
    ("T10Y2Y", "10 年 − 2 年利差", "利率", "百分點", "level", "負值 = 殖利率倒掛，歷史上常領先衰退；由負轉正（解除倒掛）時也要留意"),
]
CATEGORIES = ["就業", "通膨", "利率"]
LOOKBACK_DAYS = 365 * 3


def _transform(rows, how):
    """rows = [(date, value)] → [(date, value)] 依轉換方式。"""
    if how == "diff":
        return [(rows[i][0], rows[i][1] - rows[i - 1][1]) for i in range(1, len(rows))]
    if how == "yoy":
        out = []
        for i in range(12, len(rows)):
            if rows[i - 12][1]:
                out.append((rows[i][0], (rows[i][1] / rows[i - 12][1] - 1) * 100.0))
        return out
    return list(rows)


def load():
    """回傳 [{id, name, cat, unit, note, date, value, prev, prev_date, change, history: [(date, value)], error}]。"""
    out = []
    for sid, name, cat, unit, how, note in SERIES:
        item = {"id": sid, "name": name, "cat": cat, "unit": unit, "note": note, "how": how,
                "date": None, "value": None, "prev": None, "prev_date": None, "change": None, "history": [],
                "error": None}
        try:
            rows = _transform(ms.fetch_fred(sid, lookback_days=LOOKBACK_DAYS), how)
            if not rows:
                raise ValueError("FRED 沒有回傳資料")
            daily = len(rows) >= 2 and (rows[-1][0] - rows[-2][0]).days < 5
            item["daily"] = daily
            # 日資料：跟前一天比幾乎都是 0，改跟約 1 個月前（21 個交易日）比；走勢圖取近 1 年、每 10 筆取 1 筆
            hist = rows[-260::10] + ([rows[-1]] if daily and rows[-260::10][-1:] != [rows[-1]] else []) if daily else rows
            item["history"] = [(d.isoformat(), v) for d, v in hist]
            item["date"], item["value"] = rows[-1][0].isoformat(), rows[-1][1]
            back = 21 if daily else 1
            if len(rows) > back:
                item["prev_date"], item["prev"] = rows[-1 - back][0].isoformat(), rows[-1 - back][1]
                item["change"] = rows[-1][1] - rows[-1 - back][1]
                item["change_label"] = "較 1 個月前" if daily else "較前期"
            if sid == "ICSA" and len(rows) >= 4:
                item["avg4"] = sum(v for _, v in rows[-4:]) / 4.0
            if sid == "UNRATE" and len(rows) >= 13:
                low12 = min(v for _, v in rows[-13:-1])
                item["vs_low12"] = rows[-1][1] - low12
            item["stale_days"] = (date.today() - rows[-1][0]).days
        except Exception as e:  # noqa: BLE001
            item["error"] = "%s: %s" % (type(e).__name__, e)
        out.append(item)
    return out
