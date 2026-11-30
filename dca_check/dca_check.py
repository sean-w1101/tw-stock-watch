# 加碼條件提醒（只算條件、只輸出建議；不連券商、不下單、不讀任何金鑰）
import os, sys, json, subprocess, re, requests, urllib3
from datetime import date, datetime
import yfinance as yf
urllib3.disable_warnings()
HERE=os.path.dirname(os.path.abspath(__file__))
CFG=json.load(open(os.path.join(HERE,"config.json"),encoding="utf8"))
SF=os.path.join(HERE,"state.json")
ST=json.load(open(SF,encoding="utf8")) if os.path.exists(SF) else dict(batches=[],limitdown={},last_run="")
out=dict(errors=[])
# 大盤
h=yf.Ticker("^TWII").history(period="6mo",auto_adjust=False)
if len(h)<30: print(json.dumps(dict(errors=["TAIEX 資料不足"]),ensure_ascii=False)); sys.exit(0)
today=h.index[-1].date().isoformat(); c=h["Close"].tolist(); lo=h["Low"].tolist(); hi=h["High"].tolist()
out.update(date=today,taiex=round(c[-1],2),chg_pct=round((c[-1]/c[-2]-1)*100,2))
if today==datetime.now().date().isoformat() and datetime.now().hour<14: out["errors"].append("尚未收盤，資料為盤中")
INTRA="--intraday" in sys.argv
if INTRA:
    s2={}
    s2["今天盤中沒再破昨日低點"]=bool(lo[-1]>lo[-2])
    s2["盤中翻紅(高於昨收)"]=bool(c[-1]>c[-2])
    try:
        r=requests.get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",timeout=30,verify=False).json()
        n=0
        for d in r:
            try:
                if len(d["Code"])==4 and d["Code"].isdigit():
                    cp=float(d["ClosingPrice"]); ch=float(d["Change"])
                    if cp>0 and ch/(cp-ch)<=-0.094: n+=1
            except Exception: pass
        ad=r[0].get("Date","") if r else ""; adi=f"{int(ad[:-4])+1911}-{ad[-4:-2]}-{ad[-2:]}" if len(ad)>=7 else ""
        if adi and adi!=today:
            ST["limitdown"][adi]=n; out["limit_down_prev_close"]=n; out["limit_down_now"]=None
            s2["跌停家數收斂"]=None   # 盤中 API 還是上一個交易日資料，無法即時判斷
        else:
            out["limit_down_now"]=n; s2["跌停家數收斂"]=None
    except Exception as e:
        out["errors"].append(f"跌停家數取得失敗:{str(e)[:60]}"); s2["跌停家數收斂"]=None
    out["mode"]="intraday"; out["signals"]=s2; sc=sum(1 for v in s2.values() if v); out["score"]=sc
    out["intraday_alert"]=bool(sc>=2 and ST.get("intraday_alert_date")!=today and not any("尚未" in e for e in []))
    if out["intraday_alert"]:
        ST["intraday_alert_date"]=today; json.dump(ST,open(SF,"w",encoding="utf8"),ensure_ascii=False,indent=1)
    out["errors"]=[e for e in out["errors"] if "尚未收盤" not in e]
    print(json.dumps(out,ensure_ascii=False,indent=1)); sys.exit(0)
sig={}
# a) 不再破前低：近2日最低都高於「更早20日」最低
prior=min(lo[-22:-2]); sig["不再破前低(連2天)"]=bool(lo[-1]>prior and lo[-2]>prior)
# c) 收盤站回前一日高點
sig["收盤>前一日高點"]=bool(c[-1]>hi[-2])
# b) 跌停家數收斂
try:
    r=requests.get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",timeout=30,verify=False).json()
    n=0
    for d in r:
        try:
            if len(d["Code"])==4 and d["Code"].isdigit():
                cp=float(d["ClosingPrice"]); ch=float(d["Change"]); 
                if cp>0 and ch/(cp-ch)<=-0.094: n+=1
        except Exception: pass
    api_date=r[0].get("Date","") if r else ""
    ad=r[0].get("Date","") if r else ""; adi=f"{int(ad[:-4])+1911}-{ad[-4:-2]}-{ad[-2:]}" if len(ad)>=7 else ""
    if adi!=today:
        out["errors"].append(f"跌停家數資料尚未更新（API 日期 {adi}）"); sig["跌停家數收斂"]=None
        if adi: ST["limitdown"][adi]=n
    else:
        ST["limitdown"][today]=n; out["limit_down_count"]=n
        prev=[ST["limitdown"][k] for k in sorted(ST["limitdown"]) if k<today]
        sig["跌停家數收斂"]=bool(prev and (n<=0.5*prev[-1] or n<=20))
except Exception as e:
    out["errors"].append(f"跌停家數取得失敗:{str(e)[:60]}"); sig["跌停家數收斂"]=None
# d) 外資現貨賣超縮到 -300億內
try:
    CHIPS=os.path.join(HERE,"..","market_chips.py")   # 籌碼摘要腳本（輸出每日外資現貨億元）；找不到就略過這個訊號
    if not os.path.exists(CHIPS): raise FileNotFoundError("找不到 ../market_chips.py，略過外資訊號")
    t=subprocess.run([sys.executable,"-X","utf8",CHIPS,"5"],capture_output=True,text=True,timeout=120,encoding="utf8").stdout
    rows=[l.split() for l in t.splitlines() if re.match(r"^\d{4}-\d\d-\d\d",l)]
    if rows and rows[-1][0]==today:
        fv=float(rows[-1][1].replace(",","")); out["foreign_cash_100m"]=fv; sig["外資賣超縮到-300億內"]=bool(fv>-300)
    else: sig["外資賣超縮到-300億內"]=None; out["errors"].append("籌碼尚缺今天")
except Exception as e:
    out["errors"].append(f"籌碼失敗:{str(e)[:60]}"); sig["外資賣超縮到-300億內"]=None
out["signals"]=sig; score=sum(1 for v in sig.values() if v); out["score"]=score
# 批次判斷
done=ST["batches"]; nb=len(done); out["batches_done"]=nb
elig=False; why=""
if nb>=len(CFG["batches"]): why="三批都完成，剩預備金 %s"%CFG["reserve"]
else:
    if nb==0:
        elig=score>=CFG["need_signals"]; why=f"止跌訊號 {score}/{CFG['need_signals']}"
    else:
        last=done[-1]; days=(date.fromisoformat(today)-date.fromisoformat(last["date"])).days
        first=done[0]["taiex"]; fd=(c[-1]/first-1)*100; ld=(c[-1]/last["taiex"]-1)*100
        out["drop_from_first_pct"]=round(fd,1); out["drop_from_last_pct"]=round(ld,1)
        if fd<=-CFG["pause_drop_pct_from_first"]-0: out["pause"]=f"加權較第1批已再跌 {fd:.1f}%，超過暫停線，先停下來重新評估再買"
        ok_gap=days>=CFG["min_days_between_batches"]*7/5 or days>=CFG["min_days_between_batches"]
        elig=ok_gap and (score>=CFG["need_signals"] or ld<=-CFG["extra_drop_pct_for_next_batch"]) and "pause" not in out
        why=f"距上批 {days} 天；止跌訊號 {score}；較上批大盤 {ld:+.1f}%"
out["eligible"]=bool(elig); out["why"]=why
if elig and nb<len(CFG["batches"]):
    b=CFG["batches"][nb]; lines=[]; px={}
    for k in b["alloc"]:
        p=yf.Ticker(k+".TW").history(period="5d",auto_adjust=False)["Close"].iloc[-1]; px[k]=float(p)
        sh=int(b["amount"]*b["alloc"][k]/p); lines.append(f"{k} 約 {sh} 股 @{p:.2f}（約 {sh*p:,.0f}）")
    out["suggest"]=dict(batch=b["name"],amount=b["amount"],lines=lines)
    # 台積電含 0050 曝險檢查
    hold=dict(CFG["holdings"]); 
    for k,l in zip(b["alloc"],lines): hold[k]=hold.get(k,0)+int(l.split("約 ")[1].split(" 股")[0])
    allp={k:float(yf.Ticker(k+".TW").history(period="5d",auto_adjust=False)["Close"].iloc[-1]) for k in hold}
    tot=sum(hold[k]*allp[k] for k in hold); ts=hold["2330"]*allp["2330"]+CFG["tsmc_weight_in_0050"]*hold["0050"]*allp["0050"]
    out["tsmc_lookthrough_pct_after"]=round(ts/tot*100,1)
    out["tsmc_cap_ok"]=bool(ts/tot*100<=CFG["tsmc_lookthrough_cap_pct"])
ST["last_run"]=today
json.dump(ST,open(SF,"w",encoding="utf8"),ensure_ascii=False,indent=1)
print(json.dumps(out,ensure_ascii=False,indent=1))
