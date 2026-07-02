#!/usr/bin/env bash
set -euo pipefail

ONELAKE_DFS_ENDPOINT="onelake.dfs.fabric.microsoft.com"
CONFIG_PATH="config/onelake-azcopy-config.sample.json"
STATE_PATH="state/onelake-azcopy-state.json"
AUDIT_PATH="audit/onelake-azcopy-audit.jsonl"
JOB_IDS=""
FORCE_RUN="false"
EXECUTE="false"
AZCOPY_PATH="${AZCOPY_PATH:-azcopy}"
RUN_AS_OF_UTC=""
VALIDATE_ONLY="false"

usage() {
  cat <<'USAGE'
Uso: scripts/run_onelake_azcopy_backup.sh [opciones]

Opciones:
  --config <path>          JSON de configuracion. Default: config/onelake-azcopy-config.sample.json
  --state <path>           JSON de estado local. Default: state/onelake-azcopy-state.json
  --audit <path>           JSONL de auditoria. Default: audit/onelake-azcopy-audit.jsonl
  --job-ids <ids>          Lista opcional separada por comas.
  --force-run              Ejecuta aunque el schedule no este vencido.
  --execute                Ejecuta AzCopy. Sin este flag solo imprime el plan y fuerza --dry-run.
  --azcopy-path <path>     Binario AzCopy. Default: azcopy o variable AZCOPY_PATH.
  --run-as-of-utc <iso>    Timestamp UTC para pruebas de schedule.
  --validate-only          Solo valida configuracion y URLs calculadas.
  -h, --help               Muestra esta ayuda.
USAGE
}

log() {
  printf '%s\n' "$*"
}

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "No se encontro '$1' en PATH"
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --config) CONFIG_PATH="$2"; shift 2 ;;
      --state) STATE_PATH="$2"; shift 2 ;;
      --audit) AUDIT_PATH="$2"; shift 2 ;;
      --job-ids) JOB_IDS="$2"; shift 2 ;;
      --force-run) FORCE_RUN="true"; shift ;;
      --execute) EXECUTE="true"; shift ;;
      --azcopy-path) AZCOPY_PATH="$2"; shift 2 ;;
      --run-as-of-utc) RUN_AS_OF_UTC="$2"; shift 2 ;;
      --validate-only) VALIDATE_ONLY="true"; shift ;;
      -h|--help) usage; exit 0 ;;
      *) fail "Argumento no soportado: $1" ;;
    esac
  done
}

json_bool() {
  local value="${1:-false}"
  case "${value,,}" in
    true|1|yes|y) printf 'true' ;;
    *) printf 'false' ;;
  esac
}

urlencode() {
  jq -nr --arg v "$1" '$v|@uri'
}

normalize_path() {
  local value="${1:-}"
  value="${value//\\//}"
  while [[ "$value" == /* ]]; do value="${value#/}"; done
  while [[ "$value" == */ ]]; do value="${value%/}"; done
  printf '%s' "$value"
}

urlencode_path() {
  local value
  value="$(normalize_path "$1")"
  [[ -z "$value" ]] && return 0
  local IFS='/'
  local part encoded output=""
  read -r -a parts <<< "$value"
  for part in "${parts[@]}"; do
    [[ -z "$part" ]] && continue
    encoded="$(urlencode "$part")"
    if [[ -z "$output" ]]; then
      output="$encoded"
    else
      output="$output/$encoded"
    fi
  done
  printf '%s' "$output"
}

sanitize_segment() {
  local value="${1:-}"
  value="${value//\\/_}"
  value="${value//\//_}"
  value="${value:-unknown}"
  printf '%s' "$value"
}

iso_now() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

now_epoch() {
  if [[ -n "$RUN_AS_OF_UTC" ]]; then
    date -u -d "$RUN_AS_OF_UTC" '+%s'
  else
    date -u '+%s'
  fi
}

format_epoch_iso() {
  date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ'
}

run_id_from_epoch() {
  date -u -d "@$1" '+%Y%m%dT%H%M%SZ'
}

day_index() {
  case "${1,,}" in
    monday|lunes|1) printf '1' ;;
    tuesday|martes|2) printf '2' ;;
    wednesday|miercoles|miércoles|3) printf '3' ;;
    thursday|jueves|4) printf '4' ;;
    friday|viernes|5) printf '5' ;;
    saturday|sabado|sábado|6) printf '6' ;;
    sunday|domingo|7|0) printf '7' ;;
    *) fail "dayOfWeek invalido: $1" ;;
  esac
}

last_scheduled_epoch() {
  local job_json="$1"
  local now="$2"
  local schedule_type time_utc interval_hours day_of_week hour minute candidate today current_day target_day days_back candidate_date
  schedule_type="$(jq -r '.schedule.type // "daily"' <<< "$job_json")"
  case "${schedule_type,,}" in
    manual)
      printf ''
      ;;
    daily)
      time_utc="$(jq -r '.schedule.timeUtc // "02:00"' <<< "$job_json")"
      hour="${time_utc%%:*}"
      minute="${time_utc##*:}"
      today="$(date -u -d "@$now" '+%Y-%m-%d')"
      candidate="$(date -u -d "$today $hour:$minute:00 UTC" '+%s')"
      if (( candidate > now )); then candidate=$((candidate - 86400)); fi
      printf '%s' "$candidate"
      ;;
    weekly)
      time_utc="$(jq -r '.schedule.timeUtc // "02:00"' <<< "$job_json")"
      day_of_week="$(jq -r '.schedule.dayOfWeek // "sunday"' <<< "$job_json")"
      hour="${time_utc%%:*}"
      minute="${time_utc##*:}"
      current_day="$(date -u -d "@$now" '+%u')"
      target_day="$(day_index "$day_of_week")"
      days_back=$(( (current_day - target_day + 7) % 7 ))
      candidate_date="$(date -u -d "@$((now - days_back * 86400))" '+%Y-%m-%d')"
      candidate="$(date -u -d "$candidate_date $hour:$minute:00 UTC" '+%s')"
      if (( candidate > now )); then candidate=$((candidate - 604800)); fi
      printf '%s' "$candidate"
      ;;
    hourly)
      interval_hours="$(jq -r '.schedule.intervalHours // 1' <<< "$job_json")"
      (( interval_hours > 0 )) || fail "intervalHours debe ser mayor que cero"
      printf '%s' "$(( now - (now % (interval_hours * 3600)) ))"
      ;;
    *)
      fail "schedule.type no soportado: $schedule_type"
      ;;
  esac
}

state_last_success() {
  local job_id="$1"
  if [[ ! -f "$STATE_PATH" ]]; then
    return 0
  fi
  jq -r --arg id "$job_id" '.[$id].last_success_utc // empty' "$STATE_PATH"
}

is_job_selected() {
  local job_id="$1"
  [[ -z "$JOB_IDS" ]] && return 0
  local IFS=',' item
  read -r -a selected <<< "$JOB_IDS"
  for item in "${selected[@]}"; do
    item="${item//[[:space:]]/}"
    [[ "$item" == "$job_id" ]] && return 0
  done
  return 1
}

is_due() {
  local job_json="$1"
  local now="$2"
  local job_force previous last_success last_success_epoch
  job_force="$(jq -r '.forceRun // false' <<< "$job_json")"
  if [[ "$FORCE_RUN" == "true" || "$(json_bool "$job_force")" == "true" ]]; then
    DUE_REASON="forceRun"
    return 0
  fi
  previous="$(last_scheduled_epoch "$job_json" "$now")"
  if [[ -z "$previous" ]]; then
    DUE_REASON="manual schedule"
    return 1
  fi
  local job_id
  job_id="$(jq -r '.id' <<< "$job_json")"
  last_success="$(state_last_success "$job_id")"
  if [[ -z "$last_success" ]]; then
    DUE_REASON="never succeeded; due since $(format_epoch_iso "$previous")"
    return 0
  fi
  last_success_epoch="$(date -u -d "$last_success" '+%s')"
  if (( last_success_epoch < previous )); then
    DUE_REASON="last success $last_success before schedule $(format_epoch_iso "$previous")"
    return 0
  fi
  DUE_REASON="already succeeded for schedule $(format_epoch_iso "$previous")"
  return 1
}

build_onelake_url() {
  local job_json="$1"
  local workspace_ref path root encoded_path
  workspace_ref="$(jq -r '.source.workspaceReference // .source.workspace // empty' <<< "$job_json")"
  [[ -n "$workspace_ref" ]] || fail "Job sin source.workspace/source.workspaceReference"
  path="$(jq -r '.source.path // ""' <<< "$job_json")"
  root="https://${ONELAKE_DFS_ENDPOINT}/$(urlencode "$workspace_ref")"
  encoded_path="$(urlencode_path "$path")"
  if [[ -n "$encoded_path" ]]; then
    printf '%s/%s' "$root" "$encoded_path"
  else
    printf '%s' "$root"
  fi
}

format_destination_url() {
  local job_json="$1"
  local now="$2"
  local run_id="$3"
  local template workspace workspace_reference alias workspace_segment workspace_url result
  template="$(jq -r '.destination.urlTemplate // .destination.url // empty' <<< "$job_json")"
  [[ -n "$template" ]] || fail "Job $(jq -r '.id' <<< "$job_json") sin destination.urlTemplate"
  workspace="$(jq -r '.source.workspace // empty' <<< "$job_json")"
  workspace_reference="$(jq -r '.source.workspaceReference // .source.workspace // empty' <<< "$job_json")"
  alias="$(jq -r '.source.workspaceAlias // .source.workspace // .source.workspaceReference // "workspace"' <<< "$job_json")"
  workspace_segment="$(sanitize_segment "$alias")"
  workspace_url="$(urlencode "$workspace_segment")"
  result="$template"
  result="${result//\{workspace_url\}/$workspace_url}"
  result="${result//\{workspace\}/$workspace_segment}"
  result="${result//\{workspace_name\}/$(sanitize_segment "$workspace")}"
  result="${result//\{workspace_reference\}/$(sanitize_segment "$workspace_reference")}"
  result="${result//\{job_id\}/$(sanitize_segment "$(jq -r '.id' <<< "$job_json")")}"
  result="${result//\{yyyy\}/$(date -u -d "@$now" '+%Y')}"
  result="${result//\{MM\}/$(date -u -d "@$now" '+%m')}"
  result="${result//\{dd\}/$(date -u -d "@$now" '+%d')}"
  result="${result//\{HH\}/$(date -u -d "@$now" '+%H')}"
  result="${result//\{mm\}/$(date -u -d "@$now" '+%M')}"
  result="${result//\{run_id\}/$run_id}"
  printf '%s' "${result%/}"
}

build_azcopy_command() {
  local job_json="$1"
  local source_url="$2"
  local destination_url="$3"
  local dry_run overwrite include_patterns exclude_patterns include_regex exclude_regex extra_count i extra
  dry_run="$(json_bool "$(jq -r '.copy.dryRun // false' <<< "$job_json")")"
  overwrite="$(jq -r '.copy.overwrite // true' <<< "$job_json")"
  case "$overwrite" in
    true|false|prompt|ifSourceNewer) ;;
    *) overwrite="$(json_bool "$overwrite")" ;;
  esac

  AZCOPY_COMMAND=(
    "$AZCOPY_PATH"
    copy
    "$source_url"
    "$destination_url"
    --recursive=true
    "--overwrite=$overwrite"
    --from-to=BlobFSBlobFS
  )

  if [[ "$dry_run" == "true" || "$EXECUTE" != "true" ]]; then
    AZCOPY_COMMAND+=(--dry-run)
  fi

  include_patterns="$(jq -r '(.copy.includePatterns // []) | join(";")' <<< "$job_json")"
  exclude_patterns="$(jq -r '(.copy.excludePatterns // []) | join(";")' <<< "$job_json")"
  include_regex="$(jq -r '(.copy.includeRegex // []) | join(";")' <<< "$job_json")"
  exclude_regex="$(jq -r '(.copy.excludeRegex // []) | join(";")' <<< "$job_json")"
  [[ -n "$include_patterns" ]] && AZCOPY_COMMAND+=("--include-pattern=$include_patterns")
  [[ -n "$exclude_patterns" ]] && AZCOPY_COMMAND+=("--exclude-pattern=$exclude_patterns")
  [[ -n "$include_regex" ]] && AZCOPY_COMMAND+=("--include-regex=$include_regex")
  [[ -n "$exclude_regex" ]] && AZCOPY_COMMAND+=("--exclude-regex=$exclude_regex")

  extra_count="$(jq -r '(.copy.extraArgs // []) | length' <<< "$job_json")"
  for ((i=0; i<extra_count; i++)); do
    extra="$(jq -r --argjson idx "$i" '.copy.extraArgs[$idx]' <<< "$job_json")"
    [[ -n "$extra" && "$extra" != "null" ]] && AZCOPY_COMMAND+=("$extra")
  done
}

command_to_string() {
  printf '%q ' "${AZCOPY_COMMAND[@]}"
}

validate_config() {
  [[ -f "$CONFIG_PATH" ]] || fail "No existe config: $CONFIG_PATH"
  jq -e '.jobs and (.jobs | length > 0)' "$CONFIG_PATH" >/dev/null || fail "La configuracion debe incluir jobs"
  local ids duplicates job source destination schedule
  duplicates="$(jq -r '.jobs[].id' "$CONFIG_PATH" | sort | uniq -d)"
  [[ -z "$duplicates" ]] || fail "Jobs duplicados: $duplicates"
  while IFS= read -r job; do
    source="$(build_onelake_url "$job")"
    destination="$(format_destination_url "$job" "$(now_epoch)" VALIDATION)"
    [[ "$source" == https://onelake.dfs.fabric.microsoft.com/* ]] || fail "Origen OneLake invalido: $source"
    [[ "$destination" == https://*.dfs.core.windows.net/* || "$destination" == https://\<* ]] || fail "Destino ADLS DFS invalido: $destination"
    schedule="$(jq -r '.schedule.type // "daily"' <<< "$job")"
    case "${schedule,,}" in manual|daily|weekly|hourly) ;; *) fail "schedule.type no soportado: $schedule" ;; esac
  done < <(jq -c '.jobs[]' "$CONFIG_PATH")
}

write_state_record() {
  local job_id="$1"
  local workspace="$2"
  local status="$3"
  local finished_utc="$4"
  local last_success_utc="$5"
  local last_error="$6"
  local destination_url="$7"
  local run_id="$8"
  mkdir -p "$(dirname "$STATE_PATH")"
  [[ -f "$STATE_PATH" ]] || printf '{}\n' > "$STATE_PATH"
  local tmp
  tmp="$(mktemp)"
  jq \
    --arg id "$job_id" \
    --arg workspace "$workspace" \
    --arg status "$status" \
    --arg last_attempt_utc "$finished_utc" \
    --arg last_success_utc "$last_success_utc" \
    --arg last_error "$last_error" \
    --arg destination_url "$destination_url" \
    --arg run_id "$run_id" \
    '.[$id] = {
      job_id: $id,
      workspace: $workspace,
      status: $status,
      last_attempt_utc: $last_attempt_utc,
      last_success_utc: (if $last_success_utc == "" then null else $last_success_utc end),
      last_error: $last_error,
      destination_url: $destination_url,
      run_id: $run_id
    }' "$STATE_PATH" > "$tmp"
  mv "$tmp" "$STATE_PATH"
}

append_audit_record() {
  local job_id="$1"
  local workspace="$2"
  local source_url="$3"
  local destination_url="$4"
  local status="$5"
  local return_code="$6"
  local run_id="$7"
  local started_utc="$8"
  local finished_utc="$9"
  local duration_seconds="${10}"
  local command_string="${11}"
  mkdir -p "$(dirname "$AUDIT_PATH")"
  jq -cn \
    --arg job_id "$job_id" \
    --arg workspace "$workspace" \
    --arg source_url "$source_url" \
    --arg destination_url "$destination_url" \
    --arg status "$status" \
    --argjson return_code "$return_code" \
    --arg run_id "$run_id" \
    --arg started_utc "$started_utc" \
    --arg finished_utc "$finished_utc" \
    --argjson duration_seconds "$duration_seconds" \
    --arg command "$command_string" \
    '{job_id:$job_id,workspace:$workspace,source_url:$source_url,destination_url:$destination_url,status:$status,return_code:$return_code,run_id:$run_id,started_utc:$started_utc,finished_utc:$finished_utc,duration_seconds:$duration_seconds,command:$command}' \
    >> "$AUDIT_PATH"
}

run_jobs() {
  local now run_id failures=0 job job_id enabled due source_url destination_url started_epoch finished_epoch started_utc finished_utc return_code status command_string workspace dry_run last_success previous_success
  now="$(now_epoch)"
  run_id="$(run_id_from_epoch "$now")"

  while IFS= read -r job; do
    job_id="$(jq -r '.id' <<< "$job")"
    enabled="$(json_bool "$(jq -r '.enabled // true' <<< "$job")")"
    [[ "$enabled" == "true" ]] || continue
    is_job_selected "$job_id" || continue

    if is_due "$job" "$now"; then
      due="true"
    else
      due="false"
    fi
    log "Job $job_id: due=$due. Reason: $DUE_REASON"
    [[ "$due" == "true" ]] || continue

    source_url="$(build_onelake_url "$job")"
    destination_url="$(format_destination_url "$job" "$now" "$run_id")"
    build_azcopy_command "$job" "$source_url" "$destination_url"
    command_string="$(command_to_string)"
    log "AzCopy command: $command_string"

    if [[ "$EXECUTE" != "true" ]]; then
      log "Plan-only mode: command not executed. Use --execute to run AzCopy."
      return_code=0
    else
      command -v "$AZCOPY_PATH" >/dev/null 2>&1 || fail "No se encontro AzCopy en '$AZCOPY_PATH'"
      started_epoch="$(date -u '+%s')"
      "${AZCOPY_COMMAND[@]}"
      return_code=$?
      finished_epoch="$(date -u '+%s')"
    fi

    started_epoch="${started_epoch:-$(date -u '+%s')}"
    finished_epoch="${finished_epoch:-$(date -u '+%s')}"
    started_utc="$(format_epoch_iso "$started_epoch")"
    finished_utc="$(format_epoch_iso "$finished_epoch")"
    dry_run="$(json_bool "$(jq -r '.copy.dryRun // false' <<< "$job")")"
    if [[ "$EXECUTE" != "true" || "$dry_run" == "true" ]]; then
      status="DryRun"
    elif [[ "$return_code" == "0" ]]; then
      status="Succeeded"
    else
      status="Failed"
    fi
    [[ "$return_code" == "0" ]] || failures=$((failures + 1))
    workspace="$(jq -r '.source.workspace // .source.workspaceReference // empty' <<< "$job")"
    previous_success="$(state_last_success "$job_id")"
    if [[ "$status" == "Succeeded" ]]; then
      last_success="$finished_utc"
    else
      last_success="$previous_success"
    fi
    write_state_record "$job_id" "$workspace" "$status" "$finished_utc" "$last_success" "$([[ "$return_code" == "0" ]] && printf '' || printf 'AzCopy returned %s' "$return_code")" "$destination_url" "$run_id"
    append_audit_record "$job_id" "$workspace" "$source_url" "$destination_url" "$status" "$return_code" "$run_id" "$started_utc" "$finished_utc" "$((finished_epoch - started_epoch))" "$command_string"
  done < <(jq -c '.jobs[]' "$CONFIG_PATH")

  if (( failures > 0 )); then
    return 1
  fi
}

main() {
  parse_args "$@"
  require_command jq
  validate_config
  if [[ "$VALIDATE_ONLY" == "true" ]]; then
    log "OK: $CONFIG_PATH contiene $(jq '.jobs | length' "$CONFIG_PATH") jobs AzCopy"
    exit 0
  fi
  run_jobs
}

main "$@"
