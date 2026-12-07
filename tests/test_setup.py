"""初始設定（SEC email、投資人背景、建立 config.toml）與錯誤紀錄。"""
import os
import shutil

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import berkshire as bk
import services

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------- SEC email
def test_sec_contact_validates_and_saves(isolated):
    assert not services.sec_contact_set()
    assert services.save_sec_contact("not-an-email") == "email 格式不正確"
    assert services.save_sec_contact("me@example.org") == ""
    assert services.sec_contact_set()
    assert bk.SEC_USER_AGENT.endswith("me@example.org")               # 不必重開程式就生效


def test_save_env_keeps_other_lines(isolated):
    with open(bk.ENV_PATH, "w", encoding="utf-8") as f:
        f.write("# 註解\nOTHER=1\nSEC_USER_AGENT=old old@example.org\n")
    services.save_sec_contact("new@example.org")
    text = open(bk.ENV_PATH, encoding="utf-8").read()
    assert "# 註解" in text and "OTHER=1" in text and "old@example.org" not in text
    assert text.count("SEC_USER_AGENT=") == 1


# ---------------------------------------------------------------- 投資人背景
def test_profile_template_counts_as_not_filled(isolated):
    services.save_profile(services.PROFILE_TEMPLATE)
    assert not services.profile_filled()
    services.save_profile("投資期間：10 年以上\n投資標的：0050\n可承受的帳面回撤：30%")
    assert services.profile_filled()


# ---------------------------------------------------------------- config.toml
def test_create_config_from_example(tmp_path, monkeypatch):
    shutil.copyfile(os.path.join(ROOT, "config.example.toml"), tmp_path / "config.example.toml")
    monkeypatch.setattr(services, "ROOT", str(tmp_path))
    assert services.create_config_from_example() is True
    assert (tmp_path / "config.toml").exists()
    assert services.create_config_from_example() is False                  # 已存在就不覆蓋


# ---------------------------------------------------------------- 錯誤紀錄
def test_errors_are_logged_with_traceback(isolated):
    try:
        raise ValueError("測試用的錯誤")
    except ValueError as e:
        msg = services._err(e, "單元測試")
    assert msg == "ValueError: 測試用的錯誤"
    text = "".join(services.recent_logs())
    assert "[單元測試] ValueError: 測試用的錯誤" in text and "Traceback" in text
    assert services.log_path().startswith(str(isolated))                   # 寫在暫存 data/，不是真正的 data/


def test_snapshot_errors_logged(web, isolated, monkeypatch):
    web.yahoo.pop("^SOX")                                                  # 讓一個參考指標抓不到
    services.load_signals(5)
    assert any("SOX" in line for line in services.recent_logs())


def test_logger_follows_data_dir(tmp_path, monkeypatch):
    services.logger().info("a")
    other = tmp_path / "other"
    monkeypatch.setattr(services, "DATA_DIR", str(other))
    services.logger().info("b")
    assert (other / "logs" / "app.log").exists()


# ---------------------------------------------------------------- 頁面
@pytest.mark.pages
def test_setup_page_and_home_hint(web, isolated):
    os.remove(os.path.join(services.DATA_DIR, services.PROFILE_FILE))      # 新使用者：還沒填背景
    st.cache_data.clear()
    at = AppTest.from_file(os.path.join(ROOT, "views", "setup_page.py"), default_timeout=120)
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert [m.value for m in at.metric][:2] == ["⚠️ 未設定", "⚠️ 未填寫"]
    at.text_input[0].input("me@example.org")
    at.button[0].click()                                                   # 第一個表單的「儲存」
    at.run()
    assert services.sec_contact_set()
    home = AppTest.from_file(os.path.join(ROOT, "views", "home.py"), default_timeout=120)
    home.run()
    assert any("初始設定" in i.value for i in home.info)                     # 投資人背景還沒填 → 首頁提示
