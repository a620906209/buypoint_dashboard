#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
journal.py - 決策日誌（SQLite，Python 內建 sqlite3，免安裝）

每次「今日判斷」查詢存一筆快照：當下看到的判斷指標（含盤中暫值與缺漏備註）、參考指標最新值、
工具的判定與建議動作、當時的規則設定。用途：
  1. 紀律檢查：工具建議可買時你有沒有買、有沒有在規則外買進（對照 purchases.csv）
  2. 實盤紀錄：不會被事後修正的資料與新規則影響，比回測更可信

去重：指標日期、狀態、目標比例、已投入比例與建議動作都沒變時，只更新同一筆（最後看到的數值、次數），
不新增；任何一項改變才新增一筆。所以盤中數值小幅變動不會灌爆資料庫，但判定一改變就會留下紀錄。
"""
import hashlib
import json
import os
import sqlite3
from datetime import date, datetime, timedelta

DB_NAME = "journal.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    first_seen      TEXT NOT NULL,      -- 第一次看到這個判定的本機時間
    last_seen       TEXT NOT NULL,      -- 最後一次看到
    check_count     INTEGER NOT NULL DEFAULT 1,
    data_key        TEXT NOT NULL UNIQUE,
    hits            INTEGER,
    n_ind           INTEGER,
    extreme         INTEGER,
    stage           INTEGER,
    rule_target_pct REAL,
    target_pct      REAL,
    invested_pct    REAL,
    drop_type       TEXT,
    slow            INTEGER,
    accelerate      INTEGER,
    buy_now         INTEGER,            -- 工具是否建議「現在可買一批」
    buy_pct         REAL,
    advice          TEXT,
    indicators_json TEXT,               -- {key: {label, date, value, status, note, error}}
    reference_json  TEXT,               -- {key: {label, date, value, chg, extra, ma, note}}
    settings_json   TEXT,
    settings_hash   TEXT,
    user_note       TEXT NOT NULL DEFAULT ''
);
"""


def db_path(data_dir):
    return os.path.join(data_dir, DB_NAME)


def connect(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    con = sqlite3.connect(db_path(data_dir))
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _s(x):
    return x.isoformat() if isinstance(x, (date, datetime)) else x


def settings_of(ms):
    """目前的規則設定（門檻、補強開關、下跌類型門檻）。"""
    return {
        "indicators": {k: {"trigger": c["trigger"], "extreme": c["extreme"], "rule": c["rule"]}
                       for k, c in ms.INDICATORS.items()},
        "confirm_days": ms.CONFIRM_DAYS, "min_gap_days": ms.MIN_GAP_DAYS,
        "extreme_alone_cap": getattr(ms, "EXTREME_ALONE_CAP", None),
        "tw_vol": getattr(ms, "TW_VOL", None), "slow_mode": getattr(ms, "SLOW_MODE", None),
        "drop_type": ms.DROP_TYPE,
    }


def _settings_hash(st):
    """規則版本：動態門檻（台股波動率的分位數）每天會變，不納入版本。"""
    st2 = json.loads(json.dumps(st))
    for k, c in st2["indicators"].items():
        if k == "TWVOL":
            c["trigger"] = c["extreme"] = None
            c["rule"] = ""
    return hashlib.sha1(json.dumps(st2, sort_keys=True).encode()).hexdigest()[:8]


def build_record(snap, ms):
    v, dt, pos = snap["verdict"], snap["drop_type"], snap["position"]
    ind = {}
    for k, ser in snap["series"].items():
        last = ser["rows"][-1] if ser.get("rows") else None
        ind[k] = {"label": ms.INDICATORS.get(k, {}).get("label", k),
                  "date": _s(last[0]) if last else None, "value": last[1] if last else None,
                  "status": last[2] if last else None, "note": ser.get("note", ""), "error": ser.get("error")}
    ref = {}
    for k, r in (snap.get("ref") or {}).items():
        last = r["rows"][-1] if r.get("rows") else None
        ref[k] = {"label": r["label"], "date": _s(last[0]) if last else None,
                  "value": last[1] if last else None, "chg": last[2] if last else None,
                  "extra": last[3] if last and len(last) > 3 else None,
                  "ma": last[4] if last and len(last) > 4 else None,
                  "note": r.get("note", ""), "error": r.get("error")}
    pol = snap.get("policy") or {}
    if pol.get("lines"):
        ref["POLICY"] = {"label": "政策狀態（國安基金、限空令）", "date": snap.get("time", "")[:10], "value": None,
                         "chg": None, "extra": "；".join(pol["lines"]), "ma": None, "note": "", "error": None}
    st = settings_of(ms)
    key_src = json.dumps({"ind": {k: (x["date"], x["status"]) for k, x in ind.items()}, "policy": pol.get("key"),
                          "stage": v["stage"], "target": pos["target_pct"], "inv": pos["invested_pct"],
                          "advice": pos["advice"], "dtype": dt.get("type"), "settings": _settings_hash(st)},
                         sort_keys=True, ensure_ascii=False)
    return {
        "data_key": hashlib.sha1(key_src.encode()).hexdigest(),
        "hits": v["hits"], "n_ind": v.get("n", len(ind)), "extreme": int(bool(v["extreme"])), "stage": v["stage"],
        "rule_target_pct": pos.get("rule_target_pct", pos["target_pct"]), "target_pct": pos["target_pct"],
        "invested_pct": pos["invested_pct"], "drop_type": dt.get("type", ""),
        "slow": int(bool(pos.get("slow"))), "accelerate": int(bool(dt.get("accelerate"))),
        "buy_now": int(bool(pos.get("buy_now"))), "buy_pct": pos.get("buy_pct", 0.0), "advice": pos["advice"],
        "indicators_json": json.dumps(ind, ensure_ascii=False, default=str),
        "reference_json": json.dumps(ref, ensure_ascii=False, default=str),
        "settings_json": json.dumps(st, ensure_ascii=False, default=str), "settings_hash": _settings_hash(st),
    }


def record(data_dir, snap, ms, now=None):
    """寫入一筆快照；判定沒變時只更新既有那筆。回傳 ("new" | "updated", id)。"""
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rec = build_record(snap, ms)
    con = connect(data_dir)
    try:
        row = con.execute("SELECT id FROM snapshots WHERE data_key = ?", (rec["data_key"],)).fetchone()
        if row:
            con.execute("UPDATE snapshots SET last_seen = ?, check_count = check_count + 1, "
                        "indicators_json = ?, reference_json = ? WHERE id = ?",
                        (now, rec["indicators_json"], rec["reference_json"], row["id"]))
            con.commit()
            return "updated", row["id"]
        cols = ["first_seen", "last_seen"] + list(rec)
        cur = con.execute("INSERT INTO snapshots (%s) VALUES (%s)" % (", ".join(cols), ", ".join("?" * len(cols))),
                          [now, now] + list(rec.values()))
        con.commit()
        return "new", cur.lastrowid
    finally:
        con.close()


def load(data_dir):
    if not os.path.exists(db_path(data_dir)):
        return []
    con = connect(data_dir)
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM snapshots ORDER BY first_seen, id")]
    finally:
        con.close()
    for r in rows:
        for k in ("indicators_json", "reference_json", "settings_json"):
            try:
                r[k[:-5]] = json.loads(r[k] or "{}")
            except ValueError:
                r[k[:-5]] = {}
    return rows


def update_notes(data_dir, notes):
    """notes = {id: 文字}"""
    con = connect(data_dir)
    try:
        con.executemany("UPDATE snapshots SET user_note = ? WHERE id = ?",
                        [(str(t or ""), int(i)) for i, t in notes.items()])
        con.commit()
    finally:
        con.close()


def _d(s):
    return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()


def compliance(rows, purchases, window_days=7):
    """紀律檢查。
    建議期：連續「buy_now」的快照併成一段（中間出現非 buy_now 即結束）。
    每段建議期：開始後 window_days 天內有買進 → 已執行；沒有 → 未執行。
    每筆買進：買進日前 window_days 天內（含當天）沒有任何 buy_now 快照 → 規則外買進。
    purchases = [(date, pct, note)]"""
    episodes, cur = [], None
    for r in rows:
        if r["buy_now"]:
            if cur is None:
                cur = {"start": r["first_seen"], "end": r["last_seen"], "ids": [r["id"]],
                       "advice": r["advice"], "buy_pct": r["buy_pct"], "target": r["target_pct"]}
            else:
                cur["end"], cur["ids"] = r["last_seen"], cur["ids"] + [r["id"]]
        elif cur is not None:
            episodes.append(cur)
            cur = None
    if cur is not None:
        episodes.append(cur)
    today = date.today()
    for e in episodes:
        s = _d(e["start"])
        hit = [p for p in purchases if s <= p[0] <= s + timedelta(days=window_days)]
        if hit:
            e["result"], e["bought"] = "已執行", "、".join("%s %.1f%%" % (p[0], p[1]) for p in hit)
        elif (today - s).days <= window_days:
            e["result"], e["bought"] = "進行中", ""
        else:
            e["result"], e["bought"] = "未執行", ""
    buy_days = [_d(r["first_seen"]) for r in rows if r["buy_now"]] + [_d(r["last_seen"]) for r in rows if r["buy_now"]]
    first_log = _d(rows[0]["first_seen"]) if rows else None
    outside = []
    for p in purchases:
        if first_log is None or p[0] < first_log:
            continue   # 日誌開始前的買進無從比對
        if not any(p[0] - timedelta(days=window_days) <= d <= p[0] for d in buy_days):
            outside.append({"date": p[0].isoformat(), "pct": p[1], "note": p[2]})
    return episodes, outside
