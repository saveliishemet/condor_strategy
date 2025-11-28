"""
Этот скрипт вычисляет греки для каждого трейда в CSV файле и записывает их обратно в файл.
"""

import argparse
import csv
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple


# Извлечь из строк инструментов Deribit дату экспирации, страйк и тип.
def parse_instrument(instrument_name: str) -> Tuple[datetime, float, str]:

    parts = instrument_name.split("-")
    if len(parts) != 4:
        raise ValueError(f"Unexpected instrument format: {instrument_name}")

    _, date_part, strike_part, option_type = parts
    try:
        expiry_date = datetime.strptime(date_part.upper(), "%d%b%y")
    except ValueError as exc:
        raise ValueError(f"Could not parse expiry from {instrument_name}") from exc

    expiry_dt = expiry_date.replace(hour=8, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    strike = float(strike_part)
    option_type = option_type.upper()
    if option_type not in ("C", "P"):
        raise ValueError(f"Unsupported option type in {instrument_name}")

    return expiry_dt, strike, option_type


# Стандартный нормальный CDF помощник для Блэка Шоулза
def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# Стандартный нормальный PDF помощник для Блэка Шоулза.
def normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


# Вычислить греки Delta/Gamma/Vega/Theta/Rho для строки трейда через Блэка Шоулза.
def compute_greeks(row: dict) -> Tuple[float, float, float, float, float]:
    instrument_name = row["instrument_name"]
    expiry_dt, strike, option_type = parse_instrument(instrument_name)

    ts = int(row["timestamp"])
    trade_dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
    time_to_expiry = (expiry_dt - trade_dt).total_seconds()

    if time_to_expiry <= 0:
        intrinsic = 1.0 if option_type == "C" else -1.0
        underlying = float(row["index_price"])
        payoff = max(underlying - strike, 0.0) if option_type == "C" else max(strike - underlying, 0.0)
        delta = intrinsic if payoff > 0 else 0.0
        return delta, 0.0, 0.0, 0.0, 0.0

    T = time_to_expiry / (365.0 * 24.0 * 3600.0)
    time_to_expiry_days = time_to_expiry / (24.0 * 3600.0)
    sigma_raw = float(row.get("iv") or 0.0)
    sigma = sigma_raw / 100.0 if sigma_raw > 1 else sigma_raw
    sigma = max(sigma, 1e-6)

    S = float(row["index_price"])
    K = strike
    if S <= 0 or K <= 0:
        return 0.0

    sqrtT = math.sqrt(T)
    d1 = (math.log(S / K) + 0.5 * sigma * sigma * T) / (sigma * sqrtT)
    d2 = d1 - sigma * sqrtT

    nd1 = normal_pdf(d1)
    delta_call = normal_cdf(d1)
    delta_put = delta_call - 1.0

    if option_type == "C":
        delta = delta_call
        theta = (-S * nd1 * sigma / (2 * sqrtT))
        rho = K * T * normal_cdf(d2)
    else:
        delta = delta_put
        theta = (-S * nd1 * sigma / (2 * sqrtT))
        rho = -K * T * normal_cdf(-d2)

    gamma = nd1 / (S * sigma * sqrtT)
    vega = S * nd1 * sqrtT / 100.0
    theta_per_day = theta / 365.0
    theta = theta_per_day * min(time_to_expiry_days, 1.0)
    rho /= 100.0

    return delta, gamma, vega, theta, rho


# Загрузить один CSV файл трейдов, добавить в каждую строку греки.
def process_file(path: Path) -> None:
    with path.open() as fh:
        reader = csv.DictReader(fh)
        rows: List[dict] = list(reader)

    if not rows:
        return

    for row in rows:
        try:
            delta, gamma, vega, theta, rho = compute_greeks(row)
        except Exception:
            delta = ""
            gamma = ""
            vega = ""
            theta = ""
            rho = ""
        row["delta"] = delta
        row["gamma"] = gamma
        row["vega"] = vega
        row["theta"] = theta
        row["rho"] = rho

    fieldnames = reader.fieldnames or []
    for col in ["delta", "gamma", "vega", "theta", "rho"]:
        if col not in fieldnames:
            fieldnames.append(col)

    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute option deltas for trade CSVs.")
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("trades_3dte"),
        help="Directory containing trade CSV files.",
    )
    args = parser.parse_args()

    input_dir = args.input_dir
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    for csv_path in sorted(input_dir.glob("*.csv")):
        process_file(csv_path)
        print(f"updated {csv_path}")


if __name__ == "__main__":
    main()


