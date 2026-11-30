"""三大法人籌碼摘要（唯讀，只抓公開資料，不碰任何交易系統）。

用法：python market_chips.py [天數=5] [--json]
資料：證交所 BFI82U（現貨）、期交所 futContractsDate（臺股期貨）。
"""
import sys, re, json, time, ssl, datetime as dt
import urllib.request as u, urllib.parse as p

N = int(next((a for a in sys.argv[1:] if a.isdigit()), 5))
AS_JSON = "--json" in sys.argv
CTX = ssl.create_default_context()
UA = {"User-Agent": "Mozilla/5.0"}


def get(url, data=None):
    global CTX
    for _ in range(2):
        try:
            return u.urlopen(u.Request(url, data=data, headers=UA), timeout=30, context=CTX).read()
        except Exception as e:
            if "CERTIFICATE" in str(e).upper():
                CTX = ssl._create_unverified_context()   # 證交所憑證在部分 Windows 驗證失敗；僅讀公開資料
            else:
                time.sleep(2)
    raise RuntimeError("fetch failed: " + url)


def spot(day):
    j = json.loads(get(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate={day:%Y%m%d}&response=json"))
    if j.get("stat") != "OK" or not j.get("data"):
        return None
    out = {}
    for r in j["data"]:
        v = int(r[3].replace(",", "")) / 1e8
        if r[0].startswith("外資及"): out["foreign"] = round(v, 1)
        elif r[0].startswith("投信"): out["trust"] = round(v, 1)
        elif r[0].startswith("自營商(自行"): out["dealer"] = round(v, 1)
        elif r[0].startswith("自營商(避險"): out["dealer"] = round(out.get("dealer", 0) + v, 1)
    return out


def fut(day):
    b = get("https://www.taifex.com.tw/cht/3/futContractsDate",
            p.urlencode({"queryType": "1", "doQuery": "1", "queryDate": f"{day:%Y/%m/%d}"}).encode())
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", b.decode("utf-8", "ignore")))
    ms = [m.start() for m in re.finditer("臺股期貨", t)]
    if not ms: return None
    n = [int(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*", t[ms[-1]:ms[-1] + 1500])[:36]]
    if len(n) < 36: return None
    res = {}
    for k, name in enumerate(("dealer", "trust", "foreign")):
        g = n[k * 12:(k + 1) * 12]          # 交易6欄＋未平倉6欄：買口,買額,賣口,賣額,淨口,淨額
        res[name] = dict(long=g[6], short=g[8], net=g[10])
    return res


def opt(day):
    """臺指選擇權（TXO）外資未平倉：買權／賣權的買方、賣方口數與淨額（千元）"""
    b = get("https://www.taifex.com.tw/cht/3/callsAndPutsDate",
            p.urlencode({"queryType": "1", "doQuery": "1", "queryDate": f"{day:%Y/%m/%d}"}).encode())
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", b.decode("utf-8", "ignore")))
    i = t.find("買權 自營商")
    j = t.find("電子選擇權", i)
    if i < 0 or j < 0: return None
    blk = t[i:j]
    k = blk.find("賣權")
    res = {}
    for side, seg in (("call", blk[:k]), ("put", blk[k:])):
        m = re.search(r"外資\s+((?:-?\d[\d,]*\s*){12})", seg)
        if not m: return None
        g = [int(x.replace(",", "")) for x in m.group(1).split()]
        res[side] = dict(buy=g[6], sell=g[8], net=g[10], net_amt=g[11])   # 未平倉；金額單位千元
    return res


rows = []
d = dt.date.today()
for _ in range(N * 3 + 6):
    if len(rows) >= N: break
    if d.weekday() < 5:
        try:
            s = spot(d)
            if s:
                f = fut(d)
                if f:
                    try: o = opt(d)
                    except Exception: o = None
                    rows.append(dict(date=str(d), spot=s, fut=f, opt=o))
        except Exception as e:
            print("skip", d, e, file=sys.stderr)
        time.sleep(1.2)
    d -= dt.timedelta(days=1)
rows.reverse()

if AS_JSON:
    print(json.dumps(rows, ensure_ascii=False, indent=1)); sys.exit()

print("日期        外資現貨   投信現貨   外資期淨口   投信期淨口  外資買權淨  外資賣權淨  (選擇權＝買方口數－賣方口數)")
for r in rows:
    o = r["opt"]
    oc = f"{o['call']['net']:+9,d}  {o['put']['net']:+9,d}" if o else "       --         --"
    print(f"{r['date']}  {r['spot']['foreign']:+9.1f}  {r['spot']['trust']:+9.1f}  {r['fut']['foreign']['net']:+10,d}  {r['fut']['trust']['net']:+10,d}  {oc}")
if len(rows) >= 2:
    a, b = rows[0], rows[-1]
    fd = b["fut"]["foreign"]["net"] - a["fut"]["foreign"]["net"]
    ss = sum(r["spot"]["foreign"] for r in rows)
    print(f"\n區間外資現貨合計 {ss:+.1f} 億；外資期貨淨口變化 {fd:+,d}")
    z = rows[-1]
    if z["fut"]["foreign"]["net"] < 0 and z["spot"]["foreign"] < 0:
        print("判讀：外資現貨賣超＋期貨淨空 → 偏空，非單純避險")
    elif z["fut"]["foreign"]["net"] < 0 and z["spot"]["foreign"] > 0:
        print("判讀：外資現貨買超＋期貨淨空 → 較像避險")
    else:
        print("判讀：外資期貨偏多")
    o = z["opt"]
    if o:
        tilt = (o["call"]["net_amt"] - o["put"]["net_amt"]) / 1e5   # 億元
        print(f"外資選擇權：買權淨 {o['call']['net']:+,d} 口、賣權淨 {o['put']['net']:+,d} 口；"
              f"（買權淨金額－賣權淨金額）{tilt:+.2f} 億 → " + ("偏樂觀" if tilt > 0.3 else "偏防守" if tilt < -0.3 else "中性"))
        print("注意：結算日（週三、月結算）前後選擇權部位會因換倉失真，只作輔助。")
    print("（單位：現貨億元、期貨/選擇權口數；僅籌碼觀察，非進出場訊號）")
