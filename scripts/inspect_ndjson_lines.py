#!/usr/bin/env python3
import argparse
import json


def main() -> int:
    parser = argparse.ArgumentParser(description="Print compact diagnostics for selected NDJSON lines.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--lines", required=True, help="Comma-separated 1-based line numbers.")
    args = parser.parse_args()

    targets = {int(value) for value in args.lines.split(",") if value}
    with open(args.input, encoding="utf-8") as handle:
        for index, line in enumerate(handle, start=1):
            if index not in targets:
                continue
            obj = json.loads(line)
            posting = next(
                (descriptor.get("data", {}) for descriptor in obj.get("descriptors", []) if descriptor.get("pack_id") == "ocp.job.posting.v1"),
                {},
            )
            print(json.dumps({
                "line": index,
                "object_id": obj.get("object_id"),
                "title": obj.get("title"),
                "job_url": posting.get("job_url"),
                "job_url_direct": posting.get("job_url_direct"),
                "title_len": len(obj.get("title") or ""),
                "summary_len": len(obj.get("summary") or ""),
                "source_url_len": len(obj.get("source_url") or ""),
                "descriptor_lengths": [
                    {
                        "pack_id": descriptor.get("pack_id"),
                        "fields": {
                            key: len(value) if isinstance(value, str) else value
                            for key, value in descriptor.get("data", {}).items()
                        },
                    }
                    for descriptor in obj.get("descriptors", [])
                ],
            }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
