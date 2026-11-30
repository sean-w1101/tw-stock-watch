"""
市場快報（唯讀，0-token）：晨報／晚報用腳本當數據底線，（可選）再讓 Claude 補新聞解讀
  --morning  週一到週六 08:15（週一重發上週五美股收盤回顧）：美股收盤、台指期夜盤、台積電 ADR 溢價、對持倉的影響
  --evening  週一到週五 19:20：加權收盤／量能／均線、三大法人（外資連買賣天數）、持倉損益（有設定自己的交易系統 log 才會多一段晚盤狀態）
  --date YYYYMMDD  測試用，指定日期
只查公開資料；若設定環境變數 V33_DIR（自己的交易系統資料夾）才會唯讀其 log／portfolio.json。不下單。
結果另存 logs/market_report_last.json，給 Claude 的加值分析讀。
"""
import os
import sys
import re
import json
import html
import urllib.request
import urllib.parse
from datetime import datetime, date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
from tg import send, log  # noqa: E402

NAME = "market_report"
V33 = os.environ.get("V33_DIR", "")   # 選用：自己的交易系統資料夾（沒有就留空，會略過該段）
LAST = os.path.join(os.path.dirname(HERE), "logs", "market_report_last.json")
HOLD = json.load(open(os.path.join(HERE, "holdings.json"), encoding="utf-8"))
UA = {"User-Agent": "Mozilla/5.0"}


import ssl
# TWSE 憑證缺 Subject Key Identifier，Python 3.13+ 預設的 X509 嚴格模式會擋；只關掉嚴格模式，憑證照常驗證
_CTX = ssl.create_default_context()
_CTX.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)


def get(url, data=None, timeout=25):
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout, context=_CTX) as r:
        return r.read().decode("utf-8", "replace")


def num(s):
    s = str(s).replace(",", "").replace("+", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def roc(d):            # 115/11/04 -> date
    y, m, dd = d.split("/")
    return date(int(y) + 1911, int(m), int(dd))


def fmt_yi(x):         # 元 -> 億
    return f"{x / 1e8:+,.0f} 億"


# ── 台股資料 ─────────────────────────────────────────────
def taiex_rows(day, months=4):
    rows, seen = [], set()
    d = day.replace(day=1)
    for _ in range(months):
        j = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={d:%Y%m%d}&response=json"))
        for r in j.get("data", []):
            dt = roc(r[0])
            if dt not in seen and dt <= day:
                seen.add(dt); rows.append((dt, num(r[2]), num(r[4]), num(r[5])))
        d = (d - timedelta(days=1)).replace(day=1)
    return sorted(rows)


def stock_close(code, day):
    j = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date={day:%Y%m%d}&stockNo={code}&response=json"))
    rows = [r for r in j.get("data", []) if roc(r[0]) <= day]
    if not rows:
        return None
    r = rows[-1]
    return dict(date=roc(r[0]), high=num(r[4]), low=num(r[5]), close=num(r[6]), chg=num(r[7]))


_INST = {}


def inst(day):
    if day in _INST:
        return _INST[day]
    _INST[day] = _inst(day)
    return _INST[day]


def _inst(day):
    j = json.loads(get(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate={day:%Y%m%d}&response=json"))
    out = {}
    for r in j.get("data", []):
        out[r[0]] = num(r[3])
    return out


def foreign_streak(days):
    """days: 由新到舊的交易日；回傳 (連續方向, 天數, 累計金額)"""
    sign, n, total = None, 0, 0.0
    for d in days:
        f = inst(d).get("外資及陸資(不含外資自營商)")
        if f is None:
            break
        s = f > 0
        if sign is None:
            sign = s
        if s != sign:
            break
        n += 1; total += f
    return sign, n, total


def v33_status(day):
    p = os.path.join(V33 or os.devnull, "log", f"run_{day:%Y%m%d}.log")
    st = dict(ok=None, exit=None, crash=None, level=None, mode=None, errors=0, shadow=None, morning_crash=None)
    if not os.path.exists(p):
        return st
    for line in open(p, encoding="utf-8", errors="replace"):
        m = re.search(r"CRASH_GUARD \| score=(\d+) level=(\S+) mode=(\S+)", line)
        if m:
            st.update(crash=int(m[1]), level=m[2], mode=m[3])
        m = re.search(r"CRASH_INTRADAY \| evening=(\d+)", line)
        if m and st["morning_crash"] is None:
            st["morning_crash"] = int(m[1])
        m = re.search(r"ENTRY_END \| run_evening\.py 結束 \(exit=(-?\d+)\)", line)
        if m:
            st["exit"] = int(m[1])
        m = re.search(r"SHADOW_UPDATE \| (.+)", line)
        if m:
            st["shadow"] = m[1].strip()
        if "Traceback" in line or re.search(r"\b(EVENING_CRASH|STREAM_CRASH|INTRADAY_CRASH|SHADOW_FAIL)\b", line):
            st["errors"] += 1
    st["ok"] = st["exit"] == 0 and st["errors"] == 0
    return st


def ma(xs, n, end=None):
    xs = xs[:end] if end else xs
    return sum(xs[-n:]) / n if len(xs) >= n else None


def rebound_signals(closes, tdays, v, day):
    """大盤回穩訊號。closes：由舊到新的加權收盤；tdays：由新到舊的交易日"""
    c = closes
    out = []
    ma5, ma10, ma20 = ma(c, 5), ma(c, 10), ma(c, 20)
    p10, p20 = ma(c, 10, -1), ma(c, 20, -1)
    # 近 10 個交易日曾收在月線下 → 才算「回穩」，避免多頭時天天叫
    weak = any(c[i] < ma(c, 20, i + 1) for i in range(len(c) - 10, len(c)) if ma(c, 20, i + 1))
    if c[-2] <= p20 and c[-1] > ma20:
        out.append(f"站回月線（20 日線 {ma20:,.0f}）")
    if weak and c[-2] <= p10 and c[-1] > ma10:
        out.append(f"站回 10 日線 {ma10:,.0f}")
    # 只在「剛好第 2 根紅」那天通知（前一天之前不是紅），避免連漲時每天重複
    if weak and c[-1] > c[-2] > c[-3] and c[-3] <= c[-4] and c[-1] > ma5:
        out.append(f"連 2 天收紅，站上 5 日線 {ma5:,.0f}")
    f0 = inst(tdays[0]).get("外資及陸資(不含外資自營商)")
    if f0 and f0 > 0:
        prev_sign, prev_n, prev_tot = foreign_streak(tdays[1:])
        if prev_sign is False and prev_n >= 3:
            out.append(f"外資由賣轉買（之前連賣 {prev_n} 天、{fmt_yi(prev_tot)}，今天買 {fmt_yi(f0)}）")
    if v["crash"] is not None:
        y = v33_status(tdays[1])["crash"]
        if y is not None and y >= 6 and v["crash"] <= 5:
            out.append(f"危險係數降溫 {y} → {v['crash']}")
    return out


def v33_positions():
    if not V33:
        return None, []
    try:
        p = json.load(open(os.path.join(V33, "portfolio.json"), encoding="utf-8"))
    except Exception:
        return None, []
    return p.get("positions", {}), p.get("closed_trades", [])


def pnl_line(name, h, px):
    """預估損益比照券商畫面：市值 − 持有成本 − 賣出手續費（0.1425% 全額預扣）− 證交稅（ETF 0.1%／個股 0.3%）"""
    if px is None:
        return f"• {name}：無資料"
    mv = px * h["shares"]
    hold = h.get("hold_cost") or h["shares"] * h["cost"] * 1.001425      # 缺券商持有成本時以買進手續費估算
    fee = max(mv * 0.001425, 20)
    tax = mv * h.get("tax_rate", 0.001)
    pnl = mv - hold - fee - tax
    return f"• {name}：收 {px:,.2f}｜{h['shares']:,} 股 均價 {h['cost']:,} → {pnl / hold * 100:+.1f}%，預估損益 {pnl:+,.0f} 元（已扣費稅）"


def evening(day):
    rows = taiex_rows(day)
    if not rows or rows[-1][0] != day:
        log(NAME, f"evening {day} 不是交易日或資料未出，略過")
        return None
    closes = [r[2] for r in rows]
    amts = [r[1] for r in rows]
    _, amt, idx, chg = rows[-1]
    pct = chg / (idx - chg) * 100
    ma20, ma60 = sum(closes[-20:]) / 20, sum(closes[-60:]) / min(60, len(closes))
    v5 = sum(amts[-6:-1]) / 5
    ins = inst(day)
    fz, inv, deal_h, total = (ins.get("外資及陸資(不含外資自營商)"), ins.get("投信"), ins.get("自營商(避險)"), ins.get("合計"))
    tdays = [r[0] for r in rows][::-1][:15]
    sign, n, tot = foreign_streak(tdays)
    v = v33_status(day)
    try:
        rebound = rebound_signals(closes, tdays, v, day)
    except Exception as e:
        log(NAME, f"回穩訊號計算失敗 {e}")
        rebound = []
    pos, closed = v33_positions()
    today_closed = [t for t in closed if str(t.get("exit_date", "")).replace("-", "/") == f"{day:%Y/%m/%d}"]
    px = {c: stock_close(c, day) for c in ("0050", "2330", "0056", "00878", "00919")}

    notes = []
    if abs(pct) >= 2: notes.append("大盤大幅" + ("上漲" if pct > 0 else "下跌"))
    notes.append("站上月線" if idx > ma20 else "在月線之下")
    if idx < ma60: notes.append("跌破季線，空頭格局")
    if amt > v5 * 1.3: notes.append("爆量（量增 3 成以上）")
    if fz is not None and abs(fz) >= 5e10: notes.append("外資大" + ("買" if fz > 0 else "賣"))
    if n >= 3: notes.append(f"外資連 {n} 天" + ("買超" if sign else "賣超"))
    if v["crash"] is not None and v["crash"] >= 6: notes.append(f"危險係數 {v['crash']}，系統全面觀望")

    head = [f"🌙 晚間快報（腳本）{day:%m/%d}", ""]
    if rebound:
        head += ["🟢 大盤回穩訊號"] + [f"• {s}" for s in rebound] + ["（短線轉強訊號，不保證是底部，建議分批）", ""]
    L = head + [
         f"📈 加權 {idx:,.2f}｜{chg:+,.2f} 點（{pct:+.2f}%）",
         f"• 成交 {amt/1e8:,.0f} 億（5 日均 {v5/1e8:,.0f} 億，{(amt/v5-1)*100:+.0f}%）",
         f"• 月線 {ma20:,.0f}（{(idx/ma20-1)*100:+.1f}%）｜季線 {ma60:,.0f}（{(idx/ma60-1)*100:+.1f}%）",
         "",
         f"🏦 三大法人 合計 {fmt_yi(total or 0)}",
         f"• 外資 {fmt_yi(fz or 0)}｜投信 {fmt_yi(inv or 0)}｜自營避險 {fmt_yi(deal_h or 0)}",
         f"• 外資已連 {n} 天{'買超' if sign else '賣超'}，累計 {fmt_yi(tot)}" if n else "• 外資連續天數：無資料",
         "",
         ] + ([
         "🤖 v33 晚盤：" + ("✅ 正常" if v["ok"] else ("⚠️ 異常，請查看" if v["exit"] is not None else "⏳ 還沒跑完或沒有紀錄")),
         f"• 模式 {v['mode'] or '—'}｜危險係數 {v['crash'] if v['crash'] is not None else '—'}"
         + (f"（{v['level']}）" if v["level"] else "")
         + (f"｜早盤 {v['morning_crash']}" if v["morning_crash"] is not None and v["morning_crash"] != v["crash"] else ""),
         f"• 持倉 {len(pos or {})} 檔" + (f"：{', '.join(pos.keys())}" if pos else "（空手）")
         + (f"｜今日出場 {len(today_closed)} 筆" if today_closed else ""),
         f"• 影子：{v['shadow']}" if v["shadow"] else "",
         ""] if V33 else []) + ["💼 你的部位"]
    for code in ("0050", "2330"):
        h = HOLD[code]
        L.append(pnl_line(h["name"], h, (px.get(code) or {}).get("close")))
    p56 = px.get("0056")
    if p56:
        h56 = HOLD["0056"]
        lines = f"（-10% 線 {h56['buy_lines'][0]}，-15% 線 {h56['buy_lines'][1]}）"
        if h56.get("shares"):
            L.append(pnl_line("0056", h56, p56["close"]) + lines)
        else:
            L.append(f"• 0056：收 {p56['close']}" + lines)
    for code in ("00878", "00919"):
        h = HOLD.get(code)
        if h and h.get("shares"):
            L.append(pnl_line(h["name"], h, (px.get(code) or {}).get("close")))
    if notes:
        L += ["", "📝 " + "；".join(notes)]
    L += ["", "數據為主，解讀與新聞由 Claude 補充。不是買賣建議。"]
    msg = "\n".join(x for x in L if x is not None)
    msg = re.sub(r"\n{3,}", "\n\n", msg)
    data = dict(kind="evening", day=str(day), taiex=idx, chg=chg, pct=round(pct, 2), amount=amt, v5=v5, ma20=ma20, ma60=ma60,
                foreign=fz, trust=inv, total=total, foreign_streak=[sign, n, tot], v33=v, positions=list((pos or {}).keys()),
                closed_today=today_closed, notes=notes, rebound=rebound)
    return msg, data


# ── 美股＋夜盤 ───────────────────────────────────────────
def yahoo(sym):
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1d&range=10d"))
    r = j["chart"]["result"][0]
    c = [x for x in r["indicators"]["quote"][0]["close"]]
    ts = r["timestamp"]
    pairs = [(t, x) for t, x in zip(ts, c) if x is not None]
    (t1, last), (_, prev) = pairs[-1], pairs[-2]
    return dict(date=datetime.fromtimestamp(t1).date(), close=last, pct=(last / prev - 1) * 100)


def night_session(day):
    body = urllib.parse.urlencode(dict(queryType=2, marketCode=1, commodity_id="TX", MarketCode=1,
                                       commodity_idt="TX", queryDate=f"{day:%Y/%m/%d}")).encode()
    t = get("https://www.taifex.com.tw/cht/3/futDailyMarketReport", data=body)
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
    i = t.find("盤後交易時段行情表")
    if i < 0:
        return None
    m = re.search(r"TX (\d{6}) (\d+) (\d+) (\d+) (\d+) [▲▼]?([+-]?\d+) [▲▼]?([+-]?[\d.]+)% (\d+)", t[i:])
    if not m:
        return None
    seg = t[i + m.start(): i + m.end()]
    down = "▼" in seg
    chg, pct = abs(float(m[6])), abs(float(m[7]))
    if down:
        chg, pct = -chg, -pct
    return dict(month=m[1], open=int(m[2]), high=int(m[3]), low=int(m[4]), last=int(m[5]), chg=chg, pct=pct, vol=int(m[8]))


# 美股持倉：代號 -> (股數, 總成本美元，含手續費)。以下為範例，請改成自己的
US_HOLDINGS = {"QQQM": (10, 2500.0), "SPYM": (20, 1800.0), "VT": (5, 700.0)}


def morning(day):
    syms = [("^GSPC", "S&P500"), ("^IXIC", "那指"), ("^DJI", "道瓊"), ("^SOX", "費半"), ("^VIX", "VIX"),
            ("^TNX", "10年債"), ("DX-Y.NYB", "美元指數"), ("TSM", "TSM ADR"), ("NVDA", "NVDA"),
            ("QQQM", "QQQM"), ("SPYM", "SPYM"), ("VT", "VT"), ("TWD=X", "台幣")]
    q = {}
    for s, n in syms:
        try:
            q[s] = yahoo(s)
        except Exception:
            q[s] = None
    us_day = q["^GSPC"]["date"] if q.get("^GSPC") else None
    try:
        last = json.load(open(LAST.replace(".json", "_morning.json"), encoding="utf-8"))
    except Exception:
        last = {}
    monday = day.weekday() == 0   # 週一也發晨報（週末沒有新交易日，重發上週五收盤回顧）
    if us_day and last.get("us_day") == str(us_day) and not monday:
        log(NAME, f"morning 美股 {us_day} 已報過（休市），略過")
        return None

    def f(s, nd=2, unit=""):
        x = q.get(s)
        return f"{x['close']:,.{nd}f}{unit}（{x['pct']:+.2f}%）" if x else "—"

    ns = None
    try:
        ns = night_session(day)
    except Exception as e:
        log(NAME, f"夜盤抓取失敗 {e}")
    rows = taiex_rows(day - timedelta(days=1), months=1)
    tw_close = rows[-1][2] if rows else None
    p2330 = None
    try:
        p2330 = stock_close("2330", day - timedelta(days=1))
    except Exception:
        pass
    prem = None
    if q.get("TSM") and q.get("TWD=X") and p2330:
        adr = q["TSM"]["close"] / 5 * q["TWD=X"]["close"]
        prem = (adr, (adr / p2330["close"] - 1) * 100, p2330["close"])

    if us_day and monday:
        title = f"☀️ 晨報數據（腳本）{day:%m/%d}｜週末無新交易日，以下為上週五美股收盤回顧（美股 {us_day:%m/%d} 收盤）"
    elif us_day:
        title = f"☀️ 晨報數據（腳本）{day:%m/%d}｜美股 {us_day:%m/%d} 收盤"
    else:
        title = f"☀️ 晨報數據（腳本）{day:%m/%d}"
    L = [title,
         "",
         "🇺🇸 美股",
         f"• S&P500 {f('^GSPC')}｜那指 {f('^IXIC')}",
         f"• 道瓊 {f('^DJI')}｜費半 {f('^SOX')}",
         f"• VIX {f('^VIX')}｜10年債 {f('^TNX', 2, '%')}｜美元 {f('DX-Y.NYB')}",
         f"• TSM ADR {f('TSM')}｜NVDA {f('NVDA')}",
         "",
         "🌙 台指期夜盤"]
    if ns:
        L.append(f"• 近月 TX 收 {ns['last']:,}，{ns['chg']:+,.0f} 點（{ns['pct']:+.2f}%），區間 {ns['low']:,}～{ns['high']:,}")
        if tw_close:
            L.append(f"• 換算加權約 {tw_close * (1 + ns['pct'] / 100):,.0f}（昨收 {tw_close:,.0f}），偏{'多' if ns['pct'] > 0.3 else '空' if ns['pct'] < -0.3 else '平'}開")
    else:
        L.append("• 夜盤資料未取得")
    if prem:
        L.append(f"• 台積電 ADR 換算 {prem[0]:,.0f} 元，比昨收 {prem[2]:,.0f} 溢價 {prem[1]:+.1f}%")
    L += ["", "💼 你的美股持倉"]
    tot_v = tot_c = 0.0
    for sym, (sh, cost) in US_HOLDINGS.items():
        x = q.get(sym)
        if not x:
            L.append(f"• {sym}：—")
            continue
        val = x["close"] * sh
        pl = val - cost
        tot_v += val
        tot_c += cost
        L.append(f"• {sym} {x['close']:,.2f}（{x['pct']:+.2f}%）｜{sh} 股｜均價 {cost / sh:,.2f}｜損益 {pl:+,.2f}（{pl / cost * 100:+.2f}%）")
    if tot_c:
        L.append(f"• 合計 市值 {tot_v:,.2f}｜成本 {tot_c:,.2f}｜損益 {tot_v - tot_c:+,.2f}（{(tot_v / tot_c - 1) * 100:+.2f}%）美元")
    L += [f"• 台幣 {f('TWD=X', 3)}（數字越大＝台幣越弱）",
          "", "Fed、經濟數據、財報等新聞解讀由 Claude 接著補充。不是買賣建議。"]
    msg = "\n".join(L)
    data = dict(kind="morning", day=str(day), us_day=str(us_day), quotes={k: (v and dict(close=v["close"], pct=round(v["pct"], 2))) for k, v in q.items()},
                night=ns, tsm_premium=prem)
    return msg, data


def main():
    args = sys.argv[1:]
    day = date.today()
    if "--date" in args:
        day = datetime.strptime(args[args.index("--date") + 1], "%Y%m%d").date()
    dry = "--dry" in args
    mode = "morning" if "--morning" in args else "evening"
    res = morning(day) if mode == "morning" else evening(day)
    if not res:
        return
    msg, data = res
    path = LAST.replace(".json", "_morning.json") if mode == "morning" else LAST
    if not dry:
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, default=str, indent=1)
        send(msg)
    else:
        print(msg)
    log(NAME, f"{mode} {day} {'dry' if dry else '已發送'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(NAME, f"錯誤 {type(e).__name__}: {e}")
        if "--dry" in sys.argv:
            raise
