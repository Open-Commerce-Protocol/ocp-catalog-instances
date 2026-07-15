#!/usr/bin/env python3
import argparse
import csv

csv.field_size_limit(32 * 1024 * 1024)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract exact JobSpy CSV rows by id.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--id", action="append", required=True, dest="ids")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    wanted = set(args.ids)
    found: set[str] = set()
    with open(args.input, "r", encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise RuntimeError("input CSV has no header")
        with open(args.out, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=reader.fieldnames)
            writer.writeheader()
            for row in reader:
                row_id = row.get("id")
                if row_id in wanted:
                    writer.writerow(row)
                    found.add(row_id)
                    if found == wanted:
                        break
    missing = sorted(wanted - found)
    if missing:
        raise RuntimeError(f"missing requested ids: {', '.join(missing)}")
    print(f"extracted {len(found)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
