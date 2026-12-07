"""測試用的假網路層：不連網，依網址回傳合成資料。

FakeWeb 取代 market_signals.http_get（Yahoo、FRED、Cboe、證交所、Google 新聞）；
FakeSEC 取代 berkshire.get（SEC EDGAR）。兩者都會記錄請求，方便驗證快取有沒有生效。
"""
import json
import math
import random
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse


def weekdays(start, end):
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def walk(days, start_px, sd, seed, crash_days=0, crash=0.0):
    """幾何隨機漫步；最後 crash_days 天每天額外下跌 crash（對數報酬）。"""
    rnd = random.Random(seed)
    px, out = start_px, []
    n = len(days)
    for i, d in enumerate(days):
        r = rnd.gauss(0.0003, sd)
        if i >= n - crash_days:
            r += crash
        px *= math.exp(r)
        out.append([d, px, px])
    return out


def _ts(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def rss(titles):
    from email.utils import format_datetime
    now = datetime.now(timezone.utc)
    items = "".join("<item><title>%s - 媒體%d</title><link>https://example.com/%d</link><source>媒體%d</source>"
                    "<pubDate>%s</pubDate></item>" % (t, i, i, i, format_datetime(now - timedelta(hours=i)))
                    for i, t in enumerate(titles))
    return "<rss><channel>%s</channel></rss>" % items


class FakeWeb:
    """合成市場：資料到 end（預設今天）為止。0050 最後 crash_days 天急跌，VIX、HY OAS 同步上升。"""

    def __init__(self, end=None, crash_days=25, crash=-0.012, seed=7):
        self.end = end or date.today()
        tw = weekdays(date(1997, 1, 2), self.end)
        us = weekdays(date(1990, 1, 2), self.end - timedelta(days=1))   # 美股比台股晚一天收盤
        self.yahoo = {
            "^TWII": walk(tw, 8000, 0.012, seed, crash_days, crash),
            "^GSPC": walk(us, 350, 0.010, seed + 1),
            "^SOX": walk(us, 200, 0.018, seed + 2),
            "TSM": walk([d for d in us if d >= date(1997, 10, 9)], 20, 0.02, seed + 3),
            "2330.TW": walk(tw, 100, 0.02, seed + 4),
            "TWD=X": [[d, 30 + 3 * math.sin(i / 400), 30 + 3 * math.sin(i / 400)] for i, d in enumerate(tw)],
            "^SKEW": [[d, 130 + 10 * math.sin(i / 50), 130 + 10 * math.sin(i / 50)] for i, d in enumerate(us)],
        }
        twii = {d: c for d, c, _ in self.yahoo["^TWII"]}
        # 0050：2003 起，價格跟著加權指數；還原股價每年配息一次（越早的還原係數越低）
        self.yahoo["0050.TW"] = [[d, twii[d] / 400, twii[d] / 400 * (0.97 ** (self.end.year - d.year))]
                                 for d in tw if d >= date(2003, 6, 30)]
        vix = []
        for i, d in enumerate(us):
            v = 15 + 8 * max(0.0, math.sin(i / 300.0))
            if i >= len(us) - 10:
                v += 15   # 最近急升
            vix.append([d, v, v])
        self.yahoo["^VIX"] = vix
        self.fred = {"BAMLH0A0HYM2": [(d, 3.2 + 1.2 * max(0.0, math.sin(i / 500.0)))
                                      for i, d in enumerate(weekdays(date(2023, 11, 1), self.end - timedelta(days=1)))]}
        self.provisional = False      # True：Yahoo 回報「盤中」（最後一筆為暫值）
        self.calls = []

    # ---------------------------------------------------------------- 分派
    def __call__(self, url):
        u = urlparse(url)
        q = parse_qs(u.query)
        self.calls.append((u.netloc, u.path, u.query))
        if "finance.yahoo.com" in u.netloc:
            sym = unquote(u.path.rsplit("/", 1)[1])
            if q.get("range") == ["1d"]:
                return self._intraday(sym)
            return self._chart(sym, int(q.get("period1", ["0"])[0]))
        if "fred.stlouisfed.org" in u.netloc:
            sid, cosd = q["id"][0], date.fromisoformat(q["cosd"][0])
            return "DATE,%s\n" % sid + "".join("%s,%s\n" % (d, v) for d, v in self.fred.get(sid, []) if d >= cosd)
        if "cboe.com" in u.netloc:
            return ("<p>TOTAL PUT/CALL RATIO</p><p>0.95</p><p>INDEX PUT/CALL RATIO 1.10</p>"
                    "<p>EQUITY PUT/CALL RATIO 0.70</p>")
        if "twse.com.tw" in u.netloc and "MI_MARGN" in u.path:
            return json.dumps({"stat": "OK", "tables": [{"data": [["融資金額(仟元)", "1", "2", "510000000", "508000000"]]}]})
        if "twse.com.tw" in u.netloc and "BFI82U" in u.path:
            return json.dumps({"stat": "OK", "data": [["投信", "1", "1", "5,000"],
                                                      ["外資及陸資(不含外資自營商)", "1", "1", "-9,000,000,000"],
                                                      ["外資自營商", "1", "1", "-1,000,000,000"],
                                                      ["合計", "1", "1", "99"]]})
        if "news.google.com" in u.netloc:
            return rss(["Berkshire trims Apple, adds Chubb", "Greg Abel outlines Berkshire plans"])
        raise RuntimeError("FakeWeb 沒有處理這個網址：%s" % url)

    def count(self, host_part, path_part=""):
        return sum(1 for n, p, _ in self.calls if host_part in n and path_part in p)

    def reset_calls(self):
        del self.calls[:]

    # ---------------------------------------------------------------- Yahoo
    def _chart(self, sym, period1):
        p1 = datetime.fromtimestamp(period1, tz=timezone.utc).date() if period1 > 0 else date(1900, 1, 1)
        rows = [r for r in self.yahoo[sym] if r[0] >= p1]
        ts = [_ts(d) for d, _, _ in rows]
        reg = {}
        if self.provisional and rows:
            reg = {"start": ts[-1], "end": int(datetime.now(timezone.utc).timestamp()) + 3600}
        return json.dumps({"chart": {"result": [{
            "meta": {"gmtoffset": 0, "currentTradingPeriod": {"regular": reg}},
            "timestamp": ts,
            "indicators": {"quote": [{"close": [c for _, c, _ in rows]}],
                           "adjclose": [{"adjclose": [a for _, _, a in rows]}]},
            "events": {}}]}})

    def _intraday(self, sym):
        prev = self.yahoo[sym][-2][1]
        day = self.yahoo[sym][-1][0]
        start = datetime(day.year, day.month, day.day, 1, 0, tzinfo=timezone.utc)   # 台北 09:00
        ts = [int((start + timedelta(minutes=5 * i)).timestamp()) for i in range(40)]
        px = [prev * (1 - 0.0008 * i) for i in range(40)]
        return json.dumps({"chart": {"result": [{
            "meta": {"gmtoffset": 28800, "chartPreviousClose": prev, "regularMarketPrice": px[-1],
                     "regularMarketTime": ts[-1], "currentTradingPeriod": {"regular": {"start": ts[0], "end": ts[0] + 16200}}},
            "timestamp": ts, "indicators": {"quote": [{"close": px, "volume": [1000 * (i + 1) for i in range(40)]}]}}]}})

    # ---------------------------------------------------------------- 修改情境
    def add_day(self, factor=1.01):
        """所有日資料往後多一天（模擬隔天）。"""
        for rows in self.yahoo.values():
            d = rows[-1][0] + timedelta(days=1)
            rows.append([d, rows[-1][1] * factor, rows[-1][2] * factor])

    def dividend(self, sym="0050.TW", factor=0.97):
        """配息：還原股價整段乘上係數（收盤價不變）。"""
        for r in self.yahoo[sym]:
            r[2] *= factor


# ---------------------------------------------------------------- SEC
NS13F = 'xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable"'


def info_row(name, cusip, shares, value, put_call="", mgr="4"):
    pc = "<putCall>%s</putCall>" % put_call if put_call else ""
    return ("<infoTable><nameOfIssuer>%s</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>%s</cusip>"
            "<value>%d</value><shrsOrPrnAmt><sshPrnamt>%d</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>%s"
            "<investmentDiscretion>DFND</investmentDiscretion><otherManager>%s</otherManager></infoTable>"
            % (name, cusip, value, shares, pc, mgr))


def info_table(*rows):
    return ("<informationTable %s>%s</informationTable>" % (NS13F, "".join(rows))).encode()


def form4_xml(issuer_cik, issuer, symbol, owners, tx_date, code, shares, price, ad, after):
    own = "".join("<reportingOwner><reportingOwnerId><rptOwnerCik>%s</rptOwnerCik><rptOwnerName>%s</rptOwnerName>"
                  "</reportingOwnerId></reportingOwner>" % o for o in owners)
    return ("<ownershipDocument><issuer><issuerCik>%s</issuerCik><issuerName>%s</issuerName>"
            "<issuerTradingSymbol>%s</issuerTradingSymbol></issuer>%s<nonDerivativeTable><nonDerivativeTransaction>"
            "<securityTitle><value>Common</value></securityTitle><transactionDate><value>%s</value></transactionDate>"
            "<transactionCoding><transactionCode>%s</transactionCode></transactionCoding><transactionAmounts>"
            "<transactionShares><value>%s</value></transactionShares><transactionPricePerShare><value>%s</value>"
            "</transactionPricePerShare><transactionAcquiredDisposedCode><value>%s</value></transactionAcquiredDisposedCode>"
            "</transactionAmounts><postTransactionAmounts><sharesOwnedFollowingTransaction><value>%s</value>"
            "</sharesOwnedFollowingTransaction></postTransactionAmounts></nonDerivativeTransaction></nonDerivativeTable>"
            "</ownershipDocument>" % (issuer_cik, issuer, symbol, own, tx_date, code, shares, price, ad, after)).encode()


def instance_xml(d, cash_ins, cash_rue, tbill, payable):
    """XBRL instance：現金按兩個部門申報、國庫券只在保險部門、另有一個「公允價值等級」維度當干擾。"""
    def ctx(cid, mem=""):
        seg = "<xbrli:segment>%s</xbrli:segment>" % mem if mem else ""
        return ('<xbrli:context id="%s"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier>%s'
                '</xbrli:entity><xbrli:period><xbrli:instant>%s</xbrli:instant></xbrli:period></xbrli:context>'
                % (cid, seg, d))

    def m(dim, v):
        return '<xbrldi:explicitMember dimension="%s">%s</xbrldi:explicitMember>' % (dim, v)
    ax = "srt:ProductOrServiceAxis"
    fv = "us-gaap:FairValueByFairValueHierarchyLevelAxis"
    body = [ctx("c0"), ctx("ci", m(ax, "brka:InsuranceAndOtherMember")),
            ctx("cr", m(ax, "brka:RailroadUtilitiesAndEnergyMember")),
            ctx("f1", m(fv, "us-gaap:FairValueInputsLevel1Member")), ctx("f2", m(fv, "us-gaap:FairValueInputsLevel2Member")),
            ctx("f3", m(fv, "us-gaap:FairValueInputsLevel3Member"))]
    fact = '<us-gaap:CashAndCashEquivalentsAtCarryingValue contextRef="%s" unitRef="usd">%d</us-gaap:CashAndCashEquivalentsAtCarryingValue>'
    body += [fact % ("ci", cash_ins), fact % ("cr", cash_rue)] + [fact % (c, 999e9) for c in ("f1", "f2", "f3")]
    body.append('<brka:USTreasuryBills contextRef="ci" unitRef="usd">%d</brka:USTreasuryBills>' % tbill)
    body.append('<brka:PayableForPurchaseOfUSTreasuryBills contextRef="c0" unitRef="usd">%d</brka:PayableForPurchaseOfUSTreasuryBills>'
                % payable)
    return ('<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
            'xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:srt="http://fasb.org/srt/2025" '
            'xmlns:brka="http://www.berkshirehathaway.com/2026">%s</xbrli:xbrl>' % "".join(body)).encode()


class FakeSEC:
    """一組最小的 Berkshire 申報：3 季 13F（其中一季有 NEW HOLDINGS 修正）、Form 4（波克夏買賣、遺產、
    聯名、內部人）、13D/A、10-Q（含 XBRL instance）與 companyfacts。"""

    def __init__(self, bk, today=None):
        self.bk = bk
        self.today = today or date.today()
        self.files = {}
        self.calls = []
        t = self.today
        subs = []

        def add(form, filed, report, acc, doc):
            subs.append((form, filed.isoformat() if hasattr(filed, "isoformat") else filed, report, acc, doc))

        # Form 4：近期
        add("4", t - timedelta(days=2), (t - timedelta(days=3)).isoformat(), "0001-26-000020", "xslF345X05/ownership.xml")
        add("4", t - timedelta(days=5), (t - timedelta(days=6)).isoformat(), "0001-26-000021", "xslF345X05/ownership.xml")
        add("4", t - timedelta(days=8), (t - timedelta(days=9)).isoformat(), "0001-26-000010", "xslF345X05/ownership.xml")
        add("4", t - timedelta(days=9), (t - timedelta(days=10)).isoformat(), "0001-26-000009", "xslF345X05/ownership.xml")
        add("SCHEDULE 13D/A", t - timedelta(days=10), "", "0001-26-000008", "primary_doc.xml")
        add("SC 13G", t - timedelta(days=200), "", "0001-26-000007", "sc13g.htm")
        add("13F-HR/A", "2026-11-20", "2026-09-30", "0001-26-000006", "primary_doc.xml")
        add("13F-HR", "2026-11-16", "2026-09-30", "0001-26-000005", "primary_doc.xml")
        add("10-Q", "2026-11-09", "2026-09-30", "0001-26-000004", "q.htm")
        add("13F-HR", "2026-08-14", "2026-06-30", "0001-26-000003", "primary_doc.xml")
        add("10-Q", "2026-08-10", "2026-06-30", "0001-26-000002", "q.htm")
        add("13F-HR", "2022-11-14", "2022-09-30", "0001-22-000001", "primary_doc.xml")
        subs.sort(key=lambda r: r[1], reverse=True)
        self.files["https://data.sec.gov/submissions/CIK0001067983.json"] = json.dumps({"filings": {"recent": {
            "form": [s[0] for s in subs], "filingDate": [s[1] for s in subs], "reportDate": [s[2] for s in subs],
            "accessionNumber": [s[3] for s in subs], "primaryDocument": [s[4] for s in subs]}, "files": []}}).encode()
        d = bk.acc_dir

        def idx(acc, names):
            self.files[d(acc) + "index.json"] = json.dumps({"directory": {"item": [{"name": n} for n in names]}}).encode()

        idx("0001-26-000005", ["primary_doc.xml", "60471.xml"])
        self.files[d("0001-26-000005") + "60471.xml"] = info_table(
            info_row("APPLE INC", "037833100", 200, 50000), info_row("APPLE INC", "037833100", 50, 12500, mgr="2,4"),
            info_row("OCCIDENTAL PETE CORP", "674599105", 300, 18000), info_row("NEWCO", "111111111", 100, 9000),
            info_row("APPLE INC", "037833100", 10, 100, put_call="PUT"))
        idx("0001-26-000006", ["primary_doc.xml", "conf.xml"])
        self.files[d("0001-26-000006") + "primary_doc.xml"] = (
            b'<edgarSubmission xmlns="http://www.sec.gov/edgar/thirteenffiler"><formData><coverPage><amendmentInfo>'
            b'<amendmentType>NEW HOLDINGS</amendmentType></amendmentInfo></coverPage></formData></edgarSubmission>')
        self.files[d("0001-26-000006") + "conf.xml"] = info_table(info_row("SECRETCO", "222222222", 40, 4000))
        idx("0001-26-000003", ["primary_doc.xml", "a.xml"])
        self.files[d("0001-26-000003") + "a.xml"] = info_table(
            info_row("APPLE INC", "037833100", 400, 80000), info_row("OCCIDENTAL PETE CORP", "674599105", 250, 15000),
            info_row("OLDCO", "333333333", 70, 7000))
        idx("0001-22-000001", ["primary_doc.xml", "b.xml"])
        self.files[d("0001-22-000001") + "b.xml"] = info_table(info_row("APPLE INC", "037833100", 400, 60))  # 千美元
        brk, buffett = ("0001067983", "BERKSHIRE HATHAWAY INC"), ("0000315090", "BUFFETT WARREN E")
        self.files[d("0001-26-000020") + "ownership.xml"] = form4_xml(
            "0001067983", "BERKSHIRE HATHAWAY INC", "BRK.A", [("0002099999", "ESTATE OF WARREN E. BUFFETT")],
            (t - timedelta(days=3)).isoformat(), "J", 182140, 0, "D", 0)
        self.files[d("0001-26-000021") + "ownership.xml"] = form4_xml(
            "0000797468", "OCCIDENTAL PETROLEUM", "OXY", [brk, buffett], (t - timedelta(days=6)).isoformat(),
            "P", 500000, 44, "A", 265000000)
        self.files[d("0001-26-000010") + "ownership.xml"] = form4_xml(
            "0000797468", "OCCIDENTAL PETROLEUM", "OXY", [brk], (t - timedelta(days=9)).isoformat(),
            "P", 1000000, 45.5, "A", 264500000)
        self.files[d("0001-26-000009") + "ownership.xml"] = form4_xml(
            "0001067983", "BERKSHIRE HATHAWAY INC", "BRK.A", [("0001269365", "GUYMAN CHARLOTTE")],
            (t - timedelta(days=10)).isoformat(), "G", 400, 0, "D", 2488)
        self.files[d("0001-26-000008") + "primary_doc.xml"] = (
            b'<edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D"><formData><coverPageHeader><issuerInfo>'
            b'<issuerName>Berkshire Hathaway Inc.</issuerName></issuerInfo><dateOfEvent>11/16/2026</dateOfEvent>'
            b'</coverPageHeader><reportingPersons><reportingPersonInfo><reportingPersonName>Warren E. Buffett'
            b'</reportingPersonName><aggregateAmountOwned>182140</aggregateAmountOwned><percentOfClass>38.4'
            b'</percentOfClass></reportingPersonInfo></reportingPersons></formData></edgarSubmission>')
        for acc, dd, ci, cr, tb, pay in (("0001-26-000004", "2026-09-30", 36034e6, 4666e6, 336735e6, 20489e6),
                                         ("0001-26-000002", "2026-06-30", 30000e6, 5000e6, 300000e6, 0)):
            idx(acc, ["brka-x_htm.xml", "brka-x_lab.xml", "FilingSummary.xml"])
            self.files[d(acc) + "brka-x_htm.xml"] = instance_xml(dd, ci, cr, tb, pay)

        def ent(end, val, filed, form="10-Q", start=None):
            e = {"end": end, "val": val, "filed": filed, "form": form}
            if start:
                e["start"] = start
            return e
        self.files["https://data.sec.gov/api/xbrl/companyfacts/CIK0001067983.json"] = json.dumps({"facts": {"us-gaap": {
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {"units": {"USD": [
                ent("2024-12-31", 50e9, "2025-02-24", "10-K"), ent("2025-03-31", 42.8e9, "2025-05-05"),
                ent("2025-06-30", 101e9, "2025-08-04"), ent("2025-09-30", 77e9, "2025-11-03"),
                ent("2025-12-31", 52.5e9, "2026-03-02", "10-K"), ent("2026-03-31", 58.81e9, "2026-05-04"),
                ent("2026-06-30", 41.36e9, "2026-08-10"), ent("2026-09-30", 41.658e9, "2026-11-09")]}},
            "PaymentsForRepurchaseOfCommonStock": {"units": {"USD": [
                ent("2024-03-31", 2.562e9, "2024-05-06", start="2024-01-01"),
                ent("2024-12-31", 2.918e9, "2025-02-24", "10-K", start="2024-01-01"),
                ent("2026-03-31", 0.235e9, "2026-05-04", start="2026-01-01"),
                ent("2026-06-30", 4.444e9, "2026-08-10", start="2026-01-01"),
                ent("2026-09-30", 13.757e9, "2026-11-09", start="2026-01-01")]}},
            "PaymentsToAcquireEquitySecuritiesFvNi": {"units": {"USD": [
                ent("2026-06-30", 20e9, "2026-08-10", start="2026-01-01"),
                ent("2026-09-30", 41.771e9, "2026-11-09", start="2026-01-01")]}},
            "ProceedsFromSaleOfEquitySecuritiesFvNi": {"units": {"USD": [
                ent("2026-06-30", 15e9, "2026-08-10", start="2026-01-01"),
                ent("2026-09-30", 30.572e9, "2026-11-09", start="2026-01-01")]}}}}}).encode()

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.files:
            raise RuntimeError("FakeSEC 沒有這個檔案：%s" % url)
        return self.files[url]
