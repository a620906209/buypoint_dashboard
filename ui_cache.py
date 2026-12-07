"""Streamlit 快取包裝：避免每次點擊都重新抓資料（Streamlit 每次互動都會重跑整支腳本）。"""
import streamlit as st

import services

TTL_LIVE = 3600          # 即時資料 1 小時
TTL_BACKTEST = 6 * 3600  # 回測 6 小時


@st.cache_data(ttl=TTL_LIVE, show_spinner=False)
def signals(days):
    return services.load_signals(days)


@st.cache_data(ttl=TTL_LIVE, show_spinner=False)
def history(days):
    return services.load_history(days)


@st.cache_data(ttl=TTL_BACKTEST, show_spinner=False)
def dd_backtest():
    return services.run_dd_backtest()


@st.cache_data(ttl=TTL_BACKTEST, show_spinner=False)
def combo(cash_rate):
    return services.run_combo(cash_rate)


def clear_live():
    signals.clear()
    history.clear()


@st.cache_data(ttl=1800, show_spinner=False)
def news():
    return services.load_news()


@st.cache_data(ttl=TTL_LIVE, show_spinner=False)
def berkshire(n_quarters):
    return services.load_berkshire(n_quarters)


@st.cache_data(ttl=1800, show_spinner=False)
def berkshire_news(days):
    return services.load_berkshire_news(days)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def company_zh(names):
    return services.company_names_zh(list(names))


@st.cache_data(ttl=TTL_LIVE, show_spinner=False)
def policy_history():
    return services.load_policy(with_history=True)


@st.cache_data(ttl=1800, show_spinner=False)
def policy_news(key):
    return services.policy_news_alerts()


@st.cache_data(ttl=60, show_spinner=False)
def intraday(symbol, bucket):
    """bucket 只是讓快取每分鐘換一次（盤中自動更新用）。"""
    return services.load_intraday(symbol)


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def macro():
    return services.load_macro()
