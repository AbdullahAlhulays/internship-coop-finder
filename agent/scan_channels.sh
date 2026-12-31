#!/usr/bin/env bash
# One full scan of every channel. Run through storage.py by
# .github/workflows/scan-opportunities.yml, which may run it again from
# fresh data, so each run starts by clearing its own result files.
set -euo pipefail

CREATED_IDS_FILE="$RUNNER_TEMP/created-ids.txt"
FAILURE_COUNT_FILE="$RUNNER_TEMP/extraction-failures.txt"
FAILURE_REASONS_FILE="$RUNNER_TEMP/extraction-failure-reasons.txt"

: > "$CREATED_IDS_FILE"
echo 0 > "$FAILURE_COUNT_FILE"
: > "$FAILURE_REASONS_FILE"

for channel in $CHANNELS; do
  if [[ ! "$channel" =~ ^[A-Za-z0-9_]+$ ]]; then
    echo "Invalid Telegram channel username: $channel" >&2
    exit 1
  fi

  ids_json="$RUNNER_TEMP/${channel}-created.json"
  summary_json="$RUNNER_TEMP/${channel}-summary.json"
  python agent/run.py \
    --channel "$channel" \
    --limit "$POST_LIMIT" \
    --pages "${LOOK_BACK_PAGES:-3}" \
    --defer-send \
    --extraction-attempts 3 \
    --created-ids-file "$ids_json" \
    --summary-file "$summary_json"

  jq -r '.[]' "$ids_json" >> "$CREATED_IDS_FILE"
  jq -r '.failures[]' "$summary_json" >> "$FAILURE_REASONS_FILE"
  current_failures=$(cat "$FAILURE_COUNT_FILE")
  channel_failures=$(jq -r '.failed' "$summary_json")
  echo $((current_failures + channel_failures)) > "$FAILURE_COUNT_FILE"
  if [ "$(jq -r '.provider_blocked' "$summary_json")" = "true" ]; then
    echo "Provider configuration failed; preserving scan state and skipping remaining channels." >&2
    break
  fi
  if [ "$(jq -r '.rate_limited // false' "$summary_json")" = "true" ]; then
    echo "Provider rate limit exhausted across retries; preserving scan state and skipping remaining channels for this hour." >&2
    break
  fi
done

sort -u "$CREATED_IDS_FILE" -o "$CREATED_IDS_FILE"
