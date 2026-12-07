#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backtest_combo.py - 三指標組合回測（只用 Python 標準庫，免安裝套件）

回答三個問題：
  1. 規則多常給出「目標 >= 1/3」？歷史上有哪幾波？
  2. 任選一天開始等，要等多久才出現第一批？（等待時間分布）
  3. 「規則 + 踏空規則（連續 N 個月目標為 0，剩餘資金改定期定額）」、「定期定額 + 訊號加速」
     和單筆投入、定期定額相比，持有 3 / 5 年後的結果如何？

兩份樣本：
  - 0050 含息（2009 年起）：最貼近實際標的，但只有多頭期。
  - 加權指數・價格（1997 年起）：壓力測試，涵蓋 2000 年網路泡沫與 2008 年金融海嘯；不含股息
    （對「越早投入越好」的策略不利），且 2000 年高點長年未刷新，回檔指標會長期處於命中狀態。

規則與 market_signals.py 相同：VIX、0050 含息回檔（連續 2 日確認）、HY OAS；
命中 2 → 1/3、3 → 2/3、任一極端 → 3/3；每次最多買 1/3、批次間隔 >= MIN_GAP_DAYS。
另算變體 B「極端需另命中 1 個」的頻率與等待時間。
新規則 N（2026-11 補強，設定在 market_signals.py）：加入台股波動率（加權指數已實現波動率，擴張視窗分位數門檻）、
單一指標極端目標 2/3（原 3/3）、慢速型（HY OAS 水位或上升速度 → 間隔拉長、每批 1/6、保留最後 1/3 直到利差自高點回落）。

假設（可在下方常數調整）：
  - 美國指標（VIX、HY OAS）取台股交易日「前一日以前」的最新值，避免偷看未來；HY OAS 超過 10 天沒更新視為缺值。
  - 訊號以當日收盤判定，隔一個交易日收盤買進；等待中的現金年化報酬為 CASH_RATE。
  - 0050 用還原股價（含息）；資料開頭 WARMUP 個交易日不計（歷史高點需要暖身）。
  - FRED 的 HY OAS 歷史若涵蓋不到一半交易日，該樣本改為只用 VIX 與回檔（HY OAS 視為未命中：命中只會偏少、等待偏長）。

用法：python backtest_combo.py [--no-open]
樣本期（2009 年起）為台股長期多頭，對「單筆投入」有利；方法論輔助，非投資建議。
"""
import bisect
import os
import statistics
import sys
from datetime import datetime, timedelta

import market_signals as ms

HORIZON_YEARS = (3, 5)
DCA_MONTHS = 12
FALLBACK_MONTHS = (None, 6, 12, 24)   # None = 不設踏空規則
ACCEL_DCA_MONTHS = (12, 24)           # 「定期定額 + 訊號加速」的定期定額月數
OAS_MIN_COVERAGE = 0.5
CASH_RATE = 0.0                       # 等待中現金年化報酬，例如 0.015 = 1.5%
WARMUP = 250
OAS_STALE_DAYS = 10
MIN_GAP_DAYS = ms.MIN_GAP_DAYS
CONFIRM = ms.CONFIRM_DAYS
STAGE_FRAC = (0.0, 1.0 / 3, 2.0 / 3, 1.0)
STAGE_NAME = ("0", "1/3", "2/3", "3/3")
HIT, EXT, NORMAL = ms.STATUS_HIT, ms.STATUS_EXTREME, ms.STATUS_NORMAL


# ---------------------------------------------------------------- 資料
def load():
    rows, prov, _, _ = ms.fetch_yahoo_full("0050.TW")
    if prov:
        rows = rows[:-1]
    twii, _, _, _ = ms.fetch_yahoo_full("^TWII")
    etf, fixes = ms.repair_jumps([(d, a) for d, _, a in rows], [(d, c) for d, c, _ in twii])
    jumps = [etf[i][0] for i in range(1, len(etf)) if abs(etf[i][1] / etf[i - 1][1] - 1) > 0.25]
    vix, vprov, _, _ = ms.fetch_yahoo_full("^VIX")
    if vprov:
        vix = vix[:-1]
    oas = ms.fetch_fred("BAMLH0A0HYM2", lookback_days=365 * 40)
    twii_px = [(d, c) for d, c, _ in twii]
    return etf, fixes, jumps, [(d, c) for d, c, _ in vix], oas, twii_px


def asof(dates, vals, d, stale=None):
    """嚴格早於 d 的最新值；超過 stale 天沒更新則視為缺值。"""
    i = bisect.bisect_left(dates, d) - 1
    if i < 0 or (stale is not None and (d - dates[i]).days > stale):
        return None
    return vals[i]


TWVOL_STALE_DAYS = 5


def build_days(etf, vix, oas, use_oas=True, twii=None):
    vd, vv = [d for d, _ in vix], [x for _, x in vix]
    od, ov = [d for d, _ in oas], [x for _, x in oas]
    # 慢速型旗標：每筆 HY OAS 只用到當筆以前的 peak_window 筆
    pw = ms.SLOW_MODE["peak_window"]
    oslow = []
    for j in range(len(oas)):
        st_ = ms.slow_mode_state(oas[max(0, j - pw + 1):j + 1])
        oslow.append((st_["active"], st_["released"]))
    # 台股波動率：同為台股收盤資料，取當日（含）以前的最新值
    td, ts = [], []
    if twii and "TWVOL" in ms.INDICATORS:
        for d_, _, s_, _, _ in ms.twvol_statuses(ms.realized_vol(twii)):
            td.append(d_)
            ts.append(s_)
    peak, raws, out = 0.0, [], []
    for d, px in etf:
        peak = max(peak, px)
        dd = (peak - px) / peak * 100.0
        raws.append(ms.classify("DD", dd))
        conf = min(raws[-CONFIRM:], key=ms.RANK.get) if len(raws) >= CONFIRM else NORMAL
        v = asof(vd, vv, d, stale=OAS_STALE_DAYS)
        o = asof(od, ov, d, stale=OAS_STALE_DAYS) if use_oas else None
        t = None
        k = bisect.bisect_right(td, d) - 1
        if k >= 0 and (d - td[k]).days <= TWVOL_STALE_DAYS:
            t = ts[k]
        if t in (HIT, EXT):   # 與即時判斷相同的計入規則（ms.effective_status）
            if ms.TW_VOL.get("min_dd") and dd < ms.TW_VOL["min_dd"]:
                t = NORMAL
            elif t == EXT and not ms.TW_VOL.get("extreme_counts", True):
                t = HIT
        slow = (False, False)
        if o is not None:
            slow = asof(od, oslow, d, stale=OAS_STALE_DAYS) or (False, False)
        sts = (conf,
               ms.classify("VIX", v) if v is not None else None,
               ms.classify("OAS", o) if o is not None else None,
               t)
        out.append({"d": d, "px": px, "dd": dd, "vix": v, "oas": o, "sts": sts, "slow": slow})
    return out[WARMUP:]


def stage(sts, variant="A"):
    """A = 原規則（3 指標）；B = 原規則但極端需另命中 1 個；N = 新規則（含台股波動率、單一極端目標 2/3）。"""
    if variant != "N":
        sts = sts[:3]
    valid = [s for s in sts if s is not None]
    hits = sum(1 for s in valid if s in (HIT, EXT))
    ext = any(s == EXT for s in valid)
    if variant == "N":
        if ext and (hits >= 2 or not ms.EXTREME_ALONE_CAP):
            return 3
        if ext or hits >= 3:
            return 2
        return 1 if hits == 2 else 0
    if ext and (variant == "A" or hits >= 2):
        return 3
    if hits >= 3:
        return 2
    if hits == 2:
        return 1
    return 0


# ---------------------------------------------------------------- 1. 頻率與各波
def episodes(days, st, merge_gap=60):
    eps = []
    for i, (x, s) in enumerate(zip(days, st)):
        if s < 1:
            continue
        if eps and i - eps[-1]["last_i"] <= merge_gap:
            e = eps[-1]
            e.update(last_i=i, end=x["d"], max=max(e["max"], s), n=e["n"] + 1)
        else:
            eps.append({"start": x["d"], "end": x["d"], "last_i": i, "max": s, "n": 1,
                        "dd": x["dd"], "vix": x["vix"], "oas": x["oas"]})
    return eps


# ---------------------------------------------------------------- 2. 等待時間
def waits(days, st):
    """每個起始日到下一個「目標 >= 1/3」的日曆天數；資料結束前沒等到為 None。"""
    out, nxt = [None] * len(days), None
    for i in range(len(days) - 1, -1, -1):
        if st[i] >= 1:
            nxt = i
        out[i] = None if nxt is None else (days[nxt]["d"] - days[i]["d"]).days
    return out


def quant(vals, q):
    """vals 含 None（視為無限大）。回傳天數或 None（落在未等到的區間）。"""
    s = sorted(vals, key=lambda x: float("inf") if x is None else x)
    return s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))]


def fmt_wait(x):
    return "資料結束前未出現" if x is None else ("%.1f 個月" % (x / 30.44))


# ---------------------------------------------------------------- 3. 策略模擬（預算 = 1）
def month_starts(days, lo, hi):
    out, seen = [], set()
    for i in range(lo, hi + 1):
        k = (days[i]["d"].year, days[i]["d"].month)
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def grow(cash, d0, d1):
    return cash * (1 + CASH_RATE) ** ((d1 - d0).days / 365.0) if CASH_RATE else cash


def sim_lump(days, s0, e):
    return days[e]["px"] / days[s0]["px"], 1.0


def sim_dca(days, s0, e, months=DCA_MONTHS):
    sh, cash = 0.0, 1.0
    ms_idx = month_starts(days, s0, e)[:months]
    for k, i in enumerate(ms_idx):
        if k:
            cash = grow(cash, days[ms_idx[k - 1]]["d"], days[i]["d"])
        amt = cash / (len(ms_idx) - k)
        sh += amt / days[i]["px"]
        cash -= amt
    cash = grow(cash, days[ms_idx[-1]]["d"], days[e]["d"])
    return sh * days[e]["px"] + cash, 1.0 - cash if cash < 1 else 0.0


def sim_rule(days, st, s0, e, fallback_m, base_dca=None, slow=False):
    """base_dca = M：一開始就分 M 個月定期定額，訊號出現時依規則額外加買（訊號加速）。
    slow = True：套用慢速型節奏（間隔、每批上限、保留最後 1/3），設定見 ms.SLOW_MODE。"""
    SM = ms.SLOW_MODE
    sh, cash, cost, pending = 0.0, 1.0, 0.0, 0.0
    last_buy, quiet_since = None, days[s0]["d"]
    fb_on, fb_left, fb_month = bool(base_dca), base_dca or 0, None
    for i in range(s0, e + 1):
        d, px = days[i]["d"], days[i]["px"]
        if i > s0:
            cash = grow(cash, days[i - 1]["d"], d)
        if pending > 0 and cash > 1e-12:          # 前一日訊號，今日收盤買進
            amt = min(pending, cash)
            sh, cash, cost, last_buy = sh + amt / px, cash - amt, cost + amt, d
        pending = 0.0
        if fb_on and fb_left > 0 and fb_month != (d.year, d.month) and cash > 1e-12:
            amt = cash / fb_left
            sh, cash, cost = sh + amt / px, cash - amt, cost + amt
            fb_left, fb_month = fb_left - 1, (d.year, d.month)
        s = st[i]
        if s > 0:
            quiet_since = d
        elif fallback_m and not fb_on and (d - quiet_since).days >= fallback_m * 30.44 and cash > 1e-12:
            fb_on, fb_left = True, DCA_MONTHS            # 次一交易日起每月投入
        gap_req, batch, cap = MIN_GAP_DAYS, 1.0 / 3, 1.0
        if slow and SM["enabled"] and days[i]["slow"][0]:
            gap_req, batch = SM["gap_days"], SM["batch"] / 100.0
            if not days[i]["slow"][1]:
                cap = 1.0 - SM["hold_last"] / 100.0
        target = min(STAGE_FRAC[s], cap)
        if (i < e and target > cost + 1e-9
                and (last_buy is None or (d - last_buy).days >= gap_req)):
            pending = min(batch, target - cost)
    return sh * days[e]["px"] + cash, min(cost, 1.0)


def simulate(days, st, years, stn=None):
    last_d = days[-1]["d"]
    dates = [x["d"] for x in days]
    starts = []
    for s0 in month_starts(days, 0, len(days) - 1):
        end_d = days[s0]["d"] + timedelta(days=int(years * 365.25))
        if end_d > last_d:
            break
        starts.append((s0, bisect.bisect_right(dates, end_d) - 1))
    strategies = [("單筆投入（起始日全投）", lambda s0, e: sim_lump(days, s0, e)),
                  ("定期定額 %d 個月" % DCA_MONTHS, lambda s0, e: sim_dca(days, s0, e))]
    for m in ACCEL_DCA_MONTHS:
        if m != DCA_MONTHS:
            strategies.append(("定期定額 %d 個月" % m, lambda s0, e, m=m: sim_dca(days, s0, e, m)))
    for n in FALLBACK_MONTHS:
        name = "規則（無踏空規則）" if n is None else "規則 + 踏空 %d 個月" % n
        strategies.append((name, lambda s0, e, n=n: sim_rule(days, st, s0, e, n)))
    for m in ACCEL_DCA_MONTHS:
        strategies.append(("定期定額 %d 個月 + 訊號加速" % m, lambda s0, e, m=m: sim_rule(days, st, s0, e, None, m)))
    if stn is not None:
        strategies.append(("★新規則（無踏空規則）", lambda s0, e: sim_rule(days, stn, s0, e, None, slow=True)))
        strategies.append(("★新規則 + 踏空 12 個月", lambda s0, e: sim_rule(days, stn, s0, e, 12, slow=True)))
        for m in ACCEL_DCA_MONTHS:
            strategies.append(("★定期定額 %d 個月 + 新規則加速" % m,
                               lambda s0, e, m=m: sim_rule(days, stn, s0, e, None, m, slow=True)))
    res = {name: [f(s0, e) for s0, e in starts] for name, f in strategies}
    lump = [w for w, _ in res[strategies[0][0]]]
    dca = [w for w, _ in res[strategies[1][0]]]
    rows = []
    for name, _ in strategies:
        w = [x for x, _ in res[name]]
        inv = [c for _, c in res[name]]
        rows.append([name, len(w), "%.2f" % statistics.median(w), "%.2f" % quant(w, 0.10), "%.2f" % min(w),
                     "%.0f%%" % (100.0 * sum(a > b for a, b in zip(w, lump)) / len(w)),
                     "%.0f%%" % (100.0 * sum(a > b for a, b in zip(w, dca)) / len(w)),
                     "%.0f%%" % (100.0 * statistics.median(inv))])
    span = "%s 至 %s 起始" % (days[starts[0][0]]["d"], days[starts[-1][0]]["d"]) if starts else "無"
    return rows, span


# ---------------------------------------------------------------- 報告
def analyze_scenario(title, days, note):
    secs = []
    sta = [stage(x["sts"], "A") for x in days]
    stb = [stage(x["sts"], "B") for x in days]
    stn = [stage(x["sts"], "N") for x in days]
    tw_cov = sum(1 for x in days if x["sts"][3] is not None) / float(len(days))
    slow_share = sum(1 for x in days if x["slow"][0]) / float(len(days))
    n = len(days)
    years = (days[-1]["d"] - days[0]["d"]).days / 365.25
    freq = []
    for k in range(4):
        freq.append([STAGE_NAME[k], "%.1f%%" % (100.0 * sum(s == k for s in sta) / n),
                     "%.1f%%" % (100.0 * sum(s == k for s in stb) / n),
                     "%.1f%%" % (100.0 * sum(s == k for s in stn) / n)])
    eps_a, eps_b, eps_n = episodes(days, sta), episodes(days, stb), episodes(days, stn)
    secs.append({"title": "%s｜1. 規則多常出手" % title,
                 "paras": [note, "期間 %s 至 %s（約 %.1f 年、%d 個交易日）。各目標比例所占交易日："
                           % (days[0]["d"], days[-1]["d"], years, n),
                           "出現「目標 ≥ 1/3」的波段（相隔 60 個交易日內併為一波）：A 規則 %d 波、B 規則 %d 波，約每 %s 年一波（A）。"
                           % (len(eps_a), len(eps_b), ("%.1f" % (years / len(eps_a))) if eps_a else "—"),
                           "★新規則：%d 波。台股波動率涵蓋 %.0f%% 的交易日（門檻需約 3 年暖身，未涵蓋日視為未命中）；"
                           "慢速型啟動的交易日占 %.0f%%。" % (len(eps_n), tw_cov * 100, slow_share * 100)],
                 "tables": [(["目標累計比例", "A 規則（原規則）", "B 規則（極端需另命中 1 個）", "★新規則"], freq),
                            (["開始", "結束", "訊號天數", "最高目標", "開始時 0050 回檔", "VIX", "HY OAS"],
                             [[str(e["start"]), str(e["end"]), e["n"], STAGE_NAME[e["max"]], "%.1f%%" % e["dd"],
                               "-" if e["vix"] is None else "%.1f" % e["vix"],
                               "-" if e["oas"] is None else "%.2f%%" % e["oas"]] for e in eps_a]),
                            (["★新規則 開始", "結束", "訊號天數", "最高目標", "開始時回檔", "VIX", "HY OAS"],
                             [[str(e["start"]), str(e["end"]), e["n"], STAGE_NAME[e["max"]], "%.1f%%" % e["dd"],
                               "-" if e["vix"] is None else "%.1f" % e["vix"],
                               "-" if e["oas"] is None else "%.2f%%" % e["oas"]] for e in eps_n])]})
    wa, wb, wn = waits(days, sta), waits(days, stb), waits(days, stn)
    wrows = []
    for label, w in (("A 規則（原規則）", wa), ("B 規則", wb), ("★新規則", wn)):
        wrows.append([label, fmt_wait(quant(w, 0.5)), fmt_wait(quant(w, 0.75)), fmt_wait(quant(w, 0.9)),
                      "%.0f%%" % (100.0 * sum(x is None for x in w) / len(w))])
    secs.append({"title": "%s｜2. 從任一天開始，要等多久才有第一批" % title,
                 "paras": ["以每個交易日為起點，計算到下一個「目標 ≥ 1/3」的日曆時間。"
                           "「資料結束前未出現」的比例越高，代表越可能長期不出手。"],
                 "tables": [(["規則", "中位數", "75 百分位", "90 百分位", "到資料結束仍未出現"], wrows)]})
    for y in HORIZON_YEARS:
        rows, span = simulate(days, sta, y, stn)
        if not rows:
            continue
        secs.append({"title": "%s｜3. 持有 %d 年：規則 vs 單筆 vs 定期定額（A 原規則 vs ★新規則）" % (title, y),
                     "paras": ["每月第一個交易日各開始一次（%s），預算 = 1，表中為 %d 年後的資產倍數；"
                               "等待中現金年化報酬 %.1f%%；踏空規則 = 連續 N 個月目標為 0，剩餘資金分 %d 個月定期定額；"
                               "訊號加速 = 一開始就定期定額，規則給出目標時依規則額外加買（每次最多 1/3、間隔 >= %d 天）。"
                               % (span, y, CASH_RATE * 100, DCA_MONTHS, MIN_GAP_DAYS),
                               "★ = 新規則：4 指標（加台股波動率）、單一極端目標 2/3（台股波動率只算命中、0050 回檔 >= 10%% 才計入）、慢速型期間間隔 %d 天、每批 1/6、"
                               "HY OAS 自高點回落 %.2f 個百分點前保留最後 1/3。重點看「第 10 百分位」與「最差」有沒有改善，"
                               "而不是中位數。" % (ms.SLOW_MODE["gap_days"], ms.SLOW_MODE["release_off_peak"])],
                     "tables": [(["策略", "樣本", "倍數中位數", "第 10 百分位", "最差", "勝過單筆", "勝過定期定額",
                                  "期末已投入（中位數）"], rows)]})
    return secs


def render_md(secs, head):
    L = head[:]
    for s in secs:
        L += ["", "## " + s["title"], ""]
        for p in s["paras"]:
            L += [p, ""]
        for hdr, rows in s["tables"]:
            L.append("| " + " | ".join(hdr) + " |")
            L.append("|" + "---|" * len(hdr))
            for r in rows:
                L.append("| " + " | ".join(str(c) for c in r) + " |")
            L.append("")
    return "\n".join(L)


def render_html(secs, head):
    from html import escape
    body = "".join("<p class=\"note\">%s</p>" % escape(h.lstrip("> #")) for h in head[1:] if h.strip())
    for s in secs:
        body += "<section class=\"card\"><h2>%s</h2>" % escape(s["title"])
        body += "".join("<p>%s</p>" % escape(p) for p in s["paras"] if p)
        for hdr, rows in s["tables"]:
            body += "<div class=\"tw\"><table><tr>%s</tr>%s</table></div>" % (
                "".join("<th>%s</th>" % escape(h) for h in hdr),
                "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % escape(str(c)) for c in r) for r in rows))
        body += "</section>"
    return """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>組合規則回測</title><style>
:root{--bg:#f6f7f9;--card:#fff;--tx:#1b1f24;--mu:#5d6773;--bd:#e1e5ea}
@media(prefers-color-scheme:dark){:root{--bg:#14171b;--card:#1d2127;--tx:#e8ebef;--mu:#9aa5b1;--bd:#2c323a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.6 "Segoe UI","Microsoft JhengHei",sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 6px}
.note{color:var(--mu);font-size:13px;margin:2px 0}.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px;margin:14px 0}
.card h2{font-size:16px;margin:0 0 8px}.tw{overflow-x:auto}table{border-collapse:collapse;width:100%%;font-variant-numeric:tabular-nums;margin:6px 0}
th,td{border-bottom:1px solid var(--bd);padding:5px 8px;text-align:right;white-space:nowrap}th:first-child,td:first-child{text-align:left}th{color:var(--mu);font-weight:600;font-size:13px}
</style></head><body><main><h1>組合規則回測</h1>%s</main></body></html>""" % body


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    here = os.path.dirname(os.path.abspath(__file__))
    etf, fixes, jumps, vix, oas, twii_px = load()
    head = ["# 組合規則回測", "",
            "產生時間 %s｜資料：Yahoo Finance（0050 還原股價、^VIX、^TWII）、FRED（HY OAS）" % datetime.now().strftime("%Y-%m-%d %H:%M"),
            "> 規則同 market_signals.py：0050 含息回檔觸發 >= 20%% / 極端 >= 30%%（連續 %d 日）、VIX > 30 / > 40、HY OAS > 5%% / > 8%%；"
            "每次最多 1/3、間隔 >= %d 天。訊號日收盤判定、隔日收盤買進；美國指標取前一日以前的值。" % (CONFIRM, MIN_GAP_DAYS),
            "> 樣本期 2009 年後為台股長期多頭，對「單筆投入」有利；樣本少、期間重疊，僅供決定規則參考，非投資建議。"]
    if fixes:
        head.append("> 0050 已自動修正分割跳空：%s。" % "、".join(str(d) for d, _, _ in fixes))
    if jumps:
        head.append("> ⚠️ 0050 仍有無法確認的單日跳空（%s），結果可能失真。" % "、".join(map(str, jumps)))
    oas_start = oas[0][0] if oas else None
    head.append("> HY OAS 資料起點：%s（共 %d 筆）；VIX 起點：%s；0050 起點：%s。"
                % (oas_start or "無資料", len(oas), vix[0][0] if vix else "無", etf[0][0]))
    secs = []
    for name, series in (("0050 含息（2009 起）", etf),
                         ("壓力測試：加權指數・價格（1997 起，含 2000、2008）", twii_px)):
        days = build_days(series, vix, oas, use_oas=True, twii=twii_px)
        cov = sum(1 for x in days if x["oas"] is not None) / float(len(days))
        if cov >= OAS_MIN_COVERAGE:
            note = "三指標；HY OAS 涵蓋 %.0f%% 的交易日，缺值日視為未命中。" % (cov * 100)
        else:
            days = build_days(series, vix, oas, use_oas=False, twii=twii_px)
            note = ("HY OAS 只涵蓋 %.0f%% 的交易日，本樣本只用 VIX 與回檔（HY OAS 視為未命中，命中偏少、等待偏長）；"
                    "因此「命中 3 個 → 2/3」不會出現。" % (cov * 100))
        if series is twii_px:
            note += ("加權指數為價格報酬（不含股息），且 2000 年高點長年未刷新，回檔指標約有一半時間處於命中狀態，"
                     "此時只要 VIX > 30 就會命中 2 個；結果用來看規則在大空頭裡的表現，不代表 0050 實際報酬。")
        secs += analyze_scenario(name, days, note)
    md = render_md(secs, head)
    print(md)
    mp, hp = os.path.join(here, "backtest_combo_report.md"), os.path.join(here, "backtest_combo_report.html")
    with open(mp, "w", encoding="utf-8") as f:
        f.write(md)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(render_html(secs, head))
    print("\n已產生：%s\n已產生：%s" % (mp, hp))
    if "--no-open" not in sys.argv:
        import webbrowser
        webbrowser.open("file:///" + hp.replace("\\", "/"))


if __name__ == "__main__":
    main()
