"""Extract the development-only NVDA subset from the supplied multi-ticker CSV."""
import csv
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "all_stocks_5yr.csv"
DESTINATION = ROOT / "data" / "raw" / "nvda.csv"
COLUMNS = ("date", "open", "high", "low", "close", "volume")


def main() -> None:
    with SOURCE.open(newline="", encoding="utf-8-sig") as source:
        rows = [
            {column: row[column] for column in COLUMNS}
            for row in csv.DictReader(source)
            if row["Name"] == "NVDA"
        ]
    if not rows:
        raise ValueError("Source contains no NVDA rows")
    dates = [row["date"] for row in rows]
    if dates != sorted(set(dates)):
        raise ValueError("NVDA dates must be strictly increasing and unique")
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    with DESTINATION.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    digest = hashlib.sha256(DESTINATION.read_bytes()).hexdigest()
    print(f"NVDA rows={len(rows)} first={dates[0]} last={dates[-1]} sha256={digest}")


if __name__ == "__main__":
    main()
