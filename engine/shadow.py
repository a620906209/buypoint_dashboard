#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
shadow.py - 影子運行（Shadow Mode）：過熱 / 減碼規則只記錄「會不會觸發」，不給建議、不影響今日判斷

目的：先不定賣出規則，而是每天記下過熱相關指標的原始值。跑完一輪（恐慌買進 → 回升）之後，
用真實紀錄回頭看「如果當時用這條規則，會在哪裡觸發、觸發後 0050 漲跌多少」，再決定要不要正式採用。

資料存在 data/journal.db（與決策日誌同一個檔，表名以 shadow_ 開頭）：
  shadow_daily     每個 0050 交易日一筆指標快照；只用「當天收盤時已知」的資料計算（防前視偏差）
  shadow_rules     規則定義；改門檻一律升版本，不覆蓋舊版
  shadow_triggers  每條規則（含版本）每天的命中數與是否觸發
  shadow_forward   事後補寫：該日之後 20 / 60 / 250 個交易日的 0050 含息報酬，用來評估訊號品質

防前視偏差：
  - VIX 是美股收盤，台股收盤時當天的 VIX 還不存在 → 只用日期「早於」台股當天的最新 VIX
  - 百分位只用當天以前（含當天）的 252 個交易日
  - shadow_daily 一旦寫入「收盤值」就不再改寫；盤中暫值會在收盤後被覆蓋
  - 第一次執行會用歷史資料回補（source = backfill），之後每天的最新一筆為 live；評估時可分開看

原始值都存下來，之後想換門檻不需要重抓資料：新增一個版本，重算 shadow_triggers 即可。
"""
import bisect
import json
import os
import sqlite3
from datetime import date, datetime

DB_NAME = "journal.db"
PCT_WINDOW = 252          # 百分位回看：約 1 年交易日
FWD_HORIZONS = (20, 60, 250)

# 影子規則：只記錄、不建議。改任何參數 → version + 1（舊版本保留，方便比較）
SHADOW_RULES = [
    {
        "rule_id": "overheat_trim", "version": 1, "side": "sell", "label": "v1｜過熱就賣",
        "note": "過熱減碼：4 個條件命中 >= 2 個，且連續 5 個交易日 → 假設減碼 10%",
        "params": {
            "dev_ma200_min": 15.0,    # 0050 高於 200 日均線 >= 15%
            "ret_250d_min": 30.0,     # 近 250 個交易日含息報酬 >= 30%
            "vix_pct_max": 20.0,      # VIX 位於近 1 年第 20 百分位以下（市場過度安心）
            "twvol_pct_max": 20.0,    # 台股已實現波動率位於近 1 年第 20 百分位以下
            "min_hits": 2,
            "confirm_days": 5,
            "action": "trim_10pct",
        },
    },
    {
        "rule_id": "overheat_fade", "version": 1, "side": "sell", "label": "v2｜過熱後轉弱",
        "note": "過熱後轉弱：近 60 日曾觸發過熱（同 overheat_trim v1），且跌破 50 日均線或 VIX 回到 1 年第 50 百分位以上，"
                "連續 2 日 → 假設減碼 10%。不在漲勢中途賣，代價是賣不到最高點",
        "params": {
            "overheat": {"dev_ma200_min": 15.0, "ret_250d_min": 30.0, "vix_pct_max": 20.0, "twvol_pct_max": 20.0,
                         "min_hits": 2, "confirm_days": 5},
            "window": 60,             # 過熱觸發後幾個交易日內仍算「近期過熱」
            "ma50_max": 0.0,          # 相對 50 日均線 <= 0% = 跌破
            "vix_pct_min": 50.0,      # VIX 百分位回到 50 以上 = 恐慌升溫
            "confirm_days": 2,
            "action": "trim_10pct",
        },
    },
    {
        "rule_id": "overheat_greed", "version": 1, "side": "sell", "label": "v3｜過熱＋貪婪確認",
        "note": "過熱 + 貪婪確認：當天 v1 過熱成立，且融資暴增、Put/Call 偏低、信用利差偏低至少 1 項，"
                "VIX 不在恐慌區（1 年百分位 < 80），連續 2 日 → 假設減碼 10%。"
                "融資與 Put/Call 沒有長期歷史，只能從開始記錄起累積；HY OAS 的 FRED 歷史約 3 年",
        "params": {
            "overheat": {"dev_ma200_min": 15.0, "ret_250d_min": 30.0, "vix_pct_max": 20.0, "twvol_pct_max": 20.0,
                         "min_hits": 2, "confirm_days": 5},
            "margin_chg_60d_min": 10.0,   # 上市融資餘額 60 個交易日增幅 >= 10%（初始猜測，待校準）
            "pc_equity_max": 0.5,         # 美股個股 Put/Call <= 0.5（初始猜測，待校準）
            "oas_pct_max": 20.0,          # HY OAS 位於 1 年第 20 百分位以下
            "panic_vix_pct": 80.0,        # VIX 1 年百分位 >= 80 視為恐慌，不減碼
            "confirm_days": 2,
            "action": "trim_10pct",
        },
    },
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS shadow_daily (
    date            TEXT PRIMARY KEY,        -- 0050 交易日 YYYY-MM-DD
    close_0050      REAL NOT NULL,           -- 收盤價（未還原）
    adj_0050        REAL NOT NULL,           -- 還原股價（含息）
    dd_pct          REAL,                    -- 距含息歷史高點 %
    dev_ma200_pct   REAL,                    -- 含息價相對 200 日均線 %
    dev_ma50_pct    REAL,                    -- 含息價相對 50 日均線 %（v2 規則加入；舊列由歷史資料補值）
    ret_250d_pct    REAL,                    -- 近 250 個交易日含息報酬 %
    oas             REAL,                    -- 早於當天的最新 HY OAS（v3 加入）
    oas_pct_1y      REAL,
    margin_bil      REAL,                    -- 上市融資餘額（億元，當天收盤後公布）
    margin_chg_60d_pct REAL,                 -- 融資餘額相對 60 個交易日前 %
    pc_equity       REAL,                    -- 早於當天的美股個股 Put/Call
    vix             REAL,                    -- 早於當天的最新 VIX 收盤
    vix_date        TEXT,
    vix_pct_1y      REAL,                    -- 該 VIX 在近 252 筆中的百分位（0-100）
    twvol           REAL,                    -- 加權指數 20 日已實現波動率（年化 %）
    twvol_pct_1y    REAL,
    provisional     INTEGER NOT NULL DEFAULT 0,   -- 1 = 盤中暫值，收盤後會被覆蓋
    source          TEXT NOT NULL,           -- live / backfill
    recorded_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shadow_rules (
    rule_id         TEXT NOT NULL,
    version         INTEGER NOT NULL,
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    params_json     TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    PRIMARY KEY (rule_id, version)
);
CREATE TABLE IF NOT EXISTS shadow_triggers (
    date            TEXT NOT NULL REFERENCES shadow_daily(date),
    rule_id         TEXT NOT NULL,
    version         INTEGER NOT NULL,
    hits            INTEGER NOT NULL,        -- 命中幾個條件（缺值的條件不算命中）
    n_cond          INTEGER NOT NULL,        -- 有資料的條件數
    triggered       INTEGER NOT NULL,        -- 連續 confirm_days 日命中 >= min_hits
    would_action    TEXT,
    PRIMARY KEY (date, rule_id, version)
);
CREATE TABLE IF NOT EXISTS shadow_forward (
    date            TEXT PRIMARY KEY REFERENCES shadow_daily(date),
    ret_20d         REAL,                    -- 之後第 20 個交易日的含息報酬 %
    ret_60d         REAL,
    ret_250d        REAL,
    max_dd_60d      REAL,                    -- 之後 60 個交易日內相對當天的最大跌幅 %（<= 0）
    updated_at      TEXT NOT NULL
);
"""


def label_of(rule_id, version=1):
    """畫面用的中文名稱；同一條規則改版時加註第幾版。label 只是顯示用，不參與版本檢查。"""
    base = next((r.get("label") for r in SHADOW_RULES if r["rule_id"] == rule_id), None) or rule_id
    return base if version == 1 else "%s（第 %d 版）" % (base, version)


def rule_order(rule_id):
    """依 SHADOW_RULES 的順序排（v1、v2、v3…），不認得的排最後。"""
    ids = [r["rule_id"] for r in SHADOW_RULES]
    return ids.index(rule_id) if rule_id in ids else len(ids)


class RuleVersionError(ValueError):
    """同一個 (rule_id, version) 的參數被改了：請升版本。"""


# ------------------------------------------------------------------ 計算（純函式，方便測試）
def pct_rank(window, v):
    """v 在 window 中的百分位（<= v 的比例 × 100）。"""
    if not window or v is None:
        return None
    s = sorted(window)
    return bisect.bisect_right(s, v) / len(s) * 100.0


def _asof(dates, values, d, strict):
    """dates 已排序；回傳 d 當時已知的最新一筆索引（strict=True 表示日期必須早於 d）。"""
    i = (bisect.bisect_left(dates, d) if strict else bisect.bisect_right(dates, d)) - 1
    return i if i >= 0 else None


def compute_daily(adj_rows, vix_rows, twvol_rows, extra=None):
    """adj_rows = [(date, close, adjclose)]（0050，由舊到新）；vix_rows = [(date, close)]；
    twvol_rows = [(date, vol)]；extra = {"oas": [(date, v)], "margin": [(date, 億元)], "pc": [(date, equity)]}。
    回傳 [dict]，每個 0050 交易日一筆，只用當天已知的資料。"""
    extra = extra or {}
    od = [d for d, _ in extra.get("oas", [])]
    ov = [v for _, v in extra.get("oas", [])]
    margin = dict(extra.get("margin", []))
    pd_ = [d for d, _ in extra.get("pc", [])]
    pv = [v for _, v in extra.get("pc", [])]
    vd = [d for d, _ in vix_rows]
    vv = [v for _, v in vix_rows]
    td = [d for d, _ in twvol_rows]
    tv = [v for _, v in twvol_rows]
    out, peak, ma_sum, ma50_sum = [], 0.0, 0.0, 0.0
    adj = [a for _, _, a in adj_rows]
    for i, (d, c, a) in enumerate(adj_rows):
        peak = max(peak, a)
        ma_sum += a
        if i >= 200:
            ma_sum -= adj[i - 200]
        ma50_sum += a
        if i >= 50:
            ma50_sum -= adj[i - 50]
        rec = {"date": d, "close_0050": c, "adj_0050": a,
               "dd_pct": (peak - a) / peak * 100.0 if peak else None,
               "dev_ma200_pct": (a / (ma_sum / 200.0) - 1) * 100.0 if i >= 199 else None,
               "dev_ma50_pct": (a / (ma50_sum / 50.0) - 1) * 100.0 if i >= 49 else None,
               "ret_250d_pct": (a / adj[i - 250] - 1) * 100.0 if i >= 250 and adj[i - 250] else None,
               "vix": None, "vix_date": None, "vix_pct_1y": None, "twvol": None, "twvol_pct_1y": None}
        j = _asof(vd, vv, d, strict=True)
        if j is not None:
            rec["vix"], rec["vix_date"] = vv[j], vd[j]
            if j + 1 >= PCT_WINDOW:
                rec["vix_pct_1y"] = pct_rank(vv[j + 1 - PCT_WINDOW:j + 1], vv[j])
        k = _asof(td, tv, d, strict=False)
        if k is not None and td[k] == d:          # 台股同一天收盤，可以用當天
            rec["twvol"] = tv[k]
            if k + 1 >= PCT_WINDOW:
                rec["twvol_pct_1y"] = pct_rank(tv[k + 1 - PCT_WINDOW:k + 1], tv[k])
        j = _asof(od, ov, d, strict=True)             # 美國資料：只用早於台股當天的
        rec["oas"] = ov[j] if j is not None else None
        rec["oas_pct_1y"] = pct_rank(ov[j + 1 - PCT_WINDOW:j + 1], ov[j]) if j is not None and j + 1 >= PCT_WINDOW else None
        rec["margin_bil"] = margin.get(d)             # 證交所當天收盤後公布
        prev = margin.get(adj_rows[i - 60][0]) if i >= 60 else None
        rec["margin_chg_60d_pct"] = (rec["margin_bil"] / prev - 1) * 100.0 if rec["margin_bil"] and prev else None
        j = _asof(pd_, pv, d, strict=True)
        rec["pc_equity"] = pv[j] if j is not None and (d - pd_[j]).days <= 7 else None   # 太舊的不用
        out.append(rec)
    return out


def conditions(rule, rec):
    """回傳 [(條件名, 是否命中 or None=缺值)]。"""
    p = rule["params"]

    def ge(x, t):
        return None if x is None else x >= t

    def le(x, t):
        return None if x is None else x <= t

    if rule["rule_id"] == "overheat_greed":
        v = rec.get("vix_pct_1y")
        return [("overheat_now", bool(rec.get("overheat_now"))),
                ("margin_surge", ge(rec.get("margin_chg_60d_pct"), p["margin_chg_60d_min"])),
                ("pc_low", le(rec.get("pc_equity"), p["pc_equity_max"])),
                ("oas_low", le(rec.get("oas_pct_1y"), p["oas_pct_max"])),
                ("no_panic", None if v is None else v < p["panic_vix_pct"])]
    if rule["rule_id"] == "overheat_fade":
        return [("recent_overheat", rec.get("recent_overheat_days") is not None),
                ("below_ma50", le(rec.get("dev_ma50_pct"), p["ma50_max"])),
                ("vix_jump", ge(rec.get("vix_pct_1y"), p["vix_pct_min"]))]
    if rule["rule_id"] == "overheat_trim":
        return [("dev_ma200", ge(rec.get("dev_ma200_pct"), p["dev_ma200_min"])),
                ("ret_250d", ge(rec.get("ret_250d_pct"), p["ret_250d_min"])),
                ("vix_pct", le(rec.get("vix_pct_1y"), p["vix_pct_max"])),
                ("twvol_pct", le(rec.get("twvol_pct_1y"), p["twvol_pct_max"]))]
    raise ValueError("未知的影子規則：%s" % rule["rule_id"])


COND_INFO = {   # 條件名 → (欄位, 顯示名稱, 白話說明, 門檻參數, 方向)
    "dev_ma200": ("dev_ma200_pct", "200 日均線乖離", "價格比近一年平均價高多少（衝太遠）", "dev_ma200_min", ">="),
    "ret_250d": ("ret_250d_pct", "近 250 日報酬", "一年內漲了多少（漲太多）", "ret_250d_min", ">="),
    "vix_pct": ("vix_pct_1y", "VIX 1 年百分位", "美股多緊張；0 = 一年來最放心（太安心）", "vix_pct_max", "<="),
    "twvol_pct": ("twvol_pct_1y", "台股波動率 1 年百分位", "台股震盪多大；0 = 一年來最平靜（太平靜）", "twvol_pct_max", "<="),
    "recent_overheat": ("recent_overheat_days", "近期曾過熱", "距最近一次過熱觸發幾個交易日（太久就不算）", "window", "<="),
    "below_ma50": ("dev_ma50_pct", "50 日均線乖離", "價格相對近 50 日平均價；跌破 = 漲勢轉弱", "ma50_max", "<="),
    "vix_jump": ("vix_pct_1y", "VIX 1 年百分位", "美股恐慌升溫（從安心轉緊張）", "vix_pct_min", ">="),
    "overheat_now": ("overheat_now", "過熱狀態（v1）", "當天 overheat_trim v1 的過熱條件是否成立", None, "成立"),
    "margin_surge": ("margin_chg_60d_pct", "融資 60 日增幅", "散戶借錢買股的增加速度；暴增 = 追高", "margin_chg_60d_min", ">="),
    "pc_low": ("pc_equity", "美股個股 Put/Call", "買保護的比例；越低 = 越沒人避險", "pc_equity_max", "<="),
    "oas_low": ("oas_pct_1y", "HY OAS 1 年百分位", "信用利差；越低 = 越不擔心違約", "oas_pct_max", "<="),
    "no_panic": ("vix_pct_1y", "VIX 1 年百分位（排除恐慌）", "太高代表在恐慌、不是過熱，這時不減碼", "panic_vix_pct", "<"),
}


def describe(rule, rec):
    """給畫面用：[{name, label, plain, value, threshold, hit}]；hit 為 None 表示缺值。"""
    out = []
    for name, hit in conditions(rule, rec):
        col, label, plain, key, op = COND_INFO[name]
        out.append({"name": name, "label": label, "plain": plain, "value": rec.get(col),
                    "threshold": op if key is None else "%s %g" % (op, rule["params"][key]), "hit": hit, "col": col})
    return out


def annotate(rule, daily):
    """有狀態的規則需要的衍生欄位，就地加在 daily 的 dict 上（只看當天以前，不偷看未來）。"""
    if rule["rule_id"] == "overheat_greed":
        base = {"rule_id": "overheat_trim", "params": rule["params"]["overheat"]}
        for rec, res in zip(daily, evaluate_rule(base, daily)):
            rec["overheat_now"] = bool(res[3])
    if rule["rule_id"] == "overheat_fade":
        p = rule["params"]
        base = {"rule_id": "overheat_trim", "params": p["overheat"]}
        last = None
        for i, (rec, res) in enumerate(zip(daily, evaluate_rule(base, daily))):
            if res[3]:
                last = i
            rec["recent_overheat_days"] = i - last if last is not None and i - last <= p["window"] else None
    return daily


def _ok(rule, cs):
    if rule["rule_id"] == "overheat_greed":
        c = dict(cs)
        return (c["overheat_now"] and bool(c["margin_surge"] or c["pc_low"] or c["oas_low"])
                and c["no_panic"] is not False)
    if rule["rule_id"] == "overheat_fade":
        c = dict(cs)
        return bool(c["recent_overheat"]) and bool(c["below_ma50"] or c["vix_jump"])
    return sum(1 for _, h in cs if h) >= rule["params"]["min_hits"]


def evaluate_rule(rule, daily):
    """daily 由舊到新。回傳 [(date, hits, n_cond, triggered, would_action)]。"""
    p, out, streak = rule["params"], [], 0
    annotate(rule, daily)
    for rec in daily:
        cs = conditions(rule, rec)
        hits = sum(1 for _, h in cs if h)
        n = sum(1 for _, h in cs if h is not None)
        streak = streak + 1 if _ok(rule, cs) else 0
        trig = streak >= p["confirm_days"]
        out.append((rec["date"], hits, n, int(trig), p.get("action") if trig else None))
    return out


def forward_returns(adj_rows):
    """回傳 {date: {ret_20d, ret_60d, ret_250d, max_dd_60d}}；未來資料不足的欄位為 None。"""
    adj = [a for _, _, a in adj_rows]
    n, out = len(adj), {}
    for i, (d, _, a) in enumerate(adj_rows):
        r = {"ret_%dd" % h: ((adj[i + h] / a - 1) * 100.0 if i + h < n else None) for h in FWD_HORIZONS}
        r["max_dd_60d"] = (min(adj[i + 1:i + 61]) / a - 1) * 100.0 if i + 60 < n else None
        out[d] = r
    return out


# ------------------------------------------------------------------ 資料庫
def connect(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    con = sqlite3.connect(os.path.join(data_dir, DB_NAME))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    have = {r["name"] for r in con.execute("PRAGMA table_info(shadow_daily)")}
    for col, typ in ADDED_COLS.items():
        if col not in have:
            con.execute("ALTER TABLE shadow_daily ADD COLUMN %s %s" % (col, typ))
    return con


def _iso(d):
    return d.isoformat() if isinstance(d, (date, datetime)) else d


def sync_rules(con, rules=None, now=None):
    """把 SHADOW_RULES 寫進 shadow_rules；同版本參數不同 → RuleVersionError。"""
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for r in rules or SHADOW_RULES:
        pj = json.dumps(r["params"], sort_keys=True)
        row = con.execute("SELECT params_json FROM shadow_rules WHERE rule_id = ? AND version = ?",
                          (r["rule_id"], r["version"])).fetchone()
        if row is None:
            con.execute("INSERT INTO shadow_rules VALUES (?, ?, ?, ?, ?, ?)",
                        (r["rule_id"], r["version"], r["side"], pj, r.get("note", ""), now))
        elif row["params_json"] != pj:
            raise RuleVersionError("影子規則 %s v%d 的參數和資料庫裡的不同；改參數請把 version 加 1"
                                   % (r["rule_id"], r["version"]))


DAILY_COLS = ["date", "close_0050", "adj_0050", "dd_pct", "dev_ma200_pct", "dev_ma50_pct", "ret_250d_pct", "vix",
              "vix_date", "vix_pct_1y", "twvol", "twvol_pct_1y", "oas", "oas_pct_1y", "margin_bil",
              "margin_chg_60d_pct", "pc_equity", "provisional", "source", "recorded_at"]
DATA_COLS = DAILY_COLS[1:-3]
ADDED_COLS = {"dev_ma50_pct": "REAL", "oas": "REAL", "oas_pct_1y": "REAL", "margin_bil": "REAL",
              "margin_chg_60d_pct": "REAL", "pc_equity": "REAL"}   # 後來加的欄位：舊資料庫自動 ALTER TABLE，舊列用歷史資料補值


def record(data_dir, adj_rows, vix_rows, twvol_rows, provisional=False, rules=None, now=None, extra=None):
    """寫入 / 補齊影子紀錄。provisional 表示 adj_rows 最後一筆是盤中暫值。
    回傳 {"new": 新增天數, "live": 最新一天, "triggered": [今天觸發的規則]}。"""
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rules = rules or SHADOW_RULES
    daily = compute_daily(adj_rows, vix_rows, twvol_rows, extra)
    if not daily:
        return {"new": 0, "live": None, "triggered": []}
    last = _iso(daily[-1]["date"])
    con = connect(data_dir)
    try:
        sync_rules(con, rules, now)
        final = {r["date"] for r in con.execute("SELECT date FROM shadow_daily WHERE provisional = 0")}
        rows, new = [], 0
        for i, rec in enumerate(daily):
            d = _iso(rec["date"])
            if d in final:
                continue        # 收盤值寫入後不再改寫（保留當時看到的數字）
            is_last = i == len(daily) - 1
            prov = int(provisional and is_last)
            rows.append([d] + [_iso(rec[c]) for c in DATA_COLS]
                        + [prov, "live" if is_last else "backfill", now])
            new += 1
        con.executemany("INSERT OR REPLACE INTO shadow_daily (%s) VALUES (%s)"
                        % (", ".join(DAILY_COLS), ", ".join("?" * len(DAILY_COLS))), rows)
        # 後來加的欄位：既有收盤列只補空值（同樣只用當天以前的資料算），其他欄位不動
        for col in ADDED_COLS:
            con.executemany("UPDATE shadow_daily SET %s = ? WHERE date = ? AND %s IS NULL" % (col, col),
                            [(rec[col], _iso(rec["date"])) for rec in daily if rec[col] is not None])

        # 規則用「資料庫裡的紀錄」計算（舊日子用當時存下的數字，而不是今天重算的）
        stored = [dict(r) for r in con.execute("SELECT * FROM shadow_daily ORDER BY date")]
        triggered = []
        for rule in rules:
            res = evaluate_rule(rule, stored)
            con.executemany("INSERT OR REPLACE INTO shadow_triggers VALUES (?, ?, ?, ?, ?, ?, ?)",
                            [(d, rule["rule_id"], rule["version"], h, n, t, a) for d, h, n, t, a in res])
            if res and res[-1][0] == last and res[-1][3]:
                triggered.append("%s v%d" % (rule["rule_id"], rule["version"]))

        fwd = forward_returns(adj_rows[:-1] if provisional else adj_rows)   # 暫值不拿來算未來報酬
        con.executemany("INSERT OR REPLACE INTO shadow_forward VALUES (?, ?, ?, ?, ?, ?)",
                        [(_iso(d), r["ret_20d"], r["ret_60d"], r["ret_250d"], r["max_dd_60d"], now)
                         for d, r in fwd.items() if r["ret_20d"] is not None])
        con.commit()
        return {"new": new, "live": last, "triggered": triggered}
    finally:
        con.close()


def record_from_market(data_dir, ms):
    """從 market_signals 已抓好的資料寫入（與今日判斷同一次執行，共用程序內快取，不另外連網）。"""
    rows, prov, _, _ = ms.fetch_yahoo_full("0050.TW")
    twii, _, _, _ = ms.fetch_yahoo_full("^TWII")
    adj = [(d, a) for d, _, a in rows]
    try:
        adj, _ = ms.repair_jumps(adj, [(d, c) for d, c, _ in twii])   # 同今日判斷：修正分割跳空
    except Exception:  # noqa: BLE001
        pass
    fixed = dict(adj)
    adj_rows = [(d, c, fixed.get(d, a)) for d, c, a in rows]
    vix, _ = ms.fetch_yahoo("^VIX", "max")
    vol = ms.realized_vol([(d, c) for d, c, _ in twii])
    extra = {}
    try:   # 以下都是今日判斷已抓好、存在快取的資料；缺了就留空，不影響其他欄位
        extra["oas"] = ms.fetch_fred("BAMLH0A0HYM2", lookback_days=100000)
    except Exception:  # noqa: BLE001
        pass
    mc = ms.load_cache("twse_margin") or {}
    extra["margin"] = sorted((ms._d(d), r[1] / 1e5) for d, r in mc.items() if r and r[1])
    pc = ms.load_cache("cboe_pc") or {}
    extra["pc"] = sorted((ms._d(d), v["EQUITY"]) for d, v in pc.items() if v and v.get("EQUITY") is not None)
    return record(data_dir, adj_rows, vix, vol, provisional=prov, extra=extra)


# ------------------------------------------------------------------ 評估（給頁面與事後檢討）
def evaluate(data_dir, rule_id=None, version=None, source=None):
    """把連續觸發的日子併成一段，每段只取第一天當樣本（避免重疊樣本灌水）。
    回傳 {"rules": [...], "episodes": [...], "baseline": {...}, "trigger": {...}}。"""
    if not os.path.exists(os.path.join(data_dir, DB_NAME)):
        return {"rules": [], "episodes": [], "baseline": {}, "trigger": {}, "n_days": 0}
    con = connect(data_dir)
    try:
        rules = [dict(r) for r in con.execute("SELECT * FROM shadow_rules ORDER BY rule_id, version")]
        if not rules:
            return {"rules": [], "episodes": [], "baseline": {}, "trigger": {}, "n_days": 0}
        rule_id = rule_id or rules[-1]["rule_id"]
        version = version or max(r["version"] for r in rules if r["rule_id"] == rule_id)
        q = ("SELECT d.*, t.hits, t.triggered, f.ret_20d, f.ret_60d, f.ret_250d, f.max_dd_60d "
             "FROM shadow_daily d JOIN shadow_triggers t ON t.date = d.date "
             "LEFT JOIN shadow_forward f ON f.date = d.date "
             "WHERE t.rule_id = ? AND t.version = ?")
        args = [rule_id, version]
        if source:
            q += " AND d.source = ?"
            args.append(source)
        rows = [dict(r) for r in con.execute(q + " ORDER BY d.date", args)]
    finally:
        con.close()

    rule = next(r for r in rules if r["rule_id"] == rule_id and r["version"] == version)
    rule = dict(rule, params=json.loads(rule["params_json"]))
    if source is None:
        annotate(rule, rows)                 # 衍生欄位（例如近期曾過熱）只在完整序列上算才正確

    episodes, cur = [], None
    for r in rows:
        if r["triggered"]:
            if cur is None:
                cur = dict(r, start=r["date"], end=r["date"], days=1)
            else:
                cur["end"], cur["days"] = r["date"], cur["days"] + 1
        elif cur is not None:
            episodes.append(cur)
            cur = None
    if cur is not None:
        episodes.append(cur)

    def stats(xs):
        out = {}
        for k in ("ret_20d", "ret_60d", "ret_250d", "max_dd_60d"):
            v = [x[k] for x in xs if x.get(k) is not None]
            out[k] = sum(v) / len(v) if v else None
            out["n_" + k] = len(v)
        v = [x["ret_250d"] for x in xs if x.get("ret_250d") is not None]
        out["neg_250d_rate"] = sum(1 for x in v if x < 0) / len(v) * 100.0 if v else None
        return out

    for x in episodes + rows[-1:]:
        x["conds"] = describe(rule, x)
    return {"rules": rules, "rule_id": rule_id, "version": version, "n_days": len(rows),
            "series": [{"date": r["date"], "adj": r["adj_0050"], "triggered": r["triggered"]} for r in rows],
            "episodes": episodes, "baseline": stats(rows), "trigger": stats(episodes),
            "latest": rows[-1] if rows else None}
