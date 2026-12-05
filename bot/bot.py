import os
from datetime import datetime
import pytz
import requests
import yfinance as yf
import json
from pathlib import Path
import numpy as np

RADAR_TICKERS_FILE = Path(__file__).resolve().parent.parent / "radar_tickers.json"
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")
FORCE_OPEN = os.environ.get("FORCE_OPEN", "false").lower() == "true"

PARIS_TZ = pytz.timezone("Europe/Paris")
MAX_RADAR_CAP = 5
VALID_PERIODS = {"1mo", "3mo", "6mo", "1y", "2y", "5y"}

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


def build_sparkline(closes, points: int = 20) -> list[float]:
    vals = [float(x) for x in closes.dropna().tolist() if float(x) > 0]
    if not vals:
        return []
    if len(vals) <= points:
        return [round(v, 4) for v in vals]
    idx = np.linspace(0, len(vals) - 1, points).round().astype(int)
    return [round(vals[i], 4) for i in idx]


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


def update_watchlist_name(item_id: int, name: str) -> None:
    resp = requests.patch(
        f"{SUPABASE_URL}/rest/v1/watchlist_items?id=eq.{item_id}",
        headers=SB_HEADERS,
        json={"name": name},
        timeout=15,
    )
    if not resp.ok:
        log(f"⚠️ Erreur mise à jour du nom (id={item_id}) : HTTP {resp.status_code}")
    resp.raise_for_status()


def open_position(ticker: str, name: str, exchange: str, qty: int, entry_price: float, stop_loss_pct: float) -> None:
    payload = {
        "ticker": ticker,
        "name": name,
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


def fetch_stock_name(yf_symbol: str, fallback: str) -> str:
    try:
        resp = requests.get(
            "https://query2.finance.yahoo.com/v1/finance/search",
            params={"q": yf_symbol, "quotesCount": 3, "newsCount": 0},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if resp.ok:
            quotes = resp.json().get("quotes") or []
            for q in quotes:
                if q.get("symbol") == yf_symbol:
                    name = q.get("shortname") or q.get("longname")
                    if name:
                        return str(name).strip()
            if quotes:
                name = quotes[0].get("shortname") or quotes[0].get("longname")
                if name:
                    return str(name).strip()
    except Exception:
        pass

    try:
        info = yf.Ticker(yf_symbol).info or {}
        name = info.get("shortName") or info.get("longName")
        if name:
            return str(name).strip()
    except Exception:
        pass

    return fallback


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


def get_radar_config() -> dict:
    default_cfg = {
        "history_period": "6mo",
        "sma_window": 20,
        "min_prob_pct": 55,
        "max_picks": MAX_RADAR_CAP,
    }
    try:
        rows = sb_get("radar_config?id=eq.1&select=history_period,sma_window,min_prob_pct,max_picks")
        if not rows:
            return default_cfg
        r = rows[0]
        period = str(r.get("history_period") or "6mo").strip()
        if period not in VALID_PERIODS:
            period = "6mo"
        sma_win = max(5, min(200, int(r.get("sma_window") or 20)))
        min_prob = max(1, min(99, int(r.get("min_prob_pct") or 55)))
        max_picks = max(1, min(MAX_RADAR_CAP, int(r.get("max_picks") or MAX_RADAR_CAP)))
        return {
            "history_period": period,
            "sma_window": sma_win,
            "min_prob_pct": min_prob,
            "max_picks": max_picks,
        }
    except Exception as e:
        log(f"⚠️ Lecture radar_config impossible, valeurs par défaut utilisées : {e}")
        return default_cfg


def compute_radar_metrics(closes, sma_window: int) -> tuple[float, float, int]:
    """
    Calcule :
    - last_price : dernier cours de clôture
    - upside_pct : potentiel indicatif (%) vers le plus haut de la période analysée
    - prob_up_pct : estimation heuristique de probabilité de hausse (50% à 85%)
    """
    last_price = float(closes.iloc[-1])
    period_high = float(closes.max())
    window = max(1, min(int(sma_window), len(closes)))
    sma_val = float(closes.tail(window).mean())

    raw_upside = ((period_high - last_price) / last_price) * 100.0 if last_price > 0 else 0.0
    upside_pct = round(max(raw_upside, 5.0), 2)

    score = 55
    if last_price > sma_val:
        score += 10
    if len(closes) >= 10:
        recent_ret = ((last_price - float(closes.iloc[-10])) / float(closes.iloc[-10])) * 100.0
        if recent_ret > 0:
            score += 10
    if last_price < sma_val and raw_upside >= 10.0:
        score += 5

    prob_up_pct = max(50, min(85, score))
    return last_price, upside_pct, prob_up_pct


def save_daily_picks(picks: list[dict]) -> None:
    """Remplace le contenu de daily_picks par la sélection du jour (max 5)."""
    del_resp = requests.delete(
        f"{SUPABASE_URL}/rest/v1/daily_picks?id=gt.0",
        headers=SB_HEADERS,
        timeout=15,
    )
    del_resp.raise_for_status()

    if not picks:
        return

    ins_resp = requests.post(
        f"{SUPABASE_URL}/rest/v1/daily_picks",
        headers=SB_HEADERS,
        json=picks[:MAX_RADAR_CAP],
        timeout=15,
    )
    ins_resp.raise_for_status()


def load_radar_universe() -> list[dict]:
    if not RADAR_TICKERS_FILE.exists():
        return []
    try:
        data = json.loads(RADAR_TICKERS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        cleaned = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            ticker = str(entry.get("ticker", "")).upper().strip()
            exchange = str(entry.get("exchange", "")).upper().strip()
            if ticker and exchange:
                cleaned.append({
                    "ticker": ticker,
                    "name": entry.get("name") or ticker,
                    "exchange": exchange,
                    "type": entry.get("type", "stock"),
                })
        return cleaned
    except Exception as e:
        log(f"⚠️ Lecture radar_tickers.json impossible : {e}")
        return []


def build_radar_candidates(watchlist_items: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for src in (watchlist_items or []) + load_radar_universe():
        ticker = str(src.get("ticker", "")).upper().strip()
        exchange = str(src.get("exchange", "")).upper().strip()
        if not ticker or not exchange:
            continue
        key = (ticker, exchange)
        if key in seen:
            continue
        seen.add(key)
        merged.append({
            "ticker": ticker,
            "name": src.get("name") or ticker,
            "exchange": exchange,
            "type": src.get("type", "stock"),
            "yf_symbol": str(src.get("yf_symbol") or "").strip(),
        })

    return merged

def run_dynamic_radar(candidates: list[dict]) -> list[dict]:
    cfg = get_radar_config()
    period = cfg["history_period"]
    sma_window = cfg["sma_window"]
    min_prob_pct = cfg["min_prob_pct"]
    limit = min(cfg["max_picks"], MAX_RADAR_CAP)

    scored = []
    for item in candidates[:120]:
        ticker = str(item["ticker"]).upper().strip()
        exchange = str(item["exchange"]).upper().strip()
        yf_sym = (item.get("yf_symbol") or "").strip() or to_yf_symbol(ticker, exchange)
        cur = get_currency_symbol(exchange)

        hist = yf.Ticker(yf_sym).history(period=period, interval="1d")
        if hist is None or hist.empty or "Close" not in hist:
            continue
        closes = hist["Close"].dropna()
        if len(closes) < 5:
            continue

        last_price, upside_pct, prob_up_pct = compute_radar_metrics(closes, sma_window)
        if prob_up_pct < min_prob_pct:
            continue

        stock_name = item.get("name") or fetch_stock_name(yf_sym, ticker)
        rank_score = upside_pct * (prob_up_pct / 100.0)

        scored.append({
            "ticker": ticker,
            "name": stock_name,
            "exchange": exchange,
            "currency": cur,
            "price": round(last_price, 4),
            "upside_pct": upside_pct,
            "prob_up_pct": prob_up_pct,
            "history_period": period,
            "sma_window": sma_window,
            "_rank_score": rank_score,
            "sparkline": build_sparkline(closes, 20),
        })

    scored.sort(key=lambda x: x["_rank_score"], reverse=True)
    top_picks = scored[:limit]

    payload = [
        {k: v for k, v in row.items() if k != "_rank_score"}
        for idx, row in enumerate(top_picks, start=1)
    ]
    for idx, row in enumerate(payload, start=1):
        row["rank_order"] = idx

    save_daily_picks(payload)

    if payload:
        log(
            f"🎯 Radar ({period}, SMA{sma_window}, min {min_prob_pct}%) — "
            f"Top {len(payload)}/{limit} opportunités (estimations indicatives) :"
        )
        for p in payload:
            label = f"{p['name']} ({p['ticker']})" if p["name"] and p["name"] != p["ticker"] else p["ticker"]
            log(
                f"  #{p['rank_order']} {label} [{p['exchange']}] : {p['price']:.2f} {p['currency']} "
                f"| Rentabilité estimée : +{p['upside_pct']:.1f} % "
                f"| Prob. hausse estimée : {p['prob_up_pct']} %"
            )
    else:
        log(f"🎯 Radar ({period}, SMA{sma_window}) : aucune action ne dépasse {min_prob_pct} % de probabilité estimée.")

    return payload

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
                    f"🔴 VENTE STOP-LOSS {label} : {qty} action(s) vendue(s) à {price:.2f} {cur} "
                    f"(Perf : {perf_pct:+.2f} % vs entrée {entry_price:.2f} {cur})"
                )
            else:
                log(
                    f"📊 SUIVI {label} (x{qty}) : {price:.2f} {cur} "
                    f"({perf_pct:+.2f} % vs entrée {entry_price:.2f} {cur} | Stop-Loss à {stop_price:.2f} {cur})"
                )
            continue

        # 2. Règle d'achat simple : prix sous la SMA20 et budget suffisant pour >= 1 action
        qty = int(budget // price)
        if qty < 1:
            log(
                f"💸 {label} ({exchange}) : cours à {price:.2f} {cur}, "
                f"budget max de {budget:.2f} {cur} insuffisant pour 1 action."
            )
            continue

        if price < sma20:
            stop_price = price * (1.0 - stop_loss_pct / 100.0)
            total_cost = qty * price
            open_position(ticker, stock_name, exchange, qty, price, stop_loss_pct)
            log(
                f"🟢 ACHAT SIMULÉ {label} : {qty} action(s) à {price:.2f} {cur} "
                f"(Total : {total_cost:.2f} {cur} | Moyenne 20j : {sma20:.2f} {cur} | Stop-Loss fixé à {stop_price:.2f} {cur})"
            )
        else:
            log(
                f"⏳ {label} ({exchange}) : {price:.2f} {cur} — "
                f"Pas d'achat (cours au-dessus de la moyenne 20j à {sma20:.2f} {cur})"
            )

    radar_candidates = build_radar_candidates(items)
    run_dynamic_radar(radar_candidates)

if __name__ == "__main__":
    main()
