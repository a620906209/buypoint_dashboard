"""
services.py - 介面與引擎之間的服務層

不依賴 Streamlit，可以單獨用 python 測試；介面（views/）只呼叫這裡的函式。
引擎（engine/）沿用原本的 market_signals.py、backtest_dd.py、backtest_combo.py，不改動計算邏輯。
"""
import csv
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
ENGINE_DIR = os.path.join(ROOT, "engine")
DATA_DIR = os.path.join(ROOT, "data")
if ENGINE_DIR not in sys.path:
    sys.path.insert(0, ENGINE_DIR)

import market_signals as ms  # noqa: E402

LEDGER_COLS = ["日期", "投入比例%", "備註"]
INDICATOR_ORDER = list(ms.INDICATORS)  # VIX、DD、OAS，啟用時加 TWVOL


def _fresh():
    """引擎有模組層級快取；Streamlit 程序常駐，不清掉會一直用第一次抓到的資料。"""
    ms._YCACHE.clear()
    ms._YFULL.clear()
    ms._FRED.clear()
    ms._GAPS.clear()
    del ms.FETCH_LOG[:]


# ------------------------------------------------------------------ 錯誤紀錄（data/logs/app.log）
LOG_NAME = "buypoint"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


def log_path():
    return os.path.join(DATA_DIR, "logs", "app.log")


def logger():
    """取得紀錄器；檔案位置跟著 DATA_DIR（測試會把 DATA_DIR 指到暫存資料夾）。輪替保留 3 份、每份 1 MB。"""
    import logging
    from logging.handlers import RotatingFileHandler
    lg = logging.getLogger(LOG_NAME)
    path = log_path()
    handlers = [h for h in lg.handlers if isinstance(h, RotatingFileHandler)]
    if not handlers or handlers[0].baseFilename != os.path.abspath(path):
        for h in handlers:
            lg.removeHandler(h)
            h.close()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            h = RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
            lg.addHandler(h)
        except OSError:
            pass   # 寫不了檔就算了，不能讓紀錄影響主功能
        lg.setLevel(logging.INFO)
        lg.propagate = False
    return lg


def _err(e, where=""):
    """例外 → 給畫面顯示的短訊息；同時把完整堆疊寫進 data/logs/app.log。"""
    msg = "%s: %s" % (type(e).__name__, e)
    try:
        logger().warning("%s%s", ("[%s] " % where) if where else "", msg, exc_info=e)
    except Exception:  # noqa: BLE001
        pass
    return msg


def log_snapshot_errors(where, items):
    """把資料取得失敗（只存在結果裡、沒有拋出例外的錯誤）也寫進紀錄。items = [(名稱, 錯誤字串)]。"""
    lg = logger()
    for name, err in items:
        if err:
            lg.warning("[%s] %s：%s", where, name, err)


def recent_logs(n=200):
    """最近 n 行紀錄（給初始設定頁顯示）。"""
    try:
        with open(log_path(), encoding="utf-8", errors="replace") as f:
            return f.readlines()[-n:]
    except OSError:
        return []


# ------------------------------------------------------------------ 今日判斷
def load_signals(days=5):
    """抓最新資料並跑完整判斷流程，回傳一個快照 dict（只含可序列化的資料）。"""
    import time as _t
    t0 = _t.time()
    _fresh()
    os.makedirs(DATA_DIR, exist_ok=True)
    series = ms.build_series(days)
    v = ms.verdict(series)
    ref = ms.build_reference(days)
    dt = ms.drop_type(series, ref)
    pos = ms.position(v, ms.read_ledger(DATA_DIR), dt=dt)
    prompt = ms.render_prompt(series, v, ref, DATA_DIR, pos, dt)
    try:
        policy = load_policy()
        prompt = prompt.replace("### 參考指標（不計入命中數）",
                                "### 政策狀態（參考，不計入命中數；依財政部 / 金管會公告手動維護）\n"
                                + "".join("- %s\n" % x for x in policy["lines"])
                                + "- 注意：國安基金「授權」不等於已實際買進；八大行庫買超也不等於國安基金資金\n\n"
                                + "### 參考指標（不計入命中數）")
    except Exception as e:  # noqa: BLE001
        policy = {"error": _err(e), "lines": [], "key": "error"}
    log = list(ms.FETCH_LOG)
    snap = {
        "load": {"seconds": round(_t.time() - t0, 1), "requests": len(log),
                 "full": sum(1 for x in log if x[0] == "yahoo" and x[2] == "full"),
                 "detail": log},
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "series": series, "verdict": v, "ref": ref,
        "drop_type": dt, "position": pos, "prompt": prompt, "policy": policy,
        "indicators": {k: {f: c[f] for f in ("label", "unit", "trigger", "extreme", "rule")}
                       for k, c in ms.INDICATORS.items()},
    }
    try:  # 決策日誌：寫入失敗不影響判斷結果
        import journal
        snap["journal"] = journal.record(DATA_DIR, snap, ms)
    except Exception as e:  # noqa: BLE001
        snap["journal_error"] = _err(e)
    try:  # 影子運行（過熱 / 減碼規則只記錄不建議）：寫入失敗不影響判斷結果
        import shadow
        snap["shadow"] = shadow.record_from_market(DATA_DIR, ms)
    except Exception as e:  # noqa: BLE001
        snap["shadow_error"] = _err(e, "影子運行")
    try:  # 給 LLM 讀的文字紀錄（data/llm/）：寫入失敗不影響判斷結果
        import llm_export
        snap["llm_export"] = llm_export.export_signals(DATA_DIR, snap, ms)
    except Exception as e:  # noqa: BLE001
        snap["llm_export_error"] = _err(e)
    log_snapshot_errors("今日判斷", [(k, x.get("error")) for k, x in series.items()]
                        + [(k, x.get("error")) for k, x in ref.items()]
                        + [("下跌類型", dt.get("error")), ("政策狀態", policy.get("error")),
                           ("決策日誌", snap.get("journal_error")), ("影子運行", snap.get("shadow_error")),
                           ("LLM 紀錄", snap.get("llm_export_error"))])
    return snap


def load_history(days=130):
    """三個判斷指標的近期走勢（畫圖用）。應在 load_signals 之後呼叫，可共用其抓到的資料。"""
    out = {}

    def vix():
        rows, _ = ms.fetch_yahoo("^VIX", "1y")
        return rows[-days:]

    def dd():
        rows, _, _, _ = ms.fetch_yahoo_full("0050.TW")
        adj = [(d, a) for d, _, a in rows]
        try:
            twii, _, _, _ = ms.fetch_yahoo_full("^TWII")
            adj, _ = ms.repair_jumps(adj, [(d, c) for d, c, _ in twii])
        except Exception:  # noqa: BLE001
            pass
        peak, res = 0.0, []
        for d, a in adj:
            peak = max(peak, a)
            res.append((d, (peak - a) / peak * 100.0))
        return res[-days:]

    def oas():
        return ms.fetch_fred("BAMLH0A0HYM2", lookback_days=int(days * 1.5) + 10)[-days:]

    def twvol():
        rows, _, _, _ = ms.fetch_yahoo_full("^TWII")
        return ms.realized_vol([(d, c) for d, c, _ in rows])[-days:]

    fns = [("VIX", vix), ("DD", dd), ("OAS", oas)]
    if "TWVOL" in ms.INDICATORS:
        fns.append(("TWVOL", twvol))
    for key, fn in fns:
        try:
            out[key] = {"rows": fn(), "error": None}
        except Exception as e:  # noqa: BLE001
            out[key] = {"rows": [], "error": _err(e)}
    return out


# ------------------------------------------------------------------ 買進紀錄
def ledger_path():
    return os.path.join(DATA_DIR, ms.LEDGER_FILE)


def read_ledger_rows():
    """回傳 [{"日期", "投入比例%", "備註"}]（原始字串，給編輯器用）。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    ms.read_ledger(DATA_DIR)  # 檔案不存在時建立
    out = []
    with open(ledger_path(), encoding="utf-8-sig", newline="") as f:
        for i, r in enumerate(csv.reader(f)):
            if i == 0 or not r or not r[0].strip() or r[0].strip().startswith("#"):
                continue
            r = (r + ["", ""])[:3]
            out.append(dict(zip(LEDGER_COLS, (x.strip() for x in r))))
    return out


def _parse_date(s):
    return datetime.strptime(str(s).strip().replace("/", "-"), "%Y-%m-%d").date()


def validate_ledger(rows):
    errs, total = [], 0.0
    for i, r in enumerate(rows, 1):
        try:
            _parse_date(r.get("日期", ""))
        except ValueError:
            errs.append("第 %d 列：日期格式錯誤（應為 YYYY-MM-DD）" % i)
        try:
            p = ms._parse_pct(r.get("投入比例%", ""))
            if not 0 < p <= 100:
                errs.append("第 %d 列：投入比例需介於 0 到 100" % i)
            total += p
        except (ValueError, ZeroDivisionError):
            errs.append("第 %d 列：投入比例格式錯誤（例如 33.3 或 1/3）" % i)
    if total > 100.5:
        errs.append("投入比例合計 %.1f%%，超過 100%%" % total)
    return errs


def save_ledger(rows):
    """驗證後依日期排序寫回 CSV；有錯誤時不寫入，回傳錯誤清單。"""
    errs = validate_ledger(rows)
    if errs:
        return errs
    rows = sorted(rows, key=lambda r: _parse_date(r["日期"]))
    with open(ledger_path(), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(LEDGER_COLS)
        for r in rows:
            w.writerow([_parse_date(r["日期"]).isoformat(), str(r["投入比例%"]).strip(),
                        str(r.get("備註") or "").strip()])
    return []


def ledger_summary():
    L = ms.read_ledger(DATA_DIR)
    invested = sum(p for _, p, _ in L["rows"])
    last = L["rows"][-1][0] if L["rows"] else None
    return {"invested_pct": invested, "last_buy": last.isoformat() if last else None,
            "days_since": (datetime.now().date() - last).days if last else None,
            "count": len(L["rows"]), "bad": L["bad"], "min_gap_days": ms.MIN_GAP_DAYS}


# ------------------------------------------------------------------ 回測
def run_dd_backtest():
    """台股回檔事件研究（同 backtest_dd.py）。回傳 [(標題, markdown, 錯誤)]。"""
    _fresh()
    import backtest_dd as bt
    out = []

    def run(label, rows, ref=None, extra=()):
        try:
            res = bt.analyze_series(rows, ref=ref)
            res["notes"] = list(extra) + res["notes"]
            out.append((label, bt.render(label, res), None))
        except Exception as e:  # noqa: BLE001
            out.append((label, "", _err(e)))

    twii = etf = None
    twii_err = etf_err = ""
    try:
        rows, prov, _, _ = ms.fetch_yahoo_full("^TWII")
        twii = [(d, c) for d, c, _ in (rows[:-1] if prov else rows)]
    except Exception as e:  # noqa: BLE001
        twii_err = _err(e)
    try:
        rows, prov, splits, n_div = ms.fetch_yahoo_full("0050.TW")
        etf = rows[:-1] if prov else rows
    except Exception as e:  # noqa: BLE001
        etf_err = _err(e)

    if etf:
        sp = "、".join("%s（%s）" % x for x in splits) or "無"
        base = ["說明：Yahoo 記錄的分割事件：%s；配息紀錄 %d 筆。" % (sp, n_div)]
        if twii is None:
            base.append("資料警告：加權指數取得失敗，無法確認分割跳空，只能切段處理。")
        tr_extra = base + ([] if n_div else ["資料警告：Yahoo 未回傳配息紀錄，「含息」序列可能等同價格序列。"])
        run("0050｜含息", [(d, a) for d, _, a in etf], twii, tr_extra)
        run("0050｜價格", [(d, c) for d, c, _ in etf], twii, base)
    else:
        out.append(("0050", "", etf_err))
    if twii:
        if etf:
            start = etf[0][0]
            run("加權指數｜與 0050 同期", [r for r in twii if r[0] >= start],
                extra=["說明：只取與 0050 相同的起點（%s），用來和 0050 直接比較。" % start])
        run("加權指數｜全期", twii)
    else:
        out.append(("加權指數", "", twii_err))
    return out


def run_combo(cash_rate=0.0):
    """組合規則回測（同 backtest_combo.py）。回傳 {"notes": [...], "samples": [(名稱, secs)]}。"""
    _fresh()
    import backtest_combo as bc
    bc.CASH_RATE = cash_rate
    etf, fixes, jumps, vix, oas, twii_px = bc.load()
    notes = []
    if fixes:
        notes.append("0050 已自動修正分割跳空：%s。" % "、".join(str(d) for d, _, _ in fixes))
    if jumps:
        notes.append("⚠️ 0050 仍有無法確認的單日跳空（%s），結果可能失真。" % "、".join(map(str, jumps)))
    notes.append("資料起點：HY OAS %s、VIX %s、0050 %s。" % (
        oas[0][0] if oas else "無資料", vix[0][0] if vix else "無", etf[0][0]))
    notes.append("★新規則設定（market_signals.py）：台股波動率 %s、單一極端上限 2/3 %s、慢速型 %s。"
                 % ("啟用" if "TWVOL" in ms.INDICATORS else "關閉", "啟用" if ms.EXTREME_ALONE_CAP else "關閉",
                    "啟用" if ms.SLOW_MODE["enabled"] else "關閉"))
    samples = []
    for name, series in (("0050 含息（2009 起）", etf),
                         ("壓力測試：加權指數（1997 起）", twii_px)):
        days = bc.build_days(series, vix, oas, use_oas=True, twii=twii_px)
        cov = sum(1 for x in days if x["oas"] is not None) / float(len(days))
        if cov >= bc.OAS_MIN_COVERAGE:
            note = "三指標；HY OAS 涵蓋 %.0f%% 的交易日，缺值日視為未命中。" % (cov * 100)
        else:
            days = bc.build_days(series, vix, oas, use_oas=False, twii=twii_px)
            note = ("HY OAS 只涵蓋 %.0f%% 的交易日，本樣本只用 VIX 與回檔；因此「命中 3 個 → 2/3」不會出現。"
                    % (cov * 100))
        if series is twii_px:
            note += ("加權指數為價格報酬（不含股息），且 2000 年高點長年未刷新；"
                     "結果用來看規則在大空頭裡的表現，不代表 0050 實際報酬。")
        samples.append((name, bc.analyze_scenario(name, days, note)))
    return {"notes": notes, "samples": samples}


# ------------------------------------------------------------------ 財經新聞
# Google News RSS 搜尋：免金鑰；標題格式為「標題 - 來源」，另有 <source> 元素
NEWS_FEEDS = [
    # (分區, 查詢字串, 語系參數, 篇數)
    ("台灣", "台股 OR 央行 OR 外資 OR 台積電 OR 新台幣 OR 金管會 OR 國安基金",
     "hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 30),
    ("國際｜美國", "Federal Reserve OR Wall Street OR Treasury yields OR \"S&P 500\" OR US inflation OR Nasdaq",
     "hl=en-US&gl=US&ceid=US:en", 15),
    ("國際｜歐洲・亞洲・商品", "ECB OR \"Bank of Japan\" OR \"China economy\" OR \"oil prices\" OR yen OR tariffs OR gold prices",
     "hl=en-US&gl=US&ceid=US:en", 15),
]
NEWS_WINDOW = "when:2d"  # 只抓近 2 天
TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-TW&dt=t"


TRANSLATE_STATUS = {"error": None}   # 最近一次翻譯的錯誤（給畫面顯示原因）
TRANSLATE_CHUNK = 10                 # 每次請求翻幾則；太大容易被限流或行數對不上
TRANSLATE_CACHE_MAX = 3000


def _translate_one(text, retries=2):
    """Google 翻譯的免金鑰端點（非官方，可能變動或限流）。先 POST（避免網址過長），被拒時改 GET；
    限流（429）或伺服器錯誤時退避重試。"""
    import json
    import time
    import urllib.error
    import urllib.parse
    import urllib.request
    last = None
    for i in range(retries + 1):
        for method in ("POST", "GET"):
            if method == "GET" and len(text) > 1500:
                continue
            try:
                if method == "POST":
                    req = urllib.request.Request(TRANSLATE_URL, headers=ms.HEADERS,
                                                 data=urllib.parse.urlencode({"q": text}).encode("utf-8"))
                else:
                    req = urllib.request.Request(TRANSLATE_URL + "&q=" + urllib.parse.quote(text), headers=ms.HEADERS)
                with urllib.request.urlopen(req, timeout=ms.TIMEOUT) as r:
                    js = json.loads(r.read().decode("utf-8"))
                return "".join(seg[0] for seg in (js[0] or []) if seg and seg[0])
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 429 or e.code >= 500:
                    break   # 限流 / 伺服器錯誤：換方法也沒用，等一下再試
            except (urllib.error.URLError, TimeoutError, ValueError, IndexError, TypeError) as e:
                last = e
        if i < retries:
            time.sleep(1.5 * (i + 1))
    raise last or RuntimeError("翻譯失敗")


def _err_text(e):
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP %d%s" % (e.code, "（暫時被限流）" if e.code == 429 else "")
    return "%s: %s" % (type(e).__name__, e)


def translate_titles(titles):
    """英翻繁中。已翻過的從 data/cache/translate.json 讀取；其餘每 TRANSLATE_CHUNK 則一批（一行一則），
    行數對不上時該批逐則翻；連續失敗就停止，剩下的回傳 None（畫面顯示原文），原因記在 TRANSLATE_STATUS。"""
    TRANSLATE_STATUS["error"] = None
    if not titles:
        return []
    cache = ms.load_cache("translate") or {}
    out = [cache.get(t) for t in titles]
    todo = [i for i, t in enumerate(titles) if not out[i] and t]
    fails, dirty = 0, False
    for k in range(0, len(todo), TRANSLATE_CHUNK):
        if fails >= 2:
            break
        idx = todo[k:k + TRANSLATE_CHUNK]
        batch = [titles[i] for i in idx]
        parts = None
        try:
            parts = [p.strip() for p in _translate_one("\n".join(batch)).split("\n")]
            fails = 0
        except Exception as e:  # noqa: BLE001
            TRANSLATE_STATUS["error"] = _err_text(e)
            fails += 1
            continue
        if len(parts) != len(batch) or not all(parts):
            parts = []
            for t in batch:
                try:
                    parts.append(_translate_one(t, retries=1).strip() or None)
                except Exception as e:  # noqa: BLE001
                    TRANSLATE_STATUS["error"] = _err_text(e)
                    parts.append(None)
        for i, z in zip(idx, parts):
            if z:
                out[i] = cache[titles[i]] = z
                dirty = True
    if dirty:
        if len(cache) > TRANSLATE_CACHE_MAX:   # 只保留最近加入的（dict 保持插入順序）
            cache = dict(list(cache.items())[-TRANSLATE_CACHE_MAX:])
        ms.save_cache("translate", cache)
    return out


def _news_url(query, locale):
    import urllib.parse
    return "https://news.google.com/rss/search?q=%s&%s" % (
        urllib.parse.quote_plus("%s %s" % (query, NEWS_WINDOW)), locale)


def parse_news_rss(xml_text):
    """解析 Google News RSS，回傳 [{"title", "source", "link", "time"}]（time 為台灣時間字串，可能為空）。"""
    import xml.etree.ElementTree as ET
    from datetime import timedelta, timezone
    from email.utils import parsedate_to_datetime
    tw = timezone(timedelta(hours=8))
    out = []
    for it in ET.fromstring(xml_text).iter("item"):
        title = (it.findtext("title") or "").strip()
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].rstrip()
        elif not source and " - " in title:
            title, source = title.rsplit(" - ", 1)
        ts = None
        try:
            ts = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(tw)
        except (TypeError, ValueError):
            pass
        if title:
            out.append({"title": title, "source": source or "未知來源",
                        "link": (it.findtext("link") or "").strip(),
                        "ts": ts.timestamp() if ts else 0.0,
                        "time": ts.strftime("%m-%d %H:%M") if ts else ""})
    return out


def load_news():
    """依 NEWS_FEEDS 抓新聞，各分區依時間由新到舊、跨分區去除重複標題。
    回傳 {"time", "sections": [(分區, [新聞], 錯誤)]}。"""
    seen, sections = set(), []
    for name, query, locale, n in NEWS_FEEDS:
        try:
            items = sorted(parse_news_rss(ms.http_get(_news_url(query, locale))),
                           key=lambda x: x["ts"], reverse=True)
            picked = []
            for x in items:
                key = "".join(x["title"].lower().split())
                if key in seen:
                    continue
                seen.add(key)
                picked.append(x)
                if len(picked) >= n:
                    break
            if not locale.startswith("hl=zh"):
                for x, zh in zip(picked, translate_titles([x["title"] for x in picked])):
                    x["title_orig"] = x["title"]
                    if zh:
                        x["title"] = zh
                    x["translated"] = bool(zh)
            sections.append((name, picked, None))
        except Exception as e:  # noqa: BLE001
            sections.append((name, [], _err(e)))
    return {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "sections": sections}


# ------------------------------------------------------------------ 巴菲特動向
def load_berkshire(n_quarters=8):
    """Berkshire Hathaway 的 13F、Form 4、13D/G、現金與庫藏股。各區塊獨立，一塊失敗不影響其他。"""
    import berkshire as bk
    bk.clear_memory_cache()
    out = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "errors": {}, "ua_default": "example.com" in bk.SEC_USER_AGENT}
    try:
        fl = bk.filings(min_13f=n_quarters + 1)
    except Exception as e:  # noqa: BLE001
        out["fatal"] = _err(e)
        return out
    out["recent"] = [dict(r, link=bk.index_url(r["acc"])) for r in fl[:40]]
    try:
        qs = bk.holdings_13f(n_quarters, fl)
        meta = lambda q: {"period": q["period"], "filed": q["filed"], "total": q["total"],  # noqa: E731
                          "count": len(q["rows"]), "link": bk.index_url(q["acc"]),
                          "amendments": [(a, t, f, bk.index_url(a)) for a, t, f in q["amendments"]]}
        out["q13f"] = {"cur": meta(qs[0]), "prev": meta(qs[1]) if len(qs) > 1 else None,
                       "diff": bk.diff_13f(qs[0], qs[1]) if len(qs) > 1 else [],
                       "summary": bk.summary_13f(qs), "history": bk.weight_history(qs)}
    except Exception as e:  # noqa: BLE001
        out["errors"]["13F"] = _err(e)
    try:
        out["form4"], out["form4_errors"] = bk.form4_transactions(fl=fl)
    except Exception as e:  # noqa: BLE001
        out["errors"]["Form 4"] = _err(e)
    try:
        out["schedules"] = bk.schedules(fl=fl)
    except Exception as e:  # noqa: BLE001
        out["errors"]["13D/G"] = _err(e)
    try:
        out["cash"] = bk.cash_and_buybacks(fl=fl)
    except Exception as e:  # noqa: BLE001
        out["errors"]["現金與庫藏股"] = _err(e)
    log_snapshot_errors("波克夏", list(out["errors"].items())
                        + [("Form 4 #%d" % i, e) for i, e in enumerate(out.get("form4_errors") or [], 1)])
    try:  # 給 LLM 讀的文字紀錄：data/llm/berkshire/
        import llm_export
        names = []
        if out.get("q13f"):
            names += [r["name"] for r in out["q13f"]["diff"]]
        names += [r["issuer"] for r in out.get("form4") or []] + [r["issuer"] for r in out.get("schedules") or []]
        try:
            zh = company_names_zh(sorted(set(n for n in names if n)))
        except Exception:  # noqa: BLE001
            zh = {}
        out["llm_export"] = llm_export.export_berkshire(DATA_DIR, out, zh)
    except Exception as e:  # noqa: BLE001
        out["llm_export_error"] = _err(e)
    return out


# ------------------------------------------------------------------ 決策日誌
def load_journal(window_days=7):
    """回傳 {"rows": 快照（由舊到新）, "episodes": 建議期與執行結果, "outside": 規則外買進, "purchases": 買進紀錄}。"""
    import journal
    rows = journal.load(DATA_DIR)
    purchases = ms.read_ledger(DATA_DIR)["rows"]
    episodes, outside = journal.compliance(rows, purchases, window_days)
    try:
        import policy as pl
        pctx = pl.purchase_context(pl.read_events(DATA_DIR)[0], purchases)
    except Exception:  # noqa: BLE001
        pctx = []
    return {"rows": rows, "episodes": episodes, "outside": outside, "policy_ctx": pctx,
            "purchases": [(d.isoformat(), p, n) for d, p, n in purchases]}


def load_shadow(rule_id=None, version=None, source=None):
    """影子規則的觸發紀錄與評估（連續觸發併成一段，每段只取第一天）。"""
    import shadow
    return shadow.evaluate(DATA_DIR, rule_id, version, source)


def save_journal_notes(notes):
    import journal
    journal.update_notes(DATA_DIR, notes)


# ------------------------------------------------------------------ 本地快取
def clear_data_cache():
    """刪除 data/cache/（行情快取）；下次載入會整段重抓。決策日誌與 SEC 快取不受影響。"""
    return ms.clear_disk_cache()


# ------------------------------------------------------------------ 巴菲特相關新聞
# 篇數決策：Berkshire 新聞量遠少於大盤、但轉載重複率高（13F 公布時數十家改寫同一則）。
# 去除近似重複後，國際 15 + 中文 10 = 25 篇約 2 分鐘可掃完；再多多半是轉載，邊際資訊很低。
BRK_NEWS_FEEDS = [
    # (分區, 查詢字串, 語系參數, 篇數)
    # 巴菲特 2026-12-01 逝世後，單搜「Warren Buffett」幾乎都是悼念與生平回顧，會擠掉持股新聞；
    # 改以波克夏與 Abel 為主，巴菲特只搭配遺產、股權相關的字
    ("國際", '"Berkshire Hathaway" OR "Greg Abel" OR "Buffett estate" OR "Buffett shares" OR "Buffett will" '
             'OR "Buffett trust"', "hl=en-US&gl=US&ceid=US:en", 15),
    ("中文", "波克夏 OR 阿貝爾 OR 巴菲特遺產 OR 巴菲特遺囑 OR 巴菲特持股", "hl=zh-TW&gl=TW&ceid=TW:zh-Hant", 10),
]
NEAR_DUP = 0.6   # 標題字元雙字組 Jaccard 相似度 >= 此值視為同一則新聞的轉載


def _grams(title):
    import re
    t = re.sub(r"\W+", "", title.lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _is_near_dup(g, seen):
    for s in seen:
        u = len(g | s)
        if u and len(g & s) / float(u) >= NEAR_DUP:
            return True
    return False


def load_berkshire_news(days=7):
    """回傳 {"time", "days", "sections": [(分區, [新聞], 錯誤, 去除重複數)]}。英文標題翻成繁中。"""
    import urllib.parse
    sections = []
    for name, query, locale, n in BRK_NEWS_FEEDS:
        url = "https://news.google.com/rss/search?q=%s&%s" % (
            urllib.parse.quote_plus("%s when:%dd" % (query, days)), locale)
        try:
            items = sorted(parse_news_rss(ms.http_get(url)), key=lambda x: x["ts"], reverse=True)
            picked, seen, dup = [], [], 0
            for x in items:
                g = _grams(x["title"])
                if _is_near_dup(g, seen):
                    dup += 1
                    continue
                seen.append(g)
                picked.append(x)
                if len(picked) >= n:
                    break
            if not locale.startswith("hl=zh"):
                for x, zh in zip(picked, translate_titles([x["title"] for x in picked])):
                    x["title_orig"] = x["title"]
                    if zh:
                        x["title"] = zh
                    x["translated"] = bool(zh)
            sections.append((name, picked, None, dup))
        except Exception as e:  # noqa: BLE001
            sections.append((name, [], _err(e), 0))
    return {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "days": days, "sections": sections,
            "translate_error": TRANSLATE_STATUS["error"]}


# 13F 名稱（大寫縮寫）→ 新聞常用名稱（英文、中文）。不在表內的用清理後的名稱比對。
HOLDING_ALIASES = {
    "APPLE": ["Apple", "蘋果"], "BANK AMER": ["Bank of America", "BofA", "美國銀行", "美銀"],
    "BANK OF AMERICA": ["Bank of America", "BofA", "美國銀行", "美銀"],
    "AMERICAN EXPRESS": ["American Express", "AmEx", "美國運通"], "COCA COLA": ["Coca-Cola", "Coke", "可口可樂"],
    "CHEVRON": ["Chevron", "雪佛龍"], "OCCIDENTAL": ["Occidental", "OXY", "西方石油"],
    "MOODYS": ["Moody's", "穆迪"], "MOODY S": ["Moody's", "穆迪"], "KRAFT HEINZ": ["Kraft Heinz", "卡夫亨氏"], "CHUBB": ["Chubb", "安達保險"],
    "DAVITA": ["DaVita"], "KROGER": ["Kroger"], "VERISIGN": ["VeriSign"], "SIRIUS XM": ["Sirius", "SiriusXM"],
    "CONSTELLATION BRANDS": ["Constellation Brands"], "DOMINOS PIZZA": ["Domino's", "達美樂"], "DOMINO S PIZZA": ["Domino's", "達美樂"], "POOL": ["Pool Corp"],
    "VISA": ["Visa"], "MASTERCARD": ["Mastercard"], "AMAZON": ["Amazon", "亞馬遜"],
    "CAPITAL ONE": ["Capital One"], "UNITEDHEALTH": ["UnitedHealth", "聯合健康"], "ALLY FINL": ["Ally Financial"],
    "CITIGROUP": ["Citigroup", "Citi", "花旗"], "NUCOR": ["Nucor"], "LENNAR": ["Lennar"],
    "ALPHABET": ["Alphabet", "Google", "谷歌"],
}
_DROP = {"INC", "CORP", "CO", "LTD", "PLC", "NEW", "DEL", "COM", "CL", "A", "B", "C", "THE", "HLDGS", "HOLDINGS",
         "GROUP", "GRP", "N", "V", "SA", "AG", "FINL", "INTL", "CORPORATION", "COMPANY", "LP", "TR", "SHS", "ORD",
         "CAP", "STK", "ADR", "SPONSORED", "SPON", "CLASS", "LIMITED", "COMMON", "STOCK"}


def holding_keywords(names):
    """[13F 或 Form 4 名稱] → [(顯示名稱, [比對關鍵字])]。"""
    import re
    out = []
    for nm in names:
        key = _clean_name(nm)
        alias = next((v for k, v in HOLDING_ALIASES.items() if key.startswith(k)), None)
        words = alias or ([key.title()] if len(key) >= 4 else [])
        if words:
            out.append((alias[0] if alias else key.title(), words))
    return out


def tag_news(items, keywords):
    """依關鍵字標記與持股相關的新聞（英文以單字邊界比對，中文直接比對）。"""
    import re
    for x in items:
        text = " ".join([x.get("title", ""), x.get("title_orig", "")])
        hits = []
        for label, words in keywords:
            for w in words:
                pat = re.escape(w) if re.search(r"[^\x00-\x7f]", w) else r"\b%s\b" % re.escape(w)
                if re.search(pat, text, re.I):
                    hits.append(label)
                    break
        x["tags"] = hits
    return items


# ------------------------------------------------------------------ 公司中文名稱（hover 用）
# 先查人工對照表（常見持股，名稱較準確），查不到才用機器翻譯，並註明；翻譯結果存在 data/cache/company_zh.json。
COMPANY_ZH = {
    "APPLE": "蘋果", "BANK AMER": "美國銀行", "BANK OF AMERICA": "美國銀行", "AMERICAN EXPRESS": "美國運通", "COCA COLA": "可口可樂",
    "CHEVRON": "雪佛龍", "OCCIDENTAL": "西方石油", "MOODYS": "穆迪", "MOODY S": "穆迪", "KRAFT HEINZ": "卡夫亨氏",
    "CHUBB": "安達保險", "ALPHABET": "Alphabet（Google 母公司）", "KROGER": "克羅格（美國超市）",
    "VERISIGN": "威瑞信", "VISA": "Visa（信用卡組織）", "MASTERCARD": "萬事達卡", "AMAZON": "亞馬遜",
    "CAPITAL ONE": "第一資本金融", "UNITEDHEALTH": "聯合健康", "CITIGROUP": "花旗集團", "NUCOR": "紐柯鋼鐵",
    "DOMINOS PIZZA": "達美樂披薩", "DOMINO S PIZZA": "達美樂披薩", "SIRIUS XM": "天狼星 XM 衛星廣播", "CONSTELLATION BRANDS": "星座品牌（酒類）",
    "AON": "怡安", "DIAGEO": "帝亞吉歐", "CHARTER COMMUNICATIONS": "特許通訊", "T MOBILE": "T-Mobile 美國電信",
    "JEFFERIES": "傑富瑞金融", "D R HORTON": "霍頓房屋", "LENNAR": "萊納房屋", "BERKSHIRE HATHAWAY": "波克夏・海瑟威",
    "LIBERTY": "Liberty（媒體控股集團）", "ALLY": "Ally 金融", "HP": "惠普", "GENERAL MTRS": "通用汽車", "GENERAL MOTORS": "通用汽車",
    "PARAMOUNT": "派拉蒙", "TAIWAN SEMICONDUCTOR": "台積電", "SNOWFLAKE": "Snowflake 雲端資料",
    "US BANCORP": "美國合眾銀行", "BYD": "比亞迪", "ACTIVISION": "動視暴雪", "STONECO": "StoneCo（巴西支付）",
    "NU HLDGS": "Nu Holdings（巴西數位銀行）", "MARKEL": "馬克爾保險", "GLOBE LIFE": "Globe Life 人壽",
    "FLOOR DECOR": "Floor & Decor（地板建材零售）", "ATLANTA BRAVES": "亞特蘭大勇士（棒球隊）", "POOL": "Pool Corp（泳池用品）",
    "LOUISIANA PAC": "路易斯安那太平洋（建材）", "HEICO": "海科（航太零件）", "NVR": "NVR（住宅建商）",
    "DAVITA": "DaVita（洗腎服務）", "OXFORD": "牛津", "MITSUBISHI": "三菱商事", "MITSUI": "三井物產",
    "ITOCHU": "伊藤忠商事", "MARUBENI": "丸紅", "SUMITOMO": "住友商事",
    "NEW YORK TIMES": "紐約時報", "DELTA AIR LINES": "達美航空", "MACYS": "梅西百貨",
    "BENDING SPOONS": "Bending Spoons（義大利 App 開發商）",
}


def _clean_name(nm):
    """去掉 13F / SEC 名稱「結尾」的公司型態與股別字（INC、CORP、CL A、NEW…）；開頭的 THE 也去掉。
    只砍結尾，避免把 NEW YORK TIMES 的 NEW 之類的字誤刪。"""
    import re
    toks = re.sub(r"[^A-Z0-9 ]", " ", str(nm).upper()).split()
    while toks and toks[-1] in _DROP:
        toks.pop()
    if toks and toks[0] == "THE":
        toks.pop(0)
    return " ".join(toks)


def company_names_zh(names):
    """[英文公司名] → {名稱: (中文, 來源)}；來源為「對照表」或「機器翻譯」，無法翻譯時不列入。"""
    import re
    out, todo = {}, []
    cache = ms.load_cache("company_zh") or {}
    for nm in dict.fromkeys(n for n in names if n):
        if not re.search(r"[A-Za-z]", nm):
            continue   # 已是中文
        key = _clean_name(nm)
        hit = next((v for k, v in sorted(COMPANY_ZH.items(), key=lambda kv: -len(kv[0])) if key.startswith(k)), None)
        if hit:
            out[nm] = (hit, "對照表")
        elif key in cache:
            out[nm] = (cache[key], "機器翻譯")
        elif key:
            todo.append((nm, key))
    if todo:
        zh = translate_titles([k.title() for _, k in todo])
        dirty = False
        for (nm, key), z in zip(todo, zh):
            if z and z.strip().lower() != key.title().lower():
                out[nm] = (z.strip(), "機器翻譯")
                cache[key] = z.strip()
                dirty = True
        if dirty:
            ms.save_cache("company_zh", cache)
    return out


# ------------------------------------------------------------------ 政策狀態（國安基金、限空令）
def load_policy(with_history=False):
    """政策狀態快照（可序列化）。with_history=True 時附各次護盤與加權指數漲跌。"""
    import policy as pl
    events, bad = pl.read_events(DATA_DIR)
    st = pl.status(events)
    out = {"lines": st["lines"], "key": st["key"], "bad": bad,
           "nsf": {"name": st["nsf"]["name"], "start": st["nsf"]["start"].isoformat(), "note": st["nsf"]["note"]}
           if st["nsf"] else None,
           "short": {"start": st["short"]["start"].isoformat(), "note": st["short"]["note"]} if st["short"] else None,
           "last_nsf_end": st["last_nsf_end"].isoformat() if st["last_nsf_end"] else None}
    if with_history:
        twii, _ = ms.fetch_yahoo("^TWII", "max")
        out["history"] = [dict(h, start=h["start"].isoformat(), end=h["end"].isoformat() if h["end"] else None)
                          for h in pl.history_with_returns(events, twii)]
    return out


def read_policy_rows():
    import policy as pl
    pl.read_events(DATA_DIR)  # 不存在時建立
    with open(pl.path(DATA_DIR), encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    return [dict(zip(pl.COLS, (r + [""] * len(pl.COLS))[:len(pl.COLS)])) for r in rows[1:] if r and r[0].strip()]


def save_policy_rows(rows):
    """驗證後寫回 policy_events.csv；有錯誤時不寫入，回傳錯誤清單。"""
    import policy as pl
    errs, clean = [], []
    for i, r in enumerate(rows, 1):
        t = str(r.get("類型") or "").strip()
        if t not in ("國安基金", "限空令"):
            errs.append("第 %d 列：類型需為「國安基金」或「限空令」" % i)
        try:
            st = _parse_date(r.get("開始", ""))
            en = _parse_date(r["結束"]) if str(r.get("結束") or "").strip() else None
            if en and en < st:
                errs.append("第 %d 列：結束日早於開始日" % i)
        except ValueError:
            errs.append("第 %d 列：日期格式錯誤（YYYY-MM-DD；結束日可空白）" % i)
            continue
        clean.append([t, st.isoformat(), en.isoformat() if en else ""] +
                     [str(r.get(c) or "").strip() for c in pl.COLS[3:]])
    if errs:
        return errs
    clean.sort(key=lambda r: (r[1], r[0]))
    with open(pl.path(DATA_DIR), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(pl.COLS)
        w.writerows(clean)
    return []


def policy_news_alerts(status=None):
    """近 3 天新聞若提到狀態可能改變（例如進場、退場、限空令解除），提醒你確認公告後更新 CSV。不會自動改狀態。"""
    import urllib.parse
    status = status or load_policy()
    url = "https://news.google.com/rss/search?q=%s&hl=zh-TW&gl=TW&ceid=TW:zh-Hant" % urllib.parse.quote_plus(
        "國安基金 OR 限空令 when:3d")
    items = parse_news_rss(ms.http_get(url))
    rules = []
    if status.get("nsf"):
        rules.append(("新聞提到國安基金「退場」：確認財政部公告後，在 CSV 填上結束日",
                      lambda t: "國安基金" in t and any(k in t for k in ("退場", "停止執行", "結束護盤"))))
    else:
        rules.append(("新聞提到國安基金「進場 / 授權」：確認財政部公告後，在 CSV 新增一列",
                      lambda t: "國安基金" in t and any(k in t for k in ("進場", "授權", "啟動", "護盤"))
                      and "退場" not in t and "不排除" not in t))
    if status.get("short"):
        rules.append(("新聞提到限空令「解除 / 取消」：確認金管會公告後，在 CSV 填上結束日",
                      lambda t: "限空" in t and any(k in t for k in ("解除", "取消", "落日", "恢復", "退場", "鬆綁"))))
    else:
        rules.append(("新聞提到限空令「實施」：確認金管會公告後，在 CSV 新增一列",
                      lambda t: "限空" in t and any(k in t for k in ("實施", "上路", "祭出", "啟動"))))
    out = []
    for msg, fn in rules:
        hits = [x for x in items if fn(x["title"])][:3]
        if hits:
            out.append((msg, [{"title": x["title"], "link": x["link"], "source": x["source"], "time": x["time"]}
                              for x in hits]))
    return out


# ------------------------------------------------------------------ 0050 當日走勢
def load_intraday(symbol="0050.TW"):
    """當日盤中走勢（5 分鐘），另算 0050「含息回檔 20% / 30%」對應的價格，方便看今天離觸發多遠。
    回檔指標用還原股價（含息），換算成今天的價格：觸發價 = 歷史高點（還原）× (1 − 門檻) ÷（還原 / 收盤 比例）。"""
    d = ms.fetch_intraday(symbol)
    out = dict(d, rows=[(t.isoformat(), p, v) for t, p, v in d["rows"]], symbol=symbol, levels=[])
    if d["prev_close"] and d["last"]:
        out["chg"] = d["last"] - d["prev_close"]
        out["chg_pct"] = out["chg"] / d["prev_close"] * 100.0
    if symbol == "0050.TW":
        try:
            rows, _, _, _ = ms.fetch_yahoo_full("0050.TW")
            adj = [(dd, a) for dd, _, a in rows]
            try:
                twii, _, _, _ = ms.fetch_yahoo_full("^TWII")
                adj, _ = ms.repair_jumps(adj, [(dd, c) for dd, c, _ in twii])
            except Exception:  # noqa: BLE001
                pass
            peak = max(a for _, a in adj)
            # 用最近一個「非今天」的交易日算還原 / 收盤比例（今天若有配息，比例會不同，但很少見）
            base = [(dd, c, a) for (dd, c, _), (_, a) in zip(rows, adj) if c]
            ratio = base[-1][2] / base[-1][1]
            cfg = ms.INDICATORS["DD"]
            for name, th in (("觸發", cfg["trigger"]), ("極端", cfg["extreme"])):
                out["levels"].append({"name": "回檔 %g%% %s價" % (th, name), "price": peak * (1 - th / 100.0) / ratio})
            if d["last"]:
                out["dd_now"] = (1 - d["last"] * ratio / peak) * 100.0
        except Exception as e:  # noqa: BLE001
            out["levels_error"] = _err(e)
    return out


# ------------------------------------------------------------------ 美國總經數據
def load_macro():
    """美國就業、通膨、利率數據（FRED）。參考資訊，不計入命中。"""
    import macro
    ms._FRED.clear()   # 程序常駐：清記憶體快取，讓本地快取有機會增量更新
    return {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "items": macro.load(),
            "categories": macro.CATEGORIES}


# ------------------------------------------------------------------ 初始設定（給第一次使用的人）
PROFILE_FILE = "investor_profile.txt"
PROFILE_TEMPLATE = """投資期間：（例如：10 年以上 / 3-5 年）
投資標的：（例如：0050）
預計投入總額：（可用比例，例如：可動用資金的 20%）
可承受的帳面回撤：（例如：30%）
其他限制或想法：
"""


def config_status():
    """規則設定檔（config.toml）的套用狀態。"""
    return dict(ms.CONFIG_STATUS, example=os.path.join(ROOT, "config.example.toml"))


def read_profile_text():
    try:
        with open(os.path.join(DATA_DIR, PROFILE_FILE), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def profile_filled(text=None):
    """有內容、而且不是原封不動的範本（範本裡的「（例如：…）」都還在就算沒填）。"""
    text = read_profile_text() if text is None else text
    return bool(text.strip()) and text.count("（例如：") < 3


def save_profile(text):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, PROFILE_FILE), "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")


def read_env():
    import berkshire as bk
    return bk._load_env()


def save_env_value(key, value):
    """寫入 .env 的一個值，保留其他行與註解。"""
    import berkshire as bk
    lines, found = [], False
    try:
        with open(bk.ENV_PATH, encoding="utf-8") as f:
            for line in f:
                if line.strip() and not line.lstrip().startswith("#") and line.split("=", 1)[0].strip() == key:
                    lines.append("%s=%s\n" % (key, value))
                    found = True
                else:
                    lines.append(line if line.endswith("\n") else line + "\n")
    except OSError:
        lines = ["# 本機設定，不進版控（.gitignore 已排除）\n"]
    if not found:
        lines.append("%s=%s\n" % (key, value))
    with open(bk.ENV_PATH, "w", encoding="utf-8") as f:
        f.writelines(lines)


def save_sec_contact(email, name="buypoint-dashboard personal-use"):
    """SEC 規定的 User-Agent：名稱 + email。回傳錯誤訊息（空字串 = 成功）。"""
    import re
    import berkshire as bk
    email = (email or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return "email 格式不正確"
    save_env_value("SEC_USER_AGENT", "%s %s" % (name.strip() or "buypoint-dashboard", email))
    bk.reload_user_agent()
    return ""


def sec_contact_set():
    import berkshire as bk
    return bk.SEC_USER_AGENT != bk.DEFAULT_USER_AGENT and "example.com" not in bk.SEC_USER_AGENT


def create_config_from_example():
    """把 config.example.toml 複製成 config.toml（已存在就不覆蓋）。回傳是否有建立。"""
    import shutil
    dst = os.path.join(ROOT, "config.toml")
    if os.path.exists(dst):
        return False
    shutil.copyfile(os.path.join(ROOT, "config.example.toml"), dst)
    return True


def setup_status():
    """初始設定的完成狀態（首頁提示與設定頁用）。"""
    cs = config_status()
    return {"sec": sec_contact_set(), "profile": profile_filled(),
            "purchases": len(ms.read_ledger(DATA_DIR)["rows"]),
            "config_loaded": cs["loaded"], "config_warnings": cs["warnings"], "config_applied": cs["applied"],
            "config_path": cs["path"]}
