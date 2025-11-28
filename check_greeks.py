"""
Скрипт для сравнения локальных греков с Deribit греками.
"""

import argparse
import math
from datetime import datetime, timezone
from typing import Tuple

import requests


# Стандартный нормальный CDF помощник для Блэка Шоулза.
def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# Стандартный нормальный PDF помощник для Блэка Шоулза.
def normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


# Расшифровать строки инструментов Deribit в дату экспирации, страйк и тип.
def parse_instrument(instrument: str) -> Tuple[datetime, float, str]:
    parts = instrument.split("-")
    if len(parts) != 4:
        raise ValueError(f"Unexpected instrument format: {instrument}")
    _, date_code, strike_str, opt_type = parts
    expiry = datetime.strptime(date_code, "%d%b%y").replace(hour=8, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    strike = float(strike_str)
    opt_type = opt_type.upper()
    if opt_type not in ("C", "P"):
        raise ValueError(f"Unknown option type {opt_type}")
    return expiry, strike, opt_type


# Вычислить греки Блэка Шоулза для предоставленного рыночного снэпшота.
def compute_greeks(S: float, K: float, sigma: float, T: float, r: float, opt_type: str):
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return {
            "delta": 0.0,
            "gamma": 0.0,
            "vega": 0.0,
            "theta": 0.0,
            "rho": 0.0,
        }

    sqrtT = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqrtT)
    d2 = d1 - sigma * sqrtT
    nd1 = normal_pdf(d1)

    if opt_type == "C":
        delta = normal_cdf(d1)
        theta_year = -S * nd1 * sigma / (2 * sqrtT) - r * K * math.exp(-r * T) * normal_cdf(d2)
        rho = K * T * math.exp(-r * T) * normal_cdf(d2) / 100.0
    else:
        delta = normal_cdf(d1) - 1.0
        theta_year = -S * nd1 * sigma / (2 * sqrtT) + r * K * math.exp(-r * T) * normal_cdf(-d2)
        rho = -K * T * math.exp(-r * T) * normal_cdf(-d2) / 100.0

    gamma = nd1 / (S * sigma * sqrtT)
    vega = S * nd1 * sqrtT / 100.0
    theta_per_day = theta_year / 365.0
    theta = theta_per_day * min(T * 365.0, 1.0)

    return {
        "delta": delta,
        "gamma": gamma,
        "vega": vega,
        "theta": theta,
        "rho": rho,
    }


# Извлечь живой пэйлоад тикера Deribit для запрошенного опциона.
def fetch_ticker(instrument: str) -> dict:
    resp = requests.get(
        "https://www.deribit.com/api/v2/public/ticker",
        params={"instrument_name": instrument},
        timeout=10,
    )
    resp.raise_for_status()
    payload = resp.json()
    if "error" in payload:
        raise RuntimeError(payload["error"])
    return payload["result"]


# Красиво напечатать разницу между локальными греками и Deribit греками.
def format_diff(ours: float, theirs: float) -> str:
    diff = ours - theirs
    return f"{ours:+.6f} | deribit {theirs:+.6f} | diff {diff:+.6f}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare locally computed greeks with Deribit's ticker greeks.")
    parser.add_argument("--instrument", required=True, help="Deribit option instrument name, e.g. BTC-28NOV25-90000-C")
    parser.add_argument("--risk-free", type=float, default=0.0, help="Risk-free rate to use in Black-Scholes (annualised, decimal).")
    args = parser.parse_args()

    ticker = fetch_ticker(args.instrument)
    expiry, strike, opt_type = parse_instrument(args.instrument)

    index_price = float(ticker["index_price"])
    sigma = float(ticker.get("mark_iv") or ticker.get("iv")) / 100.0
    now_ts = ticker["timestamp"]
    now = datetime.fromtimestamp(now_ts / 1000, tz=timezone.utc)
    T = max((expiry - now).total_seconds(), 0.0) / (365.0 * 24.0 * 3600.0)

    ours = compute_greeks(index_price, strike, sigma, T, args.risk_free, opt_type)
    theirs = ticker["greeks"]

    print(f"Instrument: {args.instrument}")
    print(f"Now UTC: {now.isoformat()}")
    print(f"Expiry UTC: {expiry.isoformat()}")
    print(f"Time to expiry (years): {T:.6f}")
    print(f"IV used (decimal): {sigma:.6f}")
    print(f"Risk-free rate: {args.risk_free:.6f}")
    print()
    for greek in ["delta", "gamma", "vega", "theta", "rho"]:
        ours_val = float(ours[greek])
        theirs_val = float(theirs[greek])
        print(f"{greek:>6}: {format_diff(ours_val, theirs_val)}")


if __name__ == "__main__":
    main()

