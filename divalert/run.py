"""
高股息 ETF 回檔提醒（唯讀，0-token）— 取代 Claude session cron 4862a21c
Windows 工作排程器：週一到週五 09:05 起每 10 分鐘，跑到 13:30

0056／00878／00919 盤中最低價碰到「一年高點 -10%／-15%／-20%」就發 Telegram；每個價位只通知一次（state.json）。
一年高點用未還原的盤中最高價（auto_adjust=False，否則過去的高點會被配息扣掉）。
只查價，不下單、不碰任何交易程式。

止跌訊號（--eod，週一到週五 13:40 收盤後跑一次，用今天完整的日 K 判斷）：
  已經進入加碼區（收盤距一年高點 ≥10%）的標的，出現以下任一個就通知「可以考慮進場」，同一訊號一天只通知一次：
  ① 連 2 天收紅（收盤 > 前一天收盤）且收盤站上 5 日線
  ② 長下影線（下影線 ≥ 實體 2 倍、且 ≥ 當天振幅一半，收在上半部）或吞噬紅 K（今天紅 K 把昨天黑 K 整根包住）
  ③ 收盤由下往上站回 10 日線
"""
import os
import sys
import json
from datetime import datetime, date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
from tg import send, log, notify_once  # noqa: E402
from quote import quote  # noqa: E402

STATE = os.path.join(HERE, "state.json")
NAME = "divalert"
TICKERS = {"0056.TW": "0056", "00878.TW": "00878", "00919.TW": "00919"}
LEVELS = [(10, "範例金額 A"), (15, "範例金額 B"), (20, "範例金額 C")]   # (距一年高點跌幅%, 該批備註)
AVG_COST = {"0056": 50.0, "00878": 30.0, "00919": 30.0}   # 範例持倉均價，請改成自己的
RESET_PCT = 3   # 價位提醒重置：收盤站上價位線 +3%（已確認）
SWING_PCT = 3  # 波段新低：收盤比參考價（上次提醒價）再低 3%（已確認）


_EX_CACHE = {}


def ex_cash_today(name):
    """今天若是該檔除息日，回傳每股現金股利，否則 None。只讀公開資料；任何錯誤都回 None（備註是加值，不能弄壞提醒）。
    來源：① Yahoo 配息事件（除息日當天就有）② 證交所除權除息預告表 TWT48U"""
    if name in _EX_CACHE:
        return _EX_CACHE[name]
    cash = None
    try:
        import urllib.request
        import ssl
        ua = {"User-Agent": "Mozilla/5.0"}
        r = json.load(urllib.request.urlopen(urllib.request.Request(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{name}.TW?interval=1d&range=5d&events=div", headers=ua), timeout=15))
        ev = (r["chart"]["result"][0].get("events") or {}).get("dividends", {})
        for v in ev.values():
            if datetime.fromtimestamp(int(v["date"])).date() == date.today() and float(v["amount"]) > 0:
                cash = float(v["amount"])
        if cash is None:
            d = json.load(urllib.request.urlopen(urllib.request.Request(
                "https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json", headers=ua), timeout=15,
                context=ssl._create_unverified_context()))
            f = d.get("fields") or []
            for row in d.get("data") or []:
                if row[1].strip() != name:
                    continue
                y, m, dd = row[0].replace("年", "/").replace("月", "/").replace("日", "").split("/")
                if date(int(y) + 1911, int(m), int(dd)) == date.today():
                    cash = float(str(row[f.index("現金股利")]).replace(",", ""))
    except Exception as e:
        log(NAME, f"{name} 除息查詢失敗（略過備註）{type(e).__name__}")
    _EX_CACHE[name] = cash
    return cash


def exdiv_note(cash, px, prev, hi):
    """除息備註（只加註，不改觸發邏輯）。
    px 現價、prev 昨收、hi 一年高點（未還原）。回傳一行文字。"""
    drop = prev - px
    head = f"⚠️ 今天除息 {cash:g} 元"
    if drop > 0:
        head += f"，約占今日跌幅 {min(cash / drop * 100, 100):.0f}%"
    adj = (1 - (px + cash) / hi) * 100
    return head + f"，扣掉配息後實際回檔約 {adj:.1f}%（未扣約 {(1 - px / hi) * 100:.1f}%）"


def _note_line(name, px, prev, hi):
    try:
        cash = ex_cash_today(name)
        return ("\n  " + exdiv_note(cash, px, prev, hi)) if cash else ""
    except Exception:
        return ""


def main():
    now = datetime.now()
    if now.weekday() >= 5 or not ((9, 0) <= (now.hour, now.minute) <= (13, 35)):
        return
    import yfinance as yf
    try:
        st = json.load(open(STATE, encoding="utf-8"))
    except Exception:
        st = {}
    alerts, status = [], []
    for t, name in TICKERS.items():
        h = yf.Ticker(t).history(period="1y", auto_adjust=False).dropna(subset=["Close"])
        if h.empty:
            continue
        last = h.index[-1].date()
        if last != date.today():                     # Yahoo 沒有今天的 K 棒 → 改用證交所即時報價
            q = quote(name)
            if not q:
                status.append(f"{name} 無今日資料")
                continue
            px, lo, hi = q["px"], q["lo"], max(float(h["High"].max()), q["hi"])
            prev = q.get("prev") or float(h["Close"].iloc[-1])
        else:
            px, lo, hi = float(h["Close"].iloc[-1]), float(h["Low"].iloc[-1]), float(h["High"].max())
            prev = float(h["Close"].iloc[-2]) if len(h) > 1 else px
        status.append(f"{name} 價 {px:.2f} 低 {lo:.2f} 高點 {hi:.2f}")
        for pct, amt in LEVELS:
            key = f"{name}-{pct}"
            line = hi * (1 - pct / 100)
            if lo <= line and key not in st:
                st[key] = {"date": date.today().isoformat(), "price": round(px, 2)}
                alerts.append(f"• {name} 碰到 -{pct}%（{line:.2f}）→ 第 {LEVELS.index((pct, amt)) + 1} 批加碼點（{amt}）\n"
                              f"  現價 {px:.2f}｜今日低 {lo:.2f}｜一年高點 {hi:.2f}（目前 {(1 - px / hi) * 100:.1f}%）"
                              + _note_line(name, px, prev, hi))
        # 回到均價／站回 120 日線（向上穿越才提醒；價格在線下時「上膛」，穿越後發一次並解除，不會一開始就誤發）
        try:
            ma120 = float(h["Close"].astype(float).tail(120).mean()) if len(h) >= 60 else None
            for tag, lv, text in (("avg", AVG_COST.get(name), f"回到你的均價 {AVG_COST.get(name)}"),
                                  ("ma120", ma120, f"站回 120 日線 {ma120:.2f}" if ma120 else "")):
                if not lv:
                    continue
                k = f"up-{name}-{tag}"
                s0 = st.get(k)
                if s0 == "armed":
                    if px >= lv:
                        st[k] = "done"
                        alerts.append(f"• {name} {text}\n  現價 {px:.2f}｜今日低 {lo:.2f}")
                elif s0 == "done":
                    if px <= lv * (1 - RESET_PCT / 100):      # 跌回線下 3% 才重新上膛
                        st[k] = "armed"
                elif px < lv:
                    st[k] = "armed"
        except Exception as e:
            log(NAME, f"{name} 均價／120日線檢查失敗（略過）{type(e).__name__}")
    log(NAME, " / ".join(status) + f" 觸發 {len(alerts)}")
    if not alerts:
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
        return
    # 有觸發：訊息發送成功才存 state（失敗不記為已提醒，下次重試）
    ok = False
    try:
        ok = send("📉 高股息回檔提醒（腳本，盤中）\n" + "\n".join(alerts) +
                  "\n\n盤中碰到不代表收盤也在這裡，可以等收盤或分批買。以上只是提醒，不是買賣建議。")
    except Exception as e:
        log(NAME, f"Telegram 發送失敗 {type(e).__name__}，不記為已提醒，下次重試")
    if ok:
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
    else:
        log(NAME, "提醒未送出，state 未更新")


def rebound_signals(h):
    """h: 日 K（最後一根是今天）。回傳觸發的止跌訊號說明清單"""
    if len(h) < 12:
        return []
    o, hi, lo, c = (h[k].astype(float).values for k in ("Open", "High", "Low", "Close"))
    ma5, ma10 = h["Close"].rolling(5).mean().values, h["Close"].rolling(10).mean().values
    out = []
    if c[-1] > c[-2] > c[-3] and c[-1] > ma5[-1]:
        out.append(f"① 連 2 天收紅，收盤 {c[-1]:.2f} 站上 5 日線 {ma5[-1]:.2f}")
    body, rng = abs(c[-1] - o[-1]), hi[-1] - lo[-1]
    lower = min(o[-1], c[-1]) - lo[-1]
    if rng > 0 and lower >= 2 * body and lower >= rng / 2 and c[-1] >= lo[-1] + rng / 2:
        out.append(f"② 長下影線（最低 {lo[-1]:.2f} 拉回收 {c[-1]:.2f}）")
    if c[-1] > o[-1] and c[-2] < o[-2] and c[-1] >= o[-2] and o[-1] <= c[-2]:
        out.append(f"② 吞噬紅 K（今天紅 K 包住昨天黑 K，收 {c[-1]:.2f}）")
    if c[-2] < ma10[-2] and c[-1] > ma10[-1]:
        out.append(f"③ 收盤站回 10 日線 {ma10[-1]:.2f}")
    return out


def eod():
    """收盤後檢查止跌訊號（只看已進入加碼區的標的）"""
    if datetime.now().weekday() >= 5:
        return
    import yfinance as yf
    try:
        st = json.load(open(STATE, encoding="utf-8"))
    except Exception:
        st = {}
    today = date.today().isoformat()
    msgs, status, summary, swing, resets = [], [], [], [], []
    for t, name in TICKERS.items():
        h = yf.Ticker(t).history(period="1y", auto_adjust=False).dropna(subset=["Close"])
        q = None
        if not h.empty and h.index[-1].date() != date.today():
            # Yahoo 沒有今天的 K 棒 → 用證交所今天的開高低收補一根
            q = quote(name)
            if q and q["open"]:
                import pandas as pd
                row = pd.DataFrame({"Open": [q["open"]], "High": [q["hi"]], "Low": [q["lo"]], "Close": [q["px"]]},
                                   index=[pd.Timestamp(date.today()).tz_localize(h.index.tz)])
                h = pd.concat([h[["Open", "High", "Low", "Close"]], row])
        if h.empty or h.index[-1].date() != date.today():
            status.append(f"{name} 無今日資料")
            continue
        px, top = float(h["Close"].iloc[-1]), float(h["High"].max())
        dd = (1 - px / top) * 100
        # 價位提醒重置。收盤站上該價位線 +3% → 清掉紀錄，之後再碰到會再提醒一次（當天才觸發的不重置）
        sk0 = f"swing-{name}"
        if sk0 not in st:                            # 先固定波段新低的參考價，免得重置後找不到
            ps0 = [v["price"] for pct, _ in LEVELS if isinstance((v := st.get(f"{name}-{pct}")), dict) and v.get("price")]
            if ps0:
                st[sk0] = {"ref": round(min(ps0), 2), "date": today}
        for pct, _ in LEVELS:
            k = f"{name}-{pct}"
            line = top * (1 - pct / 100)
            if isinstance(st.get(k), dict) and st[k].get("date") != today and px >= line * (1 + RESET_PCT / 100):
                del st[k]
                resets.append(f"• {name} -{pct}% 價位已重置（收盤 {px:.2f} ≥ {line * (1 + RESET_PCT / 100):.2f}），之後再碰到 {line:.2f} 會再提醒")
        # 收盤後每天都發一則總覽（不論有沒有訊號）
        c = h["Close"].astype(float)
        chg = (c.iloc[-1] / (q["prev"] if q and q.get("prev") else c.iloc[-2]) - 1) * 100
        ma5, ma10, ma20 = (c.rolling(n).mean().iloc[-1] for n in (5, 10, 20))
        nxt = next((p for p, _ in LEVELS if dd < p), None)
        zone = (f"已進第 {sum(dd >= p for p, _ in LEVELS)} 批加碼區" if dd >= 10 else "未進加碼區")
        summary.append(f"• {name} 收 {px:.2f}（{chg:+.2f}%）｜距一年高點 {top:.2f} -{dd:.1f}%，{zone}"
                       + (f"，下一批 -{nxt}% = {top * (1 - nxt / 100):.2f}" if nxt else "")
                       + f"\n  5日 {ma5:.2f}｜10日 {ma10:.2f}｜月線 {ma20:.2f}"
                       + f"（收盤在月線{'上' if px > ma20 else '下'}）"
                       + _note_line(name, px, float(q["prev"]) if q and q.get("prev") else float(c.iloc[-2]), top))
        if dd < 10:
            status.append(f"{name} 距高點 -{dd:.1f}%，未進加碼區")
            continue
        # 波段新低提醒（不占批數）。已進加碼區後，收盤比參考價再低 3% 才發一次，發完參考價更新
        sk = f"swing-{name}"
        ref = (st.get(sk) or {}).get("ref")
        if ref is None:
            ps = [v["price"] for pct, _ in LEVELS if isinstance((v := st.get(f"{name}-{pct}")), dict) and v.get("price")]
            ref = min(ps) if ps else px          # 沒有歷史提醒價就以今天收盤當起點，不發
        if px <= ref * (1 - SWING_PCT / 100):
            swing.append(f"• {name} 收 {px:.2f}，比上次提醒價 {ref:.2f} 再低 {(1 - px / ref) * 100:.1f}%\n"
                         f"  距一年高點 -{dd:.1f}%（{sum(dd >= p for p, _ in LEVELS)} 批加碼點已觸發），下次門檻 {px * (1 - SWING_PCT / 100):.2f}")
            ref = px
        st[sk] = {"ref": round(ref, 2), "date": today}
        sig = rebound_signals(h)
        key = f"rebound-{name}-{today}"
        status.append(f"{name} 距高點 -{dd:.1f}% 訊號 {len(sig)}")
        if sig and key not in st:
            st[key] = sig
            msgs.append(f"• {name} 收 {px:.2f}（距一年高點 -{dd:.1f}%）\n  " + "\n  ".join(sig))
    if "--dry" not in sys.argv:      # dry 不寫 state，避免試跑吃掉真正的訊號
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False)
    log(NAME, "EOD " + " / ".join(status))
    if not summary:
        return
    body = "📊 高股息收盤總覽（腳本）\n" + "\n".join(summary)
    if msgs:
        body += "\n\n🟢 止跌訊號\n" + "\n".join(msgs) + "\n出現止跌訊號只代表短線可能止跌，不保證是底部；可以考慮分批小量試單。"
    else:
        body += "\n\n今天沒有止跌訊號。"
    if resets:
        body += "\n\n🔄 加碼價位重置\n" + "\n".join(resets)
    if swing:
        body +="\n\n📉 波段新低（不占批數，不影響 -10/-15/-20% 三批）\n" + "\n".join(swing)
    out = body + "\n以上只是提醒，不是買賣建議。"
    if "--dry" in sys.argv:
        print(out)
    else:
        send(out)


if __name__ == "__main__":
    try:
        eod() if "--eod" in sys.argv else main()
    except Exception as e:
        log(NAME, f"錯誤 {type(e).__name__}: {e}")
        if "--dry" not in sys.argv:
            notify_once(f"{NAME}:err", f"⚠️ 高股息回檔提醒腳本出錯（{type(e).__name__}），今天這支提醒可能沒在運作。"
                        f"細節在 tools/scheduled/logs/{NAME}.log。這則今天只發一次。")
