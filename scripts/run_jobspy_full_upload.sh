#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: $0 <input-csv> <batch-id> [max-reject-percent] [chunk-size] [limit] [max-rejections-absolute]" >&2
  exit 2
fi

INPUT="$1"
BATCH_ID="$2"
MAX_REJECT_PERCENT="${3:-8}"
CHUNK_SIZE="${4:-500}"
LIMIT="${5:-0}"
MAX_REJECTIONS_ABSOLUTE="${6:-0}"

ROOT_DIR="/home/deeplumen/jobspy-service"
EXPORT_DIR="$ROOT_DIR/ocp-export"
KEY_FILE="$EXPORT_DIR/jobspy.provider-api-key"
REJECTS_OUT="$EXPORT_DIR/${BATCH_ID}.rejects.jsonl"
LOG_FILE="$EXPORT_DIR/${BATCH_ID}.log"

if [[ ! -f "$INPUT" ]]; then
  echo "input CSV not found: $INPUT" >&2
  exit 1
fi

if [[ ! -s "$KEY_FILE" ]]; then
  echo "provider API key file missing or empty: $KEY_FILE" >&2
  exit 1
fi

mkdir -p "$EXPORT_DIR"

TOTAL_LINES="$(wc -l < "$INPUT")"
if [[ "$TOTAL_LINES" -le 1 ]]; then
  echo "input CSV has no data rows: $INPUT" >&2
  exit 1
fi

TOTAL_ROWS="$((TOTAL_LINES - 1))"
if [[ "$MAX_REJECTIONS_ABSOLUTE" -gt 0 ]]; then
  MAX_REJECTIONS="$MAX_REJECTIONS_ABSOLUTE"
else
  MAX_REJECTIONS="$(((TOTAL_ROWS * MAX_REJECT_PERCENT + 99) / 100))"
fi
PROVIDER_API_KEY="$(cat "$KEY_FILE")"

{
  echo "batch_id=$BATCH_ID"
  echo "input=$INPUT"
  echo "total_rows=$TOTAL_ROWS"
  echo "max_reject_percent=$MAX_REJECT_PERCENT"
  echo "max_rejections_absolute=$MAX_REJECTIONS_ABSOLUTE"
  echo "max_rejections=$MAX_REJECTIONS"
  echo "chunk_size=$CHUNK_SIZE"
  echo "limit=$LIMIT"
  echo "rejects_out=$REJECTS_OUT"
  echo "started_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} | tee "$LOG_FILE"

ARGS=(
  "$ROOT_DIR/scripts/jobspy_to_ocp_stream.py"
  --input "$INPUT" \
  --upload \
  --provider-api-key "$PROVIDER_API_KEY" \
  --registration-version 2 \
  --batch-id "$BATCH_ID" \
  --chunk-size "$CHUNK_SIZE" \
  --rejects-out "$REJECTS_OUT" \
  --max-rejections "$MAX_REJECTIONS"
)

if [[ "$LIMIT" -gt 0 ]]; then
  ARGS+=(--limit "$LIMIT")
fi

python3 "${ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"

code="${PIPESTATUS[0]}"
echo "finished_at=$(date -u +%Y-%m-%dT%H:%M:%SZ) exit_code=$code" | tee -a "$LOG_FILE"
exit "$code"
