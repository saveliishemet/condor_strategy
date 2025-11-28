"""
Этот скрипт сгруппировывает трейды по дате экспирации и объединяет их в один CSV файл.
"""

import argparse
import csv
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple


INSTRUMENT_REGEX = re.compile(
    r"^(?P<underlying>[A-Z]+)-(?P<day>\d{1,2})(?P<month>[A-Z]{3})(?P<year>\d{2})-(?P<strike>[\d.]+)-(?P<option_type>[CP])$"
)


# Извлечь дату экспирации из имени инструмента.
def parse_instrument_name(name: str) -> Tuple[str, datetime.date]:
    match = INSTRUMENT_REGEX.match(name)
    if not match:
        raise ValueError(f"Unexpected instrument format: {name}")
    year = int(match.group("year"))
    month = datetime.strptime(match.group("month"), "%b").month
    day = int(match.group("day"))
    year += 2000
    expiry_date = datetime(year, month, day, tzinfo=timezone.utc).date()
    return name, expiry_date


# Сгруппировать отдельные CSV файлы инструментов по дате экспирации.
def collect_files(input_dir: Path) -> Dict[datetime.date, List[Path]]:
    expiry_map: Dict[datetime.date, List[Path]] = defaultdict(list)
    for csv_path in input_dir.glob("BTC-*.csv"):
        try:
            instrument_name = csv_path.stem  # without .csv
            _, expiry_date = parse_instrument_name(instrument_name)
        except ValueError:
            continue
        expiry_map[expiry_date].append(csv_path)
    return expiry_map


# Объединить все файлы инструментов для одной даты экспирации в один CSV файл.
def merge_expiry_group(expiry: datetime.date, files: List[Path], output_dir: Path) -> None:
    merged_rows: List[dict] = []
    fieldnames = set()

    for path in sorted(files):
        with path.open() as fh:
            reader = csv.DictReader(fh)
            fieldnames.update(reader.fieldnames or [])
            for row in reader:
                if not row:
                    continue
                row["source_file"] = path.name
                merged_rows.append(row)

    if not merged_rows:
        return

    ordered_fields = ["source_file"] + sorted(fieldnames)
    output_path = output_dir / f"expiry_{expiry.isoformat()}.csv"
    with output_path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=ordered_fields)
        writer.writeheader()
        for row in merged_rows:
            ordered_row = {key: row.get(key, "") for key in ordered_fields}
            writer.writerow(ordered_row)


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge Deribit option trade CSVs by expiry date.")
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("trades_3dte"),
        help="Directory containing per-instrument trade CSVs.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("merged_by_expiry"),
        help="Directory to write merged CSVs.",
    )
    args = parser.parse_args()

    input_dir = args.input_dir
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")

    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    expiry_groups = collect_files(input_dir)
    for expiry_date, files in sorted(expiry_groups.items()):
        merge_expiry_group(expiry_date, files, output_dir)
        print(f"Merged expiry {expiry_date} ({len(files)} files) -> {output_dir}")


if __name__ == "__main__":
    main()


