#!/usr/bin/env python3
import argparse
import csv
import json
import sys
from pathlib import Path

csv.field_size_limit(32 * 1024 * 1024)


def main() -> int:
    parser = argparse.ArgumentParser(description="Find a JobSpy CSV row by id and print selected fields.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--id", required=True)
    args = parser.parse_args()

    with Path(args.input).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for line_number, row in enumerate(reader, start=2):
            if row.get("id") != args.id:
                continue
            print(json.dumps({
                "line_number": line_number,
                "id": row.get("id"),
                "title": row.get("title"),
                "company": row.get("company"),
                "job_url": row.get("job_url"),
                "job_url_direct": row.get("job_url_direct"),
                "location": row.get("location"),
            }, ensure_ascii=False, separators=(",", ":")))
            return 0
    print(f"id not found: {args.id}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
