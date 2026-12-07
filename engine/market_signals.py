#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
market_signals.py - 買點分批指標查詢工具（只用 Python 標準庫，免安裝套件）

查詢判斷指標「最近 N 個交易日」(預設 3) 的即時數值，並依《買點分批規格.md》判斷：
  1. VIX（Yahoo Finance ^VIX）              觸發 > 30，極端 > 40
  2. 0050 距歷史高點回檔・含息（Yahoo 0050.TW 還原股價） 觸發 >= 20%，極端 >= 30%，需連續 2 日達標
  3. 高收益債利差 HY OAS（FRED BAMLH0A0HYM2） 觸發 > 5.00，極端 > 8.00（單位 %）

用法：
  python market_signals.py              # 最近 3 日
  python market_signals.py --days 5     # 最近 5 日
  python market_signals.py --json       # JSON 輸出
  python market_signals.py --html       # 產生 report.html 與 prompt_for_opus.md，並開啟瀏覽器
  python market_signals.py --html --opus  # 另外請 Claude Opus（claude CLI）寫投資建議並存檔

  4. 台股波動率（加權指數 20 日已實現，年化）   觸發 > 歷史 P90，極端 > P97.5（2026-11 補強，TW_VOL）
2026-11 補強：單一指標極端目標 2/3（原 3/3，EXTREME_ALONE_CAP）、慢速型節奏（SLOW_MODE）；三項都可在設定區關閉。

下跌類型：依 VIX 飆升幅度與 HY OAS（信用）判斷「快速型 / 慢速型」，快速型會提醒立刻加買一批（門檻見 DROP_TYPE，未經回測）。
買進紀錄：同資料夾 purchases.csv（日期,投入比例%,備註），工具會算出已投入比例、距上次買進天數與建議動作。
本工具為方法論輔助，非投資建議。
"""
import argparse
import bisect
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TIMEOUT = 20
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) market-signals-tool/1.0",
    "Accept": "*/*",
}

# strict=True 表示「大於」；False 表示「大於等於」
INDICATORS = {
    "VIX": {
        "label": "VIX 恐慌指數",
        "unit": "",
        "trigger": 30.0, "extreme": 40.0, "strict": True,
        "rule": "觸發 > 30 / 極端 > 40",
        "fmt": "{:.2f}",
    },
    "DD": {
        "label": "0050 距歷史高點回檔（含息）",
        "unit": "%",
        "trigger": 20.0, "extreme": 30.0, "strict": False,
        "rule": "觸發 >= 20% / 極端 >= 30%（連續 2 日達標才計入）",
        "fmt": "{:.2f}",
    },
    "OAS": {
        "label": "HY OAS 高收益債利差",
        "unit": "%",
        "trigger": 5.00, "extreme": 8.00, "strict": True,
        "rule": "觸發 > 5.00% (500bp) / 極端 > 8.00% (800bp)",
        "fmt": "{:.2f}",
    },
}

STATUS_NORMAL, STATUS_HIT, STATUS_EXTREME = "未觸發", "觸發", "極端"
STATUS_PENDING = "達標待確認"  # 當日達標，但未連續 CONFIRM_DAYS 日，不計入命中
RANK = {STATUS_NORMAL: 0, STATUS_HIT: 1, STATUS_EXTREME: 2}
CONFIRM_DAYS = 2     # 0050 回檔需連續幾個交易日達標才計入命中（避免在門檻上下閃動）
LEDGER_FILE = "purchases.csv"
MIN_GAP_DAYS = 14    # 批次間隔下限（規格：2-4 週）；想更保守可改成 28

# ---------------------------------------------------------------- 2026-11 規則補強
# 三項補強各自可關閉（設 False / enabled=False 即回到原規則）。門檻為起始值，請用「組合規則回測」頁比較新舊規則。
EXTREME_ALONE_CAP = True   # 補強 1a：單一指標達極端、沒有其他命中 → 目標 2/3（原規則 3/3）；極端 + 另 1 個命中才到 3/3

TW_VOL = {                 # 補強 1b：台股本地恐慌指標（VIXTWN 的替代：加權指數已實現波動率）
    "enabled": True,
    "window": 20,          # 20 個交易日的日報酬標準差，年化（x √252）
    "trigger_pct": 90.0,   # 觸發：高於歷史第 90 百分位
    "extreme_pct": 97.5,   # 極端：高於歷史第 97.5 百分位
    "min_history": 750,    # 至少累積約 3 年資料才計算分位數
    # 2026-11-24 修正：已實現波動率不分漲跌、且落後 window 個交易日（崩跌後的反彈日也會推高它），
    # 單獨達極端時不應把目標拉到 2/3。
    "extreme_counts": False,  # False：達極端也只算「命中」，不觸發極端規則（極端規則只留給 VIX、0050 回檔、HY OAS）
    "min_dd": 10.0,           # 0050 回檔 >= 此值（%）才計入命中，避免大漲行情的波動被當成恐慌；設 0 即不限制
}

SLOW_MODE = {              # 補強 2：看信用惡化的「速度」→ 慢速型節奏
    "enabled": True,
    "oas_rise": 1.00,      # HY OAS 較近 rise_window 筆最低值上升 >= 1.00 個百分點（約 20 個交易日內 +100bp），或
    "oas_level": 4.00,     # HY OAS > 4.00% → 進入慢速型
    "rise_window": 21,
    "gap_days": 28,        # 慢速型批次間隔（天）
    "batch": 100.0 / 6,    # 慢速型每批上限（%）
    "hold_last": 100.0 / 3,  # 慢速型期間保留的比例（累計上限 = 100 - hold_last）
    "release_off_peak": 0.50,  # HY OAS 自近 peak_window 筆高點回落 >= 0.50 個百分點，才動用保留的部分
    "peak_window": 60,
}

if TW_VOL["enabled"]:
    INDICATORS["TWVOL"] = {
        "label": "台股波動率（加權指數 %d 日已實現，年化）" % TW_VOL["window"],
        "unit": "%",
        "trigger": None, "extreme": None, "strict": True,  # 執行時依歷史分位數填入
        "rule": "觸發 > 歷史第 %g 百分位 / 極端 > 第 %g 百分位" % (TW_VOL["trigger_pct"], TW_VOL["extreme_pct"]),
        "fmt": "{:.2f}",
    }


def http_get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="replace")


_YCACHE = {}
_GAPS = {}   # symbol -> 近期 Yahoo 回傳收盤為空值、快取也沒有的日期
GAP_WARN_DAYS = 14

# ---------------------------------------------------------------- 本地快取（data/cache/）
# 已公布後不會再變的資料存在本地，下次只抓新增的部分：
#   - Yahoo 日資料：增量抓最近 YAHOO_OVERLAP_DAYS 天，和快取重疊的日期比對收盤與還原股價；
#     不一致（配息、分割使還原股價整段重算，或 Yahoo 修正資料）就整段重抓。每 FULL_REFRESH_DAYS 天強制整段重抓一次。
#     盤中暫值不寫入快取。快取有、新回應缺少（或收盤為空值）的日期一律保留。
#   - FRED：增量抓最近 FRED_OVERLAP_DAYS 天並覆蓋（近期數值可能被修正）；FRED 刪掉的舊資料會保留在快取。
#   - Cboe Put/Call、證交所融資：每日數字公布後不變，以日期為鍵快取，只抓沒有的日期。
DISK_CACHE = True
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "cache")
FULL_REFRESH_DAYS = 30
YAHOO_OVERLAP_DAYS = 14
FRED_OVERLAP_DAYS = 30
FETCH_LOG = []   # 本次程序實際發出的請求（給「載入時間」說明與測試用）


def _cache_file(name):
    import re as _re
    return os.path.join(CACHE_DIR, _re.sub(r"[^A-Za-z0-9._-]", "_", name) + ".json")


def load_cache(name):
    if not DISK_CACHE:
        return None
    try:
        with open(_cache_file(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_cache(name, obj):
    if not DISK_CACHE:
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        path = _cache_file(name)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)   # 原子寫入，避免寫到一半的檔案
    except OSError:
        pass


def clear_disk_cache():
    """刪除 data/cache/ 下的快取檔，回傳刪除數量。"""
    n = 0
    if os.path.isdir(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            if f.endswith(".json") or f.endswith(".tmp"):
                try:
                    os.remove(os.path.join(CACHE_DIR, f))
                    n += 1
                except OSError:
                    pass
    return n


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def to_float(x):
    try:
        return float(str(x).replace(",", "").replace("%", "").strip())
    except ValueError:
        return None


def _yahoo_raw(symbol, period1):
    """抓 Yahoo 日資料（含還原股價與配息、分割事件）。回傳 (rows, provisional, splits, div_dates)。"""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=1d&period1=%d&period2=%d"
           "&events=div%%2Csplit" % (urllib.parse.quote(symbol), int(period1), int(time.time()) + 86400))
    FETCH_LOG.append(("yahoo", symbol, "full" if period1 == 0 else "incremental"))
    result = json.loads(http_get(url))["chart"]["result"][0]
    meta = result.get("meta", {})
    offset = meta.get("gmtoffset", 0)
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    ts_list = result.get("timestamp") or []
    closes = quote.get("close") or [None] * len(ts_list)
    adj = ((result["indicators"].get("adjclose") or [{}])[0].get("adjclose")) or [None] * len(closes)
    by_date, empty = {}, set()
    for ts, c, a in zip(ts_list, closes, adj):
        d = datetime.fromtimestamp(ts + offset, tz=timezone.utc).date()
        if c is None:
            empty.add(d)
            continue
        by_date[d] = (float(c), float(a) if a is not None else float(c))  # 同日重複時保留最後一筆
    rows = [(d, c, a) for d, (c, a) in sorted(by_date.items())]
    cutoff = datetime.now().date() - timedelta(days=GAP_WARN_DAYS)
    _GAPS[symbol] = sorted(d for d in empty - set(by_date) if d >= cutoff)
    # 防呆：最近幾筆若日期間隔過大，代表拿到的不是日資料（農曆年休市最長約 10 天，故門檻設 20）
    tail = rows[-6:]
    if any((tail[i][0] - tail[i - 1][0]).days > 20 for i in range(1, len(tail))):
        raise ValueError("%s 回傳的不是日資料（日期間隔異常），已中止以免算錯" % symbol)
    events = result.get("events") or {}
    splits = sorted((datetime.fromtimestamp(int(v.get("date", k)) + offset, tz=timezone.utc).date(),
                     v.get("splitRatio") or "%s:%s" % (v.get("numerator"), v.get("denominator")))
                    for k, v in (events.get("splits") or {}).items())
    divs = sorted(datetime.fromtimestamp(int(v.get("date", k)) + offset, tz=timezone.utc).date()
                  for k, v in (events.get("dividends") or {}).items())
    provisional = False
    reg = meta.get("currentTradingPeriod", {}).get("regular", {})
    if rows and reg.get("start") and reg.get("end"):
        start_d = datetime.fromtimestamp(reg["start"] + offset, tz=timezone.utc).date()
        provisional = (time.time() < reg["end"]) and rows[-1][0] == start_d
    return rows, provisional, splits, divs


def _same(a, b, tol):
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-12)


def _yahoo_incremental(symbol, cache):
    """回傳 (rows, provisional, splits, divs) 或 None（需要整段重抓）。"""
    old = [(_d(d), c, a) for d, c, a in cache["rows"]]
    if not old:
        return None
    since = old[-1][0] - timedelta(days=YAHOO_OVERLAP_DAYS)
    p1 = int(datetime(since.year, since.month, since.day, tzinfo=timezone.utc).timestamp())
    new, prov, nsplits, ndivs = _yahoo_raw(symbol, p1)
    if not new:
        return None
    oldmap = {d: (c, a) for d, c, a in old}
    overlap = [(oldmap[d], (c, a)) for d, c, a in new if d in oldmap]
    if len(overlap) < 3:
        return None
    if not all(_same(o[0], n[0], 1e-4) and _same(o[1], n[1], 1e-5) for o, n in overlap):
        return None   # 配息 / 分割使還原股價重算，或 Yahoo 修正資料 → 整段重抓
    first_new = new[0][0]
    rows = [r for r in old if r[0] < first_new] + new
    splits = sorted(set((_d(d), r) for d, r in cache.get("splits", [])) | set(nsplits))
    divs = sorted(set(_d(d) for d in cache.get("divs", [])) | set(ndivs))
    return rows, prov, splits, divs


def _keep_cached(old, new):
    """把快取有、新回應沒有的日期補回。若還原股價或分割使數值整段重算，
    依前一個共同日期的新舊比例換算。old / new = [(date, close, adjclose)]。"""
    merged = {d: (c, a) for d, c, a in new}
    fc = fa = 1.0
    for d, c, a in old:
        if d in merged:
            fc = merged[d][0] / c if c else 1.0
            fa = merged[d][1] / a if a else 1.0
        else:
            merged[d] = (c * fc, a * fa)
    return [(d, c, a) for d, (c, a) in sorted(merged.items())]


def gap_note(symbol):
    days = _GAPS.get(symbol)
    return "⚠️ Yahoo %s 收盤為空值：%s" % (symbol, "、".join(str(d) for d in days)) if days else ""


def fetch_yahoo_full(symbol):
    """完整日資料，含還原股價（adjclose：Yahoo 依配息與分割回溯調整）與分割、配息事件。
    回傳 (rows, provisional, splits, n_div)；rows = [(date, close, adjclose)]，splits = [(date, 比例字串)]。
    有本地快取時只增量抓最近幾天（見 DISK_CACHE 說明）。"""
    if symbol in _YFULL:
        return _YFULL[symbol]
    today = datetime.now().date()
    cache = load_cache("yahoo_" + symbol)
    res, full = None, True
    if cache and (today - _d(cache["full_at"])).days < FULL_REFRESH_DAYS:
        try:
            res = _yahoo_incremental(symbol, cache)
            full = res is None
        except Exception:  # noqa: BLE001
            res = None
    if res is None:
        res = _yahoo_raw(symbol, 0)
    rows, prov, splits, divs = res
    if cache:
        rows = _keep_cached([(_d(d), c, a) for d, c, a in cache["rows"]], rows)
        have = {r[0] for r in rows}
        _GAPS[symbol] = [d for d in _GAPS.get(symbol, []) if d not in have]
    keep = rows[:-1] if prov else rows   # 盤中暫值不寫入快取
    save_cache("yahoo_" + symbol, {
        "full_at": today.isoformat() if full else cache["full_at"],
        "rows": [(d.isoformat(), c, a) for d, c, a in keep],
        "splits": [(d.isoformat(), r) for d, r in splits], "divs": [d.isoformat() for d in divs]})
    _YFULL[symbol] = (rows, prov, splits, len(divs))
    return _YFULL[symbol]


def fetch_intraday(symbol, interval="5m"):
    """當日（最近一個交易日）的盤中走勢，不快取。回傳 dict：
    rows=[(datetime 當地時間, 價格, 成交量)]、prev_close、last、high、low、day、state（盤中 / 已收盤 / 盤前）、as_of。"""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=%s&range=1d&includePrePost=false"
           % (urllib.parse.quote(symbol), interval))
    FETCH_LOG.append(("yahoo", symbol, "intraday"))
    result = json.loads(http_get(url))["chart"]["result"][0]
    meta = result.get("meta", {})
    offset = meta.get("gmtoffset", 0)
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    ts_list = result.get("timestamp") or []
    closes = quote.get("close") or [None] * len(ts_list)
    vols = quote.get("volume") or [None] * len(ts_list)
    rows = []
    for ts, c, v in zip(ts_list, closes, vols):
        if c is None:
            continue
        rows.append((datetime.fromtimestamp(ts + offset, tz=timezone.utc).replace(tzinfo=None), float(c), v or 0))
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    last = meta.get("regularMarketPrice") or (rows[-1][1] if rows else None)
    reg = meta.get("currentTradingPeriod", {}).get("regular", {})
    now = time.time()
    if reg.get("start") and reg.get("end") and reg["start"] <= now < reg["end"] and rows:
        state = "盤中"
    elif rows:
        state = "已收盤"
    else:
        state = "盤前（尚無今日資料）"
    as_of = meta.get("regularMarketTime")
    return {"rows": rows, "prev_close": float(prev) if prev else None, "last": float(last) if last else None,
            "high": max((r[1] for r in rows), default=None), "low": min((r[1] for r in rows), default=None),
            "volume": sum(r[2] for r in rows), "day": rows[-1][0].date().isoformat() if rows else None,
            "state": state,
            "as_of": datetime.fromtimestamp(as_of + offset, tz=timezone.utc).strftime("%Y-%m-%d %H:%M") if as_of else None,
            "session": [datetime.fromtimestamp(reg[k] + offset, tz=timezone.utc).replace(tzinfo=None).isoformat()
                        for k in ("start", "end")] if reg.get("start") and reg.get("end") else None}


RANGE_DAYS = {"5d": 7, "1mo": 31, "3mo": 92, "6mo": 183, "1y": 366, "2y": 731, "5y": 1827}


def fetch_yahoo(symbol, rng):
    """回傳 (rows, provisional)；rows = [(date, close)]，provisional 表示最後一筆為盤中暫值。
    由 fetch_yahoo_full 的同一份資料切出（同一檔不同期間不再各抓一次）。"""
    if (symbol, rng) in _YCACHE:
        return _YCACHE[(symbol, rng)]
    rows, prov, _, _ = fetch_yahoo_full(symbol)
    closes = [(d, c) for d, c, _ in rows]
    if rng != "max":
        cutoff = datetime.now().date() - timedelta(days=RANGE_DAYS.get(rng, 366))
        closes = [r for r in closes if r[0] >= cutoff]
    _YCACHE[(symbol, rng)] = (closes, prov)
    return closes, prov


_FRED = {}


def _fred_raw(series_id, cosd):
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=%s&cosd=%s" % (series_id, cosd)
    FETCH_LOG.append(("fred", series_id, cosd))
    reader = csv.reader(io.StringIO(http_get(url)))
    next(reader, None)  # header
    rows = []
    for rec in reader:
        if len(rec) < 2 or rec[1] in ("", "."):
            continue
        rows.append((datetime.strptime(rec[0], "%Y-%m-%d").date(), float(rec[1])))
    return sorted(rows)


def fetch_fred(series_id, lookback_days=45):
    """回傳 rows = [(date, value)]（FRED 缺值以 '.' 表示，會略過）。同一程序內只抓一次，跨次使用本地快取增量更新。"""
    if series_id not in _FRED:
        today = datetime.now().date()
        cache = load_cache("fred_" + series_id)
        old = [(_d(d), v) for d, v in cache["rows"]] if cache else []
        full = not old or (today - _d(cache["full_at"])).days >= FULL_REFRESH_DAYS
        # 月資料（非農、CPI…）每次公布會修正前兩個月，重疊期要拉長，才會抓到修正後的數字
        overlap = FRED_OVERLAP_DAYS
        if len(old) >= 2 and (old[-1][0] - old[-2][0]).days >= 25:
            overlap = 120
        cosd = "1900-01-01" if full else (old[-1][0] - timedelta(days=overlap)).isoformat()
        new = _fred_raw(series_id, cosd)
        if new:
            rows = [r for r in old if r[0] < new[0][0]] + new   # 新資料覆蓋重疊期；FRED 已刪除的舊資料保留
        else:
            rows = old
        save_cache("fred_" + series_id, {"full_at": today.isoformat() if full or not cache else cache["full_at"],
                                         "rows": [(d.isoformat(), v) for d, v in rows]})
        _FRED[series_id] = rows
    start = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).date()
    return [r for r in _FRED[series_id] if r[0] >= start]


_YFULL = {}


def repair_jumps(rows, ref=None, limit=0.25, tol=0.03, ref_limit=0.10):
    """單日變動超過 limit、接近整數比（1/2、1/4…或其倒數），且參考指數（ref）當日變動 < ref_limit 者，
    判定為股票分割未還原：把跳空之前的價格乘上該比例接續。無法確認者原樣保留（之後由 split_segments 切段）。
    回傳 (rows, fixes)；fixes = [(date, 單日變動, 參考指數當日變動)]。"""
    if not ref:
        return rows, []
    rdates = [d for d, _ in ref]
    rpx = [c for _, c in ref]
    fixes = []
    for i in range(1, len(rows)):
        r = rows[i][1] / rows[i - 1][1]
        if abs(r - 1.0) <= limit:
            continue
        big = 1.0 / r if r < 1 else r
        m = round(big)
        if m < 2 or abs(big - m) / m > tol:
            continue
        j = bisect.bisect_left(rdates, rows[i][0])
        if j == 0 or j >= len(rdates) or rdates[j] != rows[i][0]:
            continue  # 參考指數當天沒資料，無法確認
        ref_mv = rpx[j] / rpx[j - 1] - 1.0
        if abs(ref_mv) >= ref_limit:
            continue
        fixes.append((i, r, rows[i][0], ref_mv))
    if not fixes:
        return rows, []
    out = [list(x) for x in rows]
    for i, r, _, _ in fixes:
        for k in range(i):
            out[k][1] *= r
    return [tuple(x) for x in out], [(d, r - 1.0, mv) for _, r, d, mv in fixes]


def classify(key, value):
    cfg = INDICATORS[key]
    cmp = (lambda v, t: v > t) if cfg["strict"] else (lambda v, t: v >= t)
    if cmp(value, cfg["extreme"]):
        return STATUS_EXTREME
    if cmp(value, cfg["trigger"]):
        return STATUS_HIT
    return STATUS_NORMAL


def classify_by(value, trigger, extreme, strict=True):
    """門檻由參數給定的分類（動態門檻的指標與回測用）。"""
    cmp = (lambda v, t: v > t) if strict else (lambda v, t: v >= t)
    if extreme is not None and cmp(value, extreme):
        return STATUS_EXTREME
    if trigger is not None and cmp(value, trigger):
        return STATUS_HIT
    return STATUS_NORMAL


def percentile(sorted_vals, q):
    """最近秩法分位數；sorted_vals 須已排序，q 為 0-100。"""
    if not sorted_vals:
        return None
    k = int(round(q / 100.0 * (len(sorted_vals) - 1)))
    return sorted_vals[max(0, min(len(sorted_vals) - 1, k))]


def realized_vol(rows, window=None):
    """rows = [(date, close)] → [(date, 年化已實現波動率 %)]。"""
    import math
    window = window or TW_VOL["window"]
    rets = [(rows[i][0], math.log(rows[i][1] / rows[i - 1][1])) for i in range(1, len(rows))
            if rows[i - 1][1] > 0 and rows[i][1] > 0]
    out = []
    for i in range(window - 1, len(rets)):
        w = [r for _, r in rets[i - window + 1:i + 1]]
        m = sum(w) / window
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / (window - 1))
        out.append((rets[i][0], sd * math.sqrt(252) * 100.0))
    return out


def twvol_statuses(vols):
    """擴張視窗分位數：門檻只用「當日以前」的資料計算（回測不偷看未來）。
    回傳 [(date, vol, status, trigger, extreme)]；歷史不足 min_history 筆時 status / 門檻為 None。"""
    c, hist, out = TW_VOL, [], []
    for d, v in vols:
        if len(hist) >= c["min_history"]:
            t, e = percentile(hist, c["trigger_pct"]), percentile(hist, c["extreme_pct"])
            out.append((d, v, classify_by(v, t, e), t, e))
        else:
            out.append((d, v, None, None, None))
        bisect.insort(hist, v)
    return out


def slow_mode_state(oas, force=False):
    """oas = [(date, value)]（由舊到新，只會用到最後 peak_window 筆）。force=True 表示其他規則已判定信用惡化。"""
    c = SLOW_MODE
    if not c["enabled"] or not oas:
        return {"active": False, "released": False, "fact": ""}
    vals = [x for _, x in oas[-c["peak_window"]:]]
    o = vals[-1]
    rise = o - min(vals[-c["rise_window"]:])
    peak = max(vals)
    off = peak - o
    active = force or rise >= c["oas_rise"] or o > c["oas_level"]
    released = active and off >= c["release_off_peak"]
    fact = ("慢速型檢查：HY OAS %.2f%%（門檻 > %.2f%%）、近 %d 筆上升 %+.2f（門檻 +%.2f）、自近 %d 筆高點 %.2f%% 回落 %.2f"
            "（門檻 %.2f）→ %s" % (o, c["oas_level"], c["rise_window"], rise, c["oas_rise"], len(vals), peak, off,
                                 c["release_off_peak"],
                                 ("慢速型，" + ("可動用保留的 1/3" if released else "保留最後 1/3")) if active else "未啟動"))
    return {"active": active, "released": released, "oas": o, "rise": rise, "off_peak": off, "fact": fact}


def classify_confirmed(key, values, n=CONFIRM_DAYS, gaps=None):
    """連續 n 日確認：狀態取最近 n 日中最弱的一級；當日達標但未確認者標為「達標待確認」。
    gaps[i] = True 表示第 i 筆與前一筆之間缺了交易日，此時視窗不連續，不予確認。
    回傳長度 len(values) - n + 1 的狀態清單，對齊 values[n-1:]。"""
    raw = [classify(key, x) for x in values]
    gaps = gaps or [False] * len(values)
    out = []
    for i in range(n - 1, len(values)):
        conf = min(raw[i - n + 1:i + 1], key=RANK.get)
        if any(gaps[i - n + 2:i + 1]):
            conf = STATUS_NORMAL
        if conf == STATUS_NORMAL and raw[i] != STATUS_NORMAL:
            conf = STATUS_PENDING
        out.append(conf)
    return out


def build_series(days):
    """回傳 {key: {"rows": [(date, value, status)], "note": str, "error": str|None}}。"""
    out = {}

    # VIX
    try:
        rows, prov = fetch_yahoo("^VIX", "1mo")
        rows = rows[-days:]
        out["VIX"] = {
            "rows": [(d, v, classify("VIX", v)) for d, v in rows],
            "note": "；".join(x for x in (gap_note("^VIX"), "最後一筆為盤中暫值" if prov else "") if x),
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        out["VIX"] = {"rows": [], "note": "", "error": "%s: %s" % (type(e).__name__, e)}

    # 0050 含息回檔：用還原股價（含配息）與完整歷史算歷史高點；以加權指數確認分割跳空（同 backtest_dd.py）
    try:
        rows, prov, _, _ = fetch_yahoo_full("0050.TW")
        adj = [(d, a) for d, _, a in rows]
        twii_dates = None
        try:
            twii, _, _, _ = fetch_yahoo_full("^TWII")
            twii_dates = [d for d, _, _ in twii]
            adj, fixes = repair_jumps(adj, [(d, c) for d, c, _ in twii])
        except Exception:  # noqa: BLE001
            fixes = None
        running_max, peak_d, dd_rows = 0.0, None, []
        for d, a in adj:
            if a > running_max:
                running_max, peak_d = a, d
            dd_rows.append((d, (running_max - a) / running_max * 100.0))
        tail = dd_rows[-(days + CONFIRM_DAYS - 1):]
        # 以加權指數的交易日檢查 0050 是否缺資料（Yahoo 偶有漏日），缺日時不跨越缺口確認
        missing, gaps = [], [False] * len(tail)
        own_gaps = _GAPS.get("0050.TW", [])
        ref_dates = sorted(set(twii_dates or []) | set(own_gaps))
        if ref_dates:
            for i in range(1, len(tail)):
                lo, hi = tail[i - 1][0], tail[i][0]
                m = ref_dates[bisect.bisect_right(ref_dates, lo):bisect.bisect_left(ref_dates, hi)]
                if m:
                    gaps[i] = True
                    missing += m
            m = [d for d in ref_dates if d > tail[-1][0]]
            missing += m
        sts = classify_confirmed("DD", [x for _, x in tail], gaps=gaps)
        notes = ["含息（還原股價）；歷史高點日 %s" % peak_d,
                 "需連續 %d 日達標才計入命中" % CONFIRM_DAYS]
        if fixes:
            notes.append("已自動修正 %s 的分割跳空" % "、".join(str(d) for d, _, _ in fixes))
        if fixes is None:
            notes.append("加權指數取得失敗，未檢查分割跳空與缺日")
        if missing:
            notes.append("⚠️ Yahoo 缺 0050 %s 的資料，缺口前後不予連續確認" % "、".join(str(d) for d in missing))
        if prov:
            notes.append("最後一筆為盤中暫值")
        out["DD"] = {
            "rows": [(d, dd, st) for (d, dd), st in zip(tail[CONFIRM_DAYS - 1:], sts)],
            "note": "；".join(notes),
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        out["DD"] = {"rows": [], "note": "", "error": "%s: %s" % (type(e).__name__, e)}

    # HY OAS
    try:
        rows = fetch_fred("BAMLH0A0HYM2")[-days:]
        out["OAS"] = {
            "rows": [(d, v, classify("OAS", v)) for d, v in rows],
            "note": "FRED 通常延遲約 1 個營業日",
            "error": None,
        }
    except Exception as e:  # noqa: BLE001
        out["OAS"] = {"rows": [], "note": "", "error": "%s: %s" % (type(e).__name__, e)}

    # 台股波動率（加權指數已實現波動率，門檻為歷史分位數）
    if "TWVOL" in INDICATORS:
        try:
            twii, prov, _, _ = fetch_yahoo_full("^TWII")
            tv = twvol_statuses(realized_vol([(d, c) for d, c, _ in twii]))
            t, e = tv[-1][3], tv[-1][4]
            if t is None:
                raise ValueError("加權指數歷史不足 %d 筆，無法計算分位數" % TW_VOL["min_history"])
            cfg = INDICATORS["TWVOL"]
            cfg["trigger"], cfg["extreme"] = t, e
            cfg["rule"] = "觸發 > %.1f%%（歷史第 %g 百分位）/ 極端 > %.1f%%（第 %g 百分位）" % (
                t, TW_VOL["trigger_pct"], e, TW_VOL["extreme_pct"])
            notes = ["VIXTWN 的替代指標：已實現波動率反應比隱含波動率慢",
                     "門檻為 %s 起至前一交易日的歷史分位數，每天微幅變動" % tv[0][0]]
            if gap_note("^TWII"):
                notes.append(gap_note("^TWII"))
            if prov:
                notes.append("最後一筆為盤中暫值")
            out["TWVOL"] = {
                "rows": [(d, v, s or STATUS_NORMAL) for d, v, s, _, _ in tv[-days:]],
                "note": "；".join(notes),
                "error": None,
            }
        except Exception as e:  # noqa: BLE001
            out["TWVOL"] = {"rows": [], "note": "", "error": "%s: %s" % (type(e).__name__, e)}

    return out


REFERENCES = {
    "SPX": {"label": "S&P 500 (^GSPC)", "symbol": "^GSPC", "ma": True},
    "TWII": {"label": "台灣加權指數 (^TWII)", "symbol": "^TWII", "ma": True},
    "0050": {"label": "元大台灣50 (0050.TW)", "symbol": "0050.TW"},
    "TWD": {"label": "美元兌台幣 (TWD=X)", "symbol": "TWD=X", "dd": False,
            "note": "數值上升 = 台幣貶值"},
    "SOX": {"label": "費城半導體指數 (^SOX)", "symbol": "^SOX", "ma": True,
            "note": "0050 約一半權重是台積電；SOX 為美股收盤，是台股隔天的領先指標"},
    "SKEW": {"label": "CBOE SKEW 指數 (^SKEW)", "symbol": "^SKEW", "dd": False,
             "note": "越高 = 市場對尾端下跌風險定價越高，非方向訊號"},
}


def extra_str(dd, ma):
    if isinstance(dd, str):
        return dd
    parts = []
    if dd is not None:
        parts.append("距高點 %.2f%%" % dd)
    if ma is not None:
        parts.append("200日均線 %+.2f%%" % ma)
    return "｜".join(parts) if parts else "-"


def build_reference(days):
    """參考行情（不計入命中數）：收盤、日漲跌 %、距歷史高點 %（價格報酬，未含股息）。"""
    out = {}
    for key, cfg in REFERENCES.items():
        try:
            rows, prov = fetch_yahoo(cfg["symbol"], "max")
            running, enriched, prev = 0.0, [], None
            for d, c in rows:
                running = max(running, c)
                chg = (c - prev) / prev * 100.0 if prev else None
                dd = (running - c) / running * 100.0 if cfg.get("dd", True) else None
                enriched.append([d, c, chg, dd, None])
                prev = c
            if cfg.get("ma"):
                n = len(rows)
                for i in range(max(199, n - days), n):
                    ma = sum(c for _, c in rows[i - 199:i + 1]) / 200.0
                    enriched[i][4] = (rows[i][1] - ma) / ma * 100.0
            notes = [x for x in (cfg.get("note", ""), gap_note(cfg["symbol"]),
                                 "最後一筆為盤中暫值" if prov else "") if x]
            out[key] = {"label": cfg["label"], "rows": [tuple(r) for r in enriched[-days:]],
                        "note": "；".join(notes), "error": None}
        except Exception as e:  # noqa: BLE001
            out[key] = {"label": cfg["label"], "rows": [], "note": "",
                        "error": "%s: %s" % (type(e).__name__, e)}
    out.update(build_extra_reference(days))
    return out

def build_cboe_pc(days):
    """美股 Put/Call 比（Cboe 每日市場統計頁）。解析頁面文字中的 Total / Index / Equity / VIX 四個比率。"""
    import re
    import html as htmllib
    spx, _ = fetch_yahoo("^GSPC", "max")  # 美股交易日取自 S&P 500
    out, prev, first_err = [], None, None
    cache = load_cache("cboe_pc") or {}
    dirty, fetched = False, 0
    for d, _ in spx[-(days + 2):]:
        vals = cache.get(d.isoformat())
        if vals is None:
            if fetched:
                time.sleep(1.0)   # 只在連續實際請求之間等待
            fetched += 1
            try:
                FETCH_LOG.append(("cboe", d.isoformat(), ""))
                page = http_get("https://www.cboe.com/us/options/market_statistics/daily/?dt=%s" % d.isoformat())
            except Exception as e:  # noqa: BLE001
                first_err = first_err or e
                continue
            text = htmllib.unescape(re.sub(r"<[^>]+>", " ", page))
            vals = {}
            for name in ("TOTAL", "INDEX", "EQUITY", "VIX"):
                m = re.search(name + r"\s+PUT\s*/\s*CALL\s+RATIO[^0-9]{0,200}?(\d*\.\d+|\d+)", text, re.I | re.S)
                if m:
                    vals[name] = float(m.group(1))
            if "TOTAL" in vals:
                cache[d.isoformat()] = vals   # 公布後不變，存起來
                dirty = True
        if "TOTAL" not in vals:
            continue
        chg = None if not prev else (vals["TOTAL"] - prev) / prev * 100.0
        extra = "指數 %s｜個股 %s｜VIX %s" % tuple("%.2f" % vals[k] if k in vals else "-" for k in ("INDEX", "EQUITY", "VIX"))
        out.append((d, vals["TOTAL"], chg, extra, None))
        prev = vals["TOTAL"]
    if dirty:
        save_cache("cboe_pc", cache)
    if not out:
        raise first_err or ValueError("未解析到 Cboe 資料（頁面格式可能已變動或需瀏覽器）")
    return out[-days:]


def fetch_margin_day(d):
    """回傳 (前日餘額, 今日餘額)，單位仟元；無資料回 None。同時相容 creditList 與 tables 兩種 JSON 格式。"""
    ds = d.strftime("%Y%m%d")
    urls = ["https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date=%s&selectType=MS&response=json" % ds,
            "https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date=%s&selectType=MS" % ds]
    last_err = None
    for u in urls:
        try:
            data = json.loads(http_get(u))
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
        if data.get("stat") not in (None, "OK"):
            return None
        candidates = list(data.get("creditList") or [])
        for t in data.get("tables") or []:
            candidates.extend(t.get("data") or [])
        for row in candidates:
            if row and str(row[0]).startswith("融資金額"):
                nums = [to_float(x) for x in row[1:]]
                if len(nums) >= 2 and nums[-1] is not None and nums[-2]:
                    return nums[-2], nums[-1]
        return None
    if last_err:
        raise last_err
    return None


def build_margin(days):
    """上市融資餘額（億元）與單日增減 %；交易日取自加權指數日期。"""
    twii, _ = fetch_yahoo("^TWII", "max")
    out, first_err = [], None
    cache = load_cache("twse_margin") or {}
    dirty, fetched = False, 0
    for d, _ in twii[-(days + 2):]:
        r = cache.get(d.isoformat())
        if r is None:
            if fetched:
                time.sleep(1.2)  # 證交所有流量限制；只在連續實際請求之間等待
            fetched += 1
            try:
                FETCH_LOG.append(("twse", d.isoformat(), ""))
                r = fetch_margin_day(d)
            except Exception as e:  # noqa: BLE001
                first_err = first_err or e
                r = None
            if r:
                cache[d.isoformat()] = list(r)   # 公布後不變，存起來
                dirty = True
        if r:
            prev, today = r
            out.append((d, today / 1e5, (today - prev) / prev * 100.0,
                        "較前日 %+.1f 億" % ((today - prev) / 1e5), None))
    if dirty:
        save_cache("twse_margin", cache)
    if not out:
        raise first_err or ValueError("查無融資資料（可能尚未公布或格式變動）")
    return out[-days:]


ADR_RATIO = 5   # 1 股 TSM ADR = 5 股台積電（2330）


def build_adr_premium(days):
    """台積電 ADR 溢價 %：TSM 收盤 × 美元兌台幣 ÷ 5，對比台積電台股收盤。
    對齊方式：台股第 t 日，對照「前一個美股交易日」的 TSM 收盤（美股收盤在台股開盤前）與第 t 日的匯率。"""
    tsm, _ = fetch_yahoo("TSM", "max")
    tw, prov = fetch_yahoo("2330.TW", "max")
    fx, _ = fetch_yahoo("TWD=X", "max")
    td, fd = [d for d, _ in tsm], [d for d, _ in fx]
    out, prev = [], None
    for d, px in tw[-(days + 1):]:
        i = bisect.bisect_left(td, d) - 1          # 嚴格早於 d 的 TSM 收盤
        j = bisect.bisect_right(fd, d) - 1         # 當日（或之前最近）的匯率
        if i < 0 or j < 0 or (d - td[i]).days > 5:
            continue
        adr_twd = tsm[i][1] * fx[j][1] / ADR_RATIO
        prem = (adr_twd / px - 1) * 100.0
        chg = None if prev is None else prem - prev
        out.append((d, prem, chg, "ADR 換算 %.1f 元｜台股 %.1f 元（TSM %s 收盤）" % (adr_twd, px, td[i]), None))
        prev = prem
    if not out:
        raise ValueError("TSM 或 2330 資料不足")
    return out[-days:]


def fetch_foreign_day(d):
    """證交所三大法人買賣金額（元）。回傳外資淨買超（外資及陸資 + 外資自營商）或 None。"""
    ds = d.strftime("%Y%m%d")
    urls = ["https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate=%s&response=json" % ds,
            "https://www.twse.com.tw/fund/BFI82U?response=json&dayDate=%s&type=day" % ds]
    last_err = None
    for u in urls:
        try:
            data = json.loads(http_get(u))
        except Exception as e:  # noqa: BLE001
            last_err = e
            continue
        if data.get("stat") not in (None, "OK"):
            return None
        rows = list(data.get("data") or [])
        for t in data.get("tables") or []:
            rows.extend(t.get("data") or [])
        net, found = 0.0, False
        for r in rows:
            name = str(r[0]) if r else ""
            if "外資" in name and "合計" not in name:   # 外資及陸資(不含外資自營商)、外資自營商
                v = to_float(r[-1])
                if v is not None:
                    net += v
                    found = True
        return net if found else None
    if last_err:
        raise last_err
    return None


def build_foreign(days):
    """外資淨買賣超（億元）與近 5 日累計；交易日取自加權指數日期。公布後不變，快取在 data/cache/twse_foreign.json。"""
    twii, _ = fetch_yahoo("^TWII", "max")
    cache = load_cache("twse_foreign") or {}
    dirty, fetched, first_err, series = False, 0, None, []
    for d, _ in twii[-(days + 4):]:
        v = cache.get(d.isoformat())
        if v is None:
            if fetched:
                time.sleep(1.2)   # 證交所有流量限制
            fetched += 1
            try:
                FETCH_LOG.append(("twse", "foreign " + d.isoformat(), ""))
                v = fetch_foreign_day(d)
            except Exception as e:  # noqa: BLE001
                first_err = first_err or e
                v = None
            if v is not None:
                cache[d.isoformat()] = v
                dirty = True
        if v is not None:
            series.append((d, v / 1e8))
    if dirty:
        save_cache("twse_foreign", cache)
    if not series:
        raise first_err or ValueError("查無外資買賣超資料（可能尚未公布或格式變動）")
    out = []
    for k, (d, v) in enumerate(series):
        win = [x for _, x in series[max(0, k - 4):k + 1]]
        extra = "近 %d 日累計 %+.0f 億" % (len(win), sum(win))
        out.append((d, v, None, extra, None))
    return out[-days:]


def build_extra_reference(days):
    out = {}
    specs = [
        ("PC", "美股 Put/Call 比 (Cboe)", build_cboe_pc,
         "主數值為 Total P/C 比，大於 1 代表賣權量多於買權量；右欄為指數 / 個股 / VIX 比"),
        ("MARGIN", "上市融資餘額 (億元，證交所)", build_margin,
         "中間欄 % = 單日融資增減，負值即「融資減幅」；右欄為較前日金額變動"),
        ("FOREIGN", "外資買賣超 (億元，證交所)", build_foreign,
         "正值 = 買超、負值 = 賣超（外資及陸資 + 外資自營商）；看連續與累計，比單日數字有意義"),
        ("ADR", "台積電 ADR 溢價 (%)", build_adr_premium,
         "TSM × 匯率 ÷ 5 對比 2330 收盤；溢價收斂常代表外資對台積電轉保守。中間欄為較前日變化（百分點）"),
    ]
    for key, label, fn, note in specs:
        try:
            out[key] = {"label": label, "rows": fn(days), "note": note, "error": None}
        except Exception as e:  # noqa: BLE001
            out[key] = {"label": label, "rows": [], "note": "", "error": "%s: %s" % (type(e).__name__, e)}
    return out


def render_ref_html(ref):
    from html import escape
    if not ref:
        return ""
    cards = []
    for key, r in ref.items():
        if r["error"]:
            body = '<p class="err">資料取得失敗：%s</p>' % escape(r["error"])
        else:
            trs = []
            for d, c, chg, dd, ma in r["rows"]:
                cls = "" if chg is None else ("up" if chg > 0 else "down" if chg < 0 else "")
                chg_s = "-" if chg is None else "%+.2f%%" % chg
                trs.append('<tr><td class="d">%s<span>%s</span></td><td class="n">%s</td>'
                           '<td class="c %s">%s</td><td class="c">%s</td></tr>'
                           % (d.isoformat(), "一二三四五六日"[d.weekday()], "{:,.2f}".format(c), cls, chg_s, extra_str(dd, ma)))
            body = "<table>%s</table>" % "".join(trs)
            if r["note"]:
                body += '<p class="note">%s</p>' % escape(r["note"])
        cards.append('<section class="card"><h2>%s</h2><p class="rule">參考行情，不計入命中數</p>%s</section>'
                     % (escape(r["label"]), body))
    return '<div class="grid refgrid">%s</div>' % "".join(cards)


def effective_status(latest):
    """各指標「計入規則」的狀態（latest = {key: (date, value, status)}）。
    台股波動率：0050 回檔未達 min_dd 不計入；extreme_counts=False 時極端只算命中。回傳 ({key: status}, [說明])。"""
    eff = {k: x[2] for k, x in latest.items()}
    notes = []
    if "TWVOL" in eff and eff["TWVOL"] in (STATUS_HIT, STATUS_EXTREME):
        dd = latest.get("DD")
        if TW_VOL.get("min_dd") and dd is not None and dd[1] < TW_VOL["min_dd"]:
            notes.append("台股波動率%s，但 0050 回檔 %.1f%% 未達 %.0f%%，不計入命中（避免把上漲行情的波動當成恐慌）"
                         % (eff["TWVOL"], dd[1], TW_VOL["min_dd"]))
            eff["TWVOL"] = STATUS_NORMAL
        elif eff["TWVOL"] == STATUS_EXTREME and not TW_VOL.get("extreme_counts", True):
            notes.append("台股波動率達極端，但只計為「命中」、不觸發極端規則（已實現波動率不分漲跌、落後約 %d 個交易日）"
                         % TW_VOL["window"])
            eff["TWVOL"] = STATUS_HIT
    return eff, notes


def verdict(series):
    """依最新一筆數值，套用規格第 3 節。"""
    latest, missing = {}, []
    for key in INDICATORS:
        rows = series[key]["rows"]
        if rows:
            latest[key] = rows[-1]
        else:
            missing.append(key)
    eff, notes = effective_status(latest)
    hits = sum(1 for s in eff.values() if s in (STATUS_HIT, STATUS_EXTREME))
    extreme = any(s == STATUS_EXTREME for s in eff.values())
    if extreme and (hits >= 2 or not EXTREME_ALONE_CAP):
        stage, ratio, action = 3, "約 3/3", ("指標達極端且另有命中：目標累計投入約 3/3（每次檢查最多買一批，批次間隔 2-4 週）"
                                            if EXTREME_ALONE_CAP else
                                            "任一指標達極端：目標累計投入約 3/3（每次檢查最多買一批，批次間隔 2-4 週）")
    elif extreme:
        stage, ratio, action = 2, "約 2/3", "單一指標達極端、沒有其他命中：目標累計約 2/3（原規則為 3/3；極端 + 另 1 個命中才到 3/3）"
    elif hits >= 3:
        stage, ratio, action = 2, "約 2/3", "命中 %d 個：目標累計投入約 2/3" % hits
    elif hits == 2:
        stage, ratio, action = 1, "約 1/3", "命中 2 個：目標累計投入約 1/3"
    else:
        stage, ratio, action = 0, "0", "命中 %d 個：不動作，只觀察" % hits
    return {"hits": hits, "extreme": extreme, "stage": stage, "n": len(INDICATORS), "notes": notes, "effective": eff,
            "target_cumulative": ratio, "action": action, "missing": missing}


# 下跌類型判斷的門檻（經驗值，HY OAS 歷史太短無法回測，請視為可調參數）
DROP_TYPE = {
    "vix_spike_level": 25.0,   # VIX 至少到這個水準，且
    "vix_spike_ratio": 1.5,    # 為近 20 個交易日最低值的 1.5 倍以上 → 情緒飆升
    "oas_calm": 4.5,           # HY OAS 低於此、且
    "oas_calm_rise": 0.5,      # 較近 60 筆最低值上升不到 0.5 個百分點 → 信用平靜
    "oas_stress": 5.0,         # HY OAS 高於此、或
    "oas_stress_rise": 1.0,    # 較近 60 筆最低值上升 1 個百分點以上 → 信用惡化
    "tw_only_dd": 15.0,        # 0050 回檔達此、而
    "us_calm_dd": 10.0,        # S&P 500 回檔低於此 → 台股特有衝擊
    "delever_pct": -5.0,       # 近幾日融資單日減幅達此 → 去槓桿
    "correction_dd": 10.0,     # 0050 回檔達此 → 修正中
}


def drop_type(series, ref):
    """判斷目前屬於哪種下跌：快速型（情緒衝擊、信用平靜）/ 慢速型（信用惡化）/ 過渡 / 修正中 / 無。"""
    c = DROP_TYPE
    try:
        vix, _ = fetch_yahoo("^VIX", "3mo")
        oas = fetch_fred("BAMLH0A0HYM2", lookback_days=120)
        v, vmin = vix[-1][1], min(x for _, x in vix[-20:])
        o, omin = oas[-1][1], min(x for _, x in oas[-60:])
        rise = o - omin
    except Exception as e:  # noqa: BLE001
        return {"type": "無法判斷", "action": "", "accelerate": False, "facts": [], "tags": [], "slow": {},
                "error": "%s: %s" % (type(e).__name__, e)}
    spike = v >= c["vix_spike_level"] and v / vmin >= c["vix_spike_ratio"]
    if o > c["oas_stress"] or rise >= c["oas_stress_rise"]:
        credit = "惡化"
    elif o < c["oas_calm"] and rise < c["oas_calm_rise"]:
        credit = "平靜"
    else:
        credit = "轉弱"
    dd_rows = series.get("DD", {}).get("rows") or []
    dd = dd_rows[-1][1] if dd_rows else None
    spx = (ref or {}).get("SPX", {}).get("rows") or []
    spx_dd = spx[-1][3] if spx and isinstance(spx[-1][3], (int, float)) else None
    mrg = (ref or {}).get("MARGIN", {}).get("rows") or []
    worst_mrg = min((r[2] for r in mrg if r[2] is not None), default=None)
    facts = ["VIX %.2f（近 20 日最低 %.2f，%.1f 倍）%s" % (v, vmin, v / vmin, "→ 飆升" if spike else ""),
             "HY OAS %.2f%%（%s，較近 60 筆最低 %+.2f）→ 信用%s" % (o, oas[-1][0], rise, credit)]
    tags = []
    if dd is not None and spx_dd is not None and dd >= c["tw_only_dd"] and spx_dd < c["us_calm_dd"]:
        tags.append("台股特有衝擊（0050 回檔 %.1f%%，S&P 500 僅 %.1f%%）" % (dd, spx_dd))
    if worst_mrg is not None and worst_mrg <= c["delever_pct"]:
        tags.append("去槓桿（融資單日減幅 %.1f%%）" % worst_mrg)
    slow = slow_mode_state(oas, force=(credit == "惡化"))
    if slow["fact"]:
        facts.append(slow["fact"])
    accelerate = False
    if credit == "惡化":
        kind, action = "慢速型（信用惡化）", ("依慢速型節奏：間隔 %d 天、每批 ≤ 1/6、保留最後 1/3，等 HY OAS 自高點回落 %.2f 個百分點"
                                          % (SLOW_MODE["gap_days"], SLOW_MODE["release_off_peak"])
                                          if SLOW_MODE["enabled"] else "改為每 2-4 週一批、保留最後 1/3，不急著一次買")
    elif spike and credit == "平靜":
        kind, action, accelerate = "快速型（情緒衝擊、信用平靜）", "提醒：這類下跌通常反彈快，立刻加買一批，不等規則確認", True
    elif credit == "轉弱":
        kind, action = "過渡（信用開始轉弱）", (
            "依慢速型節奏（間隔 %d 天、每批 ≤ 1/6、保留最後 1/3）" % SLOW_MODE["gap_days"] if slow["active"] else
            "先觀察；HY OAS 超過 %.1f%% 或近 %d 筆上升 %.1f 個百分點，即改按慢速型處理"
            % (SLOW_MODE["oas_level"], SLOW_MODE["rise_window"], SLOW_MODE["oas_rise"]))
    elif (dd is not None and dd >= c["correction_dd"]) or v >= c["vix_spike_level"]:
        kind, action = "修正中（情緒未飆升、信用平靜）", "依原規則；VIX 若飆升會轉為快速型提醒"
    else:
        kind, action = "無明顯下跌", "照常（定期定額或觀察）"
    if slow["active"]:
        accelerate = False  # 信用在惡化時不套用「快速型立刻加買」
    return {"type": kind, "action": action, "accelerate": accelerate, "facts": facts, "tags": tags,
            "slow": slow, "error": None}


def drop_type_lines(dt):
    if dt.get("error"):
        return ["下跌類型：無法判斷（%s）" % dt["error"]]
    out = ["下跌類型：%s" % dt["type"], "建議：%s" % dt["action"]]
    out += ["依據：%s" % f for f in dt["facts"]]
    out += ["特徵：%s" % t for t in dt["tags"]]
    return out


def _parse_pct(s):
    s = str(s).strip().replace("%", "")
    if "/" in s:
        a, b = s.split("/", 1)
        return float(a) / float(b) * 100.0
    return float(s.replace(",", ""))


def read_ledger(here):
    """讀 purchases.csv（第一列為標題；# 開頭為註解）。不存在時建立只有標題的空檔。"""
    path = os.path.join(here, LEDGER_FILE)
    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("日期,投入比例%,備註\n")
        except OSError:
            pass
        return {"rows": [], "bad": [], "path": path}
    rows, bad = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for n, rec in enumerate(csv.reader(f), 1):
            if n == 1 or not rec or not rec[0].strip() or rec[0].strip().startswith("#"):
                continue
            try:
                d = datetime.strptime(rec[0].strip().replace("/", "-"), "%Y-%m-%d").date()
                rows.append((d, _parse_pct(rec[1]), rec[2].strip() if len(rec) > 2 else ""))
            except (ValueError, IndexError, ZeroDivisionError):
                bad.append(n)
    rows.sort()
    return {"rows": rows, "bad": bad, "path": path}


def position(v, ledger, today=None, dt=None):
    """對照目標累計比例、已投入比例與批次間隔，給出本次檢查的動作（含慢速型節奏）。"""
    today = today or datetime.now().date()
    invested = sum(p for _, p, _ in ledger["rows"])
    last = ledger["rows"][-1][0] if ledger["rows"] else None
    gap = (today - last).days if last else None
    slow = (dt or {}).get("slow") or {}
    slow_on = bool(slow.get("active"))
    min_gap = SLOW_MODE["gap_days"] if slow_on else MIN_GAP_DAYS
    batch = SLOW_MODE["batch"] if slow_on else 100.0 / 3
    cap = 100.0 - SLOW_MODE["hold_last"] if slow_on and not slow.get("released") else 100.0
    rule_target = (0.0, 100.0 / 3, 200.0 / 3, 100.0)[v["stage"]]
    buy_now, buy_pct = False, 0.0
    target = min(rule_target, cap)
    short = target - invested
    if rule_target == 0:
        advice = "目標為 0，只觀察，不買進"
    elif short <= 1.0:  # 容許 1 個百分點誤差
        if target < rule_target:
            advice = "規則目標 %.0f%%，但慢速型保留最後 1/3：已達上限 %.0f%%，等 HY OAS 自高點回落 %.2f 個百分點" % (
                rule_target, cap, SLOW_MODE["release_off_peak"])
        else:
            advice = "已投入比例已達（或超過）目標，不需加碼"
    elif gap is not None and gap < min_gap:
        advice = "低於目標 %.0f 個百分點，但距上次買進僅 %d 天（未滿 %d 天），先等待" % (short, gap, min_gap)
    else:
        advice = "低於目標 %.0f 個百分點，可買下一批（約 %.0f%%）" % (short, min(short, batch))
        buy_now, buy_pct = True, min(short, batch)
    if slow_on and rule_target > 0:
        advice += "｜慢速型：間隔 %d 天、每批 ≤ %.0f%%、%s" % (
            min_gap, batch, "可動用保留的 1/3" if slow.get("released") else "保留最後 1/3")
    room = 100.0 - invested
    if dt and dt.get("accelerate") and room > 1.0:
        if gap is not None and gap < MIN_GAP_DAYS:
            advice = "⚡ 快速型下跌，但距上次買進僅 %d 天（未滿 %d 天），先等待" % (gap, MIN_GAP_DAYS)
        else:
            advice = "⚡ 快速型下跌：依你的設定，提醒立刻加買一批（約 %.0f%%），不等規則確認" % min(room, 100.0 / 3)
            buy_now, buy_pct = True, min(room, 100.0 / 3)
    warn = ("purchases.csv 第 %s 列格式錯誤，已略過" % "、".join(map(str, ledger["bad"]))) if ledger.get("bad") else ""
    return {"invested_pct": round(invested, 1), "target_pct": round(target, 1), "rule_target_pct": round(rule_target, 1),
            "last_buy": last.isoformat() if last else None, "days_since_last": gap,
            "min_gap_days": min_gap, "slow": slow_on, "advice": advice, "warn": warn,
            "buy_now": buy_now, "buy_pct": round(buy_pct, 1)}


def position_str(p):
    s = "已投入 %.1f%% / 目標 %.1f%%；上次買進 %s" % (
        p["invested_pct"], p["target_pct"],
        "%s（%d 天前）" % (p["last_buy"], p["days_since_last"]) if p["last_buy"] else "無紀錄")
    return s


def render_text(series, v, ref=None, pos=None, dt=None):
    lines = []
    lines.append("=" * 58)
    lines.append("買點分批指標  查詢時間 %s (本機時間)" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    lines.append("=" * 58)
    for key, cfg in INDICATORS.items():
        s = series[key]
        lines.append("")
        lines.append("[%s]  %s" % (cfg["label"], cfg["rule"]))
        if s["error"]:
            lines.append("  資料取得失敗：%s" % s["error"])
            continue
        prev = None
        for d, val, status in s["rows"]:
            arrow = ""
            if prev is not None:
                arrow = "  (較前日 %+.2f)" % (val - prev)
            mark = {"未觸發": "  ", "觸發": "! ", "極端": "!!", STATUS_PENDING: "? "}[status]
            lines.append("  %s %s  %s%s  %s%s" % (mark, d.isoformat(),
                         cfg["fmt"].format(val), cfg["unit"], status, arrow))
            prev = val
        if s["note"]:
            lines.append("  備註：%s" % s["note"])
    lines.append("")
    if ref:
        lines.append("")
        lines.append("[參考行情]  不計入命中數（價格報酬，未含股息）")
        for r in ref.values():
            lines.append("  %s" % r["label"])
            if r["error"]:
                lines.append("    資料取得失敗：%s" % r["error"])
                continue
            for d, c, chg, dd, ma in r["rows"]:
                lines.append("    %s  %12s  %8s  %s" % (
                    d.isoformat(), "{:,.2f}".format(c), "-" if chg is None else "%+.2f%%" % chg,
                    extra_str(dd, ma)))
            if r["note"]:
                lines.append("    備註：%s" % r["note"])
        lines.append("")
    lines.append("-" * 58)
    lines.append("結論（依各指標最新一筆）")
    lines.append("  命中 %d / %d 個%s" % (v["hits"], len(INDICATORS), "，且有指標達極端" if v["extreme"] else ""))
    lines.append("  %s" % v["action"])
    lines += ["  說明：%s" % x for x in v.get("notes", [])]
    if v["missing"]:
        lines.append("  警告：%s 資料缺失，結論可能低估，請勿單獨依賴。" % ", ".join(v["missing"]))
    if dt:
        lines += ["  " + x for x in drop_type_lines(dt)]
    if pos:
        lines.append("  部位：%s" % position_str(pos))
        lines.append("  動作：%s" % pos["advice"])
        if pos["warn"]:
            lines.append("  警告：%s" % pos["warn"])
    lines.append("  提醒：買進後請在 purchases.csv 記一筆；各指標最新日期可能不同。")
    lines.append("  （方法論輔助，非投資建議）")
    return "\n".join(lines)


def render_html(series, v, ref=None, pos=None, dt=None):
    from html import escape
    stage_names = ["觀察", "第 1 批 約 1/3", "第 2 批 約 2/3", "第 3 批 約 3/3"]
    badge = {STATUS_NORMAL: "ok", STATUS_HIT: "hit", STATUS_EXTREME: "ext", STATUS_PENDING: "pend"}
    cards = []
    for key, cfg in INDICATORS.items():
        s = series[key]
        if s["error"]:
            body = '<p class="err">資料取得失敗：%s</p>' % escape(s["error"])
        else:
            scale = cfg["extreme"] * 1.25
            rows = []
            prev = None
            for d, val, st in s["rows"]:
                chg = "" if prev is None else "%+.2f" % (val - prev)
                pct = max(0.0, min(val / scale * 100.0, 100.0))
                rows.append(
                    '<tr><td class="d">%s<span>%s</span></td><td class="n">%s%s</td>'
                    '<td class="c">%s</td><td><span class="badge %s">%s</span></td></tr>'
                    '<tr class="bar"><td colspan="4"><div class="track">'
                    '<i class="fill %s" style="width:%.1f%%"></i>'
                    '<b style="left:%.1f%%" title="觸發"></b><b style="left:%.1f%%" title="極端"></b>'
                    '</div></td></tr>'
                    % (d.isoformat(), "一二三四五六日"[d.weekday()], cfg["fmt"].format(val), cfg["unit"],
                       chg, badge[st], st, badge[st], pct,
                       cfg["trigger"] / scale * 100.0, cfg["extreme"] / scale * 100.0))
                prev = val
            body = '<table>%s</table>' % "".join(rows)
            if s["note"]:
                body += '<p class="note">%s</p>' % escape(s["note"])
        cards.append('<section class="card"><h2>%s</h2><p class="rule">%s</p>%s</section>'
                     % (escape(cfg["label"]), escape(cfg["rule"]), body))
    dots = "".join('<li class="%s">%s</li>' % ("on" if i <= v["stage"] else "", n)
                   for i, n in enumerate(stage_names))
    warn = ('<p class="err">警告：%s 資料缺失，結論可能低估。</p>' % escape(", ".join(v["missing"]))
            if v["missing"] else "")
    page = """<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>買點分批指標</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--tx:#1b1f24;--mu:#5d6773;--bd:#e1e5ea;--ok:#2f7d4f;--okb:#e3f3ea;--hit:#9a5b00;--hitb:#fdf0d5;--ext:#b3261e;--extb:#fbe4e2;--ac:#2b5fd9}
@media(prefers-color-scheme:dark){:root{--bg:#14171b;--card:#1d2127;--tx:#e8ebef;--mu:#9aa5b1;--bd:#2c323a;--ok:#6fcf97;--okb:#1f3a2b;--hit:#f2b94b;--hitb:#3d3016;--ext:#ff8a80;--extb:#431f1d;--ac:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.5 "Segoe UI","Microsoft JhengHei",sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px}
h1{font-size:22px;margin:0 0 4px}.sub{color:var(--mu);margin:0 0 20px;font-size:13px}
.verdict{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px 18px;margin-bottom:16px}
.verdict h2{margin:0 0 6px;font-size:17px}.verdict p{margin:4px 0}
ol.steps{list-style:none;display:flex;gap:6px;padding:0;margin:12px 0 0;flex-wrap:wrap}
ol.steps li{flex:1;min-width:110px;text-align:center;padding:6px 4px;border:1px solid var(--bd);border-radius:8px;color:var(--mu);font-size:13px}
ol.steps li.on{background:var(--ac);border-color:var(--ac);color:#fff;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px}
.card h2{font-size:16px;margin:0}.rule{color:var(--mu);font-size:12px;margin:2px 0 10px}
table{width:100%;border-collapse:collapse}td{padding:3px 4px;vertical-align:middle}
td.d{font-size:13px;white-space:nowrap}td.d span{color:var(--mu);margin-left:4px}
td.n{font-weight:700;font-variant-numeric:tabular-nums;text-align:right}td.c{color:var(--mu);font-size:12px;text-align:right}
tr.bar td{padding:0 4px 10px}.track{position:relative;height:6px;background:var(--bd);border-radius:3px}
.track .fill{position:absolute;left:0;top:0;bottom:0;border-radius:3px}.fill.ok{background:var(--ok)}.fill.hit{background:var(--hit)}.fill.ext{background:var(--ext)}
.track b{position:absolute;top:-3px;width:2px;height:12px;background:var(--tx);opacity:.45}
.badge{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;font-weight:600}
.badge.pend{border:1px dashed var(--hit);color:var(--hit)}.fill.pend{background:var(--hit);opacity:.5}.dt{margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--bg);font-size:14px}.dt.fast{background:var(--hitb)}.dt p{margin:2px 0}.dt .mu{color:var(--mu);font-size:12px}
.pos{margin-top:8px;padding-top:8px;border-top:1px solid var(--bd);font-size:14px}
.badge.ok{background:var(--okb);color:var(--ok)}.badge.hit{background:var(--hitb);color:var(--hit)}.badge.ext{background:var(--extb);color:var(--ext)}
.note{color:var(--mu);font-size:12px;margin:6px 0 0}.err{color:var(--ext);font-size:13px}
.refgrid{margin-top:14px;grid-template-columns:repeat(auto-fit,minmax(min(400px,100%),1fr))}@media(min-width:700px){.refgrid td.c{white-space:nowrap}}td.c.up{color:var(--ext)}td.c.down{color:var(--ok)}
footer{color:var(--mu);font-size:12px;margin-top:18px}
</style></head><body><main>
<h1>買點分批指標</h1>
<p class="sub">查詢時間 @@now@@（本機時間）｜最近 @@n@@ 個交易日｜資料：Yahoo Finance、FRED</p>
<div class="verdict"><h2>命中 @@hits@@ / @@nind@@ 個@@ext@@</h2><p>@@action@@</p>@@warn@@@@dtype@@@@pos@@
<ol class="steps">@@dots@@</ol></div>
<div class="grid">@@cards@@</div>@@ref@@
<footer>圖中短直線為「觸發」與「極端」門檻。「達標待確認」不計入命中；買進後請在 purchases.csv 記一筆；各指標最新日期可能不同（FRED 約延遲 1 個營業日）。方法論輔助，非投資建議。</footer>
</main></body></html>"""
    vals = {
        "now": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n": str(max([len(series[k]["rows"]) for k in INDICATORS] + [0])),
        "hits": str(v["hits"]), "nind": str(len(INDICATORS)), "ext": "，且有指標達極端" if v["extreme"] else "",
        "action": escape(v["action"]), "warn": warn,
        "dtype": ("" if not dt else
                  '<div class="dt%s"><p><b>下跌類型：%s</b></p><p>%s</p>%s</div>' % (
                      " fast" if dt.get("accelerate") else "", escape(dt["type"]),
                      escape(dt["action"] or dt.get("error") or ""),
                      "".join('<p class="mu">%s</p>' % escape(x) for x in dt["facts"] + dt["tags"]))),
        "pos": ('<div class="pos"><p>%s</p><p><b>%s</b></p>%s</div>' % (
            escape(position_str(pos)), escape(pos["advice"]),
            '<p class="err">%s</p>' % escape(pos["warn"]) if pos["warn"] else "")) if pos else "", "dots": dots, "cards": "".join(cards), "ref": render_ref_html(ref)}
    for k, val in vals.items():
        page = page.replace("@@" + k + "@@", val)
    return page


def read_profile(here):
    import os
    try:
        with open(os.path.join(here, "investor_profile.txt"), encoding="utf-8") as f:
            txt = f.read().strip()
        if txt:
            return txt
    except OSError:
        pass
    return "（尚未提供。請明說你採用的假設，並提醒我補充。）"


def render_prompt(series, v, ref, here, pos=None, dt=None):
    L = []
    a = L.append
    a("# 任務")
    a("你是資深的資產配置分析師。請依下方「即時指標數據」與「我自訂的分批買進規則」，用**繁體中文**為我撰寫一份投資建議。")
    a("")
    a("## 我的背景（請依此調整建議；未填寫的項目請明說你採用的假設）")
    a(read_profile(here))
    a("")
    if pos:
        a("")
        a("## 我的買進紀錄（purchases.csv 自動計算，與上方背景衝突時以此為準）")
        a("- %s" % position_str(pos))
        a("- 工具依規則與批次間隔（至少 %d 天）得出的動作：%s" % (pos["min_gap_days"], pos["advice"]))
        if pos["warn"]:
            a("- 警告：%s" % pos["warn"])
    a("")
    a("## 我自訂的分批買進規則")
    a("以「預計投入總額 = 100%%」為基準，%d 個判斷指標（命中 = 觸發或極端）：" % len(INDICATORS))
    for cfg in INDICATORS.values():
        a("- %s：%s" % (cfg["label"], cfg["rule"]))
    a("")
    if EXTREME_ALONE_CAP:
        a("- 命中 0-1 個：不動作，只觀察；命中 2 個：目標累計約 1/3；命中 3 個以上：目標累計約 2/3；"
          "指標達極端且另有 1 個以上命中：目標累計約 3/3；單一指標達極端、沒有其他命中：目標累計約 2/3"
          "（這是目標，不是上限；原規則為 3/3）")
    if "TWVOL" in INDICATORS:
        a("- 台股波動率%s%s" % ("：達極端也只算命中，不觸發極端規則" if not TW_VOL.get("extreme_counts", True) else "",
                            "；0050 回檔 >= %.0f%% 才計入命中" % TW_VOL["min_dd"] if TW_VOL.get("min_dd") else ""))
    else:
        a("- 命中 0-1 個：不動作，只觀察；命中 2 個：目標累計約 1/3；命中 3 個以上：目標累計約 2/3；任一指標達極端：目標累計約 3/3")
    if SLOW_MODE["enabled"]:
        c = SLOW_MODE
        a("- 慢速型（HY OAS > %.2f%%，或近 %d 筆上升 >= %.2f 個百分點，或下跌類型判為信用惡化）：批次間隔 %d 天、每批 <= 1/6、"
          "累計上限 2/3；HY OAS 自近 %d 筆高點回落 >= %.2f 個百分點才動用最後 1/3"
          % (c["oas_level"], c["rise_window"], c["oas_rise"], c["gap_days"], c["peak_window"], c["release_off_peak"]))
    a("- 每次檢查最多買一批；批次間隔至少 2-4 週；保留最後 1/3 應對「已很恐慌但仍續跌」的情境")
    a("- 0050 回檔需連續 %d 日達標才計入命中；標示「達標待確認」者不計入" % CONFIRM_DAYS)
    a("- 參考指標（均線乖離、SKEW、Put/Call、融資、匯率等）**不計入命中數**，也沒有設定門檻")
    a("")
    a("## 即時數據（查詢時間 %s，本機時間）" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    a("### 判斷用指標（由舊到新）")
    for key, cfg in INDICATORS.items():
        s_ = series[key]
        a("**%s**（%s）" % (cfg["label"], cfg["rule"]))
        if s_["error"]:
            a("- 資料取得失敗：%s" % s_["error"])
        for d, val, st in s_["rows"]:
            a("- %s：%s%s（%s）" % (d.isoformat(), cfg["fmt"].format(val), cfg["unit"], st))
        if s_["note"]:
            a("- 備註：%s" % s_["note"])
    a("")
    a("### 工具依規則得出的結論（僅依各指標最新一筆）")
    a("- 命中 %d / %d 個%s；%s" % (v["hits"], len(INDICATORS), "，且有指標達極端" if v["extreme"] else "", v["action"]))
    for x in v.get("notes", []):
        a("- 說明：%s" % x)
    if v["missing"]:
        a("- 警告：%s 資料缺失，結論可能低估" % ", ".join(v["missing"]))
    if dt:
        a("")
        a("### 下跌類型判斷（工具依經驗門檻判斷，未經回測）")
        for x in drop_type_lines(dt):
            a("- %s" % x)
        a("- 我的設定：快速型（VIX 飆升但信用平靜）時，要立刻加買一批、不等規則確認；慢速型（信用惡化）時放慢節奏、保留最後 1/3")
    a("")
    a("### 參考指標（不計入命中數）")
    for r in (ref or {}).values():
        a("**%s**" % r["label"])
        if r["error"]:
            a("- 資料取得失敗：%s" % r["error"])
        for d, c, chg, dd, ma in r["rows"]:
            a("- %s：%s｜日變動 %s｜%s" % (d.isoformat(), "{:,.2f}".format(c),
                                        "-" if chg is None else "%+.2f%%" % chg, extra_str(dd, ma)))
        if r["note"]:
            a("- 備註：%s" % r["note"])
    a("")
    a("## 資料限制（請納入考量）")
    a("- 各指標最新日期可能不同；FRED 的 HY OAS 約延遲 1 個營業日；標示「盤中暫值」者尚未收盤")
    a("- 判斷用的 0050 回檔為含息（還原股價）；參考行情為價格報酬，未含股息；資料來自 Yahoo Finance、FRED、Cboe、證交所，可能有誤或延遲")
    a("")
    a("## 請依此結構輸出")
    a("1. **一句話結論**：現在該不該動、動多少（以目標累計比例表示，並對照我已投入的比例）")
    a("2. **規則判定**：逐一說明 %d 個判斷指標狀態，如何得出目標累計比例，以及是否已滿足批次間隔與慢速型限制" % len(INDICATORS))
    a("3. **參考指標解讀**：趨勢（200 日均線）、SKEW、Put/Call、台股融資、匯率；指出彼此是否矛盾")
    a("4. **風險與反方論點**：最可能讓此建議出錯的 2-3 個情境")
    a("5. **觀察清單**：接下來要盯的指標與量化觸發條件，並建議下次檢查時間")
    a("6. **資料可信度**：缺漏、延遲或疑點")
    a("")
    a("## 規定")
    a("- 只能使用我提供的數據；需要外部資訊（新聞、財報、央行、事件）時明說「需另查證」，並標 🤔 **[推測]**，不得編造數字")
    a("- 不保證報酬，不給「全進／全出」的絕對建議；以一句話聲明你不是財務顧問即可")
    a("- 簡潔，散文約 600-900 字（表格與清單不計）；重點用 **粗體**；英文專有名詞後加中文翻譯")
    return "\n".join(L) + "\n"


def ask_opus(prompt, here):
    """透過本機 Claude Code CLI（claude -p --model opus）取得建議並存檔。"""
    import os
    import shutil
    import subprocess
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("找不到 claude 指令（需安裝並登入 Claude Code CLI）")
    r = subprocess.run([exe, "-p", "--model", "opus"], input=prompt, capture_output=True,
                       text=True, encoding="utf-8", timeout=900)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError("claude 回傳失敗（代碼 %s）：%s" % (r.returncode, (r.stderr or "").strip()[:300]))
    path = os.path.join(here, "investment_advice_%s.md" % datetime.now().strftime("%Y%m%d_%H%M"))
    with open(path, "w", encoding="utf-8") as f:
        f.write("# 投資建議（Claude Opus，依 %s 數據產生）\n\n%s\n" % (
            datetime.now().strftime("%Y-%m-%d %H:%M"), r.stdout.strip()))
    return path


def main():
    import os
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="買點分批指標查詢（最近 N 個交易日）")
    ap.add_argument("--days", type=int, default=3, help="顯示最近幾個交易日（預設 3）")
    ap.add_argument("--json", action="store_true", help="以 JSON 輸出")
    ap.add_argument("--html", action="store_true", help="產生 report.html 並用瀏覽器開啟")
    ap.add_argument("--no-open", action="store_true", help="與 --html 併用：只產生檔案，不開啟瀏覽器")
    ap.add_argument("--no-prompt", action="store_true", help="與 --html 併用：不產生 prompt_for_opus.md")
    ap.add_argument("--prompt", action="store_true", help="只產生 prompt_for_opus.md（不含網頁）")
    ap.add_argument("--opus", action="store_true", help="產生 prompt 後，用 claude CLI 請 Opus 寫投資建議並存檔")
    args = ap.parse_args()
    days = max(1, min(args.days, 20))

    series = build_series(days)
    v = verdict(series)
    ref = build_reference(days)
    here = os.path.dirname(os.path.abspath(__file__))
    dt = drop_type(series, ref)
    pos = position(v, read_ledger(here), dt=dt)

    if args.html:
        import webbrowser
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report.html")
        with open(out, "w", encoding="utf-8") as f:
            f.write(render_html(series, v, ref, pos, dt))
        print("已產生：%s" % out)
        if not args.no_prompt:
            args.prompt = True
        if not args.no_open:
            webbrowser.open("file:///" + out.replace("\\", "/"))
    elif args.json:
        payload = {
            "queried_at": datetime.now().isoformat(timespec="seconds"),
            "indicators": {
                k: {
                    "label": INDICATORS[k]["label"],
                    "rule": INDICATORS[k]["rule"],
                    "rows": [{"date": d.isoformat(), "value": round(val, 4), "status": st}
                             for d, val, st in series[k]["rows"]],
                    "note": series[k]["note"],
                    "error": series[k]["error"],
                } for k in INDICATORS
            },
            "verdict": v,
            "position": pos,
            "drop_type": dt,
            "reference": {k: {"label": r["label"], "error": r["error"], "note": r["note"],
                              "rows": [{"date": d.isoformat(), "close": round(c, 2),
                                        "change_pct": None if chg is None else round(chg, 2),
                                        "drawdown_pct": None if dd is None or isinstance(dd, str) else round(dd, 2),
                                        "extra": dd if isinstance(dd, str) else None,
                                        "ma200_dev_pct": None if ma is None else round(ma, 2)} for d, c, chg, dd, ma in r["rows"]]}
                          for k, r in ref.items()},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_text(series, v, ref, pos, dt))
    if args.prompt or args.opus:
        prompt_text = render_prompt(series, v, ref, here, pos, dt)
        if args.prompt:
            pp = os.path.join(here, "prompt_for_opus.md")
            with open(pp, "w", encoding="utf-8") as f:
                f.write(prompt_text)
            print("已產生：%s" % pp)
        if args.opus:
            try:
                print("已產生投資建議：%s" % ask_opus(prompt_text, here))
            except Exception as e:  # noqa: BLE001
                print("呼叫 Claude Opus 失敗：%s" % e)
                print("可改用 prompt_for_opus.md，手動貼給 Claude。")
    return 0 if not v["missing"] else 1



# ---------------------------------------------------------------- 使用者自訂規則（config.toml）
# 放在所有預設值定義之後：讀專案根目錄的 config.toml 覆寫門檻（見 engine/settings.py、config.example.toml）
import settings as _settings  # noqa: E402
CONFIG_STATUS = _settings.apply(sys.modules[__name__])


if __name__ == "__main__":
    sys.exit(main())
