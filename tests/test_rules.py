"""規則判定：命中數、極端規則、台股波動率的計入方式、部位建議、慢速型。

這些函式直接決定「買不買、買多少」，改規則後一定要跑。
"""
from datetime import date, timedelta

import pytest

import market_signals as ms

H, E, N, P = ms.STATUS_HIT, ms.STATUS_EXTREME, ms.STATUS_NORMAL, ms.STATUS_PENDING
DAY = date(2026, 11, 24)


def series(vix=20.0, dd=(10.0, None), oas=3.5, twvol=(20.0, N)):
    """組出 verdict() 需要的 series。dd、twvol 為 (數值, 狀態)；狀態 None 表示依門檻自動分類。"""
    dd_val, dd_st = dd
    return {"VIX": {"rows": [(DAY, vix, ms.classify("VIX", vix))]},
            "DD": {"rows": [(DAY, dd_val, dd_st or ms.classify("DD", dd_val))]},
            "OAS": {"rows": [(DAY, oas, ms.classify("OAS", oas))]},
            "TWVOL": {"rows": [(DAY, twvol[0], twvol[1])]}}


def ledger(*rows):
    return {"rows": [(date.fromisoformat(d), pct, "") for d, pct in rows], "bad": []}


# ---------------------------------------------------------------- 分類與連續確認
@pytest.mark.parametrize("key,value,expected", [
    ("VIX", 30.0, N), ("VIX", 30.01, H), ("VIX", 40.01, E),          # VIX 用「大於」
    ("DD", 19.99, N), ("DD", 20.0, H), ("DD", 30.0, E),               # 回檔用「大於等於」
    ("OAS", 5.0, N), ("OAS", 5.01, H), ("OAS", 8.01, E),
])
def test_classify_thresholds(key, value, expected):
    assert ms.classify(key, value) == expected


def test_confirm_requires_consecutive_days():
    # 只有最後一天達標 → 達標待確認；連續兩天 → 觸發
    assert ms.classify_confirmed("DD", [19.0, 21.0]) == [P]
    assert ms.classify_confirmed("DD", [21.0, 22.0]) == [H]
    # 一天極端、一天觸發 → 取較弱的一級
    assert ms.classify_confirmed("DD", [31.0, 25.0]) == [H]


def test_confirm_not_across_data_gap():
    # 中間缺一天資料：不跨缺口確認
    assert ms.classify_confirmed("DD", [21.0, 22.0], gaps=[False, True]) == [P]


# ---------------------------------------------------------------- 命中數 → 目標比例
@pytest.mark.parametrize("kw,stage", [
    (dict(), 0),
    (dict(vix=31), 0),                                   # 命中 1：不動作
    (dict(vix=31, dd=(21, H)), 1),                        # 命中 2：1/3
    (dict(vix=31, dd=(21, H), oas=5.5), 2),               # 命中 3：2/3
    (dict(vix=41), 2),                                    # 單一極端、無其他命中：2/3（原規則 3/3）
    (dict(vix=41, dd=(21, H)), 3),                        # 極端 + 另 1 個命中：3/3
    (dict(vix=31, dd=(21, P)), 0),                        # 達標待確認不計入
])
def test_verdict_stage(kw, stage):
    assert ms.verdict(series(**kw))["stage"] == stage


def test_extreme_alone_wording_is_target_not_cap():
    v = ms.verdict(series(vix=41))
    assert "目標累計約 2/3" in v["action"] and "上限" not in v["action"]


def test_extreme_alone_cap_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(ms, "EXTREME_ALONE_CAP", False)
    assert ms.verdict(series(vix=41))["stage"] == 3


# ---------------------------------------------------------------- 台股波動率的計入方式（2026-11-24 修正）
def test_twvol_extreme_counts_only_as_hit():
    v = ms.verdict(series(dd=(17.0, None), twvol=(60.0, E)))
    assert v["hits"] == 1 and not v["extreme"] and v["stage"] == 0
    assert v["effective"]["TWVOL"] == H
    assert any("只計為「命中」" in n for n in v["notes"])


def test_twvol_not_counted_when_drawdown_small():
    v = ms.verdict(series(dd=(8.0, None), twvol=(60.0, E)))
    assert v["hits"] == 0 and v["effective"]["TWVOL"] == N
    assert any("未達" in n for n in v["notes"])


def test_twvol_settings_can_be_turned_off(monkeypatch):
    monkeypatch.setitem(ms.TW_VOL, "extreme_counts", True)
    monkeypatch.setitem(ms.TW_VOL, "min_dd", 0)
    v = ms.verdict(series(dd=(8.0, None), twvol=(60.0, E)))
    assert v["extreme"] and v["stage"] == 2


def test_drawdown_extreme_still_triggers_full_target():
    # 0050 回檔本身極端 + 台股波動率命中 → 3/3（極端規則仍對回檔有效）
    assert ms.verdict(series(dd=(32.0, E), twvol=(40.0, E)))["stage"] == 3


# ---------------------------------------------------------------- 部位建議
def test_position_target_zero_means_watch():
    p = ms.position({"stage": 0}, ledger(), today=DAY)
    assert p["target_pct"] == 0 and not p["buy_now"] and "只觀察" in p["advice"]


def test_position_buys_one_batch():
    p = ms.position({"stage": 2}, ledger(), today=DAY)
    assert p["buy_now"] and p["buy_pct"] == pytest.approx(100 / 3, abs=0.1)


def test_position_waits_for_batch_gap():
    p = ms.position({"stage": 2}, ledger(("2026-11-20", 33.3)), today=DAY)
    assert not p["buy_now"] and "未滿 14 天" in p["advice"]
    p = ms.position({"stage": 2}, ledger(("2026-11-20", 33.3)), today=DAY + timedelta(days=10))
    assert p["buy_now"]


def test_position_already_at_target():
    p = ms.position({"stage": 1}, ledger(("2026-11-20", 33.3)), today=DAY + timedelta(days=30))
    assert not p["buy_now"] and "不需加碼" in p["advice"]


def test_position_slow_mode_caps_at_two_thirds_until_released():
    slow = {"slow": {"active": True, "released": False}}
    p = ms.position({"stage": 3}, ledger(("2026-10-01", 66.7)), today=DAY, dt=slow)
    assert p["target_pct"] == pytest.approx(66.7, abs=0.1) and p["rule_target_pct"] == 100
    assert not p["buy_now"] and "保留最後 1/3" in p["advice"]
    released = {"slow": {"active": True, "released": True}}
    p = ms.position({"stage": 3}, ledger(("2026-10-01", 66.7)), today=DAY, dt=released)
    assert p["buy_now"] and p["buy_pct"] == pytest.approx(100 / 6, abs=0.1)   # 慢速型每批 1/6


def test_position_slow_mode_uses_longer_gap():
    slow = {"slow": {"active": True, "released": False}}
    p = ms.position({"stage": 2}, ledger(("2026-11-04", 16.7)), today=DAY, dt=slow)   # 20 天
    assert not p["buy_now"] and "未滿 28 天" in p["advice"]


def test_position_fast_type_reminds_to_buy():
    p = ms.position({"stage": 0}, ledger(), today=DAY, dt={"accelerate": True})
    assert p["buy_now"] and "快速型" in p["advice"]


# ---------------------------------------------------------------- 慢速型判斷
def _oas(vals):
    return [(date(2026, 1, 1) + timedelta(days=i), v) for i, v in enumerate(vals)]


@pytest.mark.parametrize("vals,active,released", [
    ([3.0] * 59 + [3.4], False, False),                    # 平靜
    ([3.0] * 50 + [3.5] * 9 + [4.1], True, False),         # 水位 > 4%
    ([2.8] * 50 + [3.3] * 9 + [3.85], True, False),        # 21 筆內上升 >= 1 個百分點
    ([3.0] * 40 + [6.0] * 10 + [5.4] * 10, True, True),    # 自高點回落 >= 0.5 → 可動用最後 1/3
])
def test_slow_mode_state(vals, active, released):
    s = ms.slow_mode_state(_oas(vals))
    assert (s["active"], s["released"]) == (active, released)


def test_twvol_percentile_uses_only_past_data():
    tv = ms.twvol_statuses([(i, float(i)) for i in range(1000)])
    assert tv[749][2] is None                    # 歷史不足 min_history
    assert tv[750][3] == 674.0 and tv[750][4] == 730.0   # 門檻只用 0..749


# ---------------------------------------------------------------- 回歸測試：你的真實數值
# 指標數值為 2026-11/12 的真實市場資料；部位（2026-11-20 買進 33.3%）為虛構。
# 規則改了導致這裡失敗時，先確認新的結論是不是你要的，再更新預期值。
REAL = [
    # (說明, 查詢日, VIX, 0050 回檔與狀態, HY OAS, 台股波動率, 慢速型, 預期階段, 預期目標 %, 建議關鍵字)
    ("11-20 資料：三指標命中", date(2026, 11, 23), 35.89, (27.51, H), 3.52, 49.44, False, 2, 66.7, "未滿 14 天"),
    ("11-23：回檔、波動命中", date(2026, 11, 23), 29.23, (25.32, H), 3.52, 50.88, False, 1, 33.3, "不需加碼"),
    ("11-24：只剩波動極端（修正前誤判 2/3）", date(2026, 11, 24), 29.53, (17.85, N), 3.76, 61.45, True, 0, 0.0, "只觀察"),
    ("12-04：只剩波動極端", date(2026, 12, 4), 18.46, (17.25, N), 3.48, 62.84, False, 0, 0.0, "只觀察"),
    ("12-18 假設狀態不變（Opus 擔心會叫你買）", date(2026, 12, 18), 29.53, (17.85, N), 3.76, 61.45, True, 0, 0.0, "只觀察"),
]


@pytest.mark.parametrize("label,day,vix,dd,oas,tv,slow,stage,target,word", REAL, ids=[r[0] for r in REAL])
def test_regression_real_snapshots(label, day, vix, dd, oas, tv, slow, stage, target, word):
    v = ms.verdict(series(vix=vix, dd=dd, oas=oas, twvol=(tv, E)))
    p = ms.position(v, ledger(("2026-11-20", 33.3)), today=day, dt={"slow": {"active": slow, "released": False}})
    assert v["stage"] == stage
    assert p["target_pct"] == pytest.approx(target, abs=0.1)
    assert word in p["advice"]
