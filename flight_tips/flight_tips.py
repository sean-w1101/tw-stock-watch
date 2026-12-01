"""機票便宜買法檢查器（離線小工具，不連網、不查即時票價）。

把那張「機票便宜買法」圖的規則寫成檢查表，並修正圖裡過時或太絕對的部分。
輸入出發日、回程日，它會告訴你：提前多久、月份淡旺季、出發／回程星期幾、
建議的前後 3 天換日期選項，最後給 Google Flights 連結（價格要自己看）。

用法：
  python -X utf8 tools/flight_tips.py --to 東京 --depart 2027-03-09 --back 2027-03-14
  python -X utf8 tools/flight_tips.py --to NRT --depart 2027-03-09        # 單程
  python -X utf8 tools/flight_tips.py --to 釜山 --depart 2027-05-04 --back 2027-05-08 --today 2027-01-10

注意：規則是「經驗法則」，各航線不同；真正的價格一定要看 Google Flights／Skyscanner 的價格日曆。
"""
import argparse
import datetime as dt
import urllib.parse

WD = "一二三四五六日"
PEAK_MONTHS = {7: "暑假旺季", 8: "暑假旺季（通常全年最貴）", 12: "年底旺季", 2: "春節前後多半偏貴（看年份）"}
LOW_MONTHS = {11: "多數航線偏淡季（日韓賞楓除外）", 3: "多數航線偏淡季（避開春假）", 5: "多半偏淡（避開連假）", 6: "多半偏淡（避開端午）"}


def lead_note(days):
    if days < 0:
        return 0, "出發日已過，請確認日期"
    if days < 7:
        return -2, f"只剩 {days} 天：此時多半越來越貴，別賭「清倉票」，看到能接受的價就訂"
    if days < 42:
        return -1, f"還有 {days} 天（不到 6 週）：偏晚，價格通常已升高"
    if days <= 133:
        return 2, f"還有 {days} 天（約 {days // 7} 週）：落在 6–19 週的甜蜜區"
    return 1, f"還有 {days} 天（{days // 7} 週）：很早，可先設價格追蹤，不必急著訂"


def month_note(d):
    if d.month in PEAK_MONTHS:
        return -1, f"{d.month} 月：{PEAK_MONTHS[d.month]}"
    if d.month in LOW_MONTHS:
        return 1, f"{d.month} 月：{LOW_MONTHS[d.month]}"
    return 0, f"{d.month} 月：一般月份"


def depart_score(d):
    w = d.weekday()
    if w in (6, 0, 1):
        return 1, "週日～週二出發：通常較便宜"
    if w in (4, 5):
        return -1, "週五、週六出發：通常較貴"
    return 0, "週三、週四出發：普通"


def back_score(d):
    w = d.weekday()
    if w in (0, 1, 2):
        return 1, "週一～週三回程：通常較便宜"
    if w in (4, 6):
        return -1, "週五、週日回程：通常較貴（返程潮）"
    return 0, "週四、週六回程：普通"


def parse(s):
    return dt.date.fromisoformat(s) if s else None


def gf_link(to, dep, back):
    q = f"Flights to {to} from TPE on {dep}" + (f" through {back}" if back else "")
    return "https://www.google.com/travel/flights?q=" + urllib.parse.quote(q)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", required=True, help="目的地（中文或機場代碼）")
    ap.add_argument("--depart", required=True)
    ap.add_argument("--back", default=None)
    ap.add_argument("--today", default=None, help="預設今天")
    a = ap.parse_args()

    today = parse(a.today) or dt.date.today()
    dep, back = parse(a.depart), parse(a.back)

    print(f"TPE → {a.to}｜出發 {dep}（週{WD[dep.weekday()]}）" + (f"｜回程 {back}（週{WD[back.weekday()]}）" if back else "｜單程"))
    print(f"今天 {today}\n")

    total = 0
    for fn, arg in ((lead_note, (dep - today).days), (month_note, dep), (depart_score, dep)):
        s, msg = fn(arg)
        total += s
        print(f"{'✅' if s > 0 else '⚠️' if s < 0 else '➖'} {msg}")
    if back:
        s, msg = back_score(back)
        total += s
        print(f"{'✅' if s > 0 else '⚠️' if s < 0 else '➖'} {msg}")
    print("ℹ️ 買票是星期幾影響很小（週二週日買比較便宜是舊說法），不用特地挑日子下單")
    print("ℹ️ 廉航要把行李、選位加進去比總價；轉機要把轉機時間與風險算進去\n")
    print(f"綜合：{total:+d}（越高越有利；只是經驗法則的加總，不是票價預測）")

    # 前後 3 天、保持天數不變的替代日期
    if back:
        stay = (back - dep).days
        opts = []
        for off in range(-3, 4):
            d1 = dep + dt.timedelta(days=off)
            if d1 <= today:
                continue
            d2 = d1 + dt.timedelta(days=stay)
            opts.append((depart_score(d1)[0] + back_score(d2)[0], off, d1, d2))
        opts.sort(key=lambda x: (-x[0], abs(x[1])))
        print("\n可考慮的替代日期（天數不變，依星期規則排序）：")
        for sc, off, d1, d2 in opts[:3]:
            print(f"  {d1}（週{WD[d1.weekday()]}）→ {d2}（週{WD[d2.weekday()]}） 星期分數 {sc:+d}" + ("  ← 原定" if off == 0 else ""))

    print("\n看實際票價：", gf_link(a.to, dep, back))
    print("小提醒：在 Google Flights 開「價格追蹤」，看到合理價就訂。")


if __name__ == "__main__":
    main()
