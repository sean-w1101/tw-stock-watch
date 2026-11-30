# 台股盯盤小工具（唯讀）

用 Python 查報價（Yahoo／證交所），價位碰到設定值時用 Telegram 通知自己。
**只查價，不下單、不連券商。** 不是投資建議。

## 內容
- `watch2330/`：台積電 2330 盯盤
- `watch0050/`：0050 盯盤
- `divalert/`：0056／00878／00919 高股息 ETF 回檔提醒（距一年高點 -10%／-15%／-20%）
- `common/`：共用程式（報價、Telegram、盯盤邏輯）

## 使用前
1. `pip install yfinance pandas`
2. 到 `watch2330/run.py`、`watch0050/run.py`、`divalert/run.py` 把範例的持倉（`cost`、`shares`、`AVG_COST`）和價位改成自己的。檔案裡的數字都只是範例。
3. 設定環境變數（不要寫進程式碼、不要上傳）：
   - `TELEGRAM_BOT_TOKEN`：用 @BotFather 建 bot 取得
   - `TELEGRAM_CHAT_ID`：你自己的 chat id
4. 試跑（不發訊息、不寫狀態）：`python watch0050/run.py --dry`
5. 盤中提醒可用排程工具定時執行（例如平日 09:05 起每 10 分鐘），收盤總覽加 `--eod`。

## 注意
- 報價來源可能延遲或失敗，僅供參考。
- 請勿把 token、chat id、持倉資料提交到公開 repo。
