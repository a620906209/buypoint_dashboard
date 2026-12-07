#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
berkshire.py - 巴菲特（Berkshire Hathaway, CIK 0001067983）動向追蹤（只用 Python 標準庫）

資料全部來自 SEC EDGAR 公開申報：
  1. 13F-HR：每季持股（季末後 45 天內申報）。比較最近兩季：新建倉 / 出清 / 加碼 / 減碼；
     13F-HR/A 依修正類型處理：RESTATEMENT 取代原申報、NEW HOLDINGS 補入（常見於先前申請保密的持股）。
  2. Form 4：交易後 2 個營業日內申報。分成「Berkshire 買賣他公司」（持股 > 10% 的公司，如西方石油）
     與「BRK 內部人交易」（董事買賣或贈與 BRK 股票）；巴菲特本人 / 遺產 / 相關信託另列「巴菲特 / 遺產」
     （巴菲特 2026-12-01 逝世，之後的遺產處理會以 Form 4、13D/A 申報）。
  3. Schedule 13D / 13G：持有他公司 >= 5% 的申報與修正（欄位為盡力解析，一律附原文連結）。
  4. 現金與庫藏股：XBRL companyfacts。現金用合併現金流量表的期末現金；短期國庫券的標籤不固定，
     依名稱自動辨識並顯示採用的標籤；庫藏股為「年初至今」累計值，換算成單季。

SEC 規定：請求需帶 User-Agent（名稱 + email），且每秒不超過 10 次。email 設定在專案根目錄的 .env（範例：.env.example）。
方法論輔助，非投資建議。
"""
import gzip
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

CIK = 1067983
BUFFETT_CIK = 315090
BRK_OWNER_CIKS = {CIK, BUFFETT_CIK}
ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
DEFAULT_USER_AGENT = "buypoint-dashboard personal-use your-email@example.com"


def _load_env(path=None):
    """讀專案根目錄的 .env（KEY=VALUE，# 為註解）。只用標準庫；環境變數優先於 .env。"""
    path = path or ENV_PATH
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


# SEC 規定請求要帶 User-Agent（名稱 + email）。email 放在 .env（不進版控），範例見 .env.example
def reload_user_agent():
    """重新讀 .env（初始設定頁儲存 email 後呼叫，不必重開程式）。"""
    global SEC_USER_AGENT
    SEC_USER_AGENT = os.environ.get("SEC_USER_AGENT") or _load_env().get("SEC_USER_AGENT") or DEFAULT_USER_AGENT
    return SEC_USER_AGENT


SEC_USER_AGENT = reload_user_agent()
TIMEOUT = 30
MIN_INTERVAL = 0.15          # 秒；SEC 上限每秒 10 次
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "sec_cache")

# 經營權交接與重要事件（圖表畫垂直線標記；解讀 13F 趨勢時要分辨新舊經營團隊）
BRK_EVENTS = [
    ("2026-01-01", "Abel 接任執行長"),
    ("2026-09-18", "巴菲特卸任董事長（Howard Buffett 接任）"),
    ("2026-12-01", "巴菲特逝世"),
]
BUFFETT_DEATH = "2026-12-01"
ESTATE_KIND = "巴菲特 / 遺產"


def is_buffett_party(cik, name):
    """申報人是巴菲特本人、其遺產或相關信託（遺產可能用新的 CIK 申報，所以也比對名稱）。"""
    n = (name or "").upper()
    return cik == BUFFETT_CIK or ("BUFFETT" in n and any(k in n for k in ("WARREN", "ESTATE", "TRUST")))


FORM4_CODES = {"P": "公開市場買進", "S": "公開市場賣出", "G": "贈與", "A": "授予", "M": "行使衍生權利",
               "F": "扣繳稅款", "C": "轉換", "J": "其他", "D": "售回發行人", "X": "行使選擇權"}

_MEM = {}
_last = [0.0]


# ---------------------------------------------------------------- HTTP
def get(url):
    """抓 SEC 資料。/Archives/ 下的申報文件不會變動，存一份到 data/sec_cache/ 避免重抓。"""
    if url in _MEM:
        return _MEM[url]
    disk = None
    if "/Archives/" in url:
        disk = os.path.join(CACHE_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", url.split("/Archives/", 1)[1]))
        if os.path.exists(disk):
            with open(disk, "rb") as f:
                _MEM[url] = f.read()
            return _MEM[url]
    wait = MIN_INTERVAL - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": SEC_USER_AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    _last[0] = time.time()
    _MEM[url] = data
    if disk:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(disk, "wb") as f:
                f.write(data)
        except OSError:
            pass
    return data


def get_json(url):
    return json.loads(get(url).decode("utf-8"))


def clear_memory_cache():
    _MEM.clear()


def acc_dir(acc):
    return "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (CIK, acc.replace("-", ""))


def index_url(acc):
    return acc_dir(acc) + "%s-index.html" % acc


def list_files(acc):
    js = get_json(acc_dir(acc) + "index.json")
    return [it["name"] for it in js["directory"]["item"]]


def local(tag):
    return tag.rsplit("}", 1)[-1]


def xml_root(data):
    return ET.fromstring(data)


def find_text(el, *names):
    """在 el 底下找第一個 local name（不分大小寫）符合 names 的元素；若它有 <value> 子元素則取其文字。"""
    want = {n.lower() for n in names}
    for x in el.iter():
        if local(x.tag).lower() in want:
            for c in x:
                if local(c.tag) == "value":
                    return (c.text or "").strip()
            return (x.text or "").strip()
    return ""


def to_num(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 申報清單
def filings(min_13f=0):
    """回傳 [{form, filed, report, acc, doc}]（由新到舊）。13F 期數不足 min_13f 時往下載入舊的分頁。"""
    js = get_json("https://data.sec.gov/submissions/CIK%010d.json" % CIK)

    def rows(block):
        n = len(block["accessionNumber"])
        docs = block.get("primaryDocument") or [""] * n
        return [{"form": block["form"][i], "filed": block["filingDate"][i],
                 "report": (block.get("reportDate") or [""] * n)[i] or "",
                 "acc": block["accessionNumber"][i], "doc": docs[i] or ""} for i in range(n)]

    out = rows(js["filings"]["recent"])
    for f in js["filings"].get("files", []):
        if len({r["report"] for r in out if r["form"] == "13F-HR"}) >= min_13f:
            break
        out += rows(get_json("https://data.sec.gov/submissions/" + f["name"]))
    out.sort(key=lambda r: (r["filed"], r["acc"]), reverse=True)
    return out


# ---------------------------------------------------------------- 13F
def parse_info_table(data, dollars=True):
    """回傳 {(cusip, putCall): {name, cls, cusip, put_call, shares, value}}（同一檔跨經理人的多列加總；value 單位：美元）。"""
    out = {}
    for it in xml_root(data).iter():
        if local(it.tag) != "infoTable":
            continue
        cusip = find_text(it, "cusip").upper()
        pc = find_text(it, "putCall").upper()
        sh = to_num(find_text(it, "sshPrnamt")) or 0.0
        val = (to_num(find_text(it, "value")) or 0.0) * (1 if dollars else 1000)
        k = (cusip, pc)
        if k not in out:
            out[k] = {"name": find_text(it, "nameOfIssuer"), "cls": find_text(it, "titleOfClass"),
                      "cusip": cusip, "put_call": pc, "shares": 0.0, "value": 0.0}
        out[k]["shares"] += sh
        out[k]["value"] += val
    return out


def _info_table_file(acc):
    xs = [n for n in list_files(acc) if n.lower().endswith(".xml") and n.lower() != "primary_doc.xml"]
    if not xs:
        raise ValueError("%s 找不到持股明細 XML" % acc)
    return acc_dir(acc) + xs[0]


def _amendment_type(acc):
    try:
        return find_text(xml_root(get(acc_dir(acc) + "primary_doc.xml")), "amendmentType").upper()
    except Exception:  # noqa: BLE001
        return ""


def holdings_13f(n_quarters=8, fl=None):
    """回傳 [{period, filed, acc, rows: {key: row}, total, amendments: [(acc, type, filed)]}]（由新到舊）。"""
    fl = fl or filings(min_13f=n_quarters + 1)
    by_period = {}
    for r in fl:
        if r["form"] in ("13F-HR", "13F-HR/A") and r["report"]:
            by_period.setdefault(r["report"], []).append(r)
    out = []
    for period in sorted(by_period, reverse=True)[:n_quarters]:
        items = sorted(by_period[period], key=lambda r: (r["filed"], r["acc"]))
        base = [r for r in items if r["form"] == "13F-HR"]
        if not base:
            continue
        base = base[-1]
        dollars = base["filed"] >= "2023-01-03"   # 2023 年起 13F 的 value 改以美元申報（之前為千美元）
        rows = parse_info_table(get(_info_table_file(base["acc"])), dollars)
        amends = []
        for a in items:
            if a["form"] != "13F-HR/A" or (a["filed"], a["acc"]) < (base["filed"], base["acc"]):
                continue
            t = _amendment_type(a["acc"])
            amends.append((a["acc"], t or "未知", a["filed"]))
            try:
                extra = parse_info_table(get(_info_table_file(a["acc"])), a["filed"] >= "2023-01-03")
            except Exception:  # noqa: BLE001
                continue
            if "RESTATEMENT" in t:
                rows = extra
            elif "NEW" in t:
                for k, x in extra.items():
                    if k in rows:
                        rows[k]["shares"] += x["shares"]
                        rows[k]["value"] += x["value"]
                    else:
                        rows[k] = x
        out.append({"period": period, "filed": base["filed"], "acc": base["acc"], "rows": rows,
                    "total": sum(x["value"] for x in rows.values()), "amendments": amends})
    return out


def diff_13f(cur, prev):
    """比較兩季。回傳 rows（依估計交易金額排序；不變者排最後、依權重）。"""
    keys = set(cur["rows"]) | set(prev["rows"])
    out = []
    for k in keys:
        a, b = prev["rows"].get(k), cur["rows"].get(k)
        s0, s1 = (a["shares"] if a else 0.0), (b["shares"] if b else 0.0)
        v0, v1 = (a["value"] if a else 0.0), (b["value"] if b else 0.0)
        x = b or a
        if s0 == 0 and s1 > 0:
            status = "新建倉"
        elif s1 == 0 and s0 > 0:
            status = "出清"
        elif s1 > s0:
            status = "加碼"
        elif s1 < s0:
            status = "減碼"
        else:
            status = "不變"
        px = (v1 / s1) if s1 else ((v0 / s0) if s0 else 0.0)
        out.append({"name": x["name"], "cls": x["cls"], "cusip": x["cusip"], "put_call": x["put_call"],
                    "status": status, "shares_prev": s0, "shares": s1,
                    "chg_pct": ((s1 / s0 - 1) * 100.0) if s0 and s1 else None,
                    "value": v1, "weight": (v1 / cur["total"] * 100.0) if cur["total"] else 0.0,
                    "weight_prev": (v0 / prev["total"] * 100.0) if prev["total"] else 0.0,
                    "est_trade": (s1 - s0) * px})
    moved = sorted([r for r in out if r["status"] != "不變"], key=lambda r: -abs(r["est_trade"]))
    same = sorted([r for r in out if r["status"] == "不變"], key=lambda r: -r["weight"])
    return moved + same


def summary_13f(qs):
    """每季概況：市值、檔數、前 10 大集中度。"""
    out = []
    for q in qs:
        vals = sorted((x["value"] for x in q["rows"].values()), reverse=True)
        out.append({"period": q["period"], "filed": q["filed"], "total": q["total"], "count": len(vals),
                    "top10": (sum(vals[:10]) / q["total"] * 100.0) if q["total"] else 0.0,
                    "amendments": len(q["amendments"])})
    return out


def weight_history(qs, top=15):
    """目前前 top 大持股（依名稱合併 A/B 股與 put/call 以外的同名列）在各季的權重 %。"""
    def by_name(q):
        d = {}
        for x in q["rows"].values():
            if x["put_call"]:
                continue
            d[x["name"]] = d.get(x["name"], 0.0) + x["value"]
        return {k: v / q["total"] * 100.0 for k, v in d.items()} if q["total"] else {}
    ws = [by_name(q) for q in qs]
    names = sorted(ws[0], key=lambda n: -ws[0][n])[:top] if ws else []
    return [q["period"] for q in qs], [(n, [w.get(n, 0.0) for w in ws]) for n in names]


# ---------------------------------------------------------------- Form 4
def _form4_xml_url(r):
    doc = r["doc"]
    if doc.lower().endswith(".xml"):
        return acc_dir(r["acc"]) + doc.split("/")[-1]   # 去掉 xslF345X0x/ 這層（那是轉成網頁的版本）
    xs = [n for n in list_files(r["acc"]) if n.lower().endswith(".xml")]
    if not xs:
        raise ValueError("找不到 XML")
    return acc_dir(r["acc"]) + xs[0]


def parse_form4(data):
    root = xml_root(data)
    issuer = next((x for x in root.iter() if local(x.tag) == "issuer"), root)
    owners = []
    for ro in root.iter():
        if local(ro.tag) == "reportingOwner":
            cik = find_text(ro, "rptOwnerCik")
            owners.append((int(cik) if cik.isdigit() else None, find_text(ro, "rptOwnerName")))
    tx = []
    for t in root.iter():
        if local(t.tag) != "nonDerivativeTransaction":
            continue
        tx.append({"date": find_text(t, "transactionDate"), "code": find_text(t, "transactionCode"),
                   "shares": to_num(find_text(t, "transactionShares")),
                   "price": to_num(find_text(t, "transactionPricePerShare")),
                   "ad": find_text(t, "transactionAcquiredDisposedCode"),
                   "after": to_num(find_text(t, "sharesOwnedFollowingTransaction")),
                   "security": find_text(t, "securityTitle")})
    icik = find_text(issuer, "issuerCik")
    return {"issuer": find_text(issuer, "issuerName"), "symbol": find_text(issuer, "issuerTradingSymbol"),
            "issuer_cik": int(icik) if icik.isdigit() else None, "owners": owners, "tx": tx}


def form4_transactions(days=180, limit=60, fl=None):
    """近 days 天、最多 limit 份 Form 4。回傳 (rows, errors)。"""
    fl = fl or filings()
    since = (date.today() - timedelta(days=days)).isoformat()
    picks = [r for r in fl if r["form"] in ("4", "4/A") and r["filed"] >= since][:limit]
    rows, errs = [], []
    for r in picks:
        try:
            f = parse_form4(get(_form4_xml_url(r)))
        except Exception as e:  # noqa: BLE001
            errs.append("%s：%s: %s" % (r["acc"], type(e).__name__, e))
            continue
        brk_issuer = f["issuer_cik"] == CIK
        if brk_issuer and any(is_buffett_party(c, n) for c, n in f["owners"]):
            kind = ESTATE_KIND   # 巴菲特本人 / 遺產 / 相關信託的 BRK 股票異動
        else:
            kind = "BRK 內部人" if brk_issuer else "Berkshire 買賣"
        owner = "、".join(n for _, n in f["owners"]) or "—"
        if not f["tx"]:
            rows.append({"filed": r["filed"], "date": r["report"], "kind": kind, "issuer": f["issuer"],
                         "symbol": f["symbol"], "owner": owner, "action": "僅衍生性商品或無交易", "ad": "",
                         "shares": None, "price": None, "amount": None, "after": None,
                         "link": index_url(r["acc"])})
        for t in f["tx"]:
            amt = t["shares"] * t["price"] if t["shares"] and t["price"] else None
            rows.append({"filed": r["filed"], "date": t["date"], "kind": kind, "issuer": f["issuer"],
                         "symbol": f["symbol"], "owner": owner,
                         "action": "%s %s" % (t["code"], FORM4_CODES.get(t["code"], "")),
                         "ad": {"A": "取得", "D": "處分"}.get(t["ad"], t["ad"]),
                         "shares": t["shares"], "price": t["price"], "amount": amt, "after": t["after"],
                         "link": index_url(r["acc"])})
    return rows, errs


# ---------------------------------------------------------------- 13D / 13G
SCHEDULE_FORMS = ("SC 13D", "SC 13D/A", "SC 13G", "SC 13G/A",
                  "SCHEDULE 13D", "SCHEDULE 13D/A", "SCHEDULE 13G", "SCHEDULE 13G/A")


def schedules(days=365, limit=40, fl=None):
    """13D/13G 申報。新制（2024-12 起）為結構化 XML，盡力解析發行公司、申報人與持股比例；舊制只列連結。"""
    fl = fl or filings()
    since = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for r in [x for x in fl if x["form"] in SCHEDULE_FORMS and x["filed"] >= since][:limit]:
        row = {"filed": r["filed"], "form": r["form"], "issuer": "", "reporter": "", "pct": None,
               "amount": None, "event": "", "kind": "", "link": index_url(r["acc"])}
        if r["form"].startswith("SCHEDULE") and r["doc"].lower().endswith(".xml"):
            try:
                root = xml_root(get(acc_dir(r["acc"]) + r["doc"].split("/")[-1]))
                row["issuer"] = find_text(root, "issuerName", "nameOfIssuer")
                row["reporter"] = find_text(root, "reportingPersonName", "nameOfReportingPerson")
                row["pct"] = to_num(find_text(root, "percentOfClass", "classPercent", "percentOfClassRepresented"))
                row["amount"] = to_num(find_text(root, "aggregateAmountOwned", "aggregateAmountBeneficiallyOwned",
                                                 "reportingPersonBeneficiallyOwnedAggregateNumberOfShares"))
                row["event"] = find_text(root, "dateOfEvent", "eventDateRequiresFilingThisStatement")
            except Exception:  # noqa: BLE001
                pass
        if row["issuer"]:
            if "BERKSHIRE HATHAWAY" in row["issuer"].upper():
                row["kind"] = ESTATE_KIND if is_buffett_party(None, row["reporter"]) else "BRK 本身"
            else:
                row["kind"] = "Berkshire 持有他公司"
        out.append(row)
    return out


# ---------------------------------------------------------------- 現金與庫藏股（XBRL）
CASH_TAGS = ("CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
             "CashAndCashEquivalentsAtCarryingValue", "Cash")
TBILL_PATTERN = re.compile(r"(?i)treasury.?bill|t.?bills|ShortTermInvestments")
BUYBACK_TAGS = ("PaymentsForRepurchaseOfCommonStock",)
EQUITY_BUY_TAGS = ("PaymentsToAcquireEquitySecuritiesFvNi", "PaymentsToAcquireAvailableForSaleSecuritiesEquity",
                   "PaymentsToAcquireMarketableSecurities")
EQUITY_SELL_TAGS = ("ProceedsFromSaleOfEquitySecuritiesFvNi", "ProceedsFromSaleOfAvailableForSaleSecuritiesEquity",
                    "ProceedsFromSaleAndMaturityOfMarketableSecurities")


def _usd(facts, ns, tag):
    return ((facts.get(ns) or {}).get(tag) or {}).get("units", {}).get("USD", [])


def _instants(entries):
    """期末值：同一 end 取最晚申報的那筆（後來的申報可能重編）。"""
    best = {}
    for e in entries:
        if "start" in e or e.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
            continue
        if e["end"] not in best or e["filed"] > best[e["end"]]["filed"]:
            best[e["end"]] = e
    return sorted(((k, v["val"]) for k, v in best.items()))


def _quarterly_from_ytd(entries):
    """年初至今累計 → 單季。回傳 [(季末, 單季值, 年初至今)]。"""
    best = {}
    for e in entries:
        if "start" not in e or e.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
            continue
        k = (e["start"], e["end"])
        if k not in best or e["filed"] > best[k]["filed"]:
            best[k] = e
    by_start = {}
    for (s, e), v in best.items():
        days = (datetime.strptime(e, "%Y-%m-%d") - datetime.strptime(s, "%Y-%m-%d")).days
        if s.endswith("-01-01") and days > 80:      # 只取年初起算的累計值
            by_start.setdefault(s, []).append((e, v["val"]))
    out = []
    for s, lst in by_start.items():
        lst.sort()
        prev = 0.0
        for e, ytd in lst:
            out.append((e, ytd - prev, ytd))
            prev = ytd
    return sorted(out)


# ---- XBRL instance（含部門維度的數字）
# companyfacts API 只收錄「沒有維度」的數字；Berkshire 的國庫券（brka:USTreasuryBills）與現金都按部門申報
# （保險及其他 / 鐵路、公用事業及能源），所以要直接解析每份 10-Q / 10-K 的 XBRL instance 檔。
INSTANCE_CONCEPTS = {
    "cash": re.compile(r"^CashAndCashEquivalentsAtCarryingValue$"),
    "tbill": re.compile(r"(?i)^(US|UnitedStates)?TreasuryBills$|^ShortTermInvestmentsInU\.?S\.?TreasuryBills"),
    "payable": re.compile(r"(?i)^PayableForPurchases?Of(US|UnitedStates)?TreasuryBills"),
}
INSTANCE_FILINGS = 8


def _instance_file(acc):
    names = list_files(acc)
    xs = [n for n in names if n.lower().endswith("_htm.xml")]
    if not xs:
        xs = [n for n in names if n.lower().endswith(".xml") and not n.lower().startswith(("filingsummary", "primary"))
              and not re.search(r"_(cal|def|lab|pre)\.xml$", n.lower())]
    return acc_dir(acc) + xs[0] if xs else None


def parse_instance(data):
    """回傳 {日期: {概念: (值, 採用的元素名稱)}}。同一日期：有「無維度」的值就用它；否則把各部門（單一維度成員）加總。"""
    root = xml_root(data)
    ctx = {}
    for c in root.iter():
        if local(c.tag) != "context":
            continue
        inst = next((x.text for x in c.iter() if local(x.tag) == "instant"), None)
        mem = [(x.get("dimension"), (x.text or "").strip()) for x in c.iter() if local(x.tag) == "explicitMember"]
        has_typed = any(local(x.tag) == "typedMember" for x in c.iter())
        if inst and not has_typed:
            ctx[c.get("id")] = (inst.strip(), tuple(mem))
    raw = {}   # (日期, 概念) -> {"plain": [(值, 元素)], "seg": {(維度, 成員): (值, 元素)}}
    for el in root.iter():
        cref = el.get("contextRef")
        if not cref or cref not in ctx:
            continue
        name = local(el.tag)
        concept = next((k for k, rx in INSTANCE_CONCEPTS.items() if rx.search(name)), None)
        if not concept:
            continue
        try:
            val = float((el.text or "").strip())
        except ValueError:
            continue
        d, mem = ctx[cref]
        slot = raw.setdefault((d, concept), {"plain": [], "seg": {}})
        if not mem:
            slot["plain"].append((val, name))
        elif len(mem) == 1:
            slot["seg"][mem[0]] = (val, name)
    out = {}
    for (d, concept), slot in raw.items():
        if slot["plain"]:
            v, n = slot["plain"][0]
        elif slot["seg"]:
            # 只加總同一個維度底下的成員（部門），避免跨維度重複計算
            dims = {}
            for (dim, _), (v, n) in slot["seg"].items():
                dims.setdefault(dim, []).append((v, n))
            members = {}
            for (dim, mem) in slot["seg"]:
                members.setdefault(dim, []).append(mem)
            seg_dims = {k: v for k, v in dims.items()
                        if any(re.search(r"(?i)InsuranceAndOther|Railroad", m) for m in members.get(k, []))}
            seg_dims = seg_dims or {k: v for k, v in dims.items()
                                    if re.search(r"(?i)segment|consolidationitem|businessgroup|productorservice", k or "")}
            dim, items = max((seg_dims or dims).items(), key=lambda kv: len(kv[1]))
            v, n = sum(x for x, _ in items), items[0][1] + "（%d 個部門加總）" % len(items)
        else:
            continue
        out.setdefault(d, {})[concept] = (v, n)
    return out


def instance_series(fl, n=INSTANCE_FILINGS):
    """最近 n 份 10-Q / 10-K 的現金、國庫券、未交割國庫券應付款。回傳 ({日期: {概念: 值}}, {概念: 元素名}, 錯誤)。"""
    picks = [r for r in fl if r["form"] in ("10-Q", "10-K", "10-Q/A", "10-K/A")][:n]
    out, names, errs = {}, {}, []
    for r in reversed(picks):   # 由舊到新，新的申報覆蓋舊的（可能重編）
        try:
            url = _instance_file(r["acc"])
            if not url:
                errs.append("%s 找不到 XBRL instance 檔" % r["acc"])
                continue
            for d, vals in parse_instance(get(url)).items():
                for k, (v, nm) in vals.items():
                    out.setdefault(d, {})[k] = v
                    names[k] = nm
        except Exception as e:  # noqa: BLE001
            errs.append("%s：%s: %s" % (r["acc"], type(e).__name__, e))
    return out, names, errs


def cash_and_buybacks(since="2018-01-01", fl=None):
    facts = get_json("https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json" % CIK)["facts"]
    notes = []
    # 現金：取最新資料的標籤
    cash_tag, cash = None, []
    for t in CASH_TAGS:
        s = _instants(_usd(facts, "us-gaap", t))
        if s and (not cash or s[-1][0] > cash[-1][0]):
            cash_tag, cash = t, s
    # 短期國庫券：依名稱辨識，取最近有資料、數值最大的標籤
    cands = []
    for ns, tags in facts.items():
        for t in tags:
            if TBILL_PATTERN.search(t):
                s = _instants(_usd(facts, ns, t))
                if s and s[-1][0] >= since:
                    cands.append((s[-1][0], s[-1][1], ns, t, s))
    cands.sort(reverse=True)
    tbill_tag, tbill = (None, [])
    if cands:
        _, _, ns, t, s = cands[0]
        tbill_tag, tbill = "%s:%s" % (ns, t), s
        if len(cands) > 1:
            notes.append("其他符合「國庫券」名稱的標籤：%s" % "、".join("%s:%s" % (c[2], c[3]) for c in cands[1:6]))
    else:
        notes.append("找不到短期國庫券的 XBRL 標籤，只顯示現金。")
    buy_tag, buy = None, []
    for t in BUYBACK_TAGS:
        q = _quarterly_from_ytd(_usd(facts, "us-gaap", t))
        if q:
            buy_tag, buy = t, q
            break
    # 現金流量表：股票買進 / 賣出（含非美股，比 13F 估算準）
    def first_quarterly(tags):
        for t in tags:
            q = _quarterly_from_ytd(_usd(facts, "us-gaap", t))
            if q:
                return t, {e: qv for e, qv, _ in q}
        return None, {}
    eq_buy_tag, eq_buy = first_quarterly(EQUITY_BUY_TAGS)
    eq_sell_tag, eq_sell = first_quarterly(EQUITY_SELL_TAGS)
    tb = dict(tbill)
    cashd = dict(cash)
    # XBRL instance：含部門維度的現金與國庫券（companyfacts 沒有），優先採用
    inst, inst_names, inst_errs = ({}, {}, [])
    if fl:
        inst, inst_names, inst_errs = instance_series(fl)
        notes += ["XBRL instance：%s" % e for e in inst_errs[:3]]
    for d, vals in inst.items():
        if "cash" in vals:
            cashd[d] = vals["cash"]
        if "tbill" in vals:
            tb[d] = vals["tbill"]
    if inst_names.get("tbill"):
        notes = [n for n in notes if not n.startswith("找不到短期國庫券")]
    pay = {d: vals["payable"] for d, vals in inst.items() if "payable" in vals}
    rows = []
    for e in sorted(set(cashd) | set(tb)):
        if e < since or e not in cashd:
            continue
        v = cashd[e]
        rows.append({"end": e, "cash": v, "tbill": tb.get(e), "total": v + tb[e] if e in tb else None,
                     "payable": pay.get(e)})
    tags = {"cash": ("%s（instance）" % inst_names["cash"]) if inst_names.get("cash")
            else ("us-gaap:%s" % cash_tag if cash_tag else None),
            "tbill": ("%s（instance）" % inst_names["tbill"]) if inst_names.get("tbill") else tbill_tag,
            "payable": inst_names.get("payable"),
            "buyback": "us-gaap:%s" % buy_tag if buy_tag else None}
    # 庫藏股：以現金表的季度為準補齊；沒有這個元素的季度補 0 並標示「未揭露」
    # （Berkshire 沒有買回的季度，XBRL 常常整個不放這個元素，例如 2025 年）
    bmap = {e: (qv, ytd) for e, qv, ytd in buy}
    if buy:
        first = min(bmap)
        qends = sorted(set(r["end"] for r in rows if r["end"] >= first) | set(bmap))
        buy = [(e, bmap[e][0], bmap[e][1], "") if e in bmap else (e, 0.0, None, "未揭露") for e in qends]
    else:
        buy = []
    trades = [{"end": e, "buy": eq_buy.get(e), "sell": eq_sell.get(e),
               "net": (eq_buy[e] - eq_sell[e]) if e in eq_buy and e in eq_sell else None}
              for e in sorted(set(eq_buy) | set(eq_sell)) if e >= since]
    if rows and rows[-1]["tbill"] is None:
        notes.insert(0, "⚠️ 最新一季（%s）沒有取得短期國庫券，合計只含現金，會嚴重低估。" % rows[-1]["end"])
    tags["equity_buy"] = "us-gaap:%s" % eq_buy_tag if eq_buy_tag else None
    tags["equity_sell"] = "us-gaap:%s" % eq_sell_tag if eq_sell_tag else None
    return {"rows": rows, "buybacks": [b for b in buy if b[0] >= since], "trades": trades, "tags": tags, "notes": notes}


if __name__ == "__main__":
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fl = filings(min_13f=3)
    qs = holdings_13f(2, fl)
    print("13F %s（申報 %s）總市值 %.1f 億美元，%d 檔" % (qs[0]["period"], qs[0]["filed"], qs[0]["total"] / 1e8,
                                                    len(qs[0]["rows"])))
    for r in diff_13f(qs[0], qs[1])[:15]:
        print("  %-4s %-30s %+.1f 億美元  權重 %.1f%%" % (r["status"], r["name"][:30], r["est_trade"] / 1e8, r["weight"]))
