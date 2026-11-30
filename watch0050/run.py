"""
0050 盯盤（唯讀，0-token）— 取代 Claude session cron 3ea31805
Windows 工作排程器：
  盤中  週一到週五 09:03 起每 10 分鐘，跑到 13:30：python run.py
  收盤  週一到週五 13:40 一次：python run.py --eod
  試跑  python run.py --dry / python run.py --eod --dry（不寫 state、不發訊息）

碰到加碼參考價（100／96／93）、均價（範例 100）、站回 120 日線 105.3 才發 Telegram。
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
    name="watch0050", code="0050", yf="0050.TW", label="0050",
    title="📉 0050 盯盤提醒（腳本）",
    state=os.path.join(HERE, "state.json"),
    cost=100.0, shares=1000,   # 範例持倉，請改成自己的
    levels=[  # (價位, 方向, 說明)
        (100.0, "above", "回到你的均價 100"),
        (100.0, "below", "跌破 100 整數關卡（第 1 批加碼參考價）"),
        (96.0,  "below", "跌到 96（第 2 批加碼參考價）"),
        (93.0,  "below", "跌到 93（第 3 批加碼參考價）"),
        (105.3, "above", "站回 120 日線 105.3"),
    ],
    addon=[100.0, 96.0, 93.0],
    below_inclusive=True,      # 舊版 0050 用 最低 <= 價位
    buy_hint="加碼參考價分批 100／96／93，建議以收盤價確認。",
)

if __name__ == "__main__":
    watchlib.main(CFG)
