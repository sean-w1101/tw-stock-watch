"""
共用：單一標的價位盯盤（唯讀，0-token）。watch0050 / watch2330 共用，機制移植自 divalert（高股息）。
只查價，不下單、不碰任何交易程式。

盤中（預設模式）：碰到價位線就發 Telegram。
  · 價位提醒改為「未重置前不重發」（舊版是一天一次）：
      向下的加碼／支撐價位：收盤站上價位線 +3% → 清掉紀錄，之後再碰到會再提醒
      向上的站回價位：收盤跌到價位線 −3% 以下 → 清掉紀錄，之後再站回會再提醒
      （當天才觸發的不重置）
收盤後（--eod，週一到週五 13:40 以後跑一次）：
  · 每天一則收盤總覽（不論有沒有訊號）
  · 波段新低：已進加碼區（收盤 ≤ 第 1 批加碼價）後，收盤比參考價（上次提醒價）再低 3% → 再提醒一次，不占批數
  · 止跌訊號（只看已進加碼區）：① 連 2 天收紅且收盤站上 5 日線 ② 長下影線或吞噬紅 K ③ 收盤由下往上站回 10 日線
  · 除息備註：今天若是除息日，加註配息與扣息後實際回檔
--dry：不寫 state、不發 Telegram，只 print；盤中模式在 --dry 時略過交易時間檢查。
"""
import os
import sys
import json
import ssl
import urllib.request
from datetime import datetime, date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tg import send, log, notify_once, bump_fail, clear_fail  # noqa: E402
from quote import quote  # noqa: E402
import quote as quotemod  # noqa: E402

RESET_PCT = 3    # 價位提醒重置（與 divalert 相同）
SWING_PCT = 3    # 波段新低（與 divalert 相同）


# ───────── state ─────────
def load_state(path):
    try:
        st = json.load(open(path, encoding="utf-8"))
    except Exception:
        st = {}
    fired = st.get("fired")
    if isinstance(fired, list):          # 舊版（一天一次）格式 → 轉成新格式，沿用當天已發的紀錄
        d = st.get("date") or date.today().isoformat()
        st["fired"] = {k: {"date": d, "price": None} for k in fired}
    elif not isinstance(fired, dict):
        st["fired"] = {}
    st.pop("date", None)
    st.setdefault("swing", None)
    # rebound-日期 的紀錄只留最近 30 天，避免 state 一直長
    cutoff = (date.today() - timedelta(days=30)).isoformat()
    for k in [k for k in st if k.startswith("rebound-") and k[8:] < cutoff]:
        del st[k]
    return st


def save_state(path, st):
    json.dump(st, open(path, "w", encoding="utf-8"), ensure_ascii=False)


# ───────── 除息備註（移植自 divalert；任何錯誤都回 None，備註是加值） ─────────
_EX_CACHE = {}


def ex_cash_today(code):
    if code in _EX_CACHE:
        return _EX_CACHE[code]
    cash = None
    try:
        ua = {"User-Agent": "Mozilla/5.0"}
        r = json.load(urllib.request.urlopen(urllib.request.Request(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.TW?interval=1d&range=5d&events=div", headers=ua), timeout=15))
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
                if row[1].strip() != code:
                    continue
                y, m, dd = row[0].replace("年", "/").replace("月", "/").replace("日", "").split("/")
                if date(int(y) + 1911, int(m), int(dd)) == date.today():
                    cash = float(str(row[f.index("現金股利")]).replace(",", ""))
    except Exception as e:
        log("watchlib", f"{code} 除息查詢失敗（略過備註）{type(e).__name__}")
    _EX_CACHE[code] = cash
    return cash


def exdiv_note(cash, px, prev, hi):
    drop = prev - px
    head = f"⚠️ 今天除息 {cash:g} 元"
    if drop > 0:
        head += f"，約占今日跌幅 {min(cash / drop * 100, 100):.0f}%"
    adj = (1 - (px + cash) / hi) * 100
    return head + f"，扣掉配息後實際回檔約 {adj:.1f}%（未扣約 {(1 - px / hi) * 100:.1f}%，距一年高點）"


def _note_line(code, px, prev, hi):
    try:
        cash = ex_cash_today(code)
        return ("\n  " + exdiv_note(cash, px, prev, hi)) if cash else ""
    except Exception:
        return ""


# ───────── 止跌訊號（與 divalert.rebound_signals 相同） ─────────
def rebound_signals(h):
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


def _hit(cfg, lv, d, lo, px):
    if d == "below":
        return lo is not None and (lo <= lv if cfg.get("below_inclusive") else lo < lv)
    return px is not None and px >= lv


# ───────── 盤中 ─────────
def run_intraday(cfg, dry=False):
    now = datetime.now()
    if not dry and (now.weekday() >= 5 or not ((9, 0) <= (now.hour, now.minute) <= (13, 30))):
        return
    name, code = cfg["name"], cfg["code"]
    q = quote(code)
    if not q:
        if quotemod.LAST["all_failed"] and not dry:
            n = bump_fail(name)
            log(name, f"報價來源全部出錯（連續第 {n} 次）")
            if n >= 3:
                notify_once(f"{name}:quote", f"⚠️ {cfg['label']} 盯盤：Yahoo 和證交所報價都連續 {n} 次抓不到（網路或來源異常），"
                            "現在價位提醒沒有在運作。這則今天只發一次；恢復後會自動繼續。")
        else:
            log(name, "今天沒有成交資料（休市或來源尚無今日資料），略過")
        return
    clear_fail(name)
    px, lo, hi = q["px"], q["lo"], q["hi"]
    today = date.today().isoformat()
    st_path = cfg["state"]
    st = load_state(st_path)
    alerts = []
    for lv, d, text in cfg["levels"]:
        key = f"{d}{lv}"
        if _hit(cfg, lv, d, lo, px) and key not in st["fired"]:
            st["fired"][key] = {"date": today, "price": round(px, 2)}
            alerts.append(text)
    # 沒有新觸發 → state 沒變動，照舊存（含舊格式轉換／清理）；有觸發 → 等訊息發送成功才存（失敗不記為已提醒，下次 10 分鐘重試）
    if not dry and not alerts:
        save_state(st_path, st)
    log(name, f"價 {px} 低 {lo} 高 {hi} 觸發 {alerts}" + (" [dry]" if dry else ""))
    if not alerts:
        if dry:
            print(f"[dry] 盤中：價 {px} 低 {lo} 高 {hi}，沒有新觸發")
        return
    pnl = (px / cfg["cost"] - 1) * 100
    buy = any("加碼" in a for a in alerts)
    msg = (f"{cfg['title']}\n" + "\n".join(f"• {a}" for a in alerts) +
           f"\n\n現價 {px}｜今日 {lo}～{hi}\n"
           f"你的 {cfg['shares']:,} 股（均價 {cfg['cost']}）：{pnl:+.2f}%，約 {(px - cfg['cost']) * cfg['shares']:+,.0f} 元\n" +
           (cfg["buy_hint"] + "\n" if buy else "") +
           "價位提醒發過一次後不重發，收盤站上價位線 +3%（向上價位則收盤跌破 −3%）才重置。以上只是提醒，不是買賣建議。")
    if dry:
        print("[dry] 盤中訊息：\n" + msg)
    else:
        ok = False
        try:
            ok = send(msg)
        except Exception as e:
            log(name, f"Telegram 發送失敗 {type(e).__name__}，不記為已提醒，下次重試")
        if ok:
            save_state(st_path, st)
        else:
            log(name, "提醒未送出，state 未更新，下次執行會再試")


# ───────── 收盤後 ─────────
def run_eod(cfg, dry=False):
    now = datetime.now()
    if now.weekday() >= 5:
        return
    if not dry and (now.hour, now.minute) < (13, 35):
        # 收盤前不跑：盤中半根 K 會被當成收盤，吃掉當天止跌訊號、誤改波段參考價／價位重置（reviewer 實測）
        log(cfg["name"], "EOD 在 13:35 前執行，略過")
        return
    import yfinance as yf
    import pandas as pd
    name, code = cfg["name"], cfg["code"]
    today = date.today().isoformat()
    st_path = cfg["state"]
    st = load_state(st_path)
    h = yf.Ticker(cfg["yf"]).history(period="1y", auto_adjust=False).dropna(subset=["Close"])
    q = None
    if not h.empty and h.index[-1].date() != date.today():
        q = quote(code)
        if q and not q["open"]:          # Yahoo 即時報價沒有開盤價 → 改用證交所補開盤價，才能組出今天的 K 棒
            try:
                import quote as quotemod
                q2 = quotemod._twse(code)
                if q2 and q2.get("open"):
                    q = q2
            except Exception:
                pass
        if q and q["open"]:
            row =pd.DataFrame({"Open": [q["open"]], "High": [q["hi"]], "Low": [q["lo"]], "Close": [q["px"]]},
                               index=[pd.Timestamp(date.today()).tz_localize(h.index.tz)])
            h = pd.concat([h[["Open", "High", "Low", "Close"]], row])
    if h.empty or h.index[-1].date() != date.today():
        log(name, "EOD 無今日資料，略過")
        if dry:
            print("[dry] 無今日資料")
        return
    c = h["Close"].astype(float)
    px, top = float(c.iloc[-1]), float(h["High"].max())
    prev = float(q["prev"]) if q and q.get("prev") else float(c.iloc[-2])
    chg = (px / prev - 1) * 100
    ma = {n: float(c.rolling(n).mean().iloc[-1]) for n in (5, 10, 20, 120) if len(c) >= n}
    addon = cfg["addon"]
    in_zone = px <= addon[0]
    # ① 價位重置
    resets = []
    for lv, d, text in cfg["levels"]:
        k = f"{d}{lv}"
        rec = st["fired"].get(k)
        if not isinstance(rec, dict) or rec.get("date") == today:
            continue
        if d == "below" and px >= lv * (1 + RESET_PCT / 100):
            del st["fired"][k]
            if lv == addon[0]:
                st["swing"] = None          # 離開加碼區：波段新低參考價一併重置，下一波重新計
            resets.append(f"• 「{text}」已重置（收盤 {px:.2f} ≥ {lv * (1 + RESET_PCT / 100):.2f}），之後再碰到會再提醒")
        elif d == "above" and px <= lv * (1 - RESET_PCT / 100):
            del st["fired"][k]
            resets.append(f"• 「{text}」已重置（收盤 {px:.2f} ≤ {lv * (1 - RESET_PCT / 100):.2f}），之後再站上會再提醒")
    # ② 波段新低
    swing = []
    if in_zone:
        # 參考價 = 上次波段提醒價與所有「已提醒加碼價位」當時價格中最低者（避免盤中剛發過加碼提醒，收盤又重複發波段新低）
        ps = [v["price"] for k, v in st["fired"].items() if k.startswith("below") and isinstance(v, dict)
              and v.get("price") and float(k[5:]) in addon]
        old = (st.get("swing") or {}).get("ref")
        cands = ps + ([old] if old else [])
        ref = min(cands) if cands else px          # 沒有歷史提醒價就以今天收盤當起點，不發
        if px <= ref * (1 - SWING_PCT / 100):
            swing.append(f"• 收 {px:.2f}，比上次提醒價 {ref:.2f} 再低 {(1 - px / ref) * 100:.1f}%，下次門檻 {px * (1 - SWING_PCT / 100):.2f}")
            ref = px
        st["swing"] = {"ref": round(ref, 2), "date": today}
    # ③ 止跌訊號
    sig, sig_new = [], False
    if in_zone:
        sig = rebound_signals(h)
        key = f"rebound-{today}"
        if sig and key not in st:
            st[key] = sig
            sig_new = True
    # 收盤總覽
    nxt = next((lv for lv in sorted(addon, reverse=True) if lv < px), None)   # 下一個加碼價 = 現價下方最近的
    n_hit = sum(px <= lv for lv in addon)
    zone = f"已進加碼區（跌破 {n_hit} 個加碼參考價）" if in_zone else "未進加碼區"
    pnl = (px / cfg["cost"] - 1) * 100
    ma_txt = "｜".join(f"{n}日 {v:.2f}" for n, v in ma.items())
    lines = [f"📊 {cfg['label']} 收盤總覽（腳本）",
             f"• 收 {px:.2f}（{chg:+.2f}%）｜{zone}" + (f"，下一個加碼價 {nxt:g}" if nxt else ""),
             f"  {ma_txt}" + (f"（收盤在月線{'上' if px > ma[20] else '下'}）" if 20 in ma else ""),
             f"  你的 {cfg['shares']:,} 股（均價 {cfg['cost']}）：{pnl:+.2f}%，約 {(px - cfg['cost']) * cfg['shares']:+,.0f} 元"
             + _note_line(code, px, prev, top)]
    body = "\n".join(lines)
    if sig:
        body += "\n\n🟢 止跌訊號" + ("" if sig_new else "（今天已通知過）") + "\n  " + "\n  ".join(sig) + \
                "\n出現止跌訊號只代表短線可能止跌，不保證是底部；可以考慮分批小量試單。"
    else:
        body += "\n\n今天沒有止跌訊號。" if in_zone else ""
    if resets:
        body += "\n\n🔄 價位重置\n" + "\n".join(resets)
    if swing:
        body += "\n\n📉 波段新低（不占批數）\n" + "\n".join(swing)
    out = body + "\n以上只是提醒，不是買賣建議。"
    if dry:
        print("[dry] EOD 訊息：\n" + out)
        log(name, "EOD dry-run 完成（未寫 state、未發送）")
        return
    save_state(st_path, st)
    log(name, f"EOD 收 {px:.2f} 區內 {in_zone} 重置 {len(resets)} 新低 {len(swing)} 訊號 {len(sig) if sig_new else 0}")
    send(out)


def main(cfg):
    dry = "--dry" in sys.argv
    try:
        run_eod(cfg, dry) if "--eod" in sys.argv else run_intraday(cfg, dry)
    except Exception as e:
        log(cfg["name"], f"錯誤 {type(e).__name__}: {e}")
        if dry:
            raise
        notify_once(f"{cfg['name']}:err", f"⚠️ {cfg['label']} 盯盤腳本出錯（{type(e).__name__}），今天這支提醒可能沒在運作。"
                    f"細節在 tools/scheduled/logs/{cfg['name']}.log。這則今天只發一次。")
