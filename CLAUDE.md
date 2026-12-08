# 買點儀表板（buypoint_dashboard）— 給 Claude Code 的說明

個人用的「分批逢低買進」決策輔助工具（Streamlit，本機執行）。標的以 **0050** 為主，另追蹤波克夏（Berkshire Hathaway）動向與政府護盤狀態。
**所有數字都是工具計算或公開資料，不是投資建議。** 回答時請區分「工具算出的事實」與「推測」。

## 先讀這裡：給 LLM 的資料（`data/llm/`）

| 檔案 | 內容 | 何時讀 |
|---|---|---|
| `data/llm/daily/YYYY-MM-DD.md` | 當天最新判定：命中、目標比例、建議動作、各指標、下跌類型、政策狀態、與前一交易日的差異 | **問「現在 / 今天」時先讀最新一份** |
| `data/llm/runs/YYYY-MM.jsonl` | 每次實際抓資料一行（不去重），完整原始快照 | 要看盤中變化、某次查詢的細節、或跨日統計 |
| `data/llm/berkshire/latest.md`、`YYYY-Qn.md` | 13F 持股變化、現金 + 國庫券、股票實際買賣、庫藏股、Form 4、13D/G、巴菲特遺產申報 | 問波克夏 / 巴菲特時 |

其他資料：

| 檔案 | 內容 |
|---|---|
| `data/purchases.csv` | **實際買進紀錄**（日期、投入比例 %、備註）。已投入比例以這裡為準 |
| `data/investor_profile.txt` | 投資人背景（期間、可承受回撤等） |
| `data/policy_events.csv` | 國安基金護盤、限空令的起訖（依財政部 / 金管會公告手動維護；結束日空白 = 進行中） |
| `data/journal.db` | 決策日誌（SQLite，已去重：判定沒變只更新同一筆）。表 `snapshots`；`indicators_json` / `reference_json` / `settings_json` 為 JSON 字串，`user_note` 是使用者寫的「為什麼買 / 不買」 |
| `data/journal.db` 的 `shadow_*` 表 | **影子運行**（`engine/shadow.py`）：過熱 / 減碼規則只記錄不建議。`shadow_daily` 每個 0050 交易日的指標原始值（200 / 50 日均線乖離、近 250 日報酬、VIX / 台股波動率 / HY OAS 1 年百分位、融資 60 日增幅、美股個股 Put/Call；只用當天已知資料，收盤值寫入後不改寫；`source` = live / backfill）、`shadow_rules` 規則版本（`overheat_trim` 過熱就減碼、`overheat_fade` 過熱後轉弱才減碼、`overheat_greed` 過熱 + 融資 / Put/Call / HY OAS 貪婪確認且排除恐慌）、`shadow_triggers` 每日命中與觸發、`shadow_forward` 事後補寫的 20 / 60 / 250 日含息報酬。評估：`services.load_shadow()`（連續觸發併成一段，每段只取第一天） |
| `data/cache/`、`data/sec_cache/` | 行情與 SEC 原始檔快取，**不用讀** |
| `data/logs/app.log` | 錯誤紀錄（含 traceback，1 MB × 3 輪替）。資料抓不到、頁面出錯時**先看這裡** |

查決策日誌範例：

```bash
python -c "import sqlite3,json;c=sqlite3.connect('data/journal.db');[print(r) for r in c.execute('select first_seen,hits,n_ind,target_pct,invested_pct,buy_now,advice,user_note from snapshots order by id')]"
```

## 規則摘要（預設值在 `engine/market_signals.py` 開頭的設定區；使用者可用根目錄 `config.toml` 覆蓋）

> 下表是**預設值**。若根目錄有 `config.toml`（範本：`config.example.toml`，由 `engine/settings.py` 套用），實際門檻以它為準；
> 首頁會顯示「已套用 config.toml」與設定警告，daily 檔的規則文字也會跟著變。

以「預計投入總額 = 100%」為基準，4 個判斷指標，命中 = 觸發或極端：

| 指標 | 觸發 / 極端 | 備註 |
|---|---|---|
| VIX | > 30 / > 40 | |
| 0050 距歷史高點回檔（含息） | >= 20% / >= 30% | 需**連續 2 日**達標；「達標待確認」不計入 |
| HY OAS 高收益債利差（FRED） | > 5% / > 8% | FRED 約延遲 1 個營業日 |
| 台股波動率（加權 20 日已實現，年化） | > 歷史 P90 / > P97.5 | **極端也只算命中**（`TW_VOL.extreme_counts=False`）；**0050 回檔 >= 10% 才計入**（`min_dd`）。它不分漲跌、落後 20 個交易日 |

- 命中 0–1：不動作；2：目標累計約 1/3；3 個以上：約 2/3
- 極端 + 另 1 個命中：約 3/3；**單一指標極端、沒有其他命中：目標約 2/3**（這是目標，不是上限；原規則為 3/3）
- 每次最多買一批；批次間隔 >= 14 天
- **慢速型**（HY OAS > 4%、或近 21 筆上升 >= 1 個百分點、或下跌類型判為信用惡化）：間隔 28 天、每批 <= 1/6、保留最後 1/3，HY OAS 自近 60 筆高點回落 >= 0.5 個百分點才動用
- **快速型**（VIX 飆升但信用平靜）：提醒立刻加買一批（慢速型期間不套用）
- 參考指標（均線乖離、SKEW、Put/Call、融資、匯率、費城半導體 SOX、外資買賣超、台積電 ADR 溢價、政策狀態）**不計入命中數**
  - SOX 是美股收盤，對台股是隔天的領先指標；ADR 溢價以「前一個美股交易日」的 TSM 收盤對照當天 2330；外資買賣超看「近 5 日累計」

daily 檔中的「原始狀態」是指標本身的分級，「計入規則」才是實際用來算命中的狀態，兩者可能不同（例如台股波動率）。

## 波克夏人事時間線（解讀 13F 趨勢時必須分段）

- **2026-01-01**：Greg Abel 接任執行長（巴菲特續任董事長）
- **2026-09**：巴菲特卸任董事長，由 Howard Buffett 接任
- **2026-12-01**：波克夏宣布巴菲特逝世（96 歲）

2026 年起的 13F、現金與買回反映 Abel 團隊的決策，**不要用「巴菲特風格」或巴菲特過去的發言推論新部位**。
巴菲特本人 / 遺產 / 相關信託的 BRK 股票異動，在 Form 4、13D 中歸類為「巴菲特 / 遺產」（`engine/berkshire.py` 的 `is_buffett_party`）；遺產的處理方式以實際申報為準，不要推測。

## 解讀時常見的陷阱

- **13F 是落後資料**：季末後 45 天內申報，看到時已是 1.5–4.5 個月前的部位；只含美股上市股票。
- **13F「估計買賣」是粗估**（股數變化 × 季末均價）；**實際**股票買賣以 10-Q 現金流量表為準（berkshire md 的「股票買進 / 賣出」表）。
- **波克夏現金** = 各部門現金及約當現金 + 短期國庫券（取自 XBRL instance，含部門維度）。另有「未交割國庫券應付款」，媒體引用的數字可能有扣或沒扣。
- **庫藏股「未揭露」** = 該季 XBRL 沒有買回金額元素（沒有買回的季度常如此），以 0 表示。
- **國安基金「授權」≠ 已實際買進**；八大行庫買超 ≠ 國安基金資金。
- 標示「盤中暫值」的數值尚未收盤。

## 程式結構

```
app.py              Streamlit 入口（頁面路由）
config.example.toml 規則設定範本（複製成 config.toml 才生效；config.toml 不進版控）
run.bat / run.sh    啟動（Windows / Mac、Linux）；refresh.*、run_tests.* 同理
views/              頁面：home（今日判斷）、berkshire_page（波克夏動向）、journal_page（決策日誌）、ledger、news、backtest_*_page、
                    setup_page（⚙️ 初始設定：SEC email、投資人背景、config.toml、錯誤紀錄）
                    （與 engine/ 同名的頁面檔一律加 _page，否則 import journal 等會載入到頁面檔；網址由 app.py 的 url_path 維持）
tests/              pytest：fakes.py（假網路層）、conftest.py（隔離 data/、擋網路）、test_*.py
ui_cache.py         Streamlit 快取包裝；ui_table.py：可 hover 的 HTML 表格
services.py         服務層（不依賴 Streamlit）：views → ui_cache → services → engine
engine/
  market_signals.py 指標抓取、規則判定、部位建議、給 Opus 的 prompt；本地行情快取（data/cache）
  settings.py       讀 config.toml 覆蓋 market_signals 的門檻（環境變數 BUYPOINT_CONFIG 可指定路徑，空字串 = 不讀）
  backtest_*.py     回測（組合規則回測含 ★新規則）
  berkshire.py      SEC EDGAR：13F、Form 4、13D/G、XBRL（現金、國庫券、股票買賣、庫藏股）
  journal.py        決策日誌（SQLite）
  shadow.py         影子運行：過熱 / 減碼規則只記錄不建議（規則在檔案開頭 SHADOW_RULES；改參數一律 version + 1，同版本改參數會丟 RuleVersionError；不走 config.toml）
  policy.py         國安基金 / 限空令狀態
  llm_export.py     產生 data/llm/ 下的文字紀錄
  macro.py          美國總經數據（FRED：非農、失業率、初領失業金、時薪、CPI、核心 PCE、利率、殖利率利差）；參考用，不計入命中
```

- 引擎只用 Python 標準庫；介面用 Streamlit 1.67、pandas、altair（版本鎖在 `requirements.txt`；`.venv` 由 `run.bat` / `run.sh` 建立）。
- 改程式後重開 `run.bat`（引擎模組有快取）。
- 錯誤一律經 `services._err(e, where)` 回傳簡短訊息給畫面，同時把 traceback 寫進 `data/logs/app.log`；不要吞掉例外。
- 新增規則參數時，同步更新 `engine/settings.py`、`config.example.toml` 與 `tests/test_settings.py`（測試會檢查範本列出所有鍵）。
- **不要直接修改 `data/` 下的資料檔**（買進紀錄、政策狀態請從網頁介面編輯），除非使用者要求。

## 測試（改程式後必跑）

```bash
.venv\Scripts\python.exe -m pytest              # 全部（約 20–30 秒，含頁面）
.venv\Scripts\python.exe -m pytest -m "not pages"   # 快速（跳過頁面）
```
（Windows 也可雙擊 `run_tests.bat`，或 `run_tests.bat quick`；PowerShell 要打 `.\run_tests.bat`。Mac / Linux：`./run_tests.sh`、`./run_tests.sh quick`）
GitHub Actions（`.github/workflows/tests.yml`）每次 push 都會在 Ubuntu 跑全部測試。

- 每次的結果寫在 `.pytest_cache/last_run.xml`（JUnit 格式，含失敗原因與堆疊），要看上次結果先讀這個檔。
- 測試不連網、不碰真正的 `data/` 與 `.env`（`tests/conftest.py` 會把 data、快取、.env 指到暫存資料夾、擋掉所有網路），
  也不讀 `config.toml`（`BUYPOINT_CONFIG=""`），所以使用者改了設定也不影響測試結果。
- **`tests/test_rules.py` 的 `REAL` 是回歸測試**：用使用者真實快照的數值鎖住當時的結論。改規則後若這裡失敗，
  不要直接改預期值讓它通過——先向使用者說明「哪一天的結論會從什麼變成什麼」，經同意後再更新。
- 新增功能時，在對應的 test 檔加測試；需要外部資料就擴充 `tests/fakes.py` 的 FakeWeb / FakeSEC。
- `test_pages.py` 用 Streamlit 官方 `AppTest` 執行每個頁面；新增頁面要同時註冊到 `app.py` 並加進這個檔案。
