"""決策日誌：去重、規則版本、紀律檢查。"""
from datetime import date

import journal
import services


def test_same_verdict_updates_instead_of_inserting(web):
    a = services.load_signals(5)
    b = services.load_signals(5)
    assert a["journal"][0] == "new" and b["journal"] == ("updated", a["journal"][1])
    rows = services.load_journal()["rows"]
    assert len(rows) == 1 and rows[0]["check_count"] == 2


def test_purchase_changes_verdict_and_adds_snapshot(web, ledger):
    services.load_signals(5)
    ledger([(date.today().isoformat(), "16.7", "第一批")])
    s = services.load_signals(5)
    assert s["journal"][0] == "new"
    assert len(services.load_journal()["rows"]) == 2


def test_rule_change_adds_snapshot(web, monkeypatch):
    import market_signals as ms
    services.load_signals(5)
    monkeypatch.setitem(ms.TW_VOL, "min_dd", 5.0)        # 規則版本改變
    assert services.load_signals(5)["journal"][0] == "new"


def test_notes_saved(web):
    services.load_signals(5)
    rid = services.load_journal()["rows"][0]["id"]
    services.save_journal_notes({rid: "照規則買第一批"})
    assert services.load_journal()["rows"][0]["user_note"] == "照規則買第一批"


def _row(i, first, last, buy):
    return {"id": i, "first_seen": first, "last_seen": last, "buy_now": buy, "advice": "a", "buy_pct": 33.3,
            "target_pct": 33.3}


def test_compliance_executed_missed_and_outside():
    rows = [_row(1, "2026-10-01 10:00:00", "2026-10-03 10:00:00", 1),
            _row(2, "2026-10-05 10:00:00", "2026-10-05 10:00:00", 0),
            _row(3, "2026-10-10 10:00:00", "2026-10-10 10:00:00", 1)]
    purchases = [(date(2026, 10, 12), 16.7, "照建議"), (date(2026, 10, 25), 10.0, "手癢")]
    eps, outside = journal.compliance(rows, purchases, 7)
    assert [e["result"] for e in eps] == ["未執行", "已執行"]
    assert [o["date"] for o in outside] == ["2026-10-25"]


def test_compliance_ignores_purchases_before_journal_started():
    rows = [_row(1, "2026-11-01 10:00:00", "2026-11-01 10:00:00", 0)]
    _, outside = journal.compliance(rows, [(date(2026, 1, 2), 5.0, "")], 7)
    assert outside == []
