"""
台積電 2330 盯盤（唯讀，0-token）＋加碼參考價（價位與持倉皆為範例，請改成自己的）
Windows 工作排程器：
  盤中  週一到週五 09:03 起每 10 分鐘，跑到 13:30：python run.py
  收盤  週一到週五 13:40 一次：python run.py --eod
  試跑  python run.py --dry / python run.py --eod --dry（不寫 state、不發訊息）

跌破 2280（近 60 日低點）、加碼參考價 2200／2070／1940（距一年高點 -15/-20/-25%），或站回 2392（120 日線）／2432（月線）／2400（範例均價）才發 Telegram。
2026-11-10 起改用 common/watchlib.py（機制移植自高股息 divalert）：價位提醒「未重置前不重發」＋
價位重置 +3%、波段新低、止跌訊號、除息備註、收盤總覽（細節見 watchlib 檔頭）。
舊版備份：run.py.bak_20261110。只查價，不下單、不碰任何交易程式。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "common"))
import watchlib  # noqa: E402

CFG = dict(
    name="watch2330", code="2330", yf="2330.TW", label="台積電 2330",
    title="📊 台積電盯盤提醒（腳本）",
    state=os.path.join(HERE, "state.json"),
    cost=2400.0, shares=100,   # 範例持倉，請改成自己的
    levels=[  # (價位, 方向, 說明)
        (2280.0, "below", "跌破近 60 日低點 2,280（支撐）"),
        (2200.0, "below", "第 1 批加碼參考價 2,200（距一年高點 -15%）"),
        (2070.0, "below", "第 2 批加碼參考價 2,070（-20%）"),
        (1940.0, "below", "第 3 批加碼參考價 1,940（-25%）"),
        (2392.0, "above", "站回 120 日線 2,392"),
        (2432.0, "above", "站回月線 2,432"),
        (2400.0, "above", "回到你的均價 2,400"),
    ],
    addon=[2200.0, 2070.0, 1940.0],
    below_inclusive=False,     # 舊版 2330 用 最低 < 價位
    buy_hint="分批進場，建議以收盤確認或等止跌訊號。",
)

if __name__ == "__main__":
    watchlib.main(CFG)
