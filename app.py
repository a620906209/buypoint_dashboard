"""買點儀表板 - Streamlit 入口（只負責頁面路由）"""
import os
import sys

import streamlit as st

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

st.set_page_config(page_title="買點儀表板", page_icon="📉", layout="wide")

# 頁面檔名加 _page：避免和 engine/ 的同名模組（journal、berkshire…）衝突；url_path 維持原網址
page = st.navigation([
    st.Page(os.path.join(ROOT, "views", "home.py"), title="今日判斷", icon="🎯", default=True),
    st.Page(os.path.join(ROOT, "views", "news.py"), title="財經新聞", icon="📰"),
    st.Page(os.path.join(ROOT, "views", "berkshire_page.py"), url_path="berkshire", title="波克夏動向", icon="🐘"),
    st.Page(os.path.join(ROOT, "views", "ledger.py"), title="買進紀錄", icon="🧾"),
    st.Page(os.path.join(ROOT, "views", "journal_page.py"), url_path="journal", title="決策日誌", icon="📓"),
    st.Page(os.path.join(ROOT, "views", "backtest_dd_page.py"), url_path="backtest_dd", title="回檔事件研究", icon="📊"),
    st.Page(os.path.join(ROOT, "views", "backtest_combo_page.py"), url_path="backtest_combo", title="組合規則回測", icon="🧪"),
    st.Page(os.path.join(ROOT, "views", "setup_page.py"), url_path="setup", title="初始設定", icon="⚙️"),
])
page.run()
