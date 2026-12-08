"""影子運行：防前視偏差、收盤值不改寫、規則版本、評估去重疊。"""
import sqlite3
from datetime import date, timedelta

import pytest

import services
import shadow


def _days(n, start=date(2020, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _adj(days, prices):
    return [(d, p, p) for d, p in zip(days, prices)]


def test_vix_uses_only_earlier_us_close():
    d = _days(3)
    daily = shadow.compute_daily(_adj(d, [10, 11, 12]), [(d[0], 15.0), (d[1], 30.0), (d[2], 99.0)], [])
    # 台股 d[1] 收盤時，美股 d[1] 還沒收盤 → 只能用 d[0] 的 VIX
    assert daily[1]["vix"] == 15.0 and daily[1]["vix_date"] == d[0]
    assert daily[0]["vix"] is None


def test_ma200_and_ret250_need_enough_history():
    d = _days(260)
    daily = shadow.compute_daily(_adj(d, [100.0] * 259 + [130.0]), [], [])
    assert daily[198]["dev_ma200_pct"] is None and daily[199]["dev_ma200_pct"] == pytest.approx(0.0)
    assert daily[-1]["ret_250d_pct"] == pytest.approx(30.0)
    assert daily[-1]["dev_ma200_pct"] == pytest.approx((130 / ((199 * 100 + 130) / 200) - 1) * 100)


def test_pct_rank():
    assert shadow.pct_rank([1, 2, 3, 4], 2) == 50.0
    assert shadow.pct_rank([], 2) is None


def test_trigger_needs_consecutive_days():
    rule = {"rule_id": "overheat_trim", "version": 1, "side": "sell",
            "params": dict(shadow.SHADOW_RULES[0]["params"], confirm_days=3)}
    hot = {"dev_ma200_pct": 20.0, "ret_250d_pct": 40.0, "vix_pct_1y": 50.0, "twvol_pct_1y": 50.0}
    cold = {"dev_ma200_pct": 0.0, "ret_250d_pct": 0.0, "vix_pct_1y": 50.0, "twvol_pct_1y": 50.0}
    seq = [hot, hot, cold, hot, hot, hot]
    res = shadow.evaluate_rule(rule, [dict(x, date=i) for i, x in enumerate(seq)])
    assert [t for _, _, _, t, _ in res] == [0, 0, 0, 0, 0, 1]
    assert res[-1][4] == "trim_10pct"


def test_missing_values_do_not_count_as_hits():
    rule = shadow.SHADOW_RULES[0]
    _, hits, n, _, _ = shadow.evaluate_rule(rule, [{"date": 0, "dev_ma200_pct": 99.0}])[0]
    assert hits == 1 and n == 1


def test_final_rows_are_not_rewritten_but_provisional_is(isolated):
    data = str(isolated)
    d = _days(5)
    shadow.record(data, _adj(d, [1, 2, 3, 4, 5]), [], [], provisional=True)
    shadow.record(data, _adj(d, [9, 9, 9, 9, 6]), [], [], provisional=False)
    con = sqlite3.connect(shadow.os.path.join(data, "journal.db"))
    rows = con.execute("SELECT close_0050, provisional, source FROM shadow_daily ORDER BY date").fetchall()
    assert [r[0] for r in rows] == [1, 2, 3, 4, 6]       # 前 4 天是收盤值，不改寫；最後一天暫值被覆蓋
    assert rows[-1][1:] == (0, "live") and rows[0][2] == "backfill"


def test_changing_params_without_new_version_raises(isolated):
    d = _days(3)
    shadow.record(str(isolated), _adj(d, [1, 2, 3]), [], [])
    bad = [dict(shadow.SHADOW_RULES[0], params=dict(shadow.SHADOW_RULES[0]["params"], min_hits=3))]
    with pytest.raises(shadow.RuleVersionError):
        shadow.record(str(isolated), _adj(d, [1, 2, 3]), [], [], rules=bad)
    ok = [dict(bad[0], version=2)]
    shadow.record(str(isolated), _adj(d, [1, 2, 3]), [], [], rules=ok)


def test_evaluate_counts_each_episode_once(isolated):
    data = str(isolated)
    rule = {"rule_id": "overheat_trim", "version": 1, "side": "sell",
            "params": dict(shadow.SHADOW_RULES[0]["params"], confirm_days=1, min_hits=1, dev_ma200_min=-1000)}
    d = _days(300)
    prices = [100 * (1.001 ** i) for i in range(300)]
    shadow.record(data, _adj(d, prices), [], [], rules=[rule])
    ev = shadow.evaluate(data)
    # 第 200 天起每天都觸發 → 只算 1 段
    assert len(ev["episodes"]) == 1 and ev["episodes"][0]["days"] == 101
    assert ev["baseline"]["ret_20d"] == pytest.approx((1.001 ** 20 - 1) * 100)


def test_forward_returns():
    d = _days(70)
    fwd = shadow.forward_returns(_adj(d, [100.0] * 5 + [80.0] + [120.0] * 64))
    assert fwd[d[0]]["ret_20d"] == pytest.approx(20.0)
    assert fwd[d[0]]["max_dd_60d"] == pytest.approx(-20.0)
    assert fwd[d[-1]]["ret_20d"] is None


def test_load_signals_writes_shadow_without_affecting_verdict(web):
    snap = services.load_signals(5)
    assert "shadow_error" not in snap, snap.get("shadow_error")
    assert snap["shadow"]["new"] > 250           # 第一次執行：用歷史資料回補
    again = services.load_signals(5)
    assert again["shadow"]["new"] <= 1           # 第二次只會更新最新一天
    ev = services.load_shadow()
    assert ev["n_days"] == snap["shadow"]["new"]


def test_describe_marks_hits_and_missing():
    rule = shadow.SHADOW_RULES[0]
    rec = {"dev_ma200_pct": 23.0, "ret_250d_pct": 10.0, "vix_pct_1y": 0.0, "twvol_pct_1y": None}
    ds = {x["name"]: x for x in shadow.describe(rule, rec)}
    assert ds["dev_ma200"]["hit"] is True and ds["ret_250d"]["hit"] is False
    assert ds["vix_pct"]["hit"] is True and ds["twvol_pct"]["hit"] is None
    assert ds["dev_ma200"]["threshold"] == ">= 15"


def test_evaluate_returns_series_and_conds(isolated):
    d = _days(30)
    shadow.record(str(isolated), _adj(d, list(range(1, 31))), [], [])
    ev = shadow.evaluate(str(isolated))
    assert len(ev["series"]) == 30 and ev["series"][-1]["adj"] == 30
    assert len(ev["latest"]["conds"]) == 4


FADE = next(r for r in shadow.SHADOW_RULES if r["rule_id"] == "overheat_fade")


def test_fade_triggers_only_after_overheat_then_weakness():
    p = dict(FADE["params"], confirm_days=1, window=3, overheat=dict(FADE["params"]["overheat"], confirm_days=1))
    rule = dict(FADE, params=p)
    hot = {"dev_ma200_pct": 20.0, "ret_250d_pct": 40.0, "vix_pct_1y": 10.0, "twvol_pct_1y": 50.0, "dev_ma50_pct": 5.0}
    weak = dict(hot, dev_ma200_pct=5.0, ret_250d_pct=10.0, dev_ma50_pct=-1.0)
    seq = [weak, hot, hot, weak, weak, weak, weak, weak]
    res = shadow.evaluate_rule(rule, [dict(x, date=i) for i, x in enumerate(seq)])
    # 第 0 天沒有過熱史 → 不觸發；過熱當天價格在均線上 → 不觸發；之後轉弱 3 天內觸發，超過 window 就不算
    assert [t for _, _, _, t, _ in res] == [0, 0, 0, 1, 1, 1, 0, 0]


def test_added_column_is_migrated_and_backfilled(isolated):
    data = str(isolated)
    con = sqlite3.connect(shadow.os.path.join(data, "journal.db"))
    con.executescript(shadow.SCHEMA.replace("    dev_ma50_pct    REAL,                    "
                                            "-- 含息價相對 50 日均線 %（v2 規則加入；舊列由歷史資料補值）\n", ""))
    assert "dev_ma50_pct" not in [r[1] for r in con.execute("PRAGMA table_info(shadow_daily)")]
    con.close()
    d = _days(60)
    shadow.record(data, _adj(d, [100.0] * 60), [], [])
    con = sqlite3.connect(shadow.os.path.join(data, "journal.db"))
    vals = [r[0] for r in con.execute("SELECT dev_ma50_pct FROM shadow_daily ORDER BY date")]
    assert vals[48] is None and vals[49] == pytest.approx(0.0)


def test_evaluate_fade_rule_has_conds(isolated):
    d = _days(30)
    shadow.record(str(isolated), _adj(d, list(range(1, 31))), [], [])
    ev = shadow.evaluate(str(isolated), "overheat_fade", 1)
    assert [c["name"] for c in ev["latest"]["conds"]] == ["recent_overheat", "below_ma50", "vix_jump"]


GREED = next(r for r in shadow.SHADOW_RULES if r["rule_id"] == "overheat_greed")


def test_greed_needs_overheat_confirmation_and_no_panic():
    p = dict(GREED["params"], confirm_days=1, overheat=dict(GREED["params"]["overheat"], confirm_days=1))
    rule = dict(GREED, params=p)
    hot = {"dev_ma200_pct": 20.0, "ret_250d_pct": 40.0, "vix_pct_1y": 50.0, "twvol_pct_1y": 50.0}
    seq = [hot,                                   # 過熱但沒有貪婪確認
           dict(hot, pc_equity=0.4),              # + Put/Call 偏低 → 觸發
           dict(hot, pc_equity=0.4, vix_pct_1y=90.0),   # 恐慌區 → 不觸發
           dict(hot, ret_250d_pct=0.0, dev_ma200_pct=0.0, oas_pct_1y=5.0)]  # 沒過熱 → 不觸發
    res = shadow.evaluate_rule(rule, [dict(x, date=i) for i, x in enumerate(seq)])
    assert [t for _, _, _, t, _ in res] == [0, 1, 0, 0]


def test_extra_series_are_as_of():
    d = _days(70)
    margin = [(x, 1000.0) for x in d[:5]] + [(x, 1200.0) for x in d[5:]]
    daily = shadow.compute_daily(_adj(d, [1.0] * 70), [], [], extra={
        "oas": [(d[5], 3.0), (d[6], 9.0)], "margin": margin, "pc": [(d[0], 0.4)]})
    assert daily[6]["oas"] == 3.0                         # 美國同日資料不能用
    assert daily[69]["margin_chg_60d_pct"] == pytest.approx(0.0)
    assert daily[64]["margin_chg_60d_pct"] == pytest.approx(20.0)   # 60 個交易日前是 d[4]
    assert daily[1]["pc_equity"] == 0.4 and daily[20]["pc_equity"] is None   # 超過 7 天的舊值不用
