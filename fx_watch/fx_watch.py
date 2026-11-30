"""
fx_watch.py — 換美元綠燈即時監控（QQQM / SPYM 定期定額用）
════════════════════════════════════════════════════════════
每 10 分鐘（工作排程器）抓一次永豐 / 玉山的「即時牌告」，
只有在「轉成綠燈」那一刻發 Telegram；維持綠燈不重複發，回到非綠燈再轉綠才會再發。

綠燈定義（與晚盤報告一致）：
  銀行中間價（即期買入+賣出）/2 ≤ 美元/台幣近一年 P25
  （用中間價比，才不會因為銀行加的買賣價差被誤判）
防洗版：離開綠燈要回升到 P25 + 0.05 以上，才算真的離開（避免在線附近來回跳一直發）

可選：.env 設 FX_TARGET_USDTWD=31.5 → 最便宜的即期賣出 ≤ 目標價時另外通知一次（同樣只在「轉成」達標時發）

使用方式：
  python fx_watch.py              # 檢查一次（排程器呼叫這個）
  python fx_watch.py --test       # 不管燈號，立刻發一則目前狀態到 Telegram（確認推播正常）
  python fx_watch.py --install    # 建立工作排程：每天 09:00–23:00 每 10 分鐘執行（週末自動略過）
  python fx_watch.py --uninstall  # 移除工作排程

通知種類（都只在「轉入」時發一次）：
  🟢 綠燈（≤ 近一年 P25）：附玉山網銀實際約價（牌告 −0.031）
  🟢🟢 深綠燈（≤ 近一年 P10）：另附單筆 ≥50 萬優惠價（牌告 −0.034）
"""
import os, sys, json, time, logging, subprocess
from datetime import datetime, date
from pathlib import Path

import requests
import numpy as np

BASE = Path(__file__).resolve().parent
STATE_FILE = BASE / "fx_watch_state.json"
LOG_FILE = BASE / "log" / "fx_watch.log"
TASK_NAME = "FX_Watch_USD"
HEADERS = {"User-Agent": "Mozilla/5.0"}
GREEN_PCT = 25          # 近一年百分位 ≤ 25 → 綠燈
YELLOW_PRICE = 32.5     # 中間價 ≤ 32.5 且未達綠燈 → 黃燈（固定價位，請自訂）
DEEP_PCT = 10           # 近一年百分位 ≤ 10 → 深綠燈（可考慮大額）
RESET_BAND = 0.05       # 離開綠燈的緩衝（元）
INTERVAL_MIN = 10

try:
    from dotenv import load_dotenv
    load_dotenv(BASE / ".env")
except Exception:
    pass

LOG_FILE.parent.mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()])
log = logging.getLogger("fx")


# ── 銀行即時牌告 ─────────────────────────────────────────────
def _num(x):
    return float(str(x).replace(",", "").strip() or 0)


def sinopac_usd():
    out = {"bank": "永豐"}
    for kind, key in (("REMIT", "spot"), ("CASH", "cash")):
        url = f"https://m.sinopac.com/ws/share/rate/ws_exchange.ashx?{int(time.time() * 1000)}"
        j = requests.post(url, data={"exchangeType": kind}, headers=HEADERS, timeout=10).json()
        d = j[0] if isinstance(j, list) else j
        if d.get("Header") != "SUCCESS":
            raise RuntimeError(f"{kind} 回應 {d.get('Header')}")
        for it in d.get("SubInfo", []):
            if str(it.get("DataValue4", "")).upper().startswith("USD"):
                out[f"{key}_buy"], out[f"{key}_sell"] = _num(it["DataValue2"]), _num(it["DataValue3"])
                break
    if not (20 < out.get("spot_sell", 0) < 50):
        raise RuntimeError("找不到 USD")
    return out


def esun_usd():
    j = requests.post("https://www.esunbank.com/api/client/ExchangeRate/LastRateInfo",
                      headers=HEADERS, timeout=10).json()
    for it in j.get("Rates", []):
        if str(it.get("CCY", "")).upper().replace(" ", "") in ("USD/TWD", "USD"):
            out = {"bank": "玉山", "spot_buy": _num(it.get("BBoardRate") or 0),
                   "spot_sell": _num(it.get("SBoardRate") or 0), "cash_sell": _num(it.get("CashSBoardRate") or 0)}
            if 20 < out["spot_sell"] < 50:
                return out
    raise RuntimeError("找不到 USD")


def bank_rates():
    out = []
    for fn in (sinopac_usd, esun_usd):
        try:
            out.append(fn())
        except Exception as e:
            log.warning(f"{fn.__name__} 失敗: {str(e)[:120]}")
    return out


# ── 近一年基準（每天只算一次，存在 state）────────────────────
def yearly_baseline(state):
    today = date.today().isoformat()
    b = state.get("baseline")
    if b and b.get("date") == today:
        return b
    import yfinance as yf
    s = yf.Ticker("TWD=X").history(period="2y")["Close"].dropna()
    hist = s.iloc[-253:-1] if len(s) > 253 else s.iloc[:-1]
    b = {"date": today, "p25": round(float(np.percentile(hist, GREEN_PCT)), 3),
         "low": round(float(hist.min()), 3), "high": round(float(hist.max()), 3),
         "hist": [round(float(x), 4) for x in hist.values]}
    state["baseline"] = b
    return b


def pct_of(b, x):
    h = np.array(b["hist"])
    return float((h < x).mean() * 100)


# ── Telegram ─────────────────────────────────────────────
def telegram(text):
    token = os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        log.warning("未設定 TELEGRAM_TOKEN / TELEGRAM_CHAT_ID，無法推播")
        return False
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text}, timeout=10).raise_for_status()
        return True
    except Exception as e:
        log.error(f"Telegram 失敗: {e}")
        return False


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(st):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


ESUN_DISC = 0.031        # 玉山網銀/App 換美元即期減碼（50 萬以下，請依自己的銀行優惠調整）
ESUN_DISC_BULK = 0.034   # 單筆 ≥ 50 萬台幣


def _esun_lines(banks, bulk=False):
    """玉山線上換匯的實際價（牌告即期賣出 − 減碼）。"""
    e = next((x for x in banks if x["bank"] == "玉山"), None)
    if not e:
        return []
    out = [f"💳 玉山網銀實際約：{e['spot_sell'] - ESUN_DISC:.3f}（牌告 −{ESUN_DISC:.3f}）"]
    if bulk:
        out.append(f"💳 單筆 ≥50 萬約：{e['spot_sell'] - ESUN_DISC_BULK:.3f}（牌告 −{ESUN_DISC_BULK:.3f}）")
    return out


def build_msg(title, banks, mid, pct, b, target=None, extra=None):
    now = datetime.now().strftime("%m/%d %H:%M")
    lines = [title, "━━━━━━━━━━━━━━━━━━"]
    for x in banks:
        cash = f"／現金 {x['cash_sell']:.3f}" if x.get("cash_sell") else ""
        lines.append(f"🏦 {x['bank']}賣出：即期 {x['spot_sell']:.3f}{cash}")
    lines.append(f"📍 中間價 {mid:.3f}（近一年 P{pct:.0f}）")
    lines.append(f"🟢 划算線(P{GREEN_PCT}) ≤ {b['p25']:.3f}")
    lines.append(f"📊 近一年 {b['low']:.2f}～{b['high']:.2f}")
    if target:
        lines.append(f"🎯 目標價 {target:.3f}")
    if extra:
        lines.append("─────────────")
        lines += extra
    lines.append(f"🕐 {now}")
    lines.append("（牌告僅供參考，實際以銀行成交為準）")
    return "\n".join(lines)


# ── 主流程 ───────────────────────────────────────────────
def check(force_send=False):
    if not force_send and date.today().weekday() >= 5:
        return
    st = load_state()
    banks = bank_rates()
    if not banks:
        log.warning("兩家銀行都抓不到，本次略過")
        return
    b = yearly_baseline(st)
    mid = float(np.mean([(x["spot_buy"] + x["spot_sell"]) / 2 for x in banks if x.get("spot_buy")]
                        or [banks[0]["spot_sell"]]))
    pct = pct_of(b, mid)
    best = min(banks, key=lambda x: x["spot_sell"])
    log.info(f"mid={mid:.3f} P{pct:.0f} p25={b['p25']} best={best['bank']} {best['spot_sell']:.3f} "
             f"in_green={st.get('in_green')}")

    if force_send:
        zone = "🟢 綠燈" if mid <= b["p25"] else ("🟡 黃燈" if mid <= YELLOW_PRICE else "🔴 非綠/黃燈")
        telegram(build_msg(f"💱 換匯監控測試（目前 {zone}）", banks, mid, pct, b, extra=_esun_lines(banks, bulk=True)))
        save_state(st)
        return

    # 綠燈：轉入才發；離開需超過緩衝帶
    was = bool(st.get("in_green"))
    if mid <= b["p25"]:
        if not was:
            ok = telegram(build_msg("🟢 換美元綠燈！台幣轉強", banks, mid, pct, b,
                                    extra=_esun_lines(banks)))
            log.info(f"轉綠燈，推播={'成功' if ok else '失敗'}")
            st["last_green_alert"] = datetime.now().isoformat(timespec="minutes")
        st["in_green"] = True
    elif mid > b["p25"] + RESET_BAND:
        st["in_green"] = False

    # 黃燈：≤ 近一年中位數(P50) 但還沒到綠燈；轉入才發一次，回升超過緩衝帶才重置
    ymid = YELLOW_PRICE
    if b["p25"] < mid <= ymid:
        if not st.get("in_yellow"):
            telegram(build_msg(f"🟡 換美元黃燈：中間價 ≤ {ymid:.2f}", banks, mid, pct, b,
                               extra=_esun_lines(banks) + ["（還沒到綠燈，只是進入偏便宜區；綠燈線見上方）"]))
            log.info("轉黃燈，已推播")
        st["in_yellow"] = True
    elif mid <= b["p25"]:
        st["in_yellow"] = True   # 已進綠燈，不重複發黃燈
    elif mid > ymid + RESET_BAND:
        st["in_yellow"] = False

    # 深綠燈：≤ 近一年 P10 → 可考慮大額
    p10 = round(float(np.percentile(b["hist"], DEEP_PCT)), 3)
    if mid <= p10:
        if not st.get("in_deep"):
            extra = _esun_lines(banks, bulk=True) + [
                "⏰ 單日 ≥50 萬台幣線上換匯限營業日 09:00–15:30，需線上申報"]
            telegram(build_msg(f"🟢🟢 換美元深綠燈！近一年 P{DEEP_PCT} 以下（≤ {p10:.3f}）",
                               banks, mid, pct, b, extra=extra))
            log.info("轉深綠燈，已推播")
        st["in_deep"] = True
    elif mid > p10 + RESET_BAND:
        st["in_deep"] = False

    # 目標價（可選）
    try:
        tgt = float(os.getenv("FX_TARGET_USDTWD", "") or 0)
    except ValueError:
        tgt = 0
    if tgt > 0:
        hit_was = bool(st.get("target_hit"))
        if best["spot_sell"] <= tgt:
            if not hit_was:
                telegram(build_msg(f"🎯 {best['bank']}即期賣出達目標價！", banks, mid, pct, b, tgt))
            st["target_hit"] = True
        elif best["spot_sell"] > tgt + RESET_BAND:
            st["target_hit"] = False

    st["last"] = {"time": datetime.now().isoformat(timespec="minutes"), "mid": round(mid, 3),
                  "pct": round(pct), "banks": banks}
    save_state(st)


def install():
    py = sys.executable.replace("python.exe", "pythonw.exe")
    if not Path(py).exists():
        py = sys.executable
    tr = f'"{py}" "{Path(__file__).resolve()}"'
    cmd = ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", tr, "/SC", "MINUTE", "/MO", str(INTERVAL_MIN),
           "/ST", "09:00", "/DU", "14:00", "/F"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(r.stdout or r.stderr)
    if r.returncode == 0:
        print(f"✅ 已建立排程「{TASK_NAME}」：每天 09:00–23:00 每 {INTERVAL_MIN} 分鐘（週末程式自動略過）")


def uninstall():
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True)
    print(r.stdout or r.stderr)


if __name__ == "__main__":
    a = sys.argv[1:]
    try:
        if "--install" in a:
            install()
        elif "--uninstall" in a:
            uninstall()
        else:
            check(force_send="--test" in a)
    except Exception as e:
        log.exception(f"fx_watch 失敗: {e}")
        sys.exit(1)
