"""
Этот скрипт скачивает торги по опционам BTC за определенный период времени и сохраняет их в CSV файлы.
"""

import argparse
import csv
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

BASE_URLS = (
    "https://history.deribit.com/api/v2",
    "https://www.deribit.com/api/v2",
)
SESSION = requests.Session()
TIMEOUT = (5, 30)
MAX_RETRIES = 6
BACKOFF_BASE = 0.25
MAX_COUNT = 1000
DAY_TIMEOUT_SECONDS = 90


# Обертка вызовов REST Deribit
def call_deribit(method: str, params: Dict) -> Dict:
    last_error: Optional[Exception] = None
    for attempt in range(MAX_RETRIES):
        for base in BASE_URLS:
            try:
                response = SESSION.get(f"{base}/{method}", params=params, timeout=TIMEOUT)
                response.raise_for_status()
                payload = response.json()
                if "error" in payload:
                    raise RuntimeError(payload["error"])
                return payload["result"]
            except Exception as exc:
                last_error = exc
                continue
        time.sleep(BACKOFF_BASE * (2 ** attempt))
    raise RuntimeError(f"Deribit request failed: {last_error}")


# Поток торгов для одного инструмента в течение предоставленного временного окна.
def fetch_trades_range(
    instrument: str,
    start_ms: int,
    end_ms: int,
    deadline: Optional[float],
) -> List[Dict]:
    trades: List[Dict] = []
    seen_ids = set()
    cursor = start_ms
    last_trade_id: Optional[str] = None

    while cursor < end_ms:
        if deadline and time.monotonic() >= deadline:
            raise TimeoutError("day fetch timeout")

        params = {
            "instrument_name": instrument,
            "start_timestamp": cursor,
            "end_timestamp": end_ms,
            "count": MAX_COUNT,
            "include_old": True,
        }
        if last_trade_id is not None:
            params["start_trade_id"] = last_trade_id

        result = call_deribit("public/get_last_trades_by_instrument_and_time", params)
        batch = result.get("trades", [])
        if not batch:
            break

        batch_sorted = sorted(batch, key=lambda t: (t["timestamp"], t["trade_id"]))
        for trade in batch_sorted:
            ts = trade["timestamp"]
            trade_id = trade["trade_id"]
            if ts < start_ms or ts >= end_ms:
                continue
            if trade_id in seen_ids:
                continue
            seen_ids.add(trade_id)
            trades.append(trade)

        last = batch_sorted[-1]
        cursor = last["timestamp"]
        last_trade_id = last["trade_id"]

        if not result.get("has_more"):
                break

        cursor += 1

    trades.sort(key=lambda t: (t["timestamp"], t["trade_id"]))
    return trades


# Загрузить список инструментов.
def load_instruments() -> Tuple[Dict[str, Dict], Dict[int, List[str]]]:
    entries: List[Dict] = []
    for expired in ("true", "false"):
        params = {"currency": "BTC", "kind": "option", "expired": expired}
        result = call_deribit("public/get_instruments", params)
        entries.extend(result)
    metadata: Dict[str, Dict] = {}
    by_expiry: Dict[int, List[str]] = {}
    for entry in entries:
        name = entry["instrument_name"]
        expiry_ms = int(entry["expiration_timestamp"])
        metadata[name] = {
            "instrument_name": name,
            "expiry_ms": expiry_ms,
        }
        by_expiry.setdefault(expiry_ms, []).append(name)
    return metadata, by_expiry


# Создать родительскую директорию перед записью CSV файлов.
def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)

  
# Добавить загруженные торги в CSV инструмента.
def write_trades(path: Path, trades: List[Dict]) -> None:
    fieldnames = [
        "day",
        "timestamp",
        "instrument_name",
        "price",
        "amount",
        "direction",
        "trade_seq",
        "trade_id",
        "iv",
        "index_price",
        "mark_price",
        "tick_direction",
        "contracts",
    ]
    ensure_dir(path.parent)
    new_file = not path.exists()
    with path.open("a", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        if new_file:
            writer.writeheader()
        for trade in trades:
            writer.writerow(trade)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download Deribit BTC option trades for rolling 3DTE subjects.")
    parser.add_argument("--start-date", type=str, default="2025-07-01", help="UTC start date (YYYY-MM-DD).")
    parser.add_argument("--days", type=int, default=100, help="Number of consecutive observation days.")
    parser.add_argument("--output-dir", type=Path, default=Path("trades_3dte"), help="Directory to store CSV files.")
    args = parser.parse_args()

    start_day = datetime.strptime(args.start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc, hour=8, minute=0, second=0, microsecond=0)
    ensure_dir(args.output_dir)

    metadata, instruments_by_expiry = load_instruments()
    active_subjects: Dict[str, Dict] = {}

    for offset in range(args.days):
        observation_day = start_day + timedelta(days=offset)
        day_start = observation_day
        day_end = day_start + timedelta(days=1)

        expiry_cutoff = int(day_start.timestamp() * 1000)
        expired_symbols = [symbol for symbol, meta in active_subjects.items() if meta["expiry_ms"] <= expiry_cutoff]
        for symbol in expired_symbols:
            active_subjects.pop(symbol, None)

        target_expiry = (day_start + timedelta(days=3)).replace(hour=8, minute=0, second=0, microsecond=0)
        target_expiry_ms = int(target_expiry.timestamp() * 1000)
        for symbol in instruments_by_expiry.get(target_expiry_ms, []):
            active_subjects.setdefault(symbol, metadata[symbol])

        if not active_subjects:
            print(f"{day_start.date()} | no active subjects")
            continue

        start_ms = int(day_start.timestamp() * 1000)
        end_ms = int(day_end.timestamp() * 1000)

        total_rows = 0
        for symbol in sorted(active_subjects):
            deadline = time.monotonic() + DAY_TIMEOUT_SECONDS
            try:
                trades = fetch_trades_range(symbol, start_ms, end_ms, deadline)
            except TimeoutError:
                print(f"{day_start.date()} | {symbol} | timeout")
                continue

            if not trades:
                print(f"{day_start.date()} | {symbol} | trades 0")
                continue

            rows = []
            for trade in trades:
                row = {key: trade.get(key) for key in (
                    "timestamp",
                    "instrument_name",
                    "price",
                    "amount",
                    "direction",
                    "trade_seq",
                    "trade_id",
                    "iv",
                    "index_price",
                    "mark_price",
                    "tick_direction",
                    "contracts",
                )}
                row["day"] = day_start.date().isoformat()
                rows.append(row)

            output_path = args.output_dir / f"{symbol}.csv"
            write_trades(output_path, rows)
            total_rows += len(rows)
            print(f"{day_start.date()} | {symbol} | trades {len(rows)} | file {output_path}")

        print(f"{day_start.date()} summary | subjects {len(active_subjects)} | rows {total_rows}")


if __name__ == "__main__":
    main()
