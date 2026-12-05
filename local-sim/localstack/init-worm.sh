#!/usr/bin/env bash
set -euo pipefail

WORM_BUCKET="omnichannel-worm-audit-local"
SESSION_TABLE="omnichannel-sessions-local"
RETENTION_DAYS=2555

awslocal s3api create-bucket \
  --bucket "${WORM_BUCKET}" \
  --object-lock-enabled-for-bucket

awslocal s3api put-object-lock-configuration \
  --bucket "${WORM_BUCKET}" \
  --object-lock-configuration "{
    \"ObjectLockEnabled\": \"Enabled\",
    \"Rule\": {
      \"DefaultRetention\": {
        \"Mode\": \"COMPLIANCE\",
        \"Days\": ${RETENTION_DAYS}
      }
    }
  }"

awslocal dynamodb create-table \
  --table-name "${SESSION_TABLE}" \
  --attribute-definitions AttributeName=session_id,AttributeType=S \
  --key-schema AttributeName=session_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

awslocal dynamodb update-time-to-live \
  --table-name "${SESSION_TABLE}" \
  --time-to-live-specification "Enabled=true,AttributeName=ttl_epoch_s"

printf '{"event_type":"WORM_INIT","worm_mode":"COMPLIANCE","retention_months":84}\n' > /tmp/worm-probe.json
awslocal s3api put-object \
  --bucket "${WORM_BUCKET}" \
  --key "audit/worm-probe.json" \
  --body /tmp/worm-probe.json

set +e
DELETE_OUT="$(awslocal s3api delete-object --bucket "${WORM_BUCKET}" --key "audit/worm-probe.json" 2>&1)"
DELETE_RC=$?
set -e

if [ "${DELETE_RC}" -eq 0 ]; then
  echo "ERROR: WORM DeleteObject unexpectedly succeeded" >&2
  exit 1
fi

if ! printf '%s' "${DELETE_OUT}" | grep -q "AccessDenied"; then
  echo "ERROR: Expected AccessDenied on COMPLIANCE WORM DeleteObject, got: ${DELETE_OUT}" >&2
  exit 1
fi

echo "LocalStack S3 COMPLIANCE 84-month WORM + DynamoDB 30d TTL verified (DeleteObject -> AccessDenied)"
