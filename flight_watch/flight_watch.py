"""機票價格日報（唯讀：只查 Google Flights 公開票價，不訂票、不登入）。

查「單程去程 + 單程回程」各自最便宜的直飛班機，加總成來回價，
跟上次比、記歷史最低，比較多組日期，輸出一則可直接貼到 Telegram 的日報。

用法：
  python -X utf8 tools/flight_watch.py            # 查價、印日報、寫歷史
  python -X utf8 tools/flight_watch.py --dry      # 查價、印日報，不寫歷史
設定：改下面 TRIP（目的地、日期組、人數）。歷史存在 tools/flight_watch_history.json。
依賴：pip install fast-flights
注意：價格來自 Google Flights 即時顯示，可能延遲或查不到；單程相加不一定等於官網來回票價。
"""
import datetime as dt
import json
import os
import sys
import urllib.parse

import fast_flights as ff

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(HERE, "flight_watch_history.json")

TRIP = {
    "name": "福岡",
    "from": "TPE",
    "to": "FUK",
    "people": (6, 7),
    "nonstop": True,
    "groups": {"A": ("2027-02-24", "2027-02-28"), "B": ("2027-02-25", "2027-03-01")},
}
MOVE_PCT = 1.0  # 與上次相差超過這個百分比才算大漲大跌


def cheapest(date, a, b, nonstop):
    q = ff.create_query(
        flights=[ff.FlightQuery(date=date, from_airport=a, to_airport=b, max_stops=0 if nonstop else None)],
        trip="one-way", currency="TWD", language="zh-TW")
    best = None
    for f in ff.get_flights(q):
        if not f.price:
            continue
        if best is None or f.price < best[0]:
            s, e = f.flights[0], f.flights[-1]
            t1, t2 = s.departure.time, e.arrival.time
            best = (f.price, "、".join(f.airlines), f"{t1[0]:02d}:{t1[1]:02d}→{t2[0]:02d}:{t2[1]:02d}")
    return best


def gf_link(a, b, d1, d2, nonstop):
    q = f"Flights from {a} to {b} on {d1} through {d2}" + (" nonstop" if nonstop else "")
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(q) + "&curr=TWD&hl=zh-TW"


def load():
    try:
        return json.load(open(HIST, encoding="utf-8"))
    except Exception:
        return {}


def main():
    dry = "--dry" in sys.argv
    t = TRIP
    hist = load()
    no_prev = not any(v.get("last") for v in hist.values())
    today = dt.date.today().isoformat()
    lines, totals, links, flags = [], {}, [], []
    for g, (d1, d2) in t["groups"].items():
        try:
            out, back = cheapest(d1, t["from"], t["to"], t["nonstop"]), cheapest(d2, t["to"], t["from"], t["nonstop"])
        except Exception as e:
            lines += [f"【{g} 組】{d1} 去、{d2} 回", f"查價失敗：{str(e)[:60]}", ""]
            continue
        if not out or not back:
            lines += [f"【{g} 組】{d1} 去、{d2} 回", "查不到直飛班機（可能已售完或尚未開賣）", ""]
            continue
        tot = out[0] + back[0]
        totals[g] = tot
        h = hist.setdefault(g, {"last": None, "min_out": None, "min_back": None, "log": {}})
        prev = h["last"]
        dd = "（首次記錄）" if prev is None else f"（上次 {prev:,}，{tot - prev:+,}）"
        pct = 0 if not prev else (tot / prev - 1) * 100
        new_low = (h["min_out"] is None or out[0] < h["min_out"]) or (h["min_back"] is None or back[0] < h["min_back"])
        if h["min_out"] is not None and out[0] < h["min_out"]:
            flags.append(f"{g} 組去程創新低 {out[0]:,}")
        if h["min_back"] is not None and back[0] < h["min_back"]:
            flags.append(f"{g} 組回程創新低 {back[0]:,}")
        if abs(pct) >= MOVE_PCT:
            flags.append(f"{g} 組{'漲' if pct > 0 else '跌'} {abs(pct):.1f}%")
        mo = out[0] if h["min_out"] is None else min(h["min_out"], out[0])
        mb = back[0] if h["min_back"] is None else min(h["min_back"], back[0])
        lines += [
            f"【{g} 組】{d1} 去、{d2} 回",
            f"去程最便宜：{out[1]} {out[2]}，{out[0]:,}",
            f"回程最便宜：{back[1]} {back[2]}，{back[0]:,}",
            f"每人來回 {tot:,}{dd}",
            f"歷史最低：去程 {mo:,}／回程 {mb:,}",
            "　".join(f"{n} 人 {tot * n:,}" for n in t["people"]),
            "",
        ]
        links.append(f"{g} 組：{gf_link(t['from'], t['to'], d1, d2, t['nonstop'])}")
        h.update(last=tot, min_out=mo, min_back=mb)
        h["log"][today] = tot
    head = f"✈️ {t['name']}機票日報（{today[5:].replace('-', '/')}）"
    if not totals:
        print(head + "\n今天一組都沒查到，請稍後再試或手動看 Google Flights")
        return
    summary = "；".join(flags) if flags else "首次記錄，下次起才會跟前一次比較" if no_prev else "今天沒有大漲大跌（跟上次差不到 1%，也沒有創新低）"
    out_lines = [head, summary, ""] + lines
    if len(totals) >= 2:
        (ga, ta), (gb, tb) = sorted(totals.items(), key=lambda x: x[1])[:2]
        out_lines.append(f"👉 {ga} 組每人比 {gb} 組便宜 {tb - ta:,}（{t['people'][-1]} 人合計差 {(tb - ta) * t['people'][-1]:,}）\n")
    out_lines += links
    print("\n".join(out_lines))
    if not dry:
        json.dump(hist, open(HIST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
