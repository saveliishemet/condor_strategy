"""
Этот скрипт запускает весь пайплайн — от загрузки трейдов до построения графика.
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Tuple


ROOT = Path(__file__).parent.resolve()


# Сконфигурировать CLI и параметры пайплайна.
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the full iron condor backtest pipeline in one command.",
    )
    parser.add_argument("--start-date", default="2025-07-01", help="UTC date to start fetching 3DTE subjects (YYYY-MM-DD).")
    parser.add_argument("--days", type=int, default=100, help="How many observation days to download.")
    parser.add_argument("--trades-dir", type=Path, default=ROOT / "trades_3dte", help="Directory for per-instrument trade CSVs.")
    parser.add_argument("--merged-dir", type=Path, default=ROOT / "merged_by_expiry", help="Directory for expiry-level CSVs.")
    parser.add_argument("--candidates", type=Path, default=ROOT / "condor_candidates.csv", help="Path to save condor candidates CSV.")
    parser.add_argument("--backtest-results", type=Path, default=ROOT / "backtest_results.csv", help="Path for backtest output CSV.")
    parser.add_argument("--summary", type=Path, default=ROOT / "backtest_summary.txt", help="Text file for summary metrics.")
    parser.add_argument("--equity-plot", type=Path, default=ROOT / "equity_curve.png", help="PNG file for equity curve.")
    parser.add_argument("--tolerance", type=float, default=0.02, help="Delta tolerance forwarded to find_condor_trades.py.")
    parser.add_argument("--window-minutes", type=int, default=30, help="Half-window (minutes) around entry time for candidate scan.")
    parser.add_argument("--dry-run", action="store_true", help="Print commands instead of executing them.")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip fetch_trades.py stage.")
    parser.add_argument("--skip-greeks", action="store_true", help="Skip greeks.py stage.")
    parser.add_argument("--skip-merge", action="store_true", help="Skip merge_by_expiry.py stage.")
    parser.add_argument("--skip-condors", action="store_true", help="Skip find_condor_trades.py stage.")
    parser.add_argument("--skip-backtest", action="store_true", help="Skip backtest_condor.py stage.")
    parser.add_argument("--skip-summary", action="store_true", help="Skip summarize_backtest.py stage.")
    parser.add_argument("--skip-plot", action="store_true", help="Skip plot_equity.py stage.")
    return parser.parse_args()


# Сформировать список шагов пайплайна с готовыми командами.
def build_steps(args: argparse.Namespace) -> List[Tuple[str, List[str]]]:
    steps: List[Tuple[str, List[str]]] = []
    py = sys.executable

    if not args.skip_fetch:
        steps.append(
            (
                "fetch_trades",
                [
                    py,
                    str(ROOT / "fetch_trades.py"),
                    "--start-date",
                    args.start_date,
                    "--days",
                    str(args.days),
                    "--output-dir",
                    str(args.trades_dir),
                ],
            )
        )

    if not args.skip_greeks:
        steps.append(
            (
                "greeks",
                [
                    py,
                    str(ROOT / "greeks.py"),
                    "--input-dir",
                    str(args.trades_dir),
                ],
            )
        )

    if not args.skip_merge:
        steps.append(
            (
                "merge_by_expiry",
                [
                    py,
                    str(ROOT / "merge_by_expiry.py"),
                    "--input-dir",
                    str(args.trades_dir),
                    "--output-dir",
                    str(args.merged_dir),
                ],
            )
        )

    if not args.skip_condors:
        steps.append(
            (
                "find_condor_trades",
                [
                    py,
                    str(ROOT / "find_condor_trades.py"),
                    "--input-dir",
                    str(args.merged_dir),
                    "--tolerance",
                    f"{args.tolerance}",
                    "--window-minutes",
                    f"{args.window_minutes}",
                    "--output",
                    str(args.candidates),
                ],
            )
        )

    if not args.skip_backtest:
        steps.append(
            (
                "backtest_condor",
                [
                    py,
                    str(ROOT / "backtest_condor.py"),
                    "--candidates",
                    str(args.candidates),
                    "--trades-dir",
                    str(args.trades_dir),
                    "--output",
                    str(args.backtest_results),
                ],
            )
        )

    if not args.skip_summary:
        steps.append(
            (
                "summarize_backtest",
                [
                    py,
                    str(ROOT / "summarize_backtest.py"),
                    "--input",
                    str(args.backtest_results),
                    "--output",
                    str(args.summary),
                ],
            )
        )

    if not args.skip_plot:
        steps.append(
            (
                "plot_equity",
                [
                    py,
                    str(ROOT / "plot_equity.py"),
                    "--input",
                    str(args.backtest_results),
                    "--output",
                    str(args.equity_plot),
                ],
            )
        )

    return steps


# Выполнить команды по порядку.
def run_pipeline(steps: List[Tuple[str, List[str]]], dry_run: bool) -> None:
    overall_start = time.perf_counter()
    for name, command in steps:
        printable = " ".join(command)
        print(f"[{name}] {printable}")
        start = time.perf_counter()
        if dry_run:
            print(f"[{name}] skipped (dry-run)")
            continue
        subprocess.run(command, check=True, cwd=ROOT)
        duration = time.perf_counter() - start
        print(f"[{name}] finished in {duration:.2f}s")
    total = time.perf_counter() - overall_start
    if not dry_run:
        print(f"Pipeline finished in {total:.2f}s")


def main() -> None:
    args = parse_args()
    steps = build_steps(args)
    if not steps:
        print("Nothing to run: every stage was skipped.")
        return
    run_pipeline(steps, args.dry_run)


if __name__ == "__main__":
    main()


