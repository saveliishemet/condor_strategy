"""
Этот скрипт строит график equity curves для бэктеста кондора.
"""

import argparse
import csv
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

import matplotlib.pyplot as plt


# Загрузить трейды и извлечь время выхода плюс общий/чистый PnL.
def read_results(path: Path) -> Tuple[List[datetime], List[float], List[float]]:
    dates: List[datetime] = []
    gross: List[float] = []
    net: List[float] = []

    with path.open() as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            exit_time = datetime.fromisoformat(row["exit_time"])
            gross_pnl = float(row["gross_pnl"])
            net_pnl = float(row["net_pnl"])
            dates.append(exit_time)
            gross.append(gross_pnl)
            net.append(net_pnl)

    return dates, gross, net


# Преобразовать инкременты в кумулятивные значения для построения графика.
def cumulative(values: List[float]) -> List[float]:
    total = 0.0
    result = []
    for value in values:
        total += value
        result.append(total)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Plot equity curves for gross and net PnL.")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("test for fm/deribit_data/backtest_results.csv"),
        help="Backtest results CSV file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("test for fm/deribit_data/equity_curve.png"),
        help="Image file to save the plot.",
    )
    args = parser.parse_args()

    dates, gross_pnls, net_pnls = read_results(args.input)
    gross_equity = cumulative(gross_pnls)
    net_equity = cumulative(net_pnls)

    plt.figure(figsize=(10, 6))
    plt.plot(dates, gross_equity, label="Gross PnL", color="tab:blue")
    plt.plot(dates, net_equity, label="Net PnL", color="tab:red")
    plt.axhline(0, color="gray", linewidth=0.8)

    plt.title("Iron Condor Backtest – Equity Curves")
    plt.xlabel("Exit Time")
    plt.ylabel("Cumulative PnL (BTC)")
    plt.legend()
    plt.grid(True, alpha=0.3)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    plt.tight_layout()
    plt.savefig(args.output, dpi=150)
    plt.close()
    print(f"Saved equity plot to {args.output}")


if __name__ == "__main__":
    main()




