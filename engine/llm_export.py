#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
llm_export.py - 給 LLM（Claude Code）讀的文字紀錄，寫在 data/llm/

  runs/YYYY-MM.jsonl     每次實際抓資料加一行（不去重），完整重現當下看到的資料與判定
  daily/YYYY-MM-DD.md    每天一份（當天每次執行都覆寫成最新）：結論、指標、與前一天的差異
  berkshire/YYYY-Qn.md   每季 13F 一份；berkshire/latest.md 為最新一次的副本

只用標準庫；寫入失敗不影響畫面（呼叫端包 try）。所有數字都是工具當下的計算結果，非投資建議。
"""
import json
import os
from datetime import datetime

SUBDIR = "llm"


def _dir(data_dir, *parts):
    p = os.path.join(data_dir, SUBDIR, *parts)
    os.makedirs(p, exist_ok=True)
    return p


def _s(x):
    return x.isoformat() if hasattr(x, "isoformat") else x


def _num(x, fmt="{:.2f}"):
    return "—" if x is None else (fmt.format(x) if isinstance(x, (int, float)) else str(x))


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 今日判斷
def run_record(snap, ms):
    v, dt, pos = snap["verdict"], snap["drop_type"], snap["position"]
    eff = v.get("effective") or {}
    ind = {}
    for k, ser in snap["series"].items():
        cfg = ms.INDICATORS.get(k, {})
        ind[k] = {"label": cfg.get("label", k), "rule": cfg.get("rule"),
                  "trigger": cfg.get("trigger"), "extreme": cfg.get("extreme"),
                  "rows": [[_s(d), val, st] for d, val, st in ser.get("rows", [])],
                  "counted_as": eff.get(k), "note": ser.get("note", ""), "error": ser.get("error")}
    ref = {}
    for k, r in (snap.get("ref") or {}).items():
        last = r["rows"][-1] if r.get("rows") else None
        ref[k] = {"label": r["label"], "error": r.get("error"),
                  "latest": None if not last else {"date": _s(last[0]), "value": last[1], "chg_pct": last[2],
                                                   "extra": last[3] if len(last) > 3 else None,
                                                   "ma200_pct": last[4] if len(last) > 4 else None}}
    return {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "verdict": {"hits": v["hits"], "n": v.get("n"), "extreme": v["extreme"], "stage": v["stage"],
                    "action": v["action"], "notes": v.get("notes", []), "missing": v.get("missing", [])},
        "position": {k: pos.get(k) for k in ("invested_pct", "target_pct", "rule_target_pct", "last_buy",
                                             "days_since_last", "min_gap_days", "slow", "buy_now", "buy_pct", "advice")},
        "drop_type": {"type": dt.get("type"), "action": dt.get("action"), "accelerate": dt.get("accelerate"),
                      "facts": dt.get("facts", []), "tags": dt.get("tags", []), "error": dt.get("error")},
        "policy": {"lines": (snap.get("policy") or {}).get("lines", [])},
        "indicators": ind, "reference": ref,
        "load": {k: (snap.get("load") or {}).get(k) for k in ("seconds", "requests", "full")},
        "journal": snap.get("journal"),
    }


def write_run(data_dir, snap, ms):
    rec = run_record(snap, ms)
    path = os.path.join(_dir(data_dir, "runs"), "%s.jsonl" % rec["time"][:7])
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return rec, path


def _previous_day_record(data_dir, today):
    """runs/*.jsonl 中，日期早於 today 的最後一筆。"""
    d = _dir(data_dir, "runs")
    for name in sorted(os.listdir(d), reverse=True):
        if not name.endswith(".jsonl"):
            continue
        last = None
        with open(os.path.join(d, name), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r["time"][:10] < today:
                    last = r
        if last:
            return last
    return None


def _count_today(data_dir, today):
    path = os.path.join(_dir(data_dir, "runs"), "%s.jsonl" % today[:7])
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.startswith('{"time": "%s' % today))


def daily_markdown(rec, prev, n_today):
    v, pos, dt = rec["verdict"], rec["position"], rec["drop_type"]
    today = rec["time"][:10]
    L = ["# 今日判斷 %s" % today, "",
         "> 工具自動產生（最後更新 %s，今天第 %d 次執行）。數字為工具當下計算，非投資建議。" % (rec["time"], n_today),
         "> 規則定義見專案根目錄 CLAUDE.md；完整原始資料見 runs/%s.jsonl。" % today[:7], "",
         "## 結論", "",
         "- 命中 **%s / %s**%s；規則階段 %s" % (v["hits"], v["n"], "，有指標達極端" if v["extreme"] else "", v["stage"]),
         "- 規則：%s" % v["action"],
         "- 目標累計 **%s%%**（規則目標 %s%%）｜已投入 **%s%%**｜上次買進 %s（%s 天前）" % (
             _num(pos["target_pct"], "{:.1f}"), _num(pos["rule_target_pct"], "{:.1f}"), _num(pos["invested_pct"], "{:.1f}"),
             pos["last_buy"] or "無", _num(pos["days_since_last"], "{:d}")),
         "- 建議動作：**%s**%s" % (pos["advice"], "（可買 %s%%）" % _num(pos["buy_pct"], "{:.1f}") if pos["buy_now"] else ""),
         "- 慢速型：%s｜批次間隔 %s 天" % ("是" if pos["slow"] else "否", pos["min_gap_days"])]
    L += ["- 說明：%s" % n for n in v["notes"]]
    if v["missing"]:
        L.append("- ⚠️ 資料缺失：%s" % "、".join(v["missing"]))
    L += ["", "## 判斷指標（最新一筆）", "", "| 指標 | 日期 | 數值 | 原始狀態 | 計入規則 | 門檻 |", "|---|---|---|---|---|---|"]
    for k, x in rec["indicators"].items():
        last = x["rows"][-1] if x["rows"] else [None, None, None]
        L.append("| %s | %s | %s | %s | %s | %s |" % (x["label"], last[0] or "—", _num(last[1]), last[2] or "—",
                                                     x["counted_as"] or "—", x["rule"] or "—"))
    notes = [(x["label"], x["error"] or x["note"]) for x in rec["indicators"].values() if x["error"] or x["note"]]
    if notes:
        L += [""] + ["- %s：%s" % n for n in notes]
    L += ["", "## 下跌類型", "", "- **%s**：%s" % (dt["type"], dt["action"] or dt.get("error") or "")]
    L += ["- %s" % f for f in dt["facts"] + dt["tags"]]
    if rec["policy"]["lines"]:
        L += ["", "## 政策狀態（參考，不計入命中）", ""] + ["- %s" % x for x in rec["policy"]["lines"]]
    L += ["", "## 參考指標（不計入命中）", "", "| 指標 | 日期 | 數值 | 日變動 % | 距高點 / 備註 | 200 日均線乖離 % |",
          "|---|---|---|---|---|---|"]
    for x in rec["reference"].values():
        lt = x["latest"]
        if not lt:
            L.append("| %s | — | 取得失敗 | | | |" % x["label"])
            continue
        L.append("| %s | %s | %s | %s | %s | %s |" % (x["label"], lt["date"], _num(lt["value"], "{:,.2f}"),
                                                      _num(lt["chg_pct"], "{:+.2f}"), _num(lt["extra"]),
                                                      _num(lt["ma200_pct"], "{:+.2f}")))
    if prev:
        L += ["", "## 與前一個交易日比較（%s）" % prev["time"], ""]
        pv, pp = prev["verdict"], prev["position"]
        L.append("- 命中 %s → %s；目標 %s%% → %s%%；建議：%s → %s" % (
            pv["hits"], v["hits"], _num(pp.get("target_pct"), "{:.1f}"), _num(pos["target_pct"], "{:.1f}"),
            pp.get("advice"), pos["advice"]))
        for k, x in rec["indicators"].items():
            p = (prev["indicators"].get(k) or {}).get("rows") or []
            if x["rows"] and p:
                a, b = p[-1], x["rows"][-1]
                if a[1] is not None and b[1] is not None:
                    L.append("- %s：%s → %s（%+.2f）%s" % (x["label"], _num(a[1]), _num(b[1]), b[1] - a[1],
                                                        "，狀態 %s → %s" % (a[2], b[2]) if a[2] != b[2] else ""))
    return "\n".join(L) + "\n"


def write_daily(data_dir, rec):
    today = rec["time"][:10]
    md = daily_markdown(rec, _previous_day_record(data_dir, today), _count_today(data_dir, today))
    path = os.path.join(_dir(data_dir, "daily"), "%s.md" % today)
    _write(path, md)
    return path


def export_signals(data_dir, snap, ms):
    rec, run_path = write_run(data_dir, snap, ms)
    return {"run": run_path, "daily": write_daily(data_dir, rec)}


# ---------------------------------------------------------------- 巴菲特動向
def _b(x):
    return "—" if x is None else "%.2f 億美元" % (x / 1e8)


def quarter_label(period):
    y, m = period[:4], int(period[5:7])
    return "%s-Q%d" % (y, (m - 1) // 3 + 1)


def berkshire_markdown(b, zh=None):
    zh = zh or {}
    name = lambda n: "%s（%s）" % (n, zh[n][0]) if n in zh else n  # noqa: E731
    q, cash = b.get("q13f"), b.get("cash")
    L = ["# 波克夏動向（Berkshire Hathaway）", "",
         "> 人事時間線：2026-01-01 Greg Abel 接任執行長；2026-09 巴菲特卸任董事長（Howard Buffett 接任）；"
         "2026-12-01 巴菲特逝世。2026 年起的 13F 反映 Abel 團隊的決策。", "",
         "> 工具自動產生（查詢時間 %s），資料來源 SEC EDGAR。13F 季末後 45 天內申報，只含美國上市股票。" % b["time"], ""]
    for k, e in (b.get("errors") or {}).items():
        L.append("- ⚠️ %s 取得失敗：%s" % (k, e))
    if q:
        cur, prev = q["cur"], q["prev"]
        L += ["## 13F：%s（申報 %s）" % (cur["period"], cur["filed"]), "",
              "- 持股市值 %s，%d 檔%s" % (_b(cur["total"]), cur["count"],
                                      "；上季 %s，%d 檔" % (_b(prev["total"]), prev["count"]) if prev else ""),
              "- 原文：%s" % cur["link"]]
        for a, t, f, lk in cur.get("amendments", []):
            L.append("- 修正申報 %s（%s，%s）：%s" % (a, t, f, lk))
        moved = [r for r in q["diff"] if r["status"] != "不變"]
        L += ["", "### 有變動的持股（依估計金額排序；估計 = 股數變化 × 季末均價）", "",
              "| 變動 | 公司 | 上季股數 | 本季股數 | 股數變化 % | 估計買賣 | 本季權重 % |", "|---|---|---|---|---|---|---|"]
        for r in moved:
            L.append("| %s | %s%s | %s | %s | %s | %s | %.2f |" % (
                r["status"], name(r["name"]), "（%s）" % r["put_call"] if r["put_call"] else "",
                _num(r["shares_prev"], "{:,.0f}"), _num(r["shares"], "{:,.0f}"), _num(r["chg_pct"], "{:+.1f}"),
                _b(r["est_trade"]), r["weight"]))
        top = sorted([r for r in q["diff"] if r["shares"]], key=lambda r: -r["weight"])[:15]
        L += ["", "### 前 15 大持股", "", "| 公司 | 權重 % | 市值 |", "|---|---|---|"]
        L += ["| %s%s | %.2f | %s |" % (name(r["name"]), "（%s）" % r["put_call"] if r["put_call"] else "",
                                        r["weight"], _b(r["value"])) for r in top]
        L += ["", "### 各季概況", "", "| 期間 | 申報日 | 市值 | 檔數 | 前 10 大占比 % |", "|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %d | %.1f |" % (s["period"], s["filed"], _b(s["total"]), s["count"], s["top10"])
              for s in q["summary"]]
    if cash:
        L += ["", "## 現金、國庫券、股票買賣、庫藏股（10-Q / 10-K XBRL）", "",
              "- 採用元素：%s" % "、".join("%s=%s" % (k, v) for k, v in cash["tags"].items() if v)]
        L += ["- %s" % n for n in cash.get("notes", [])]
        L += ["", "| 季末 | 現金 | 短期國庫券 | 合計 | 未交割國庫券應付款 |", "|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s |" % (r["end"], _b(r["cash"]), _b(r["tbill"]), _b(r["total"]), _b(r.get("payable")))
              for r in cash["rows"][-8:]]
        if cash.get("trades"):
            L += ["", "| 季末 | 股票買進 | 股票賣出 | 淨買進（買 − 賣） |", "|---|---|---|---|"]
            L += ["| %s | %s | %s | %s |" % (t["end"], _b(t["buy"]), _b(t["sell"]), _b(t["net"])) for t in cash["trades"][-8:]]
        if cash.get("buybacks"):
            L += ["", "| 季末 | 單季庫藏股 | 備註 |", "|---|---|---|"]
            L += ["| %s | %s | %s |" % (e, _b(qv), flag or "") for e, qv, _, flag in cash["buybacks"][-8:]]
    f4 = [r for r in (b.get("form4") or []) if r["kind"] == "Berkshire 買賣"]
    if f4:
        L += ["", "## Form 4：Berkshire 買賣（近 180 天）", "", "| 交易日 | 公司 | 動作 | 股數 | 價格 | 交易後持股 | 原文 |",
              "|---|---|---|---|---|---|---|"]
        L += ["| %s | %s | %s %s | %s | %s | %s | %s |" % (r["date"], name(r["issuer"]), r["action"], r["ad"],
                                                         _num(r["shares"], "{:,.0f}"), _num(r["price"]),
                                                         _num(r["after"], "{:,.0f}"), r["link"]) for r in f4]
    est = [r for r in (b.get("form4") or []) if r["kind"] == "巴菲特 / 遺產"]
    est_sc = [r for r in (b.get("schedules") or []) if r.get("kind") == "巴菲特 / 遺產"]
    if est or est_sc:
        L += ["", "## 巴菲特 / 遺產相關申報（巴菲特 2026-12-01 逝世）", "",
              "| 申報日 | 交易 / 事件日 | 表單 | 動作 | 股數 | 交易後持股 / 比例 | 申報人 | 原文 |", "|---|---|---|---|---|---|---|---|"]
        L += ["| %s | %s | Form 4 | %s %s | %s | %s | %s | %s |" % (r["filed"], r["date"], r["action"], r["ad"],
              _num(r["shares"], "{:,.0f}"), _num(r["after"], "{:,.0f}"), r["owner"], r["link"]) for r in est]
        L += ["| %s | %s | %s | — | %s | %s%% | %s | %s |" % (r["filed"], r["event"] or "—", r["form"],
              _num(r["amount"], "{:,.0f}"), _num(r["pct"]), r["reporter"], r["link"]) for r in est_sc]
    ins = [r for r in (b.get("form4") or []) if r["kind"] == "BRK 內部人"]
    if ins:
        L += ["", "- BRK 內部人交易（董事等）近 180 天 %d 筆，詳見頁面。" % len(ins)]
    sc = b.get("schedules") or []
    if sc:
        L += ["", "## 13D / 13G（近 1 年）", "", "| 申報日 | 表單 | 發行公司 | 申報人 | 持股比例 % | 原文 |", "|---|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s | %s |" % (r["filed"], r["form"], name(r["issuer"]) if r["issuer"] else "—",
                                                r["reporter"] or "—", _num(r["pct"]), r["link"]) for r in sc]
    return "\n".join(L) + "\n"


def export_berkshire(data_dir, b, zh=None):
    md = berkshire_markdown(b, zh)
    d = _dir(data_dir, "berkshire")
    paths = [os.path.join(d, "latest.md")]
    if b.get("q13f"):
        paths.append(os.path.join(d, "%s.md" % quarter_label(b["q13f"]["cur"]["period"])))
    for p in paths:
        _write(p, md)
    return paths
