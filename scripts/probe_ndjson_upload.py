#!/usr/bin/env python3
import argparse
import json
import urllib.parse
import urllib.request
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe a slice of an NDJSON upload against an OCP catalog.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--start", type=int, required=True, help="1-based NDJSON line start.")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--catalog-url", default="https://overseajobs.catalog.pageflux.net")
    parser.add_argument("--provider-id", default="jobspy")
    parser.add_argument("--registration-version", type=int, default=2)
    parser.add_argument("--provider-key-file", required=True)
    parser.add_argument("--batch-id", required=True)
    args = parser.parse_args()

    if args.start < 1:
        raise SystemExit("--start must be >= 1")
    if args.count < 1:
        raise SystemExit("--count must be >= 1")

    lines = []
    first = args.start
    last = args.start + args.count - 1
    with Path(args.input).open("rb") as handle:
        for index, line in enumerate(handle, start=1):
            if index < first:
                continue
            if index > last:
                break
            lines.append(line)

    if not lines:
        raise SystemExit("selected slice is empty")

    query = urllib.parse.urlencode({
        "provider_id": args.provider_id,
        "registration_version": str(args.registration_version),
        "batch_id": args.batch_id,
        "chunk_size": str(len(lines)),
    })
    request = urllib.request.Request(
        f"{args.catalog_url.rstrip('/')}/ocp/objects/sync/stream?{query}",
        data=b"".join(lines),
        method="POST",
        headers={
            "Content-Type": "application/x-ndjson",
            "x-api-key": Path(args.provider_key_file).read_text(encoding="utf-8").strip(),
        },
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        body = json.loads(response.read().decode("utf-8"))
    print(json.dumps({
        "start": first,
        "count": len(lines),
        "status": body.get("status"),
        "accepted_count": body.get("accepted_count"),
        "rejected_count": body.get("rejected_count"),
        "body": body,
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
