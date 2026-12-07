"""使用者自訂規則（config.toml）：覆寫、警告、說明文字、範本可直接使用。"""
import os

import pytest

import market_signals as ms
import settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def fresh(monkeypatch):
    """讓每個測試在乾淨的預設值上套用設定，結束後還原。"""
    for name in ("TW_VOL", "SLOW_MODE", "DROP_TYPE"):
        monkeypatch.setattr(ms, name, dict(getattr(ms, name)))
    for name in ("CONFIRM_DAYS", "MIN_GAP_DAYS", "EXTREME_ALONE_CAP"):
        monkeypatch.setattr(ms, name, getattr(ms, name))
    return ms


def write(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_tests_do_not_read_user_config():
    assert ms.CONFIG_STATUS["path"] is None and not ms.CONFIG_STATUS["loaded"]


def test_no_config_keeps_defaults_and_texts(fresh, tmp_path):
    st = settings.apply(fresh, str(tmp_path / "missing.toml"))
    assert not st["loaded"] and not st["warnings"]
    assert fresh.INDICATORS["VIX"]["rule"] == "觸發 > 30 / 極端 > 40"
    assert fresh.INDICATORS["DD"]["rule"] == "觸發 >= 20% / 極端 >= 30%（連續 2 日達標才計入）"
    assert fresh.INDICATORS["OAS"]["rule"] == "觸發 > 5.00% (500bp) / 極端 > 8.00% (800bp)"


def test_overrides_applied_and_rule_text_updated(fresh, tmp_path):
    path = write(tmp_path, """
[indicators.VIX]
trigger = 28
[indicators.DD]
trigger = 18.5
[rules]
min_gap_days = 21
confirm_days = 3
extreme_alone_cap = false
[tw_vol]
min_dd = 0
[slow_mode]
gap_days = 35
""")
    st = settings.apply(fresh, path)
    assert st["loaded"] and not st["warnings"], st["warnings"]
    assert fresh.INDICATORS["VIX"]["trigger"] == 28.0 and isinstance(fresh.INDICATORS["VIX"]["trigger"], float)
    assert fresh.MIN_GAP_DAYS == 21 and fresh.CONFIRM_DAYS == 3 and fresh.EXTREME_ALONE_CAP is False
    assert fresh.TW_VOL["min_dd"] == 0 and fresh.SLOW_MODE["gap_days"] == 35
    assert fresh.INDICATORS["VIX"]["rule"] == "觸發 > 28 / 極端 > 40"
    assert "觸發 >= 18.5%" in fresh.INDICATORS["DD"]["rule"] and "連續 3 日" in fresh.INDICATORS["DD"]["rule"]
    assert ms.classify("VIX", 29) == ms.STATUS_HIT          # 新門檻實際生效


def test_bad_entries_warn_and_are_ignored(fresh, tmp_path):
    path = write(tmp_path, """
[indicators.VIX]
trigger = "thirty"
foo = 1
[indicators.NOPE]
trigger = 1
[rules]
min_gap_days = true
unknown = 1
[tw_vol]
enabled = "yes"
[mystery]
x = 1
""")
    st = settings.apply(fresh, path)
    assert len(st["warnings"]) == 7, st["warnings"]
    assert fresh.INDICATORS["VIX"]["trigger"] == 30.0 and fresh.MIN_GAP_DAYS == 14 and fresh.TW_VOL["enabled"] is True


def test_trigger_above_extreme_warns(fresh, tmp_path):
    st = settings.apply(fresh, write(tmp_path, "[indicators.OAS]\ntrigger = 9.0\n"))
    assert any("trigger 高於 extreme" in w for w in st["warnings"])


def test_broken_toml_falls_back_to_defaults(fresh, tmp_path):
    st = settings.apply(fresh, write(tmp_path, "[indicators.VIX\ntrigger = 1\n"))
    assert not st["loaded"] and "讀取失敗" in st["warnings"][0]
    assert fresh.INDICATORS["VIX"]["trigger"] == 30.0


def test_disable_twvol_removes_indicator(fresh, tmp_path, monkeypatch):
    monkeypatch.setattr(ms, "INDICATORS", {k: dict(v) for k, v in ms.INDICATORS.items()})
    settings.apply(fresh, write(tmp_path, "[tw_vol]\nenabled = false\n"))
    assert "TWVOL" not in ms.INDICATORS


def test_example_file_is_valid_and_changes_nothing(fresh):
    """config.example.toml 原封不動複製成 config.toml 時，不應有警告、也不應改變任何值。"""
    st = settings.apply(fresh, os.path.join(ROOT, "config.example.toml"))
    assert st["loaded"] and not st["warnings"] and not st["applied"]


def test_example_lists_every_setting():
    """範本要列出所有可調整的項目（新增設定時記得同步更新範本）。"""
    text = open(os.path.join(ROOT, "config.example.toml"), encoding="utf-8").read()
    missing = [k for k in list(ms.TW_VOL) + list(ms.SLOW_MODE) + list(ms.DROP_TYPE) + list(settings.RULE_KEYS)
               if "# %s =" % k not in text]
    assert not missing, missing
