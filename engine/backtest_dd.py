#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
backtest_dd.py - 台股「距歷史高點回檔」事件研究（只用標準庫；資料沿用 market_signals.fetch_yahoo）

問題：當加權指數 / 0050 從歷史高點回檔達 15%、20%、30% 時，
  1. 這種情況多久出現一次？
  2. 觸發當天進場，之後 20/60/120/250 個交易日報酬如何？
  3. 觸發後還會再跌多少？（分批買進最在意的風險）

定義：
  - 回檔 = (歷史最高收盤 - 當日收盤) / 歷史最高收盤。
  - 0050 同時計算「含息」（Yahoo 還原股價 adjclose）與「價格」兩版；加權指數 Yahoo 無含息版，只有價格報酬
    （價格報酬不含股息：報酬偏低、回檔偏深）。另以 0050 的資料起點切出「加權指數・與 0050 同期」，讓兩者可比。
  - 單日變動 >25% 且接近整數比（1/2、1/4…）、而加權指數當日正常者，判定為股票分割未還原，
    把之前的價格等比例調整接續；無法確認的跳空則在該處切段，各段不跨越比較。
  - 事件 = 回檔第一次跨過門檻的那天。同一波下跌只算一次；之後需「從低點反彈 >=10% 且回檔回到門檻以下」才會計算下一次，
    因此長期低於前高的年代（如 2000-2020 年的加權指數）中，2008、2011、2015 等獨立下跌仍會被納入。
  - 為避免同一輪空頭被重複計算：與前一事件相隔不足 MIN_GAP_DAYS（120 個交易日）者併入同一事件；
    資料開頭 WARMUP_DAYS（250 個交易日）內的事件不計。

用法：python backtest_dd.py [--no-open]
輸出：終端機、同資料夾 backtest_report.md 與 backtest_report.html（預設自動用瀏覽器開啟）
"""
import bisect
import json
import os
import statistics
import sys
import time
import urllib.parse
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_signals as ms  # noqa: E402

THRESHOLDS = (15, 20, 30)
HORIZONS = (20, 60, 120, 250)  # 交易日


REARM_REBOUND = 0.10  # 事件觸發後，需從低點反彈至少 10%，且回檔回到門檻以下，才會計算下一次
WARMUP_DAYS = 250     # 資料開頭的前 250 個交易日不計事件（此時「歷史高點」尚不可靠，例如 0050 從 2009 年大跌中途開始）
MIN_GAP_DAYS = 120    # 與前一個事件相隔不足 120 個交易日者併入同一事件（同一輪空頭的不同腿不重複計算）


# 共用：抓含還原股價的完整日資料、修正分割未還原的跳空（實作在 market_signals.py）
fetch_yahoo_full = ms.fetch_yahoo_full
repair_jumps = ms.repair_jumps


def analyze(rows, thresholds=THRESHOLDS, horizons=HORIZONS, rebound=REARM_REBOUND,
            warmup=WARMUP_DAYS, min_gap=MIN_GAP_DAYS):
    dates = [d for d, _ in rows]
    px = [c for _, c in rows]
    n = len(px)
    peak = px[0]
    armed = {t: True for t in thresholds}
    low = {t: None for t in thresholds}
    open_ev = {t: None for t in thresholds}
    raw = {t: [] for t in thresholds}
    days_in_state = {t: 0 for t in thresholds}
    for i in range(1, n):
        peak = max(peak, px[i])
        dd = (peak - px[i]) / peak * 100.0
        for t in thresholds:
            if dd >= t:
                days_in_state[t] += 1
            ev = open_ev[t]
            if not armed[t]:
                low[t] = min(low[t], px[i])
                if ev is not None:
                    ev["trough"] = max(ev["trough"], dd)
                if dd < t and px[i] >= low[t] * (1.0 + rebound):  # 這一波結束，重新待命
                    armed[t] = True
                    if ev is not None:
                        ev["ongoing"] = False
                        open_ev[t] = None
            if armed[t] and dd >= t:
                ev = {"i": i, "dd": dd, "trough": dd, "ongoing": True}
                raw[t].append(ev)
                open_ev[t] = ev
                armed[t] = False
                low[t] = px[i]
    out = {"dates": dates, "n": n, "years": (dates[-1] - dates[0]).days / 365.25,
           "now_dd": (peak - px[-1]) / peak * 100.0, "by_t": {}}
    for t in thresholds:
        kept = []
        for e in raw[t]:
            if e["i"] < warmup:
                continue
            if kept and e["i"] - kept[-1]["i"] < min_gap:  # 併入前一事件，谷底取較深者
                kept[-1]["trough"] = max(kept[-1]["trough"], e["trough"])
                kept[-1]["ongoing"] = e["ongoing"]
                continue
            kept.append(e)
        evs = []
        for e in kept:
            i = e["i"]
            fwd = {h: (px[i + h] / px[i] - 1.0) if i + h < n else None for h in horizons}
            window = px[i + 1:i + 1 + max(horizons)]
            worst = min(0.0, min(window) / px[i] - 1.0) if window else None  # 從未跌破觸發價則為 0%
            evs.append({"date": dates[i], "dd": e["dd"], "fwd": fwd, "worst": worst,
                        "trough": e["trough"], "ongoing": e["ongoing"],
                        "complete": i + max(horizons) < n})
        out["by_t"][t] = {"events": evs, "pct_days": days_in_state[t] / n * 100.0}
    return out


def split_segments(rows, limit=0.25):
    """台股單日漲跌幅上限約 10%；單日變動超過 limit 視為資料不連續（如股票分割未還原），在該處切開。"""
    segs, breaks, start = [], [], 0
    for i in range(1, len(rows)):
        mv = rows[i][1] / rows[i - 1][1] - 1.0
        if abs(mv) > limit:
            segs.append(rows[start:i])
            breaks.append((rows[i][0], mv))
            start = i
    segs.append(rows[start:])
    return segs, breaks


def analyze_series(rows, ref=None, min_len=60, **kw):
    rows, fixes = repair_jumps(rows, ref)
    segs, breaks = split_segments(rows)
    parts = [analyze(sg, **kw) for sg in segs if len(sg) >= min_len]
    notes = ["資料修正：%s 單日變動 %+.0f%%，但加權指數當日僅 %+.1f%%，判定為股票分割未還原，已把之前的價格等比例調整接續"
             "（不影響報酬與回檔計算）。建議以證交所該日前後收盤價核對。" % (d, mv * 100, rmv * 100)
             for d, mv, rmv in fixes]
    notes += ["資料警告：%s 價格單日變動 %+.0f%%（疑似股票分割未還原，但無法確認），已在該處切開、分段計算；各段不跨越比較。"
              % (d, mv * 100) for d, mv in breaks]
    if not parts:
        raise ValueError("可用資料不足")
    if len(parts) == 1:
        res = parts[0]
    else:
        n = sum(x["n"] for x in parts)
        res = {"dates": [parts[0]["dates"][0], parts[-1]["dates"][-1]], "n": n,
               "years": sum(x["years"] for x in parts), "now_dd": parts[-1]["now_dd"], "by_t": {}}
        for t in parts[0]["by_t"]:
            evs = sorted((e for x in parts for e in x["by_t"][t]["events"]), key=lambda e: e["date"])
            res["by_t"][t] = {"events": evs,
                              "pct_days": sum(x["by_t"][t]["pct_days"] * x["n"] for x in parts) / n}
    res["notes"] = notes
    return res


def _med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _pct(x):
    return "-" if x is None else "%+.1f%%" % (x * 100)


def render(label, res, horizons=HORIZONS):
    L = []
    a = L.append
    a("## %s" % label)
    a("")
    a("資料 %s 至 %s（約 %.1f 年、%d 個交易日）；**目前距歷史高點 %.2f%%**。" % (
        res["dates"][0], res["dates"][-1], res["years"], res["n"], res["now_dd"]))
    for note in res.get("notes", []):
        a("")
        a("> %s %s" % ("ℹ️" if note.startswith("說明") else "⚠️", note))
    for t, blk in res["by_t"].items():
        evs = blk["events"]
        a("")
        a("### 回檔 ≥ %d%%" % t)
        if not evs:
            a("- 歷史上沒有出現過。")
            continue
        a("- 出現 **%d 次**（約每 %.1f 年一次）；處於該狀態的交易日占 %.1f%%" % (
            len(evs), res["years"] / len(evs), blk["pct_days"]))
        a("")
        a("| 持有期（交易日） | 樣本數 | 中位數報酬 | 平均報酬 | 勝率 |")
        a("|---|---|---|---|---|")
        for h in horizons:
            xs = [e["fwd"][h] for e in evs if e["fwd"][h] is not None]
            win = "-" if not xs else "%.0f%%" % (sum(1 for x in xs if x > 0) / len(xs) * 100)
            a("| %d | %d | %s | %s | %s |" % (h, len(xs), _pct(_med(xs)), _pct(_mean(xs)), win))
        worsts = [e["worst"] for e in evs if e["worst"] is not None]
        deeper = [e for e in evs if e["trough"] - e["dd"] >= 10 and not e["ongoing"]]
        done = [e for e in evs if not e["ongoing"]]
        a("")
        a("- 觸發後 250 個交易日內「最大再下跌」：中位數 **%s**，最差 **%s**" % (
            _pct(_med(worsts)), _pct(min(worsts)) if worsts else "-"))
        if done:
            a("- 該週期最終谷底比觸發點再深 10 個百分點以上的比例：**%d / %d**" % (len(deeper), len(done)))
        a("")
        a("| 觸發日 | 觸發時回檔 | 60 日後 | 250 日後 | 之後最大再下跌 | 該週期谷底回檔 |")
        a("|---|---|---|---|---|---|")
        for e in evs:
            a("| %s | %.1f%% | %s | %s | %s | %.1f%%%s |" % (
                e["date"], e["dd"], _pct(e["fwd"].get(60)), _pct(e["fwd"].get(250)),
                _pct(e["worst"]), e["trough"], "（進行中）" if e["ongoing"] else ""))
    return "\n".join(L)


def _cls(x):
    return "" if x is None else ("up" if x > 0 else "down" if x < 0 else "")


def render_html(results, generated):
    from html import escape
    secs = []
    for label, res, err in results:
        if err:
            secs.append('<section><h2>%s</h2><p class="err">資料取得失敗：%s</p></section>' % (escape(label), escape(err)))
            continue
        cards = []
        for t, blk in res["by_t"].items():
            evs = blk["events"]
            if not evs:
                cards.append('<div class="card"><h3>回檔 ≥ %d%%</h3><p class="mu">歷史上沒有出現過。</p></div>' % t)
                continue
            rows = []
            for h in HORIZONS:
                xs = [e["fwd"][h] for e in evs if e["fwd"][h] is not None]
                win = "-" if not xs else "%.0f%%" % (sum(1 for x in xs if x > 0) / len(xs) * 100)
                md, mn = _med(xs), _mean(xs)
                rows.append('<tr><td>%d</td><td class="n">%d</td><td class="n %s">%s</td><td class="n %s">%s</td><td class="n">%s</td></tr>'
                            % (h, len(xs), _cls(md), _pct(md), _cls(mn), _pct(mn), win))
            worsts = [e["worst"] for e in evs if e["worst"] is not None]
            done = [e for e in evs if not e["ongoing"]]
            deeper = [e for e in done if e["trough"] - e["dd"] >= 10]
            scale = max([60.0] + [e["trough"] for e in evs])
            evrows = []
            for e in evs:
                left = e["dd"] / scale * 100.0
                width = max((e["trough"] - e["dd"]) / scale * 100.0, 0.6)
                evrows.append(
                    '<tr><td>%s</td><td class="n">%.1f%%</td><td class="n %s">%s</td><td class="n %s">%s</td>'
                    '<td class="n down">%s</td><td class="bar"><div class="track"><i class="seg%s" style="left:%.1f%%;width:%.1f%%"></i>'
                    '<b style="left:%.1f%%"></b></div><span>谷底 %.1f%%%s</span></td></tr>'
                    % (e["date"], e["dd"], _cls(e["fwd"].get(60)), _pct(e["fwd"].get(60)),
                       _cls(e["fwd"].get(250)), _pct(e["fwd"].get(250)), _pct(e["worst"]),
                       " ongoing" if e["ongoing"] else "", left, width, left, e["trough"],
                       "（進行中）" if e["ongoing"] else ""))
            cards.append(
                '<div class="card"><h3>回檔 ≥ %d%%</h3>'
                '<div class="stats"><div><b>%d</b><span>歷史次數</span></div>'
                '<div><b>%.1f</b><span>約每幾年一次</span></div>'
                '<div><b>%.1f%%</b><span>處於該狀態的交易日</span></div></div>'
                '<div class="scroll"><table><tr><th>持有期（交易日）</th><th>樣本</th><th>中位數</th><th>平均</th><th>勝率</th></tr>%s</table></div>'
                '<p class="key">觸發後 250 日內<b>最大再下跌</b>：中位數 <b class="down">%s</b>，最差 <b class="down">%s</b></p>'
                '%s'
                '<details><summary>逐次明細（%d 次）</summary><div class="scroll"><table class="ev">'
                '<tr><th>觸發日</th><th>觸發時</th><th>60 日後</th><th>250 日後</th><th>之後最大再下跌</th><th>→ 週期谷底</th></tr>%s</table></div></details></div>'
                % (t, len(evs), res["years"] / len(evs), blk["pct_days"], "".join(rows),
                   _pct(_med(worsts)), _pct(min(worsts)) if worsts else "-",
                   ('<p class="key">該週期最終谷底比觸發點再深 10 個百分點以上：<b>%d / %d</b> 次</p>' % (len(deeper), len(done))) if done else "",
                   len(evs), "".join(evrows)))
        warns = "".join('<p class="warn">%s %s</p>' % ("ℹ️" if n_.startswith("說明") else "⚠️", escape(n_))
                        for n_ in res.get("notes", []))
        secs.append('<section><h2>%s</h2><p class="mu">資料 %s 至 %s（約 %.1f 年、%d 個交易日）｜<b>目前距歷史高點 %.2f%%</b></p>%s<div class="grid">%s</div></section>'
                    % (escape(label), res["dates"][0], res["dates"][-1], res["years"], res["n"], res["now_dd"], warns, "".join(cards)))
    css = """
:root{--bg:#f6f7f9;--card:#fff;--tx:#1b1f24;--mu:#5d6773;--bd:#e1e5ea;--up:#c0392b;--down:#2f7d4f;--ac:#2b5fd9;--seg:#e6a23c}
@media(prefers-color-scheme:dark){:root{--bg:#14171b;--card:#1d2127;--tx:#e8ebef;--mu:#9aa5b1;--bd:#2c323a;--up:#ff8a80;--down:#6fcf97;--ac:#7aa2ff;--seg:#f2b94b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.5 "Segoe UI","Microsoft JhengHei",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 2px}h3{font-size:16px;margin:0 0 10px}
.mu{color:var(--mu);font-size:13px;margin:2px 0 12px}.warn{background:var(--card);border:1px solid var(--seg);border-radius:8px;padding:8px 12px;font-size:13px;margin:0 0 12px}.err{color:var(--up)}
.note{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:10px 14px;font-size:13px;color:var(--mu)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(480px,100%),1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px;min-width:0}
.stats{display:flex;gap:10px;margin-bottom:12px}.stats div{flex:1;border:1px solid var(--bd);border-radius:8px;padding:6px 8px;text-align:center}
.stats b{display:block;font-size:20px}.stats span{font-size:12px;color:var(--mu)}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}th{text-align:left;color:var(--mu);font-weight:600;padding:4px 6px;border-bottom:1px solid var(--bd);white-space:nowrap}
td{padding:4px 6px;border-bottom:1px solid var(--bd);white-space:nowrap}td.n{text-align:right;font-variant-numeric:tabular-nums}
.up{color:var(--up)}.down{color:var(--down)}.key{margin:10px 0 4px;font-size:14px}
details{margin-top:10px}summary{cursor:pointer;color:var(--ac);font-size:13px}
td.bar{min-width:150px}.track{position:relative;height:8px;background:var(--bd);border-radius:4px;margin-bottom:2px}
.seg{position:absolute;top:0;bottom:0;background:var(--seg);border-radius:4px}.seg.ongoing{opacity:.45}
.track b{position:absolute;top:-3px;width:2px;height:14px;background:var(--tx);opacity:.6}td.bar span{font-size:11px;color:var(--mu)}
footer{color:var(--mu);font-size:12px;margin-top:22px}
"""
    return ('<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>台股回檔事件研究</title><style>%s</style></head><body><main><h1>台股回檔事件研究</h1>'
            '<p class="mu">產生時間 %s｜資料：Yahoo Finance</p>'
            '<p class="note">各段標題註明<b>含息</b>或<b>價格</b>：價格報酬不含股息，報酬偏低、回檔偏深；加權指數「全期」的歷史高點長年未刷新，結果偏悲觀，請以「與 0050 同期」對照。同一波下跌每個門檻只算第一次跨過的那天；需從低點反彈 ≥10%% 且回檔回到門檻以下，才會計算下一次；相隔不足 120 個交易日的事件併入同一次（避免同一輪空頭重複計算），資料開頭 250 個交易日不計。「週期谷底」指該波下跌的最深回檔。'
            '樣本數少，僅供決定門檻時參考，非投資建議。紅色為上漲、綠色為下跌（台股慣例）。條狀圖：黑線＝觸發時回檔，橘色＝觸發後到該週期谷底「還會再跌」的幅度。</p>%s'
            '<footer>由 backtest_dd.py 產生</footer></main></body></html>') % (css, escape(generated), "".join(secs))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    here = os.path.dirname(os.path.abspath(__file__))
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    parts = ["# 台股回檔事件研究", "", "產生時間 %s" % generated, "",
             "> 各段標題註明「含息」或「價格」：價格報酬**不含股息**（台股長期股息約數 %/年），報酬偏低、回檔偏深。"
             "加權指數「全期」的歷史高點長年未刷新，結果偏悲觀，請以「與 0050 同期」對照。樣本數少，僅供參考，非投資建議。", ""]
    results = []

    def run(label, rows, ref=None, extra=()):
        try:
            res = analyze_series(rows, ref=ref)
            res["notes"] = list(extra) + res["notes"]
            results.append((label, res, None))
            parts.append(render(label, res))
        except Exception as e:  # noqa: BLE001
            fail(label, "%s: %s" % (type(e).__name__, e))
            return
        parts.append("")

    def fail(label, err):
        results.append((label, None, err))
        parts.append("## %s\n\n資料取得失敗：%s\n" % (label, err))

    twii = etf = None
    try:
        rows, prov, _, _ = fetch_yahoo_full("^TWII")
        twii = [(d, c) for d, c, _ in (rows[:-1] if prov else rows)]  # 去掉盤中暫值
    except Exception as e:  # noqa: BLE001
        twii_err = "%s: %s" % (type(e).__name__, e)
    try:
        rows, prov, splits, n_div = fetch_yahoo_full("0050.TW")
        etf = rows[:-1] if prov else rows
    except Exception as e:  # noqa: BLE001
        etf_err = "%s: %s" % (type(e).__name__, e)

    if etf:
        sp = "、".join("%s（%s）" % x for x in splits) or "無"
        base = ["說明：Yahoo 記錄的分割事件：%s；配息紀錄 %d 筆。" % (sp, n_div)]
        if twii is None:
            base.append("資料警告：加權指數取得失敗，無法確認分割跳空，只能切段處理。")
        tr_extra = base + ([] if n_div else ["資料警告：Yahoo 未回傳配息紀錄，「含息」序列可能等同價格序列。"])
        run("元大台灣50 (0050.TW)｜含息（還原股價）", [(d, a) for d, _, a in etf], twii, tr_extra)
        run("元大台灣50 (0050.TW)｜價格（不含息）", [(d, c) for d, c, _ in etf], twii, base)
    else:
        fail("元大台灣50 (0050.TW)", etf_err)
    if twii:
        run("加權指數 (^TWII)｜全期・價格", twii)
        if etf:
            start = etf[0][0]
            run("加權指數 (^TWII)｜與 0050 同期（%s 起）・價格" % start, [r for r in twii if r[0] >= start],
                extra=["說明：只取與 0050 相同的起點，起點之前的高點不計入「歷史高點」，用來和 0050 直接比較。"])
    else:
        fail("加權指數 (^TWII)", twii_err)

    text = "\n".join(parts)
    print(text)
    md_path = os.path.join(here, "backtest_report.md")
    html_path = os.path.join(here, "backtest_report.html")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(text)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_html(results, generated))
    print("\n已產生：%s\n已產生：%s" % (md_path, html_path))
    if "--no-open" not in sys.argv:
        import webbrowser
        webbrowser.open("file:///" + html_path.replace("\\", "/"))


if __name__ == "__main__":
    main()
