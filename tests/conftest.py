"""共用夾具。

每個測試都在隔離環境執行：
  - data/ 與快取指向暫存資料夾，不會讀寫你真正的 data/
  - 網路全部擋掉；需要資料的測試用 web / sec 夾具提供合成回應
  - 證交所、Cboe 的限流等待改成不等
"""
import copy
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "engine"), os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

# 測試不讀使用者的 config.toml（自訂門檻會讓回歸測試失敗）；要在 import 引擎之前設定
os.environ["BUYPOINT_CONFIG"] = ""

import berkshire as bk  # noqa: E402
import market_signals as ms  # noqa: E402
import services  # noqa: E402
from fakes import FakeSEC, FakeWeb  # noqa: E402

PROFILE = "投資期間：10 年以上\n投資標的：0050\n可承受的帳面回撤：30%\n"


class _NoSleepTime:
    """time 模組的替身：sleep 不等，其他（time.time() 等）照常。只替換在個別模組上。"""

    def sleep(self, seconds):
        pass

    def __getattr__(self, name):
        return getattr(time, name)


class NetworkBlocked(RuntimeError):
    pass


def _blocked(*a, **k):
    raise NetworkBlocked("測試中不允許連網：%s" % (a[0] if a else ""))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "investor_profile.txt").write_text(PROFILE, encoding="utf-8")
    (data / "purchases.csv").write_text("日期,投入比例%,備註\n", encoding="utf-8-sig")
    monkeypatch.setattr(services, "DATA_DIR", str(data))
    monkeypatch.setattr(ms, "CACHE_DIR", str(data / "cache"))
    monkeypatch.setattr(bk, "CACHE_DIR", str(data / "sec_cache"))
    monkeypatch.setattr(bk, "ENV_PATH", str(tmp_path / ".env"))          # 不碰真正的 .env
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(bk, "SEC_USER_AGENT", bk.DEFAULT_USER_AGENT)
    monkeypatch.setattr(ms, "http_get", _blocked)
    monkeypatch.setattr(bk, "get", _blocked)
    monkeypatch.setattr(services, "_translate_one", _blocked)
    # 只在工具自己的模組取消限流等待；不能動全域的 time.sleep：
    # Streamlit AppTest 等頁面跑完時用 time.sleep(0.001) 輪詢，sleep 變成空操作會讓它空轉占滿 CPU，
    # 在 Windows 上會把執行頁面的執行緒餓死，測試卡住（2026-12-08 在 Windows 發生過）。
    monkeypatch.setattr(ms, "time", _NoSleepTime())
    monkeypatch.setattr(bk, "time", _NoSleepTime())
    # 執行期會被改寫的全域狀態：測試前清空、測試後還原
    indicators = copy.deepcopy(ms.INDICATORS)
    for cache in (ms._YCACHE, ms._YFULL, ms._FRED, ms._GAPS, bk._MEM):
        cache.clear()
    del ms.FETCH_LOG[:]
    yield data
    ms.INDICATORS.clear()
    ms.INDICATORS.update(indicators)
    for cache in (ms._YCACHE, ms._YFULL, ms._FRED, ms._GAPS, bk._MEM):
        cache.clear()


@pytest.fixture
def web(monkeypatch):
    """合成市場資料（含最近一段急跌），取代 market_signals.http_get。"""
    w = FakeWeb()
    monkeypatch.setattr(ms, "http_get", w)
    return w


@pytest.fixture
def sec(monkeypatch):
    """合成的 Berkshire SEC 申報，取代 berkshire.get。"""
    s = FakeSEC(bk)
    monkeypatch.setattr(bk, "get", s)
    return s


@pytest.fixture
def ledger(isolated):
    """寫入買進紀錄：ledger([("2026-11-20", "33.3", "第一批")])。"""
    def write(rows):
        with open(isolated / "purchases.csv", "w", encoding="utf-8-sig") as f:
            f.write("日期,投入比例%,備註\n")
            for r in rows:
                f.write(",".join(r) + "\n")
    return write
