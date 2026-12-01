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

## 後來加入
- `dca_check/`：加碼條件檢查與「盤中預警：止跌跡象」。`python dca_check/dca_check.py` 收盤後算條件；加 `--intraday` 盤中看止跌訊號（盤中不再破昨低、翻紅等，當天只提醒一次）。只輸出 JSON，不下單。`config.json` 的資金、批次、持股皆為範例，請改成自己的。外資訊號需自備 `market_chips.py`，沒有就自動略過。需 `pip install yfinance requests`。
- `fx_watch/fx_watch.py`：美元／台幣換匯監控（永豐、玉山牌告 vs 近一年百分位，綠燈／黃燈／深綠燈才通知）。設 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`（可放同資料夾的 .env，需 python-dotenv），`python fx_watch/fx_watch.py --test` 測試。玉山減碼數字請依自己的優惠調整。

## 再後來加入
- `market_report/`：晨報／晚報數據。`python market_report/run.py --morning`（美股收盤、台指期夜盤、台積電 ADR 溢價、美股持倉損益）、`--evening`（加權、量能、均線、三大法人、持倉損益、大盤回穩訊號）。加 `--dry` 只印不發。持倉在 `market_report/holdings.json` 與 `run.py` 的 `US_HOLDINGS`（皆為範例，請改）。可選：設環境變數 `V33_DIR` 指向自己的交易系統資料夾才會多一段晚盤狀態，不設就略過。
- `market_chips.py`：三大法人籌碼摘要（外資／投信現貨、台指期淨口、外資選擇權），`python market_chips.py 5`；`dca_check` 的外資訊號會用它。
- `prompts/`：給 Claude Code 排程用的「晨報新聞解讀」「晚間加值分析」prompt 範本（需自己填路徑、chat_id、持倉）。沒有 Claude 的人可以只用上面的腳本。

## 再再後來加入
- `flight_tips/flight_tips.py`：機票便宜買法檢查表（離線，不查即時票價）。`python -X utf8 flight_tips/flight_tips.py --to 東京 --depart 2027-03-12 --back 2027-03-19`，依提前天數、月份、出發／回程星期給提示與前後 3 天替代日期，並附 Google Flights 連結。規則是經驗法則，實際價格請看價格日曆。
- `flight_watch/flight_watch.py`：機票價格日報（查 Google Flights 公開票價，唯讀）。每組日期查去程、回程最便宜的直飛，加總成來回價，與上次比較、記歷史最低、算多人合計。改檔內 `TRIP` 的目的地與日期組後 `python -X utf8 flight_watch/flight_watch.py --dry` 試跑。需 `pip install fast-flights`。
