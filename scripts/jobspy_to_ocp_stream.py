#!/usr/bin/env python3
import argparse
import csv
import hashlib
import json
import re
import sys
import time
import http.client
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_HEADERS = {
    "id",
    "site",
    "job_url",
    "job_url_direct",
    "title",
    "company",
    "location",
    "date_posted",
    "job_type",
    "salary_source",
    "interval",
    "min_amount",
    "max_amount",
    "currency",
    "is_remote",
    "job_level",
    "job_function",
    "emails",
    "description",
    "company_industry",
    "company_url",
    "company_logo",
    "company_num_employees",
    "company_revenue",
    "company_description",
    "skills",
    "experience_range",
    "company_rating",
    "company_reviews_count",
    "vacancy_count",
    "work_from_home_type",
}

JOB_POSTING_PACK_ID = "ocp.job.posting.v1"
JOB_COMPENSATION_PACK_ID = "ocp.job.compensation.v1"
JOB_WORKPLACE_PACK_ID = "ocp.job.workplace.v1"
JOB_COMPANY_PACK_ID = "ocp.job.company.v1"
JOB_REQUIREMENTS_PACK_ID = "ocp.job.requirements.v1"
MAX_DESCRIPTOR_PAYLOAD_BYTES = 64 * 1024
MAX_UPLOAD_ATTEMPTS = 5
CSV_FIELD_SIZE_LIMIT = 32 * 1024 * 1024
HOSTNAME_PATTERN = re.compile(r"^[A-Za-z0-9.-]+$")
SURROGATE_ESCAPE_PATTERN = re.compile(r"\\u[dD][89aAbB][0-9a-fA-F]{2}")


class ImporterError(Exception):
    pass


def main() -> int:
    csv.field_size_limit(CSV_FIELD_SIZE_LIMIT)
    parser = argparse.ArgumentParser(description="Convert JobSpy CSV rows to OCP job CommercialObject NDJSON and optionally stream-upload them.")
    parser.add_argument("--input", required=True, help="Explicit JobSpy CSV file path.")
    parser.add_argument("--catalog-url", default="https://overseajobs.catalog.pageflux.net", help="Job Catalog public base URL.")
    parser.add_argument("--catalog-id", default="cat_ocp_jobs_prod")
    parser.add_argument("--provider-id", default="jobspy")
    parser.add_argument("--registration-version", type=int, default=1)
    parser.add_argument("--provider-api-key", default="", help="Existing provider API key. Required for --upload unless --register-provider is used.")
    parser.add_argument("--provider-api-key-file", default="", help="Read an existing provider API key from this file. Required for --upload unless --provider-api-key or --register-provider is used.")
    parser.add_argument("--provider-key-out", default="", help="Write provider_api_key returned by --register-provider to this file with mode 0600.")
    parser.add_argument("--register-provider", action="store_true", help="Register the provider first and use the returned one-time provider_api_key.")
    parser.add_argument("--batch-id", default="", help="Stable stream batch id. Defaults to source file stem plus current UTC timestamp.")
    parser.add_argument("--chunk-size", type=int, default=500)
    parser.add_argument("--limit", type=int, default=0, help="Dry-run/upload only the first N converted rows.")
    parser.add_argument("--skip-converted", type=int, default=0, help="Skip the first N valid converted objects before writing or uploading.")
    parser.add_argument("--converted-limit", type=int, default=0, help="Stop after N valid converted objects after --skip-converted.")
    parser.add_argument("--out", default="", help="Write NDJSON to this file during dry-run.")
    parser.add_argument("--upload", action="store_true", help="Stream upload to /ocp/objects/sync/stream.")
    parser.add_argument("--rejects-out", default="", help="Write rejected CSV rows and errors as JSONL. Without this, the first invalid row fails the run.")
    parser.add_argument("--max-rejections", type=int, default=0, help="Maximum rejected row count allowed when --rejects-out is set.")
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.is_file():
        raise ImporterError(f"Input CSV not found: {input_path}")
    if args.chunk_size < 1 or args.chunk_size > 1000:
        raise ImporterError("--chunk-size must be from 1 to 1000")
    if args.max_rejections < 0:
        raise ImporterError("--max-rejections must be non-negative")
    if args.skip_converted < 0:
        raise ImporterError("--skip-converted must be non-negative")
    if args.converted_limit < 0:
        raise ImporterError("--converted-limit must be non-negative")
    if args.max_rejections > 0 and not args.rejects_out:
        raise ImporterError("--max-rejections requires --rejects-out")

    catalog_url = args.catalog_url.rstrip("/")
    stats = validate_csv(input_path)
    provider_api_key = args.provider_api_key
    if args.provider_api_key_file:
        key_path = Path(args.provider_api_key_file)
        if not key_path.is_file():
            raise ImporterError(f"--provider-api-key-file does not exist: {key_path}")
        provider_api_key = key_path.read_text(encoding="utf-8").strip()
        if not provider_api_key:
            raise ImporterError(f"--provider-api-key-file is empty: {key_path}")
    if args.upload:
      assert_catalog_ready(catalog_url, args.catalog_id)
      if args.register_provider:
          provider_api_key = register_provider(catalog_url, args)
          if args.provider_key_out:
              key_path = Path(args.provider_key_out)
              key_path.write_text(provider_api_key + "\n", encoding="utf-8")
              key_path.chmod(0o600)
      if not provider_api_key:
          raise ImporterError("--provider-api-key is required for --upload unless --register-provider is set")

    batch_id = args.batch_id or f"{input_path.stem}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    converted = 0
    rejected = 0
    duplicate_ids: dict[str, int] = {}
    seen_ids: dict[str, int] = {}

    if args.upload:
        rejected = upload_stream(input_path, catalog_url, args, provider_api_key, batch_id, seen_ids, duplicate_ids)
        converted = len(seen_ids)
    else:
        out_handle = open(args.out, "w", encoding="utf-8", newline="\n") if args.out else sys.stdout
        rejects_handle = open(args.rejects_out, "w", encoding="utf-8", newline="\n") if args.rejects_out else None
        try:
            for result in iter_object_results(input_path, args.provider_id, args.limit, rejects_handle, args.skip_converted, args.converted_limit):
                if "error" in result:
                    rejected += 1
                    if rejected > args.max_rejections:
                        raise ImporterError(f"Rejected row count {rejected} exceeds --max-rejections {args.max_rejections}")
                    continue
                line_number = result["line_number"]
                obj = result["object"]
                object_id = obj["object_id"]
                if object_id in seen_ids:
                    duplicate_ids[object_id] = line_number
                    duplicate_error = f"Duplicate object_id {object_id} at line {line_number}; first seen at line {seen_ids[object_id]}"
                    if rejects_handle:
                        write_reject(rejects_handle, line_number, duplicate_error, {})
                        rejected += 1
                        if rejected > args.max_rejections:
                            raise ImporterError(f"Rejected row count {rejected} exceeds --max-rejections {args.max_rejections}")
                        continue
                    raise ImporterError(duplicate_error)
                seen_ids[object_id] = line_number
                out_handle.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
                converted += 1
        finally:
            if out_handle is not sys.stdout:
                out_handle.close()
            if rejects_handle:
                rejects_handle.close()

    print(json.dumps({
        "status": "ok",
        "input": str(input_path),
        "header_count": stats["header_count"],
        "converted_count": converted,
        "rejected_count": rejected,
        "rejects_out": args.rejects_out or None,
        "batch_id": batch_id,
        "upload": args.upload,
    }), file=sys.stderr)
    return 0


def validate_csv(path: Path) -> dict[str, int]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ImporterError("CSV header is missing")
        headers = set(reader.fieldnames)
        missing = sorted(REQUIRED_HEADERS - headers)
        if missing:
            raise ImporterError(f"CSV header is missing required columns: {', '.join(missing)}")
        return {"header_count": len(reader.fieldnames)}


def iter_objects(path: Path, provider_id: str, limit: int):
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for line_number, row in enumerate(reader, start=2):
            if limit and line_number - 1 > limit:
                return
            yield line_number, convert_row(row, provider_id, line_number)


def iter_object_results(path: Path, provider_id: str, limit: int, rejects_handle, skip_converted: int = 0, converted_limit: int = 0):
    converted_seen = 0
    converted_yielded = 0
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for line_number, row in enumerate(reader, start=2):
            if limit and line_number - 1 > limit:
                return
            try:
                obj = convert_row(row, provider_id, line_number)
                converted_seen += 1
                if converted_seen <= skip_converted:
                    continue
                if converted_limit and converted_yielded >= converted_limit:
                    return
                converted_yielded += 1
                yield {
                    "line_number": line_number,
                    "object": obj,
                }
            except ImporterError as error:
                if converted_seen < skip_converted:
                    continue
                if not rejects_handle:
                    raise
                write_reject(rejects_handle, line_number, str(error), row)
                yield {
                    "line_number": line_number,
                    "error": str(error),
                }


def convert_row(row: dict[str, str | None], provider_id: str, line_number: int) -> dict:
    title = required(row, "title", line_number)
    company = required(row, "company", line_number)
    location = required(row, "location", line_number)
    job_url = clean(row.get("job_url"))
    job_url_direct = clean(row.get("job_url_direct"))
    validate_url(job_url, "job_url", line_number)
    validate_url(job_url_direct, "job_url_direct", line_number)
    if not job_url and not job_url_direct:
        raise ImporterError(f"Line {line_number}: one of job_url or job_url_direct is required")
    object_id = stable_object_id(row, job_url or job_url_direct or "", line_number)
    summary = clean(row.get("description"))

    descriptors = [
        {
            "pack_id": JOB_POSTING_PACK_ID,
            "data": compact({
                "title": title,
                "company_name": company,
                "location_text": location,
                "job_url": job_url,
                "job_url_direct": job_url_direct,
                "date_posted": clean(row.get("date_posted")),
                "description": summary,
                "site": clean(row.get("site")),
                "source_id": clean(row.get("id")),
            }),
        },
        {
            "pack_id": JOB_WORKPLACE_PACK_ID,
            "data": compact({
                "location_text": location,
                "is_remote": parse_bool(row.get("is_remote"), "is_remote", line_number),
                "work_from_home_type": clean(row.get("work_from_home_type")),
            }),
        },
    ]
    compensation = compact({
        "salary_source": clean(row.get("salary_source")),
        "interval": clean(row.get("interval")),
        "min_amount": parse_float(row.get("min_amount"), "min_amount", line_number),
        "max_amount": parse_float(row.get("max_amount"), "max_amount", line_number),
        "currency": clean(row.get("currency")),
    })
    if compensation:
        descriptors.append({"pack_id": JOB_COMPENSATION_PACK_ID, "data": compensation})
    company_pack = compact({
        "company_url": clean(row.get("company_url")),
        "company_logo": clean(row.get("company_logo")),
        "company_industry": clean(row.get("company_industry")),
        "company_rating": parse_float(row.get("company_rating"), "company_rating", line_number),
        "company_reviews_count": parse_int(row.get("company_reviews_count"), "company_reviews_count", line_number),
        "company_description": clean(row.get("company_description")),
    })
    if company_pack:
        descriptors.append({"pack_id": JOB_COMPANY_PACK_ID, "data": company_pack})
    requirements = compact({
        "skills": clean(row.get("skills")),
        "experience_range": clean(row.get("experience_range")),
        "job_level": clean(row.get("job_level")),
        "job_function": clean(row.get("job_function")),
        "job_type": clean(row.get("job_type")),
    })
    if requirements:
        descriptors.append({"pack_id": JOB_REQUIREMENTS_PACK_ID, "data": requirements})

    obj = compact({
        "ocp_version": "1.0",
        "kind": "CommercialObject",
        "id": f"{provider_id}:{object_id}",
        "object_id": object_id,
        "object_type": "job",
        "provider_id": provider_id,
        "title": title,
        "summary": summary,
        "status": "active",
        "source_url": job_url or job_url_direct,
        "provenance": compact({
            "authority_type": "imported_snapshot",
            "provider_id": provider_id,
            "source": "jobspy",
            "source_site": clean(row.get("site")),
            "source_uri": job_url or job_url_direct,
            "source_object_id": clean(row.get("id")),
            "collected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "verification_status": "unverified",
            "trust_tier": "unverified",
        }),
        "descriptors": descriptors,
    })
    validate_text_integrity(obj, line_number)
    validate_descriptor_payload_sizes(obj, line_number)
    return obj


def validate_text_integrity(value, line_number: int, path: str = "$") -> None:
    if isinstance(value, str):
        for char in value:
            codepoint = ord(char)
            if 0xD800 <= codepoint <= 0xDFFF:
                raise ImporterError(f"Line {line_number}: {path} contains invalid UTF-16 surrogate U+{codepoint:04X}")
            if codepoint > 0xFFFF:
                raise ImporterError(f"Line {line_number}: {path} contains unsupported supplementary-plane code point U+{codepoint:04X}")
        match = SURROGATE_ESCAPE_PATTERN.search(value)
        if match:
            raise ImporterError(f"Line {line_number}: {path} contains invalid literal surrogate escape {match.group(0)}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            validate_text_integrity(item, line_number, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            validate_text_integrity(item, line_number, f"{path}[{index}]")


def validate_descriptor_payload_sizes(obj: dict, line_number: int) -> None:
    for descriptor in obj.get("descriptors", []):
        payload_size = len(json.dumps(descriptor.get("data", {}), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if payload_size > MAX_DESCRIPTOR_PAYLOAD_BYTES:
            pack_id = descriptor.get("pack_id", "unknown")
            object_id = obj.get("object_id", "unknown")
            raise ImporterError(
                f"Line {line_number}: descriptor {pack_id} for object_id {object_id} is {payload_size} bytes; "
                f"maximum is {MAX_DESCRIPTOR_PAYLOAD_BYTES}"
            )


def upload_stream(path: Path, catalog_url: str, args, provider_api_key: str, batch_id: str, seen_ids: dict[str, int], duplicate_ids: dict[str, int]) -> int:
    rejected = 0
    rejects_handle = open(args.rejects_out, "w", encoding="utf-8", newline="\n") if args.rejects_out else None
    batch: list[bytes] = []
    batch_index = 0
    accepted = 0

    def flush_batch() -> None:
        nonlocal batch, batch_index, accepted
        if not batch:
            return
        batch_object_count = len(batch)
        post_ndjson_batch(
            catalog_url,
            args,
            provider_api_key,
            f"{batch_id}:{batch_index:08d}",
            batch,
        )
        accepted += batch_object_count
        print(json.dumps({
            "event": "batch_uploaded",
            "batch_id": f"{batch_id}:{batch_index:08d}",
            "object_count": batch_object_count,
            "accepted_so_far": accepted,
            "rejected_so_far": rejected,
        }, separators=(",", ":")), file=sys.stderr, flush=True)
        batch = []
        batch_index += 1

    try:
        for result in iter_object_results(path, args.provider_id, args.limit, rejects_handle, args.skip_converted, args.converted_limit):
            if "error" in result:
                rejected += 1
                if rejected > args.max_rejections:
                    raise ImporterError(f"Rejected row count {rejected} exceeds --max-rejections {args.max_rejections}")
                continue
            line_number = result["line_number"]
            obj = result["object"]
            object_id = obj["object_id"]
            if object_id in seen_ids:
                duplicate_ids[object_id] = line_number
                duplicate_error = f"Duplicate object_id {object_id} at line {line_number}; first seen at line {seen_ids[object_id]}"
                if rejects_handle:
                    write_reject(rejects_handle, line_number, duplicate_error, {})
                    rejected += 1
                    if rejected > args.max_rejections:
                        raise ImporterError(f"Rejected row count {rejected} exceeds --max-rejections {args.max_rejections}")
                    continue
                raise ImporterError(duplicate_error)
            seen_ids[object_id] = line_number
            batch.append(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            if len(batch) >= args.chunk_size:
                flush_batch()
        flush_batch()
        return rejected
    finally:
        if rejects_handle:
            rejects_handle.close()


def post_ndjson_batch(catalog_url: str, args, provider_api_key: str, batch_id: str, lines: list[bytes]) -> None:
    query = urllib.parse.urlencode({
        "provider_id": args.provider_id,
        "registration_version": str(args.registration_version),
        "batch_id": batch_id,
        "chunk_size": str(args.chunk_size),
    })
    url = f"{catalog_url}/ocp/objects/sync/stream?{query}"
    body = b"".join(lines)
    response = None
    for attempt in range(1, MAX_UPLOAD_ATTEMPTS + 1):
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/x-ndjson",
                "x-api-key": provider_api_key,
            },
        )
        try:
            response = open_json(request)
            break
        except ImporterError as error:
            if not str(error).startswith("Network/TLS error") or attempt == MAX_UPLOAD_ATTEMPTS:
                raise
            sleep_seconds = min(60, 2 ** attempt)
            print(json.dumps({
                "event": "batch_retry",
                "batch_id": batch_id,
                "attempt": attempt,
                "next_attempt": attempt + 1,
                "sleep_seconds": sleep_seconds,
                "error": str(error),
            }, separators=(",", ":")), file=sys.stderr, flush=True)
            time.sleep(sleep_seconds)
    if response is None:
        raise ImporterError(f"Stream upload did not return a response for batch {batch_id}")
    if response.get("status") not in {"accepted", "partial"}:
        raise ImporterError(f"Stream upload did not return accepted/partial status: {json.dumps(response, ensure_ascii=False)}")
    if response.get("rejected_count", 0) > 0:
        raise ImporterError(f"Stream upload rejected {response['rejected_count']} objects: {json.dumps(response, ensure_ascii=False)}")


def assert_catalog_ready(catalog_url: str, catalog_id: str) -> None:
    health = open_json(urllib.request.Request(f"{catalog_url}/ocp/health"))
    if health.get("catalog_id") != catalog_id or health.get("ready") is not True or health.get("status") != "healthy":
        raise ImporterError(f"Catalog health is not ready for {catalog_id}: {json.dumps(health, ensure_ascii=False)}")
    well_known = open_json(urllib.request.Request(f"{catalog_url}/.well-known/ocp-catalog"))
    if well_known.get("catalog_id") != catalog_id:
        raise ImporterError(f"Well-known catalog_id mismatch: {json.dumps(well_known, ensure_ascii=False)}")
    manifest = open_json(urllib.request.Request(f"{catalog_url}/ocp/manifest"))
    if manifest.get("catalog_id") != catalog_id:
        raise ImporterError(f"Manifest catalog_id mismatch: {json.dumps(manifest, ensure_ascii=False)}")


def register_provider(catalog_url: str, args) -> str:
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    payload = {
        "ocp_version": "1.0",
        "kind": "ProviderRegistration",
        "id": f"preg_{args.provider_id}_{int(time.time())}",
        "catalog_id": args.catalog_id,
        "registration_version": args.registration_version,
        "updated_at": now,
        "provider": {
            "provider_id": args.provider_id,
            "entity_type": "platform",
            "display_name": "JobSpy Overseas Jobs",
            "homepage": "https://github.com/Bunsly/JobSpy",
        },
        "object_declarations": [
            {
                "guaranteed_fields": [
                    f"{JOB_POSTING_PACK_ID}#/title",
                    f"{JOB_POSTING_PACK_ID}#/company_name",
                    f"{JOB_POSTING_PACK_ID}#/location_text",
                    f"{JOB_POSTING_PACK_ID}#/job_url",
                ],
                "optional_fields": [
                    f"{JOB_POSTING_PACK_ID}#/job_url_direct",
                    f"{JOB_COMPENSATION_PACK_ID}#/min_amount",
                    f"{JOB_COMPENSATION_PACK_ID}#/max_amount",
                    f"{JOB_WORKPLACE_PACK_ID}#/is_remote",
                    f"{JOB_REQUIREMENTS_PACK_ID}#/skills",
                ],
                "sync": {
                    "preferred_capabilities": ["ocp.push.batch"],
                    "avoid_capabilities_unless_necessary": [],
                    "provider_endpoints": {},
                },
            },
        ],
    }
    request = urllib.request.Request(
        f"{catalog_url}/ocp/providers/register",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    response = open_json(request)
    if response.get("status") not in {"accepted_full", "accepted_limited"}:
        raise ImporterError(f"Provider registration was not accepted: {json.dumps(response, ensure_ascii=False)}")
    provider_api_key = response.get("provider_api_key")
    if not provider_api_key:
        raise ImporterError("Provider registration response did not include provider_api_key")
    return provider_api_key


def open_json(request: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as error:
        incomplete_suffix = ""
        try:
            raw_body = error.read()
        except http.client.IncompleteRead as incomplete:
            raw_body = incomplete.partial
            incomplete_suffix = (
                f" (incomplete response body: read {len(incomplete.partial)} bytes, "
                f"missing {incomplete.expected} bytes)"
            )
        body = raw_body.decode("utf-8", errors="replace")
        raise ImporterError(f"HTTP {error.code} for {request.full_url}{incomplete_suffix}: {body}") from error
    except urllib.error.URLError as error:
        raise ImporterError(f"Network/TLS error for {request.full_url}: {error.reason}") from error
    except json.JSONDecodeError as error:
        raise ImporterError(f"Invalid JSON response from {request.full_url}: {error}") from error


def stable_object_id(row: dict[str, str | None], url: str, line_number: int) -> str:
    source_id = clean(row.get("id"))
    if source_id:
        return source_id
    if not url:
        raise ImporterError(f"Line {line_number}: cannot derive object_id without id or URL")
    return "url_" + hashlib.sha256(url.strip().lower().encode("utf-8")).hexdigest()[:32]


def required(row: dict[str, str | None], key: str, line_number: int) -> str:
    value = clean(row.get(key))
    if not value:
        raise ImporterError(f"Line {line_number}: {key} is required")
    return value


def validate_url(value: str | None, field: str, line_number: int) -> None:
    if value is None:
        return
    parsed = urllib.parse.urlparse(value)
    decoded = urllib.parse.unquote(value)
    hostname = parsed.hostname or ""
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not hostname
        or "<" in decoded
        or ">" in decoded
        or "FULL_SITE_DOMAIN" in decoded.upper()
        or "%" in hostname
        or ".." in hostname
        or not HOSTNAME_PATTERN.fullmatch(hostname)
    ):
        raise ImporterError(f"Line {line_number}: {field} must be an absolute http(s) URL, got {value!r}")


def clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def compact(value: dict) -> dict:
    return {key: item for key, item in value.items() if item is not None}


def write_reject(handle, line_number: int, error: str, row: dict) -> None:
    handle.write(json.dumps({
        "line_number": line_number,
        "error": error,
        "row": row,
    }, ensure_ascii=False, separators=(",", ":")) + "\n")


def parse_float(value: str | None, field: str, line_number: int) -> float | None:
    cleaned = clean(value)
    if cleaned is None:
        return None
    try:
        return float(cleaned)
    except ValueError as error:
        raise ImporterError(f"Line {line_number}: {field} must be numeric, got {cleaned!r}") from error


def parse_int(value: str | None, field: str, line_number: int) -> int | None:
    cleaned = clean(value)
    if cleaned is None:
        return None
    try:
        return int(float(cleaned))
    except ValueError as error:
        raise ImporterError(f"Line {line_number}: {field} must be integer, got {cleaned!r}") from error


def parse_bool(value: str | None, field: str, line_number: int) -> bool | None:
    cleaned = clean(value)
    if cleaned is None:
        return None
    normalized = cleaned.lower()
    if normalized in {"true", "1", "yes", "y"}:
        return True
    if normalized in {"false", "0", "no", "n"}:
        return False
    raise ImporterError(f"Line {line_number}: {field} must be boolean, got {cleaned!r}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ImporterError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
