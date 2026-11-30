"""
共用：用 Telegram bot 發訊息給自己（0-token 排程腳本專用）

token 與 chat_id 從環境變數 TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID 讀取，不要寫進程式碼，不要上傳。
"""
import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, date

CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")


def _token():
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not tok:
        raise RuntimeError("找不到環境變數 TELEGRAM_BOT_TOKEN")
    return tok


def send(text):
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{_token()}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r).get("ok", False)


def log(name, msg):
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, f"{name}.log"), "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")


# ───────── 異常通知（2026-11-16 加：一天同一類只發一次；狀態放獨立檔，不碰各腳本自己的 state） ─────────
NOTICE_FILE = os.path.join(LOG_DIR, "notice_state.json")


def _load_notice():
    try:
        with open(NOTICE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_notice(d):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(NOTICE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def notify_once(key, text):
    """同一個 key 一天只發一次；發送成功才記錄。任何錯誤都吞掉（通知本身不能讓腳本再出錯）。"""
    today = date.today().isoformat()
    try:
        d = _load_notice()
        if d.get(key) == today:
            return False
        ok = send(text)
        if ok:
            d = _load_notice()
            d[key] = today
            _save_notice(d)
        return bool(ok)
    except Exception:
        return False


def bump_fail(name):
    """報價來源連續失敗次數 +1（跨日重算），回傳目前次數。"""
    today = date.today().isoformat()
    d = _load_notice()
    rec = d.get(f"{name}:qfail") or {}
    n = (rec.get("n", 0) + 1) if rec.get("date") == today else 1
    d[f"{name}:qfail"] = {"date": today, "n": n}
    _save_notice(d)
    return n


def clear_fail(name):
    d = _load_notice()
    if f"{name}:qfail" in d:
        del d[f"{name}:qfail"]
        _save_notice(d)
