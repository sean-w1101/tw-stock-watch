"""
共用即時報價（唯讀）：先用 Yahoo，Yahoo 資料不是今天（例如 11/5 Yahoo 卡在前一天）就改用證交所 mis 即時報價。
回傳 dict(px, lo, hi, open, prev, src) 或 None（休市／抓不到）。
"""
import json
import ssl
import urllib.request
from datetime import datetime, date

UA = {"User-Agent": "Mozilla/5.0"}
# TWSE 憑證缺 Subject Key Identifier，Python 3.13+ 嚴格模式會擋；只關嚴格模式，照常驗證
_CTX = ssl.create_default_context()
_CTX.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)


def _yahoo(code):
    req = urllib.request.Request(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.TW?interval=1m&range=1d", headers=UA)
    m = json.load(urllib.request.urlopen(req, timeout=15, context=_CTX))["chart"]["result"][0]["meta"]
    if datetime.fromtimestamp(m.get("regularMarketTime", 0)).date() != date.today():
        return None
    return dict(px=m.get("regularMarketPrice"), lo=m.get("regularMarketDayLow"), hi=m.get("regularMarketDayHigh"),
                open=None, prev=m.get("chartPreviousClose"), src="yahoo")


def _f(x):
    try:
        v = float(str(x).split("_")[0])
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _twse(code):
    req = urllib.request.Request(f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_{code}.tw", headers=UA)
    arr = json.load(urllib.request.urlopen(req, timeout=15, context=_CTX)).get("msgArray", [])
    if not arr:
        return None
    x = arr[0]
    if x.get("d") != date.today().strftime("%Y%m%d"):
        return None
    # z = 最近成交價；剛好沒有成交時是 "-"，改用最佳買價
    px = _f(x.get("z")) or _f((x.get("trade") or {}).get("z")) or _f(x.get("b"))
    lo, hi = _f(x.get("l")), _f(x.get("h"))
    if px is None or lo is None:
        return None
    return dict(px=px, lo=min(lo, px), hi=max(hi or px, px), open=_f(x.get("o")), prev=_f(x.get("y")), src="twse")


LAST = {"all_failed": False}   # 最近一次 quote()：是否「所有來源都出錯（網路／憑證／被擋）」；來源正常回應但沒資料（休市）則為 False


def quote(code):
    errs = 0
    for fn in (_yahoo, _twse):
        try:
            q = fn(code)
            if q and q["px"] is not None:
                LAST["all_failed"] = False
                return q
        except Exception:
            errs += 1
            continue
    LAST["all_failed"] = errs == 2
    return None
