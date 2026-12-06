#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib.sh
source "${SCRIPT_DIR}/lib.sh"

VERB=""
ENV_NAME=""
DRY_RUN="false"
AS_JSON="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    preview|create|change|destroy)
      if [[ -n "$VERB" ]]; then
        echo "Multiple verbs specified" >&2
        exit 2
      fi
      VERB="$1"
      shift
      ;;
    --verb)
      [[ $# -ge 2 ]] || { echo "Missing value for --verb" >&2; exit 2; }
      VERB="$2"
      shift 2
      ;;
    --env)
      [[ $# -ge 2 ]] || { echo "Missing value for --env" >&2; exit 2; }
      ENV_NAME="$2"
      shift 2
      ;;
    --env=*)
      ENV_NAME="${1#*=}"
      shift
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    --json)
      AS_JSON="true"
      shift
      ;;
    -h|--help)
      echo "Usage: lifecycle.sh <preview|create|change|destroy> --env <dev|prod> [--dry-run] [--json]"
      exit 0
      ;;
    *)
      if [[ -z "$VERB" && "$1" != -* ]]; then
        VERB="$1"
        shift
      else
        echo "Unknown argument: $1" >&2
        exit 2
      fi
      ;;
  esac
done

validate_verb "$VERB" || { echo "Invalid or missing verb: ${VERB}" >&2; exit 2; }
validate_env "$ENV_NAME" || { echo "Invalid or missing env: ${ENV_NAME}" >&2; exit 2; }

PROJECT_SLUG="hybrid-stock-omnichannel-suite"
TEARDOWN_LABEL="app=hybrid-stock-omnichannel-suite"
BUDGET_CAP_USD=50
if [[ "$ENV_NAME" == "prod" ]]; then
  DELETION_PROTECTION="true"
else
  DELETION_PROTECTION="false"
fi

if [[ "$DRY_RUN" != "true" ]]; then
  if [[ "${ENABLE_LIVE_INFRA:-0}" != "1" ]]; then
    echo "Refusing live infrastructure action '${VERB}' for env '${ENV_NAME}': pass --dry-run for offline preview or set ENABLE_LIVE_INFRA=1 with OpenTofu installed." >&2
    exit 1
  fi
  if [[ "$VERB" == "destroy" && "$DELETION_PROTECTION" == "true" ]]; then
    echo "Refusing live destroy on '${ENV_NAME}': deletion protection is enabled." >&2
    exit 1
  fi
  if ! command -v tofu >/dev/null 2>&1; then
    echo "Refusing live infrastructure action '${VERB}': 'tofu' binary is not installed on PATH." >&2
    exit 1
  fi
  for dir in infra/gcp infra/aws infra/atlas; do
    tofu -chdir="${REPO_ROOT}/${dir}" init -input=false
    case "$VERB" in
      preview)
        tofu -chdir="${REPO_ROOT}/${dir}" plan -input=false
        ;;
      create|change)
        tofu -chdir="${REPO_ROOT}/${dir}" apply -input=false -auto-approve
        ;;
      destroy)
        tofu -chdir="${REPO_ROOT}/${dir}" destroy -input=false -auto-approve
        ;;
    esac
  done
fi

if [[ "$AS_JSON" == "true" ]]; then
  emit_lifecycle_json \
    "$VERB" \
    "$ENV_NAME" \
    "$PROJECT_SLUG" \
    "$TEARDOWN_LABEL" \
    "$DELETION_PROTECTION" \
    "$BUDGET_CAP_USD" \
    "$DRY_RUN" \
    "ok"
else
  printf 'verb=%s env=%s project_slug=%s teardown_label=%s deletion_protection=%s budget_cap_usd=%s dry_run=%s status=ok\n' \
    "$VERB" "$ENV_NAME" "$PROJECT_SLUG" "$TEARDOWN_LABEL" "$DELETION_PROTECTION" "$BUDGET_CAP_USD" "$DRY_RUN"
fi
