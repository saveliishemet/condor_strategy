"""
Этот скрипт ищет все подходящие трейды для кондора в каждом CSV файле с трейдами по истечении опционов.
"""

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple


TARGET_DELTAS = [0.20, 0.05, -0.05, -0.20]


@dataclass
class Candidate:
    expiry_file: Path
    expiry_datetime: datetime
    target_delta: float
    timestamp: datetime
    instrument: str
    delta: float
    direction: str
    price: Optional[float]
    trade_id: str

    def as_dict(self) -> Dict[str, str]:
        return {
            "expiry_file": str(self.expiry_file),
            "expiry": self.expiry_datetime.isoformat(),
            "target_delta": f"{self.target_delta:.2f}",
            "timestamp": self.timestamp.isoformat(),
            "instrument": self.instrument,
            "delta": f"{self.delta:.6f}",
            "direction": self.direction,
            "price": "" if self.price is None else f"{self.price}",
            "trade_id": self.trade_id,
        }


# Извлечь дату экспирации из имени CSV файла.
def parse_expiry(filename: Path) -> datetime:
    name = filename.stem
    _, date_part = name.split("_", 1)
    expiry_date = datetime.fromisoformat(date_part).replace(tzinfo=timezone.utc)
    return expiry_date


# Найти четыре ноги, удовлетворяющие фильтрам дельты/времени.
def find_matches_for_file(
    path: Path,
    target_window_minutes: int,
    tolerance: float,
) -> Optional[List[Candidate]]:
    expiry_dt = parse_expiry(path)
    window_center = expiry_dt - timedelta(hours=6)
    half_window = timedelta(minutes=target_window_minutes)
    window_start = window_center - half_window
    window_end = window_center + half_window

    hits: Dict[float, List[Candidate]] = {target: [] for target in TARGET_DELTAS}

    with path.open() as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            delta_raw = row.get("delta")
            if not delta_raw:
                continue
            delta_val = float(delta_raw)
            ts = int(row["timestamp"])
            trade_dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
            if not (window_start <= trade_dt <= window_end):
                continue
            for target in TARGET_DELTAS:
                if abs(delta_val - target) <= tolerance:
                    price = float(row["price"]) if row.get("price") else None
                    candidate = Candidate(
                        expiry_file=path,
                        expiry_datetime=expiry_dt,
                        target_delta=target,
                        timestamp=trade_dt,
                        instrument=row["instrument_name"],
                        delta=delta_val,
                        direction=row.get("direction", ""),
                        price=price,
                        trade_id=row.get("trade_id", ""),
                    )
                    hits[target].append(candidate)

    if all(hits[target] for target in TARGET_DELTAS):
        chosen: List[Candidate] = []
        for target in TARGET_DELTAS:
            candidates = sorted(
                hits[target],
                key=lambda c: (
                    abs((c.timestamp - window_center).total_seconds()),
                    abs(c.delta - target),
                ),
            )
            chosen.append(candidates[0])
        return chosen
    return None


# Просканировать каждый объединенный файл экспирации и собрать допустимые наборы кондоров.
def scan_directory(
    input_dir: Path,
    tolerance: float,
    window_minutes: int,
) -> List[List[Candidate]]:
    matches: List[List[Candidate]] = []
    for path in sorted(input_dir.glob("expiry_*.csv")):
        result = find_matches_for_file(path, window_minutes, tolerance)
        if result:
            matches.append(result)
    return matches


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Identify iron condor candidate trades for each expiry file.",
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("merged_by_expiry"),
        help="Directory containing expiry_YYYY-MM-DD.csv files.",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=0.02,
        help="Absolute delta tolerance (default: 0.02).",
    )
    parser.add_argument(
        "--window-minutes",
        type=int,
        default=30,
        help="Half-width of time window around 6h before expiry (default: 30 minutes).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("condor_candidates.csv"),
        help="Optional path to write matches as CSV.",
    )
    args = parser.parse_args()

    input_dir = args.input_dir
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    matches = scan_directory(input_dir, args.tolerance, args.window_minutes)

    if args.output:
        fieldnames = [
            "expiry_file",
            "expiry",
            "target_delta",
            "timestamp",
            "instrument",
            "delta",
            "direction",
            "price",
            "trade_id",
        ]
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for condor in matches:
                for candidate in condor:
                    writer.writerow(candidate.as_dict())
        print(f"Wrote {len(matches)} matches to {args.output}")
    else:
        for condor in matches:
            print(f"expiry {condor[0].expiry_datetime.date()} ->")
            for candidate in condor:
                print(
                    f"  target {candidate.target_delta:+.2f} | "
                    f"{candidate.timestamp.isoformat()} | "
                    f"{candidate.instrument} | "
                    f"delta {candidate.delta:+.4f} | "
                    f"{candidate.direction} @ {candidate.price}"
                )


if __name__ == "__main__":
    main()


