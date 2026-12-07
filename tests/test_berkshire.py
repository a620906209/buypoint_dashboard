"""波克夏：13F 解析與比較、Form 4 / 13D 分類、XBRL 現金與國庫券、庫藏股、公司中文名。"""
import berkshire as bk
import services
from fakes import instance_xml


def test_13f_amendment_new_holdings_merged_and_units(sec):
    qs = bk.holdings_13f(3)
    cur = qs[0]
    assert cur["period"] == "2026-09-30"
    assert cur["amendments"][0][1] == "NEW HOLDINGS"
    names = {r["name"] for r in cur["rows"].values()}
    assert "SECRETCO" in names                         # 修正申報補入的保密持股
    apple = cur["rows"][("037833100", "")]
    assert apple["shares"] == 250                        # 兩位經理人的列加總
    assert qs[-1]["total"] == 60000                      # 2022 年以前以千美元申報 → 換算成美元


def test_13f_diff_statuses(sec):
    qs = bk.holdings_13f(2)
    d = {r["name"] + r["put_call"]: r for r in bk.diff_13f(qs[0], qs[1])}
    assert d["APPLE INC"]["status"] == "減碼" and d["APPLE INC"]["chg_pct"] == -37.5
    assert d["OCCIDENTAL PETE CORP"]["status"] == "加碼"
    assert d["NEWCO"]["status"] == "新建倉" and d["OLDCO"]["status"] == "出清"
    assert d["APPLE INCPUT"]["status"] == "新建倉"        # 選擇權與股票分開比
    moved = [r for r in bk.diff_13f(qs[0], qs[1]) if r["status"] != "不變"]
    assert abs(moved[0]["est_trade"]) >= abs(moved[-1]["est_trade"])   # 依估計金額排序


def test_form4_classification(sec):
    rows, errs = bk.form4_transactions()
    assert not errs
    kinds = {(r["issuer"], r["owner"]): r["kind"] for r in rows}
    assert kinds[("BERKSHIRE HATHAWAY INC", "ESTATE OF WARREN E. BUFFETT")] == bk.ESTATE_KIND
    # 波克夏與巴菲特聯名申報買進他公司：仍是「Berkshire 買賣」，不能因為有 Buffett 就歸成遺產
    assert kinds[("OCCIDENTAL PETROLEUM", "BERKSHIRE HATHAWAY INC、BUFFETT WARREN E")] == "Berkshire 買賣"
    assert kinds[("BERKSHIRE HATHAWAY INC", "GUYMAN CHARLOTTE")] == "BRK 內部人"
    oxy = [r for r in rows if r["owner"] == "BERKSHIRE HATHAWAY INC"][0]
    assert oxy["amount"] == 1000000 * 45.5 and oxy["action"].startswith("P")


def test_schedule_13d_parsed_and_classified(sec):
    sc = {r["form"]: r for r in bk.schedules()}
    d = sc["SCHEDULE 13D/A"]
    assert d["issuer"] == "Berkshire Hathaway Inc." and d["pct"] == 38.4 and d["amount"] == 182140
    assert d["kind"] == bk.ESTATE_KIND
    assert sc["SC 13G"]["issuer"] == ""                  # 舊格式只列連結


def test_instance_sums_segments_and_ignores_other_axes():
    r = bk.parse_instance(instance_xml("2026-09-30", 36034e6, 4666e6, 336735e6, 20489e6))["2026-09-30"]
    assert r["cash"][0] == 40700e6                       # 兩個部門加總，不含公允價值等級維度
    assert r["tbill"][0] == 336735e6
    assert r["payable"][0] == 20489e6


def test_cash_includes_tbills_from_instance(sec):
    fl = bk.filings()
    c = bk.cash_and_buybacks(fl=fl)
    last = c["rows"][-1]
    assert last["end"] == "2026-09-30" and last["total"] == 377435e6
    assert not any(n.startswith("⚠️") for n in c["notes"])


def test_cash_warns_when_tbills_missing(sec):
    c = bk.cash_and_buybacks()                           # 沒給申報清單 → 抓不到 instance
    assert c["notes"][0].startswith("⚠️")


def test_buybacks_fill_missing_quarters_and_trades(sec):
    c = bk.cash_and_buybacks(fl=bk.filings())
    b = {e: (qv, flag) for e, qv, _, flag in c["buybacks"]}
    for q in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"):
        assert b[q] == (0.0, "未揭露")                  # 2025 沒有這個元素 → 補 0 並標示
    assert abs(b["2026-09-30"][0] - 9.313e9) < 1e3        # 年初至今 → 單季
    t = {x["end"]: x for x in c["trades"]}
    assert abs(t["2026-09-30"]["net"] - (21.771e9 - 15.572e9)) < 1e3


def test_load_berkshire_end_to_end(sec, isolated):
    b = services.load_berkshire(3)
    assert not b.get("fatal") and not b["errors"], b.get("errors")
    assert b["q13f"]["cur"]["count"] == 5
    assert (isolated / "llm" / "berkshire" / "2026-Q3.md").exists()


# ---------------------------------------------------------------- 公司中文名稱
def test_clean_name_strips_only_trailing_suffixes():
    assert services._clean_name("NEW YORK TIMES CO CL A") == "NEW YORK TIMES"
    assert services._clean_name("CHEVRON CORP NEW") == "CHEVRON"
    assert services._clean_name("ALPHABET INC CAP STK CL A") == "ALPHABET"
    assert services._clean_name("THE KRAFT HEINZ CO") == "KRAFT HEINZ"


def test_company_names_zh_covers_13f_and_form4_spellings(monkeypatch):
    monkeypatch.setattr(services, "translate_titles", lambda ts: ["機翻" + t for t in ts])
    names = ["OCCIDENTAL PETE CORP", "OCCIDENTAL PETROLEUM", "BANK AMER CORP", "BANK OF AMERICA CORP /DE/",
             "MOODYS CORP", "MOODY'S CORP", "AMAZON COM INC", "AMAZON.COM, INC.", "SOME UNKNOWN CO"]
    r = services.company_names_zh(names)
    assert all(r[n][1] == "對照表" for n in names[:-1])
    assert r["OCCIDENTAL PETROLEUM"][0] == "西方石油"
    assert r["SOME UNKNOWN CO"] == ("機翻Some Unknown", "機器翻譯")


def test_news_tags_match_whole_words_and_chinese():
    kws = services.holding_keywords(["APPLE INC", "CHUBB LIMITED"])
    items = services.tag_news([{"title": "Berkshire trims Apple, adds Chubb"}, {"title": "Applesauce makers rally"},
                               {"title": "巴菲特減持蘋果"}], kws)
    assert items[0]["tags"] == ["Apple", "Chubb"]
    assert items[1]["tags"] == []                         # Applesauce 不是 Apple
    assert items[2]["tags"] == ["Apple"]
