# Shared POSIX Bash helpers for lifecycle scripts (sourced; not executed directly).

json_escape() {
  local raw="${1:-}"
  raw="${raw//\\/\\\\}"
  raw="${raw//\"/\\\"}"
  raw="${raw//$'\n'/\\n}"
  raw="${raw//$'\r'/\\r}"
  raw="${raw//$'\t'/\\t}"
  printf '%s' "$raw"
}

validate_verb() {
  case "${1:-}" in
    preview|create|change|destroy) return 0 ;;
    *) return 2 ;;
  esac
}

validate_env() {
  case "${1:-}" in
    dev|prod) return 0 ;;
    *) return 2 ;;
  esac
}

emit_lifecycle_json() {
  local verb="$1"
  local env="$2"
  local project_slug="$3"
  local teardown_label="$4"
  local deletion_protection="$5"
  local budget_cap_usd="$6"
  local dry_run="$7"
  local status="${8:-ok}"

  printf '{"verb":"%s","env":"%s","project_slug":"%s","teardown_label":"%s","deletion_protection":%s,"budget_cap_usd":%s,"dry_run":%s,"status":"%s"}\n' \
    "$(json_escape "$verb")" \
    "$(json_escape "$env")" \
    "$(json_escape "$project_slug")" \
    "$(json_escape "$teardown_label")" \
    "$deletion_protection" \
    "$budget_cap_usd" \
    "$dry_run" \
    "$(json_escape "$status")"
}
