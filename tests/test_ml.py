import csv
import tempfile
import unittest
from pathlib import Path

from src.nvda_ml import feature_at, labeled_rows, load_bars, split


def fixture(count=60):
    from datetime import date, timedelta
    start = date(2020, 1, 1)
    return [{"date": (start + timedelta(days=i)).isoformat(), "open": 10.0,
             "high": 11.0, "low": 9.0, "close": 10.0 + (i % 3) * .1,
             "volume": 1000} for i in range(count)]


class DataAndLeakageTests(unittest.TestCase):
    def test_current_features_do_not_read_future_bar(self):
        bars = fixture()
        original = feature_at(bars, 30)
        bars[31]["close"] = 9999
        self.assertEqual(original, feature_at(bars, 30))
        self.assertEqual(labeled_rows(bars)[10]["label_date"], bars[31]["date"])

    def test_split_label_cutoffs_precede_next_partition(self):
        training, validation, test = split(labeled_rows(fixture(80)))
        self.assertLess(training[-1]["label_date"], validation[0]["as_of"])
        self.assertLess(validation[-1]["label_date"], test[0]["as_of"])

    def test_rejects_invalid_ohlc_and_duplicate_date(self):
        rows = fixture()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bars.csv"
            def write():
                with path.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=("date", "open", "high", "low", "close", "volume"))
                    writer.writeheader()
                    writer.writerows(rows)
            rows[4]["high"] = 8.0
            write()
            with self.assertRaisesRegex(ValueError, "OHLC"):
                load_bars(path)
            rows[4]["high"] = 11.0
            rows[5]["date"] = rows[4]["date"]
            write()
            with self.assertRaisesRegex(ValueError, "duplicate or nonchronological"):
                load_bars(path)


if __name__ == "__main__":
    unittest.main()
