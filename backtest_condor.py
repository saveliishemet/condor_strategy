"""
Этот скрипт проводит бэктест стратегии на основе исторических трейдов.
"""

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

TARGET_DELTA_MAP = {
    0.20: -1,    # short call
    0.05: 1,     # long call
    -0.05: 1,    # long put
    -0.20: -1,   # short put
}

BURN_IN_MINUTES = 30  # window half-width to consider around entry

def parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


@dataclass
class Leg:
    instrument: str
    target_delta: float
    position: int  # +1 long, -1 short
    entry_price: float
    entry_time: datetime


@dataclass
class TradePoint:
    timestamp: datetime
    mark: float
    delta: Optional[float]

# Сбор четырех ног из condor_candidates.csv и группировка по дате экспирации для каждого трейда.
def load_condor_candidates(path: Path) -> List[Tuple[datetime, List[Leg]]]:
    legs_by_expiry: Dict[Tuple[str, datetime], Dict[float, dict]] = {}
    with path.open() as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            target_delta = float(row["target_delta"])
            expiry = parse_datetime(row["expiry"])
            instrument = row["instrument"]
            entry_price = float(row["price"])
            entry_time = parse_datetime(row["timestamp"])
            key = (row["expiry_file"], expiry)
            legs_by_expiry.setdefault(key, {})
            legs_by_expiry[key][target_delta] = {
                "instrument": instrument,
                "entry_price": entry_price,
                "entry_time": entry_time,
            }

    condors: List[Tuple[datetime, List[Leg]]] = []
    for (_, expiry), leg_map in legs_by_expiry.items():
        if set(leg_map.keys()) != set(TARGET_DELTA_MAP.keys()):
            continue
        legs: List[Leg] = []
        for target_delta, position in TARGET_DELTA_MAP.items():
            info = leg_map[target_delta]
            legs.append(
                Leg(
                    instrument=info["instrument"],
                    target_delta=target_delta,
                    position=position,
                    entry_price=info["entry_price"],
                    entry_time=info["entry_time"],
                )
            )
        condors.append((expiry, legs))
    condors.sort(key=lambda x: max(leg.entry_time for leg in x[1]))
    return condors


# Чтение истории трейдов для инструмента и преобразование в TradePoint объекты с ценами и дельтами.
def read_trade_file(path: Path) -> List[TradePoint]:
    points: List[TradePoint] = []
    with path.open() as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            try:
                ts = int(row["timestamp"])
            except (ValueError, KeyError):
                continue
            dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
            mark_value = None
            for key in ("mark_price", "price"):
                value = row.get(key)
                if value:
                    try:
                        mark_value = float(value)
                        break
                    except ValueError:
                        continue
            if mark_value is None:
                continue
            delta = None
            value = row.get("delta")
            if value:
                try:
                    delta = float(value)
                except ValueError:
                    delta = None
            points.append(TradePoint(timestamp=dt, mark=mark_value, delta=delta))
    points.sort(key=lambda p: p.timestamp)
    return points


# Поиск последней известной цены перед входом в трейд для начала симуляции.
def get_initial_state(points: List[TradePoint], entry_time: datetime) -> Optional[TradePoint]:
    before = [p for p in points if p.timestamp <= entry_time]
    if not before:
        return None
    return before[-1]


# Генерация временных точек для оценки между входом и выходом в трейд.
def generate_event_times(
    trade_series: Dict[str, List[TradePoint]],
    entry_time: datetime,
    end_time: datetime,
) -> List[datetime]:
    all_times = {entry_time, end_time}
    for points in trade_series.values():
        for p in points:
            if entry_time <= p.timestamp <= end_time:
                all_times.add(p.timestamp)
    return sorted(all_times)


# Расчет комиссии за контракт.
def compute_fee(price: float, amount: float = 1.0) -> float:
    return min(0.0003, 0.125 * price) * amount


# Расчет комиссии за комбо с учетом скидки за сделки на разных сторонах.
def combo_fee(prices: Dict[str, float], positions: Dict[str, int], closing: bool = False) -> float:
    buy_fee = 0.0
    sell_fee = 0.0
    for instrument, price in prices.items():
        position = positions[instrument]
        if closing:
            trade_side = -position
        else:
            trade_side = position
        fee = compute_fee(price)
        if trade_side > 0:
            buy_fee += fee
        else:
            sell_fee += fee
    if buy_fee <= sell_fee:
        buy_fee = 0.0
    else:
        sell_fee = 0.0
    return buy_fee + sell_fee


# Симуляция каждого трейда и логирование результатов.
def run_backtest(
    condor_file: Path,
    trades_dir: Path,
    results_path: Path,
) -> None:
    condors = load_condor_candidates(condor_file)
    results: List[Dict[str, str]] = []
    last_exit_time: Optional[datetime] = None

    for expiry, legs in condors:
        entry_time = max(leg.entry_time for leg in legs)
        if last_exit_time and entry_time < last_exit_time:
            continue

        trade_data: Dict[str, List[TradePoint]] = {}
        initial_marks: Dict[str, TradePoint] = {}
        skip_condor = False
        for leg in legs:
            trade_path = trades_dir / f"{leg.instrument}.csv"
            if not trade_path.exists():
                skip_condor = True
                break
            series = read_trade_file(trade_path)
            initial = get_initial_state(series, entry_time)
            if not initial:
                skip_condor = True
                break
            trade_data[leg.instrument] = series
            initial_marks[leg.instrument] = initial
        if skip_condor:
            continue

        end_time = min(expiry, entry_time + timedelta(hours=4))
        event_times = generate_event_times(trade_data, entry_time, end_time)

        states = {
            instrument: {
                "mark": initial_marks[instrument].mark,
                "delta": initial_marks[instrument].delta,
                "index": 0,
            }
            for instrument in trade_data
        }

        for instrument, series in trade_data.items():
            while (
                states[instrument]["index"] < len(series)
                and series[states[instrument]["index"]].timestamp <= entry_time
            ):
                states[instrument]["index"] += 1

        entry_prices = {leg.instrument: leg.entry_price for leg in legs}
        positions = {leg.instrument: leg.position for leg in legs}
        credit = sum(-positions[leg.instrument] * entry_prices[leg.instrument] for leg in legs)
        profit_target = 0.25 * credit

        exit_time = None
        exit_reason = None
        exit_marks: Dict[str, float] = {
            instrument: states[instrument]["mark"] for instrument in states
        }

        for current_time in event_times:
            for instrument, series in trade_data.items():
                idx = states[instrument]["index"]
                while idx < len(series) and series[idx].timestamp <= current_time:
                    states[instrument]["mark"] = series[idx].mark
                    states[instrument]["delta"] = series[idx].delta
                    idx += 1
                states[instrument]["index"] = idx
                exit_marks[instrument] = states[instrument]["mark"]

            pnl = 0.0
            for leg in legs:
                instrument = leg.instrument
                mark = exit_marks[instrument]
                pnl += positions[instrument] * (mark - leg.entry_price)

            short_deltas = [
                states[leg.instrument]["delta"]
                for leg in legs
                if leg.position < 0
            ]
            short_delta_threshold = any(
                delta is not None and abs(delta) >= 0.35 for delta in short_deltas
            )

            if pnl >= profit_target:
                exit_time = current_time
                exit_reason = "profit_target"
                break
            if short_delta_threshold:
                exit_time = current_time
                exit_reason = "delta_stop"
                break

        if exit_time is None:
            exit_time = end_time
            exit_reason = "time_stop"

        final_marks = {
            instrument: exit_marks[instrument] for instrument in exit_marks
        }

        pnl = 0.0
        for leg in legs:
            instrument = leg.instrument
            pnl += positions[instrument] * (final_marks[instrument] - leg.entry_price)

        entry_fee = combo_fee(entry_prices, positions, closing=False)
        exit_fee = combo_fee(final_marks, positions, closing=True)
        net_pnl = pnl - entry_fee - exit_fee

        results.append(
            {
                "expiry": expiry.isoformat(),
                "entry_time": entry_time.isoformat(),
                "exit_time": exit_time.isoformat(),
                "exit_reason": exit_reason,
                "credit": f"{credit:.8f}",
                "gross_pnl": f"{pnl:.8f}",
                "entry_fee": f"{entry_fee:.8f}",
                "exit_fee": f"{exit_fee:.8f}",
                "net_pnl": f"{net_pnl:.8f}",
                "legs": "; ".join(
                    f"{leg.instrument}@{leg.entry_price:.6g}"
                    for leg in legs
                ),
            }
        )
        last_exit_time = exit_time

    fieldnames = [
        "expiry",
        "entry_time",
        "exit_time",
        "exit_reason",
        "credit",
        "gross_pnl",
        "entry_fee",
        "exit_fee",
        "net_pnl",
        "legs",
    ]
    results_path.parent.mkdir(parents=True, exist_ok=True)
    with results_path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in results:
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest Deribit iron condor strategy.")
    parser.add_argument(
        "--candidates",
        type=Path,
        default=Path("condor_candidates.csv"),
        help="CSV with four-leg condor candidates.",
    )
    parser.add_argument(
        "--trades-dir",
        type=Path,
        default=Path("trades_3dte"),
        help="Directory with per-instrument trade CSV files.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("backtest_results.csv"),
        help="Output CSV file for backtest results.",
    )
    args = parser.parse_args()

    run_backtest(
        condor_file=args.candidates,
        trades_dir=args.trades_dir,
        results_path=args.output,
    )


if __name__ == "__main__":
    main()


