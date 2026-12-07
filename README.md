# 買點儀表板

[![tests](https://github.com/a620906209/buypoint_dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/a620906209/buypoint_dashboard/actions/workflows/tests.yml)

「分批逢低買進」決策輔助工具（Streamlit，本機執行），標的以 **0050** 為主；另外追蹤波克夏動向、政府護盤狀態與美國總經數據。
每個人在自己的電腦執行，資料（買進紀錄、決策日誌）只存在本機的 `data/`。

**所有數字都是工具計算或公開資料，不是投資建議。**

## 免責聲明與資料來源

- 本專案是**個人研究用途**，所有數字與建議都**不構成投資建議**。規則與門檻是作者自訂，回測樣本有限，使用者需自行判斷並承擔風險。
- 資料來自下列公開來源；部分是**非官方端點**，可能隨時變更、限流或停止服務。使用時請遵守各來源的使用條款。

| 來源 | 用途 | 注意事項 |
|---|---|---|
| Yahoo Finance chart API | 指數、ETF、匯率、個股行情 | 非官方端點，僅供個人參考 |
| FRED（聖路易聯邦準備銀行） | HY OAS、美國總經數據 | 公開資料；ICE BofA 指數資料有再散布限制 |
| SEC EDGAR | 波克夏申報（13F、Form 4、13D/G、XBRL） | 須在 `.env` 設定含 email 的 User-Agent，並遵守每秒 10 次的存取規範 |
| 臺灣證券交易所 | 融資餘額、外資買賣超 | 公開資料，有流量限制 |
| Cboe | Put/Call 比 | 解析公開網頁 |
| Google 新聞 RSS、Google 翻譯 | 新聞標題、標題翻譯 | 翻譯為非官方端點 |

---

## 快速開始

需要 **Python 3.11**（測試與 CI 使用的版本；3.12 以上應可執行但未驗證）。

```bash
git clone https://github.com/a620906209/buypoint_dashboard.git
cd buypoint_dashboard
run.bat          # Windows（或直接雙擊）；PowerShell 要打 .\run.bat
./run.sh         # Mac / Linux
```

第一次執行會建立 `.venv` 並安裝 `requirements.txt` 固定版本的套件（約 1–3 分鐘，需要網路），之後秒開。瀏覽器打開 http://localhost:8501 後：

1. 到左側選單的 **⚙️ 初始設定**，填入你的 **email**（SEC 規定請求要附聯絡方式，存在本機 `.env`，不進版控）與**投資人背景**（期間、可承受回撤等，給 Opus prompt 用）。
2. 想調整門檻（VIX、回檔、HY OAS、批次間隔…）時，在同一頁按「建立 config.toml」，再編輯根目錄的 `config.toml`（每個設定都有註解，見「判斷規則」）。
3. 在「🧾 買進紀錄」記下實際買進的比例；之後每次開啟都會依此計算目標與建議。

| 動作 | Windows | Mac / Linux |
|---|---|---|
| 開啟儀表板 | `run.bat` | `./run.sh` |
| 不開網頁直接更新：重抓「今日判斷」與「波克夏動向」，更新決策日誌與 `data/llm/`，印出當天摘要 | `refresh.bat` | `./refresh.sh`（可放進 cron） |
| 跑測試（約 20–30 秒；加 `quick` 跳過頁面測試） | `run_tests.bat` | `./run_tests.sh` |

- 已開著的網頁使用 1 小時快取；`refresh` 更新後，網頁要按「重新抓取」才會看到新值。
- 資料抓不到或頁面出錯時，到 **⚙️ 初始設定 → 錯誤紀錄** 查看（檔案在 `data/logs/app.log`，回報問題時可附上）。

## 頁面

| 頁面 | 內容 | 什麼時候看 |
|---|---|---|
| 🎯 今日判斷 | 結論與部位建議、4 個判斷指標（框線顏色 = 計入規則的狀態）、政策狀態卡、**0050 / 加權指數當日走勢**、下跌類型、走勢圖、參考指標、給 Opus 的 prompt | 每週一次或市場劇烈波動時 |
| 📰 財經新聞 | 台灣、國際新聞（國際標題機器翻譯成繁中）；國際分頁上方有**美國經濟數據** | 想了解盤勢時 |
| 🐘 波克夏動向 | 13F 持股變化、Form 4 / 13D / 巴菲特遺產申報、現金與國庫券、股票實際買賣、庫藏股、相關新聞 | 有新申報時 |
| 🧾 買進紀錄 | 在表格新增 / 修改 / 刪除買進紀錄（`data/purchases.csv`） | 每次買進後 |
| 📓 決策日誌 | 每次判定的快照、紀律檢查、備註 | 回顧時 |
| 📊 回檔事件研究 | 台股歷次回檔的深度與恢復時間 | 調整門檻時 |
| 🧪 組合規則回測 | 規則多常出手、要等多久、與單筆 / 定期定額比較（★ = 現行新規則） | 調整規則時 |
| ⚙️ 初始設定 | SEC email、投資人背景、建立 `config.toml` 與設定警告、錯誤紀錄（可下載） | 第一次使用、資料抓不到時 |

## 判斷規則

下表是**預設值**（定義在 `engine/market_signals.py` 開頭的設定區）。要調整請用根目錄的 **`config.toml`**，不必改程式：

```toml
# config.toml（範本：config.example.toml；只寫想改的項目即可）
[indicators.VIX]
trigger = 25
extreme = 35

[rules]
min_gap_days = 21     # 批次間隔
```

- 可設定：4 個指標的觸發 / 極端門檻、回檔連續確認天數、批次間隔、單一極端的目標、台股波動率（含停用）、慢速型與下跌類型的各項門檻。
- 套用後首頁會顯示「已套用 config.toml」；寫錯（型別不對、未知的鍵、觸發 > 極端）會在首頁與初始設定頁列出警告，該項維持預設值。
- `config.toml` 不進版控，測試也不會讀它（測試結果不受個人設定影響）。
以「預計投入總額 = 100%」為基準，4 個判斷指標，命中 = 觸發或極端：

| 指標 | 觸發 / 極端 | 備註 |
|---|---|---|
| VIX 恐慌指數 | > 30 / > 40 | |
| 0050 距歷史高點回檔（含息） | >= 20% / >= 30% | 需**連續 2 日**達標；「達標待確認」不計入；資料缺日時不跨缺口確認 |
| HY OAS 高收益債利差 | > 5% / > 8% | FRED，約延遲 1 個營業日 |
| 台股波動率（加權 20 日已實現，年化） | > 歷史 P90 / > P97.5 | **達極端也只算命中**、**0050 回檔 >= 10% 才計入**（`TW_VOL` 的 `extreme_counts`、`min_dd`）。它不分漲跌且落後約 20 個交易日 |

**命中數 → 目標累計比例**

- 命中 0–1：不動作；2：約 1/3；3 個以上：約 2/3
- 極端 + 另 1 個命中：約 3/3；**單一指標極端、沒有其他命中：目標約 2/3**（這是目標，不是上限；`EXTREME_ALONE_CAP`）
- 每次最多買一批；批次間隔 >= 14 天（`MIN_GAP_DAYS`）

**下跌類型**

- **慢速型**（`SLOW_MODE`）：HY OAS > 4%、或近 21 筆上升 >= 1 個百分點、或判為信用惡化 → 間隔 28 天、每批 <= 1/6、累計上限 2/3；HY OAS 自近 60 筆高點回落 >= 0.5 個百分點才動用最後 1/3
- **快速型**（VIX 飆升但信用平靜，`DROP_TYPE`）：提醒立刻加買一批（慢速型期間不套用）

**參考指標（不計入命中數）**：S&P 500 與加權指數的 200 日均線乖離、費城半導體（SOX）、外資買賣超（含近 5 日累計）、台積電 ADR 溢價、SKEW、Put/Call 比、融資餘額、美元兌台幣、政策狀態、美國經濟數據。

## 參考資訊

### 🏛 政策狀態：國安基金、限空令

- 資料在 `data/policy_events.csv`，**依財政部 / 金管會正式公告手動維護**：在卡片的「更新狀態」表格填上起訖日並儲存（結束日空白 = 進行中）。
- 近 3 天新聞若提到進場、退場、限空令解除，卡片會**提醒你去確認公告**，不會自動改狀態。
- 「授權」不等於已實際買進；**八大行庫買超也不等於國安基金的錢**，所以不用來推估狀態。
- 歷次護盤表附「1 個月後 / 1 年後 / 至退場」的加權指數漲跌；樣本只有 10 次，僅供參考。

### 🇺🇸 美國經濟數據（`engine/macro.py`，資料來自 FRED，免金鑰）

| 分類 | 數據 |
|---|---|
| 就業 | 非農就業新增、失業率、初領失業救濟金（週）、平均時薪年增 |
| 通膨 | CPI 年增、核心 CPI 年增、核心 PCE 年增（聯準會 2% 目標） |
| 利率 | 聯邦基金利率上限、10 年期殖利率、10 年 − 2 年利差 |

月資料與前期比，日資料與約 1 個月前比。非農每次公布會修正前兩個月，所以月資料的快取每次重抓最近 120 天。要增減數據：改 `SERIES`。

### 📈 當日走勢

5 分鐘線，可切換 0050 / 加權指數；圖上畫出昨收、**0050 回檔 20% 觸發價與 30% 極端價**（由含息回檔換算成當天價格；離現價超過 8% 時改用文字標示）。盤中每分鐘自動更新這一塊。
「以現價估算的回檔」只供參考，**正式判斷仍以收盤、連續 2 日達標為準**。

## 🐘 波克夏動向（`engine/berkshire.py`，資料來自 SEC EDGAR）

人事時間線：**2026-01 Greg Abel 接任執行長 → 2026-09 巴菲特卸任董事長（Howard Buffett 接任）→ 2026-12-01 巴菲特逝世**。2026 年起的 13F 反映 Abel 團隊的決策；圖表上以灰色虛線標示這些事件（`BRK_EVENTS`）。

| 分頁 | 資料 | 時效 |
|---|---|---|
| 📋 13F 持股變化 | 最近兩季的新建倉 / 出清 / 加碼 / 減碼、權重、估計買賣；13F-HR/A 的 NEW HOLDINGS（保密持股公開）自動補入 | 季末後 45 天內 |
| ⚡ 即時申報 | Form 4（Berkshire 買賣、**巴菲特 / 遺產**、BRK 內部人）、13D / 13G | 交易後 2 個營業日 |
| 💵 現金與庫藏股 | 現金 + 短期國庫券、未交割國庫券應付款、股票實際買進 / 賣出、單季庫藏股 | 季報申報後 |
| 📈 持股權重歷史 | 目前前 15 大持股在各季的權重 | — |

- **現金**取自每份 10-Q / 10-K 的 XBRL instance（國庫券按部門申報，SEC 的 companyfacts API 不收錄），抓不到國庫券時會明確警告。
- **13F 的「估計買賣」只是粗估**（股數變化 × 季末均價）；實際買賣以現金流量表為準。
- 庫藏股「未揭露」= 該季沒有買回金額這個元素（沒有買回的季度常如此），以 0 表示。
- 英文公司名稱 hover 可看中文（對照表優先，查不到才機器翻譯並註明；對照表在 `services.py` 的 `COMPANY_ZH`）。
- 相關新聞以波克夏與 Abel 為主，巴菲特只搭配遺產、股權相關字詞；標題提到持股時標 🔗。

## 📓 決策日誌（`data/journal.db`）

每次開「今日判斷」自動寫入（SQLite，免安裝）。

- **記錄內容**：當下看到的判斷指標（含盤中暫值、缺漏備註）、參考指標、工具判定與建議、當時的規則設定（「規則版本」）。
- **去重**：判定、指標日期、已投入比例、建議、政策狀態與規則版本都沒變時，只更新同一筆；任一項改變才新增。
- **紀律檢查**：連續「建議可買」的快照併成一段，寬限天數（預設 7 天）內有買進算「已執行」；買進前寬限期內沒有建議，算「規則外買進」。也會列出每筆買進當時是否在國安基金護盤期間。
- **備註**：在「快照與備註」分頁寫下當時買或不買的理由，可匯出 CSV。
- 要重新開始：把 `data/journal.db` 改名或移走。

## 📝 給 LLM 讀的紀錄（`data/llm/`）與 CLAUDE.md

| 檔案 | 寫入時機 | 內容 |
|---|---|---|
| `runs/YYYY-MM.jsonl` | 每次實際抓「今日判斷」資料加一行（不去重） | 完整快照，可重現當下看到的資料與判定 |
| `daily/YYYY-MM-DD.md` | 同上，覆寫成當天最新 | 摘要，含「與前一交易日比較」 |
| `berkshire/latest.md`、`YYYY-Qn.md` | 每次抓「波克夏動向」 | 13F、現金、股票買賣、庫藏股、Form 4、13D/G、遺產申報 |

專案根目錄的 **`CLAUDE.md`** 會被 Claude Code 自動讀取，說明每個檔案的用途、規則摘要、常見誤讀與測試規範。**改了規則時記得同步更新 `CLAUDE.md`**。

## 資料與快取

| 位置 | 內容 | 進版控 |
|---|---|---|
| `data/purchases.csv` | 買進紀錄 | ❌（要另外備份） |
| `data/investor_profile.txt` | 給 Opus 的投資人背景 | ❌ |
| `data/journal.db` | 決策日誌 | ❌（要另外備份） |
| `data/policy_events.csv` | 國安基金、限空令（公開資料） | ✅ |
| `data/llm/` | 給 LLM 讀的紀錄 | ❌ |
| `data/cache/` | 行情快取（可隨時刪除，會自動重建） | ❌ |
| `data/sec_cache/` | SEC 申報原檔（內容不會變，可隨時刪除） | ❌ |
| `data/logs/app.log` | 錯誤紀錄（含 traceback，1 MB × 3 個輪替） | ❌ |
| `.env`、`config.toml` | SEC email；個人化規則門檻 | ❌ |

**本地快取規則**（`engine/market_signals.py` 的 `DISK_CACHE` 區塊）：

| 資料 | 方式 | 什麼時候整段重抓 |
|---|---|---|
| Yahoo 日資料 | 增量抓最近 14 天，與快取重疊的日期比對收盤與還原股價 | 重疊日不一致（**配息、分割**使還原股價重算）、每 30 天一次 |
| FRED | 增量抓最近 30 天（月資料 120 天）並覆蓋；FRED 刪掉的舊資料保留 | 每 30 天一次 |
| Cboe Put/Call、證交所融資與外資 | 以日期為鍵，只抓沒有的日期 | 不會（公布後不變） |
| 財經新聞、當日走勢 | 不快取到檔案 | — |

盤中暫值不寫入快取。首頁標題下的「⏱ 載入 X 秒」可看本次實際發出的請求；懷疑資料有誤時按其中的「清除本地快取」。
Streamlit 頁面快取：即時資料 1 小時、回測 6 小時、新聞 30 分鐘，按「重新抓取」可立即更新。

## 🧪 測試

| 檔案 | 測什麼 |
|---|---|
| `tests/test_rules.py` | 命中數、極端規則、台股波動率計入方式、部位建議、批次間隔、慢速型；**回歸測試**用真實快照的數值（11/20、11/23、11/24、12/04）鎖住當時的結論 |
| `tests/test_cache.py` | 增量更新、配息整段重抓、盤中暫值不寫入、有無快取結果一致；外資、ADR 溢價 |
| `tests/test_berkshire.py` | 13F 修正申報與單位換算、Form 4 / 13D 分類、XBRL 現金 + 國庫券、庫藏股補季、公司中文名 |
| `tests/test_journal.py` | 決策日誌去重、規則版本、紀律檢查 |
| `tests/test_misc.py` | 政策狀態、LLM 紀錄、總經數據、翻譯重試與快取、當日走勢觸發價 |
| `tests/test_settings.py` | `config.toml` 覆蓋門檻、型別與未知鍵警告、規則文字同步、範本列出所有設定 |
| `tests/test_setup.py` | 初始設定（email 驗證、`.env` 保留其他行、投資人背景）、錯誤紀錄寫入 |
| `tests/test_pages.py` | 用 Streamlit 官方 AppTest 執行每個頁面；檢查 `views/` 與 `engine/` 沒有同名檔 |

- 測試**不連網、不碰你的 `data/`、`.env` 與 `config.toml`**（`tests/conftest.py` 把它們指到暫存資料夾，網路由 `tests/fakes.py` 的假資料回應）。
- 每次的結果寫在 `.pytest_cache/last_run.xml`（含失敗原因與堆疊，Claude Code 可直接讀）。
- **改規則後先跑測試**。回歸測試失敗代表「某一天的結論變了」：先確認新結論是你要的，再更新 `test_rules.py` 的 `REAL` 預期值。
- 第一次執行會自動安裝 pytest（`requirements-dev.txt`，不影響執行環境）。
- 每次 push 到 GitHub 會由 GitHub Actions 自動執行測試（`.github/workflows/tests.yml`，Python 3.11、Ubuntu）。

## 專案結構

```
app.py              入口，只負責頁面路由（st.navigation）
services.py         服務層：介面與引擎之間的唯一入口，不依賴 Streamlit
ui_cache.py         Streamlit 快取包裝
ui_table.py         可在儲存格 hover 的 HTML 表格
refresh.py          不開網頁直接更新（refresh.bat / refresh.sh 呼叫）
run.* refresh.* run_tests.*   Windows（.bat）與 Mac / Linux（.sh）啟動腳本
config.example.toml 規則設定範本（複製成 config.toml 才生效）
views/              頁面：home、news、ledger、berkshire_page、journal_page、backtest_dd_page、backtest_combo_page、setup_page
engine/             計算引擎（只用 Python 標準庫）
  market_signals.py   指標、規則判定、部位建議、給 Opus 的 prompt、本地行情快取
  settings.py         讀 config.toml 覆蓋預設門檻
  backtest_*.py       回測
  berkshire.py        SEC EDGAR：13F、Form 4、13D/G、XBRL
  journal.py          決策日誌
  policy.py           國安基金 / 限空令
  macro.py            美國總經數據
  llm_export.py       data/llm/ 紀錄
tests/              pytest
.github/workflows/   GitHub Actions：push 時自動跑測試
data/               個人資料、快取、紀錄（見「資料與快取」）
.streamlit/         Streamlit 設定（headless、不回傳使用統計）
.env                本機設定（SEC_USER_AGENT），不進版控；範本 .env.example
```

- 依賴方向：`views → ui_cache → services → engine`，engine 不知道介面存在。
- **`views/` 與 `engine/` 不能有同名檔**：否則 `import journal` 之類的可能載入到頁面檔。同名的頁面一律加 `_page`，網址由 `app.py` 的 `url_path` 維持。
- 改了 engine 的程式後要重開 `run.bat` / `run.sh`（引擎模組有快取）。
- 錯誤經 `services._err()` 顯示簡短訊息，並把完整 traceback 寫進 `data/logs/app.log`。

## 版本控制與備份

- 以 git 管理；`.gitignore` 排除 `.venv/`、`.pytest_cache/`、`.env`、`config.toml` 與 `data/`（`data/policy_events.csv` 例外）。
- `.gitattributes` 固定 `.sh` 用 LF、`.bat` 用 CRLF，跨平台 clone 後腳本都能直接執行。
- **`data/` 的個人資料不在 git 裡**（買進紀錄、決策日誌），需要另外備份。
- SEC email 放在 `.env`（不進版控）；commit 作者使用 GitHub 的 noreply email。

## 修改紀錄

| 日期 | 主要變更 |
|---|---|
| 2026-11 | 規則補強：單一極端目標 2/3、台股波動率成為第 4 個指標、慢速型節奏；波克夏動向、決策日誌、本地快取、政策狀態卡 |
| 2026-11-24 | 台股波動率只算命中、0050 回檔 >= 10% 才計入（修正 11/24 反彈時被誤判為目標 2/3） |
| 2026-12-03 | `refresh.bat`；Yahoo 收盤空值不再造成資料遺失 |
| 2026-12-04 | 巴菲特逝世後的調整：頁面改名、事件標記、遺產申報類別、新聞查詢 |
| 2026-12-07 | 當日走勢、美國經濟數據、SOX / 外資 / ADR 溢價；SEC email 改由 `.env` 設定 |
| 2026-12-08 | pytest 測試、GitHub Actions；頁面檔改名避免與 engine 同名；套件版本固定；`config.toml` 規則設定、⚙️ 初始設定頁、錯誤紀錄、Mac / Linux 腳本；整理後首次公開 |

最初由作者的命令列版本改寫成網頁介面；不自動呼叫 LLM，改在「給 Opus 的 Prompt」分頁複製或下載 prompt。

## 授權

[MIT License](LICENSE)：可自由使用、修改、再發布（含商用），散布時保留 `LICENSE` 內的版權聲明即可。
本軟體依「現狀」提供，作者不負任何擔保或損失賠償責任；工具輸出**不構成投資建議**，投資決策與盈虧由使用者自行負責。
