"""初始設定：第一次使用的人在這裡完成設定；也可查看自訂規則的套用狀態與錯誤紀錄。"""
import streamlit as st

import services
import ui_cache as C

st.title("初始設定")
st.caption("第一次使用請完成 1、2；其他項目可以之後再調。設定只存在你自己的電腦（`.env`、`data/`、`config.toml` 都不進版控）。")

status = services.setup_status()

c1, c2, c3, c4 = st.columns(4)
c1.metric("1. SEC 聯絡 email", "✅ 已設定" if status["sec"] else "⚠️ 未設定", border=True)
c2.metric("2. 投資人背景", "✅ 已填寫" if status["profile"] else "⚠️ 未填寫", border=True)
c3.metric("3. 自訂規則", "使用 config.toml" if status["config_loaded"] else "使用預設值", border=True)
c4.metric("4. 買進紀錄", "%d 筆" % status["purchases"], border=True)

# ---------------------------------------------------------------- 1. SEC email
with st.container(border=True):
    st.subheader("1. SEC 聯絡 email")
    st.caption("「波克夏動向」從美國 SEC 抓申報；SEC 規定請求要附聯絡 email，沒設定可能被拒絕存取。"
               "只會寫進專案根目錄的 `.env`，不會傳給 SEC 以外的地方。")
    with st.form("sec"):
        email = st.text_input("email", placeholder="you@example.com")
        if st.form_submit_button("儲存", type="primary"):
            err = services.save_sec_contact(email)
            if err:
                st.error(err)
            else:
                C.berkshire.clear()
                st.success("已儲存到 .env")
                st.rerun()

# ---------------------------------------------------------------- 2. 投資人背景
with st.container(border=True):
    st.subheader("2. 投資人背景")
    st.caption("會放進「給 Opus 的 Prompt」，讓 AI 依你的情況調整建議。存在 `data/investor_profile.txt`。")
    current = services.read_profile_text() or services.PROFILE_TEMPLATE
    with st.form("profile"):
        text = st.text_area("內容", value=current, height=180)
        if st.form_submit_button("儲存", type="primary"):
            services.save_profile(text)
            C.clear_live()
            st.success("已儲存" if services.profile_filled(text) else "已儲存（看起來還有「例如」沒改，記得填上你自己的情況）")
            st.rerun()

# ---------------------------------------------------------------- 3. 自訂規則
with st.container(border=True):
    st.subheader("3. 自訂規則（選用）")
    st.caption("門檻與規則的預設值寫在程式裡。想調整的話，把 `config.example.toml` 複製成 `config.toml`，"
               "改掉想改的項目後重開 `run.bat`。改完建議先跑 `run_tests.bat`。")
    if status["config_loaded"]:
        st.markdown("目前使用 `%s`，套用了 **%d** 項：%s" % (
            status["config_path"], len(status["config_applied"]),
            "、".join("`%s`" % x for x in status["config_applied"]) or "（沒有改動）"))
    else:
        st.markdown("目前**全部使用預設值**。")
        if st.button("建立 config.toml（從範本複製）"):
            if services.create_config_from_example():
                st.success("已建立 config.toml：用文字編輯器打開，把想改的項目前面的 # 拿掉、改數字，再重開 run.bat")
            else:
                st.info("config.toml 已經存在")
    for w in status["config_warnings"]:
        st.warning(w)

# ---------------------------------------------------------------- 4. 錯誤紀錄
with st.container(border=True):
    st.subheader("4. 錯誤紀錄")
    st.caption("資料取得失敗、程式例外會記在 `data/logs/app.log`（最多 3 份、每份 1 MB）。回報問題時請附上這裡的內容。")
    lines = services.recent_logs(200)
    if not lines:
        st.caption("目前沒有紀錄。")
    else:
        st.code("".join(lines[-60:]), language="text", wrap_lines=True)
        st.download_button("下載最近 200 行", "".join(lines).encode("utf-8"), file_name="app_log.txt", icon="⬇️")
