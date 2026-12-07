"""其他模組：政策狀態、LLM 紀錄、美國總經數據、翻譯、當日走勢。"""
import json
import urllib.error
from datetime import date, timedelta

import pytest

import llm_export
import macro
import market_signals as ms
import policy as pl
import services


# ---------------------------------------------------------------- 政策狀態
def test_policy_status_on_dates(isolated):
    ev, bad = pl.read_events(str(isolated))
    assert not bad and len(ev) == 11
    assert pl.status(ev, date(2026, 11, 24))["nsf"]["name"] == "第10次"
    s = pl.status(ev, date(2026, 6, 1))
    assert s["nsf"] is None and s["last_nsf_end"] == date(2026, 1, 12)
    assert pl.status(ev, date(2026, 1, 12))["nsf"] is None          # 結束日當天視為已結束
    assert pl.status(ev, date(2026, 1, 11))["nsf"]["name"] == "第9次"


def test_policy_save_validates(isolated):
    rows = services.read_policy_rows()
    errs = services.save_policy_rows(rows + [{"類型": "國安基金", "開始": "2027/13/01"}, {"類型": "其他", "開始": "2027-01-01"}])
    assert len(errs) == 2
    rows[-2]["結束"] = "2026-11-20"                                  # 第 10 次退場
    assert services.save_policy_rows(rows) == []
    assert services.load_policy()["nsf"] is None


def test_policy_history_returns(isolated, web):
    h = services.load_policy(with_history=True)["history"]
    assert h[0]["ret_1y"] is not None and h[-1]["ret_since"] is not None


def test_policy_news_alerts(isolated, monkeypatch):
    from fakes import rss
    monkeypatch.setattr(ms, "http_get", lambda u: rss(["國安基金宣布退場 結束第10次護盤", "金管會宣布限空令解除"]))
    active = {"nsf": {"name": "第10次", "start": "2026-11-06"}, "short": {"start": "2026-11-09"}}
    msgs = [m for m, _ in services.policy_news_alerts(active)]
    assert len(msgs) == 2 and "退場" in msgs[0] and "解除" in msgs[1]
    # 未護盤時，「退場」新聞不該觸發「進場」提醒
    assert services.policy_news_alerts({"nsf": None, "short": None}) == []


# ---------------------------------------------------------------- LLM 紀錄
def test_llm_daily_and_comparison(web, isolated):
    services.load_signals(5)
    runs = isolated / "llm" / "runs"
    f = next(runs.iterdir())
    line = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
    line["time"] = (date.today() - timedelta(days=1)).isoformat() + " 15:00:00"
    line["indicators"]["VIX"]["rows"][-1][1] = 25.0
    f.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    s = services.load_signals(5)
    md = open(s["llm_export"]["daily"], encoding="utf-8").read()
    assert "與前一個交易日比較" in md and "VIX 恐慌指數：25.00 →" in md
    assert "計入規則" in md and "政策狀態" in md


def test_llm_berkshire_markdown(sec, isolated):
    b = services.load_berkshire(3)
    md = open(b["llm_export"][1], encoding="utf-8").read()
    assert "人事時間線" in md and "巴菲特 / 遺產相關申報" in md and "3774.35 億美元" in md


# ---------------------------------------------------------------- 美國總經數據
def test_macro_transforms():
    rows = [(date(2025, 1, 1) + timedelta(days=31 * i), 100.0 + i) for i in range(14)]
    assert macro._transform(rows, "diff")[-1][1] == 1.0
    assert abs(macro._transform(rows, "yoy")[-1][1] - ((113 / 101) - 1) * 100) < 1e-9


def test_macro_load_daily_compares_one_month(web):
    web.fred["DGS10"] = [(date(2026, 1, 1) + timedelta(days=i), 4.0 + i * 0.001) for i in range(300)]
    items = {x["id"]: x for x in macro.load()}
    d = items["DGS10"]
    assert d["daily"] and d["change_label"] == "較 1 個月前" and abs(d["change"] - 0.021) < 1e-9
    assert items["PAYEMS"]["error"]                     # 沒有資料的序列：回報錯誤，不影響其他


# ---------------------------------------------------------------- 翻譯
def _fake_translate(mode):
    calls = {"n": 0}

    def fn(text, retries=2):
        calls["n"] += 1
        if mode == "429":
            raise urllib.error.HTTPError("u", 429, "Too Many", {}, None)
        return "\n".join("譯:" + l for l in text.split("\n"))
    return fn, calls


def test_translate_rate_limited_reports_reason(monkeypatch):
    fn, calls = _fake_translate("429")
    monkeypatch.setattr(services, "_translate_one", fn)
    r = services.translate_titles(["t%d" % i for i in range(23)])
    assert not any(r) and "429" in services.TRANSLATE_STATUS["error"] and calls["n"] <= 3


def test_translate_cached(monkeypatch):
    fn, calls = _fake_translate("ok")
    monkeypatch.setattr(services, "_translate_one", fn)
    titles = ["t%d" % i for i in range(12)]
    assert services.translate_titles(titles)[5] == "譯:t5"
    n = calls["n"]
    services.translate_titles(titles)
    assert calls["n"] == n                              # 第二次全部從快取讀


# ---------------------------------------------------------------- 當日走勢
def test_intraday_trigger_price_maps_back_to_20pct(web):
    it = services.load_intraday("0050.TW")
    assert it["rows"] and it["chg_pct"] < 0
    rows = ms.fetch_yahoo_full("0050.TW")[0]
    peak = max(a for _, _, a in rows)
    ratio = rows[-1][2] / rows[-1][1]
    trigger = it["levels"][0]["price"]
    assert (1 - trigger * ratio / peak) * 100 == pytest.approx(20.0)
