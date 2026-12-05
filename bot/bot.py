import os
from datetime import datetime
import pytz
import requests
import yfinance as yf

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
FORCE_OPEN = os.environ.get("FORCE_OPEN", "false").lower() == "true"

PARIS_TZ = pytz.timezone("Europe/Paris")

SB_HEADERS = {
    "apikey": SUPABASE_ANON_KEY,
    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation",
}


def log(msg: str) -> None:
    now_str = datetime.now(PARIS_TZ).strftime("%H:%M:%S")
    line = f"[{now_str}] {msg}"
    print(line, flush=True)

    if SUPABASE_URL and SUPABASE_ANON_KEY:
        try:
            requests.post(
                f"{SUPABASE_URL}/rest/v1/bot_logs",
                headers=SB_HEADERS,
                json={"message": line},
                timeout=10,
            )
        except Exception:
            pass


def sb_get(path: str) -> list[dict]:
    resp = requests.get(f"{SUPABASE_URL}/rest/v1/{path}", headers=SB_HEADERS, timeout=15)
    resp.raise_for_status()
    return resp.json()


def get_bot_config() -> bool:
    rows = sb_get("bot_config?id=eq.1&select=is_running")
    return bool(rows and rows[0].get("is_running"))


def get_watchlist() -> list[dict]:
    return sb_get("watchlist_items?order=id.asc")


def get_positions() -> list[dict]:
    return sb_get("positions?order=id.asc")


def open_position(ticker: str, exchange: str, qty: int, entry_price: float, stop_loss_pct: float) -> None:
    payload = {
        "ticker": ticker,
        "exchange": exchange,
        "quantity": qty,
        "entry_price": round(entry_price, 4),
        "stop_loss_pct": stop_loss_pct,
    }
    resp = requests.post(f"{SUPABASE_URL}/rest/v1/positions", headers=SB_HEADERS, json=payload, timeout=15)
    resp.raise_for_status()


def close_position(position_id: int) -> None:
    resp = requests.delete(f"{SUPABASE_URL}/rest/v1/positions?id=eq.{position_id}", headers=SB_HEADERS, timeout=15)
    resp.raise_for_status()


def get_currency_symbol(exchange: str) -> str:
    if exchange in ("NASDAQ", "NYSE"):
        return "$"
    if exchange == "LSE":
        return "£"
    return "€"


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


def to_yf_symbol(ticker: str, exchange: str) -> str:
    t = ticker.upper().strip()
    ex = exchange.upper().strip()
    suffix_map = {
        "EURONEXT": ".PA",
        "XETRA": ".DE",
        "LSE": ".L",
    }
    if "." in t:
        return t
    return f"{t}{suffix_map.get(ex, '')}"


def fetch_price_and_sma20(yf_symbol: str) -> tuple[float | None, float | None]:
    hist = yf.Ticker(yf_symbol).history(period="2mo", interval="1d")
    if hist is None or hist.empty or "Close" not in hist:
        return None, None
    closes = hist["Close"].dropna()
    if closes.empty:
        return None, None
    last_price = float(closes.iloc[-1])
    sma20 = float(closes.tail(20).mean()) if len(closes) >= 20 else float(closes.mean())
    return last_price, sma20


def fetch_stock_name(yf_symbol: str, fallback: str) -> str:
    try:
        info = yf.Ticker(yf_symbol).info
        return info.get("shortName") or info.get("longName") or fallback
    except Exception:
        return fallback


def update_watchlist_name(item_id: int, name: str) -> None:
    resp = requests.patch(
        f"{SUPABASE_URL}/rest/v1/watchlist_items?id=eq.{item_id}",
        headers=SB_HEADERS,
        json={"name": name},
        timeout=15,
    )
    resp.raise_for_status()


def main() -> None:
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        raise RuntimeError("Variables SUPABASE_URL ou SUPABASE_ANON_KEY manquantes.")

    if not get_bot_config():
        log("⏸️ Bot en pause sur l'interface — aucune analyse lancée.")
        return

    items = get_watchlist()
    if not items:
        log("📭 Watchlist vide — ajoutez au moins une action sur le tableau de bord.")
        return

    positions = get_positions()
    pos_by_ticker = {p["ticker"].upper(): p for p in positions}

    for item in items:
        ticker = str(item["ticker"]).upper()
        exchange = str(item["exchange"]).upper()
        budget = float(item["budget"])
        stop_loss_pct = float(item["stop_loss"])
        cur = get_currency_symbol(exchange)

        if not FORCE_OPEN and not is_market_open(exchange):
            log(f"🔒 {ticker} ({exchange}) : marché actuellement fermé.")
            continue

        yf_sym = to_yf_symbol(ticker, exchange)

        stock_name = item.get("name")
        if not stock_name:
            stock_name = fetch_stock_name(yf_sym, ticker)
            if stock_name != ticker:
                update_watchlist_name(int(item["id"]), stock_name)

        label = f"{stock_name} ({ticker})" if stock_name and stock_name != ticker else ticker

        price, sma20 = fetch_price_and_sma20(yf_sym)
        if price is None or price <= 0 or sma20 is None:
            log(f"⚠️ {label} ({yf_sym}) : impossible de récupérer le cours boursier.")
            continue

        existing = pos_by_ticker.get(ticker)

        # 1. Vérification du Stop-Loss si une position est ouverte
        if existing:
            entry_price = float(existing["entry_price"])
            qty = int(existing["quantity"])
            stop_price = entry_price * (1.0 - stop_loss_pct / 100.0)
            perf_pct = ((price - entry_price) / entry_price) * 100.0

            if price <= stop_price:
                close_position(int(existing["id"]))
                log(
                    f"🔴 VENTE STOP-LOSS {ticker} : {qty} action(s) vendue(s) à {price:.2f} {cur} "
                    f"(Perf : {perf_pct:+.2f} % vs entrée {entry_price:.2f} {cur})"
                )
            else:
                log(
                    f"📊 SUIVI {ticker} (x{qty}) : {price:.2f} {cur} "
                    f"({perf_pct:+.2f} % vs entrée {entry_price:.2f} {cur} | Stop-Loss à {stop_price:.2f} {cur})"
                )
            continue

        # 2. Règle d'achat simple : prix sous la SMA20 et budget suffisant pour >= 1 action
        qty = int(budget // price)
        if qty < 1:
            log(
                f"💸 {ticker} ({exchange}) : cours à {price:.2f} {cur}, "
                f"budget max de {budget:.2f} {cur} insuffisant pour 1 action."
            )
            continue

        if price < sma20:
            stop_price = price * (1.0 - stop_loss_pct / 100.0)
            total_cost = qty * price
            open_position(ticker, exchange, qty, price, stop_loss_pct)
            log(
                f"🟢 ACHAT SIMULÉ {ticker} : {qty} action(s) à {price:.2f} {cur} "
                f"(Total : {total_cost:.2f} {cur} | Moyenne 20j : {sma20:.2f} {cur} | Stop-Loss fixé à {stop_price:.2f} {cur})"
            )
        else:
            log(
                f"⏳ {ticker} ({exchange}) : {price:.2f} {cur} — "
                f"Pas d'achat (cours au-dessus de la moyenne 20j à {sma20:.2f} {cur})"
            )


if __name__ == "__main__":
    main()
