"""頁面冒煙測試：用 Streamlit 官方的 AppTest 實際執行每個頁面，確認沒有例外。

AppTest 在同一個程序裡執行頁面，所以假網路層（web / sec 夾具）一樣有效。
"""
import os

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import services

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMEOUT = 120
pytestmark = pytest.mark.pages


def run_page(name):
    st.cache_data.clear()
    at = AppTest.from_file(os.path.join(ROOT, "views", name), default_timeout=TIMEOUT)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    return at


def texts(at):
    return " ".join([m.value for m in at.markdown] + [h.value for h in at.subheader] + [t.value for t in at.title]
                    + [c.value for c in at.caption] + [w.value for w in at.warning]
                    + [i.value for i in at.info] + [e.value for e in at.error])


def test_home(web, ledger):
    ledger([("2026-11-20", "33.3", "第一批")])
    at = run_page("home.py")
    assert any(m.label == "規則命中" for m in at.metric)
    labels = [m.label for m in at.metric]
    assert "以現價估算的回檔" in labels                  # 當日走勢
    assert "政策狀態" in texts(at)
    assert not at.error, [e.value for e in at.error]


def test_news(web):
    import macro
    from datetime import date, timedelta
    for sid, *_ in macro.SERIES:                        # 每個總經序列給 3 年的合成資料
        web.fred[sid] = [(date(2023, 1, 1) + timedelta(days=i), 100.0 + i * 0.01) for i in range(0, 1100, 7)]
    at = run_page("news.py")
    assert "美國經濟數據" in texts(at)
    labels = [m.label for m in at.metric]
    assert len([x for x in macro.SERIES if x[1] in labels]) == len(macro.SERIES)
    assert not [c.value for c in at.caption if "取得失敗" in c.value]


def test_berkshire(web, sec, monkeypatch):
    monkeypatch.setattr(services, "translate_titles", lambda ts: [None] * len(ts))
    at = run_page("berkshire_page.py")
    assert at.title[0].value == "波克夏動向"
    assert "遺產相關申報" in texts(at)                    # 逝世後的遺產申報提醒
    assert any("現金 + 短期國庫券" == m.label for m in at.metric)


def test_journal_empty_and_with_data(web):
    at = run_page("journal_page.py")
    assert "還沒有紀錄" in texts(at)
    services.load_signals(5)
    at = run_page("journal_page.py")
    assert any(m.label == "快照筆數" for m in at.metric)
    assert not at.exception
    import shadow
    assert shadow.SHADOW_RULES[-1]["rule_id"] in texts(at)    # 🧪 影子規則分頁（預設顯示最新規則）


def test_ledger():
    run_page("ledger.py")


@pytest.mark.parametrize("name", ["backtest_dd_page.py", "backtest_combo_page.py"])
def test_backtest_pages_render(name):
    run_page(name)                                       # 只確認頁面能開；回測本身要按按鈕才跑


def test_no_module_name_collision_between_views_and_engine():
    """views/ 與 engine/ 不能有同名檔案：否則 import journal 之類的可能載入到頁面檔（曾發生過）。"""
    views = {f[:-3] for f in os.listdir(os.path.join(ROOT, "views")) if f.endswith(".py")}
    engine = {f[:-3] for f in os.listdir(os.path.join(ROOT, "engine")) if f.endswith(".py")}
    root = {f[:-3] for f in os.listdir(ROOT) if f.endswith(".py")}
    assert not (views & engine) and not (views & root), views & (engine | root)


def test_app_routes_all_pages_with_original_urls():
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    for f in os.listdir(os.path.join(ROOT, "views")):
        if f.endswith(".py"):
            assert '"%s"' % f in src, "%s 沒有註冊在 app.py" % f
    for url in ("berkshire", "journal", "backtest_dd", "backtest_combo", "setup"):
        assert 'url_path="%s"' % url in src


def test_global_sleep_not_patched():
    """conftest 不能把全域 time.sleep 換掉（AppTest 的等待迴圈要靠它讓出 CPU）。"""
    import time
    t0 = time.perf_counter()
    time.sleep(0.02)
    assert time.perf_counter() - t0 >= 0.015
