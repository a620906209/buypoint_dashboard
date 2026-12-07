#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
settings.py - 使用者自訂規則：讀專案根目錄的 config.toml，覆寫 market_signals 的預設門檻。

- 預設值寫在 market_signals.py；config.toml 只需要放「想改的項目」，範本見 config.example.toml。
- 不認識的項目、型別錯誤、觸發門檻高於極端門檻……都會列成警告並忽略，不會讓程式壞掉。
- 環境變數 BUYPOINT_CONFIG 可指定別的設定檔；設成空字串表示不讀任何設定（測試用）。
只用 Python 標準庫（tomllib，Python 3.11 起內建）。
"""
import os

CONFIG_ENV = "BUYPOINT_CONFIG"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 可覆寫的區塊 → market_signals 上的字典名稱
DICT_SECTIONS = {"tw_vol": "TW_VOL", "slow_mode": "SLOW_MODE", "drop_type": "DROP_TYPE"}
# [rules] 區塊 → market_signals 上的單一設定
RULE_KEYS = {"confirm_days": "CONFIRM_DAYS", "min_gap_days": "MIN_GAP_DAYS", "extreme_alone_cap": "EXTREME_ALONE_CAP"}
INDICATOR_KEYS = ("VIX", "DD", "OAS")


def config_path():
    if CONFIG_ENV in os.environ:
        return os.environ[CONFIG_ENV] or None
    return os.path.join(ROOT, "config.toml")


def _same_type(default, value):
    """型別要和預設值相同；整數預設值也接受小數，小數預設值也接受整數（布林不算數字）。"""
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, type(default))


def rule_text(ms, key):
    """依目前門檻產生規則說明文字（改了門檻，畫面與 prompt 的說明也跟著變）。"""
    c = ms.INDICATORS[key]
    op = ">" if c["strict"] else ">="
    if key == "OAS":
        return "觸發 %s %.2f%% (%dbp) / 極端 %s %.2f%% (%dbp)" % (
            op, c["trigger"], round(c["trigger"] * 100), op, c["extreme"], round(c["extreme"] * 100))
    unit = c.get("unit", "")
    text = "觸發 %s %g%s / 極端 %s %g%s" % (op, c["trigger"], unit, op, c["extreme"], unit)
    if key == "DD":
        text += "（連續 %d 日達標才計入）" % ms.CONFIRM_DAYS
    return text


def refresh_rule_texts(ms):
    for k in INDICATOR_KEYS:
        if k in ms.INDICATORS:
            ms.INDICATORS[k]["rule"] = rule_text(ms, k)
    if "TWVOL" in ms.INDICATORS and ms.INDICATORS["TWVOL"].get("trigger") is None:
        ms.INDICATORS["TWVOL"]["rule"] = "觸發 > 歷史第 %g 百分位 / 極端 > 第 %g 百分位" % (
            ms.TW_VOL["trigger_pct"], ms.TW_VOL["extreme_pct"])


def apply(ms, path=None):
    """讀設定檔並套用到 market_signals。回傳 {"path", "loaded", "applied": [項目], "warnings": [訊息]}。"""
    path = path if path is not None else config_path()
    status = {"path": path, "loaded": False, "applied": [], "warnings": []}
    data = {}
    if path and os.path.exists(path):
        try:
            import tomllib
            with open(path, "rb") as f:
                data = tomllib.load(f)
            status["loaded"] = True
        except Exception as e:  # noqa: BLE001
            status["warnings"].append("設定檔讀取失敗，全部使用預設值：%s: %s" % (type(e).__name__, e))
            data = {}
    warn, applied = status["warnings"], status["applied"]

    def set_value(target, key, value, label):
        if key not in target:
            warn.append("不認識的設定項目：%s（已忽略）" % label)
        elif not _same_type(target[key], value):
            warn.append("%s 的型別應為 %s，收到 %r（已忽略）" % (label, type(target[key]).__name__, value))
        else:
            target[key] = float(value) if isinstance(target[key], float) else value
            applied.append(label)

    for section, values in data.items():
        if section == "indicators":
            for ind, kv in (values or {}).items():
                if ind not in INDICATOR_KEYS:
                    warn.append("不認識的指標：indicators.%s（可設定：%s）" % (ind, "、".join(INDICATOR_KEYS)))
                    continue
                cfg = ms.INDICATORS[ind]
                for k, v in (kv or {}).items():
                    if k not in ("trigger", "extreme"):
                        warn.append("不認識的設定項目：indicators.%s.%s（只能設 trigger、extreme）" % (ind, k))
                        continue
                    set_value(cfg, k, v, "indicators.%s.%s" % (ind, k))
                if cfg["trigger"] > cfg["extreme"]:
                    warn.append("indicators.%s 的 trigger 高於 extreme，請確認" % ind)
        elif section == "rules":
            for k, v in (values or {}).items():
                if k not in RULE_KEYS:
                    warn.append("不認識的設定項目：rules.%s（可設定：%s）" % (k, "、".join(RULE_KEYS)))
                    continue
                attr = RULE_KEYS[k]
                holder = {attr: getattr(ms, attr)}
                set_value(holder, attr, v, "rules.%s" % k)
                setattr(ms, attr, holder[attr])
        elif section in DICT_SECTIONS:
            target = getattr(ms, DICT_SECTIONS[section])
            for k, v in (values or {}).items():
                set_value(target, k, v, "%s.%s" % (section, k))
        else:
            warn.append("不認識的區塊：[%s]（可設定：indicators、rules、%s）" % (section, "、".join(DICT_SECTIONS)))

    # 台股波動率可整個關掉
    if not ms.TW_VOL.get("enabled", True):
        ms.INDICATORS.pop("TWVOL", None)
    refresh_rule_texts(ms)
    return status
