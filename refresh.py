"""不開網頁，直接重抓資料並更新 data/llm/ 與決策日誌。用法：refresh.bat"""
import sys

import services

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main():
    failed = []

    print("抓取今日判斷...")
    s = services.load_signals(5)
    for key in ("journal_error", "llm_export_error"):
        if s.get(key):
            failed.append("今日判斷 %s：%s" % (key, s[key]))
    if s.get("llm_export"):
        with open(s["llm_export"]["daily"], encoding="utf-8") as f:
            print(f.read())

    print("抓取波克夏動向...")
    b = services.load_berkshire(8)
    failed += ["波克夏 %s：%s" % kv for kv in b["errors"].items()]
    if b.get("llm_export_error"):
        failed.append("波克夏匯出：%s" % b["llm_export_error"])

    if failed:
        services.logger().warning("[refresh] 有項目失敗：%s", "；".join(failed))
        print("\n有項目失敗：\n- " + "\n- ".join(failed))
        print("詳細錯誤記在 data/logs/app.log")
        return 1
    services.logger().info("[refresh] 完成")
    print("\n完成。個別指標的缺漏請看上方備註。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
