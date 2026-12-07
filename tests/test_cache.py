"""本地行情快取：增量更新、配息時整段重抓、盤中暫值不寫入、逐日資料只抓缺的日期。

快取錯了會讓判斷用到錯的數字，而且不容易發現，所以重點是「有快取和沒快取的結果要完全一樣」。
"""
import json
from datetime import date, timedelta

import market_signals as ms
import services


def _latest(snap):
    out = {k: v["rows"][-1] for k, v in snap["series"].items()}
    out.update({k: (v["rows"][-1] if v["rows"] else v["error"]) for k, v in snap["ref"].items()})
    return out


def _fresh_process():
    """模擬重開程式：清掉記憶體快取，只留本地檔案快取。"""
    for c in (ms._YCACHE, ms._YFULL, ms._FRED, ms._GAPS):
        c.clear()


def test_warm_start_uses_cache_and_gives_identical_results(web):
    cold = services.load_signals(5)
    assert cold["load"]["full"] >= 6                     # 第一次：Yahoo 全部整段下載
    _fresh_process()
    web.reset_calls()
    warm = services.load_signals(5)
    assert warm["load"]["full"] == 0                     # 之後：只增量
    assert web.count("cboe") == 0 and web.count("twse") == 0   # 逐日資料全部從快取讀
    assert _latest(cold) == _latest(warm)


def test_new_day_is_fetched_incrementally(web):
    services.load_signals(5)
    web.add_day()
    _fresh_process()
    snap = services.load_signals(5)
    assert snap["load"]["full"] == 0
    assert snap["series"]["VIX"]["rows"][-1][0] == web.yahoo["^VIX"][-1][0]


def test_dividend_triggers_full_refetch_of_that_symbol_only(web):
    services.load_signals(5)
    web.dividend("0050.TW")
    _fresh_process()
    snap = services.load_signals(5)
    full = [x for x in snap["load"]["detail"] if x[0] == "yahoo" and x[2] == "full"]
    assert full == [("yahoo", "0050.TW", "full")]
    rows = ms.fetch_yahoo_full("0050.TW")[0]
    assert abs(rows[0][2] - web.yahoo["0050.TW"][0][2]) < 1e-9   # 快取裡的還原股價已更新


def test_provisional_close_is_not_cached(web):
    web.provisional = True
    ms.fetch_yahoo_full("^VIX")
    cached = json.load(open(ms._cache_file("yahoo_^VIX"), encoding="utf-8"))["rows"]
    assert cached[-1][0] != web.yahoo["^VIX"][-1][0].isoformat()


def test_fred_monthly_series_refetch_120_days(web):
    web.fred["PAYEMS"] = [(date(2023, m, 1) if m <= 12 else date(2024, m - 12, 1), 150000 + m) for m in range(1, 25)]
    ms.fetch_fred("PAYEMS", 9999)
    _fresh_process()
    web.reset_calls()
    ms.fetch_fred("PAYEMS", 9999)
    q = [c[2] for c in web.calls if "fred" in c[0]][0]
    assert "cosd=%s" % (date(2024, 12, 1) - timedelta(days=120)).isoformat() in q


def test_fred_daily_series_refetch_30_days(web):
    ms.fetch_fred("BAMLH0A0HYM2", 9999)
    last = web.fred["BAMLH0A0HYM2"][-1][0]
    _fresh_process()
    web.reset_calls()
    ms.fetch_fred("BAMLH0A0HYM2", 9999)
    q = [c[2] for c in web.calls if "fred" in c[0]][0]
    assert "cosd=%s" % (last - timedelta(days=30)).isoformat() in q


def test_same_symbol_different_ranges_share_one_request(web):
    ms.fetch_yahoo("^VIX", "1mo")
    ms.fetch_yahoo("^VIX", "3mo")
    ms.fetch_yahoo("^VIX", "1y")
    assert web.count("finance.yahoo.com", "%5EVIX") + web.count("finance.yahoo.com", "^VIX") == 1


def test_clear_disk_cache(web):
    services.load_signals(5)
    assert services.clear_data_cache() > 0
    _fresh_process()
    assert services.load_signals(5)["load"]["full"] >= 6


# ---------------------------------------------------------------- 新的參考指標
def test_adr_premium_uses_previous_us_close(web):
    rows = ms.build_adr_premium(3)
    d, prem, _, extra, _ = rows[-1]
    tsm = {r[0]: r[1] for r in web.yahoo["TSM"]}
    prev_us = max(x for x in tsm if x < d)
    tw = {r[0]: r[1] for r in web.yahoo["2330.TW"]}[d]
    fx = {r[0]: r[1] for r in web.yahoo["TWD=X"]}[d]
    assert abs(prem - (tsm[prev_us] * fx / 5 / tw - 1) * 100) < 1e-9
    assert prev_us.isoformat() in extra


def test_foreign_net_and_five_day_sum_cached(web):
    rows = ms.build_foreign(5)
    assert rows[-1][1] == -100.0                    # -90 億 + -10 億（外資自營商）；不含「合計」列
    assert "近 5 日累計 -500 億" in rows[-1][3]
    web.reset_calls()
    ms.build_foreign(5)
    assert web.count("twse", "BFI82U") == 0          # 第二次全部從快取讀
