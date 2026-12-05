import os
from datetime import datetime
import pytz
import requests

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
PARIS_TZ = pytz.timezone("Europe/Paris")

SB_HEADERS = {
    "apikey": SUPABASE_ANON_KEY,
    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
    "Content-Type": "application/json",
}


def log(msg: str) -> None:
    now_str = datetime.now(PARIS_TZ).strftime("%H:%M:%S")
    print(f"[{now_str}] {msg}", flush=True)


def get_bot_config() -> bool:
    url = f"{SUPABASE_URL}/rest/v1/bot_config?id=eq.1&select=is_running"
    resp = requests.get(url, headers=SB_HEADERS, timeout=10)
    resp.raise_for_status()
    rows = resp.json()
    return bool(rows and rows[0].get("is_running"))


def get_watchlist() -> list[dict]:
    url = f"{SUPABASE_URL}/rest/v1/watchlist_items?order=id.asc"
    resp = requests.get(url, headers=SB_HEADERS, timeout=10)
    resp.raise_for_status()
    return resp.json()


def is_market_open(exchange: str) -> bool:
    now_paris = datetime.now(PARIS_TZ)
    if now_paris.weekday() >= 5:
        return False

    minutes = now_paris.hour * 60 + now_paris.minute

    if exchange in ("EURONEXT", "XETRA", "LSE"):
        return (9 * 60) <= minutes <= (17 * 60 + 30)

    if exchange in ("NASDAQ", "NYSE"):
        return (15 * 60 + 30) <= minutes <= (22 * 60)

    return False


def main() -> None:
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise RuntimeError("Variables SUPABASE_URL ou SUPABASE_ANON_KEY manquantes.")

    if not get_bot_config():
        log("Bot en pause dans Supabase (is_running = false). Fin du cycle.")
        return

    items = get_watchlist()
    if not items:
        log("Watchlist vide. Fin du cycle.")
        return

    for item in items:
        ticker = str(item["ticker"]).upper()
        exchange = str(item["exchange"]).upper()
        budget = float(item["budget"])
        stop_loss = float(item["stop_loss"])

        if not is_market_open(exchange):
            log(f"{ticker} ({exchange}) : marché fermé.")
            continue

        log(f"[SIMULATION] {ticker} ({exchange}) ouvert | Budget max: {budget} | Stop-Loss: -{stop_loss}%")


if __name__ == "__main__":
    main()
