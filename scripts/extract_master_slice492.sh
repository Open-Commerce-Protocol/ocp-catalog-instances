#!/usr/bin/env bash
set -euo pipefail

python3 /home/deeplumen/jobspy-service/scripts/jobspy_to_ocp_stream.py \
  --input /home/deeplumen/jobspy-service/ocp-export/indeed_master.full-input-20260708T1554Z.csv \
  --skip-converted 492000 \
  --converted-limit 1000 \
  --out /home/deeplumen/jobspy-service/ocp-export/master-valid492001-493000.ndjson \
  --rejects-out /home/deeplumen/jobspy-service/ocp-export/master-slice492.rejects.jsonl \
  --max-rejections 250000 \
  > /tmp/master-slice492.stdout \
  2> /tmp/master-slice492.stderr

wc -l \
  /home/deeplumen/jobspy-service/ocp-export/master-valid492001-493000.ndjson \
  /home/deeplumen/jobspy-service/ocp-export/master-slice492.rejects.jsonl
cat /tmp/master-slice492.stderr
