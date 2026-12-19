#!/bin/bash

# Read-only collector for the paired Chrome experiment.
# The only state-changing operation in this script is the explicitly requested
# graceful Google Chrome quit in close mode, after the pre/post gate checks.

set -u

RUN_DIR="$1"
MODE="$2" # close or control
RAW_DIR="$RUN_DIR/raw"

mkdir -p "$RAW_DIR"

PRECHECK="$RAW_DIR/precheck.txt"
BEFORE="$RAW_DIR/before_10min.txt"
BEFORE_FOOT="$RAW_DIR/before_footprint.txt"
AFTER="$RAW_DIR/after_10min.txt"
AFTER_FOOT="$RAW_DIR/after_footprint.txt"
ACTION="$RAW_DIR/action_log.txt"
METRICS="$RAW_DIR/metrics.tsv"
GATE="$RAW_DIR/gate.txt"

: > "$PRECHECK"
: > "$BEFORE"
: > "$BEFORE_FOOT"
: > "$AFTER"
: > "$AFTER_FOOT"
: > "$ACTION"
: > "$GATE"

printf 'label\ttimestamp_utc\tload_1m\tload_5m\tload_15m\tswap_used_mb\tpages_free\tmemorystatus_level\tpressure_level\n' > "$METRICS"

utc_now() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

app_names() {
  osascript -e 'tell application "System Events" to get name of every application process whose background only is false' 2>&1
}

app_running() {
  local app_name="$1"
  osascript -e "tell application \"System Events\" to return exists application process \"$app_name\"" 2>/dev/null
}

sysctl_snapshot() {
  sysctl kern.memorystatus_level kern.memorystatus_vm_pressure_level vm.swapusage hw.memsize_usable vm.loadavg 2>&1
}

append_precheck_snapshot() {
  local stamp="$1"
  {
    printf '\n===== %s =====\n' "$stamp"
    printf '%s\n' "$(uptime 2>&1)"
    sysctl_snapshot
  } >> "$PRECHECK"
}

extract_sysctl_value() {
  local key="$1"
  local snapshot="$2"
  printf '%s\n' "$snapshot" | awk -v k="$key" '$0 ~ ("^" k ":") {sub("^[^:]+: ", ""); print; exit}'
}

parse_loads() {
  local snapshot="$1"
  local line
  line=$(extract_sysctl_value 'vm.loadavg' "$snapshot")
  # value format: { 2.02 2.12 2.05 }
  printf '%s\n' "$line" | awk '{print $2, $3, $4}'
}

parse_swap_used() {
  local snapshot="$1"
  printf '%s\n' "$snapshot" | awk '/^vm.swapusage:/ {for (i=1; i<=NF; i++) if ($i == "used") {v=$(i+2); sub(/M$/, "", v); print v; exit}}'
}

precheck_apps() {
  local names
  names=$(app_names)
  {
    printf '\n--- APP STATUS %s ---\n' "$(utc_now)"
    printf '%s\n' "$names"
    printf 'Google Chrome: '; app_running 'Google Chrome' || true
    printf 'Cursor: '; app_running 'Cursor' || true
    printf 'Code: '; app_running 'Code' || true
    printf 'OrbStack: '; app_running 'OrbStack' || true
    printf 'T3 Code (Beta): '; app_running 'T3 Code (Beta)' || true
  } >> "$PRECHECK"
}

snapshot_precheck() {
  local stamp="$1"
  append_precheck_snapshot "$stamp"
  precheck_apps
}

append_full_snapshot() {
  local target="$1"
  local label="$2"
  local stamp="$3"
  local uptime_out sysctl_out vmstat_out top_out
  uptime_out=$(uptime 2>&1)
  sysctl_out=$(sysctl_snapshot)
  vmstat_out=$(vm_stat 2>&1)
  top_out=$(top -l 1 -o mem -stats pid,command,mem,cpu -n 30 2>&1)

  {
    printf '\n===== #%s %s =====\n' "$label" "$stamp"
    printf '%s\n' "$uptime_out"
    printf '%s\n' "$sysctl_out"
    printf '%s\n' "$vmstat_out"
    printf '%s\n' "$top_out"
  } >> "$target"

  local loads swap_used pages_free mem_level pressure_level
  loads=$(parse_loads "$sysctl_out")
  swap_used=$(parse_swap_used "$sysctl_out")
  pages_free=$(printf '%s\n' "$vmstat_out" | awk -F: '/^Pages free:/ {gsub(/[ .]/, "", $2); print $2; exit}')
  mem_level=$(extract_sysctl_value 'kern.memorystatus_level' "$sysctl_out")
  pressure_level=$(extract_sysctl_value 'kern.memorystatus_vm_pressure_level' "$sysctl_out")
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$label" "$stamp" $loads "$swap_used" "$pages_free" "$mem_level" "$pressure_level" >> "$METRICS"
}

append_footprint() {
  local target="$1"
  local label="$2"
  local stamp="$3"
  {
    printf '\n===== #%s %s =====\n' "$label" "$stamp"
    footprint --sysFootprint 2>&1
  } >> "$target"
}

collect_window() {
  local target="$1"
  local foot_target="$2"
  local i stamp
  for i in $(seq 0 60); do
    stamp=$(utc_now)
    append_full_snapshot "$target" "$i" "$stamp"
    case "$i" in
      0|20|40|60) append_footprint "$foot_target" "$i" "$stamp" ;;
    esac
    if [ "$i" -lt 60 ]; then
      sleep 10
    fi
  done
}

median_for() {
  local low="$1"
  local high="$2"
  local col="$3"
  awk -F '\t' -v lo="$low" -v hi="$high" -v c="$col" 'NR > 1 && $1 >= lo && $1 <= hi {print $c}' "$METRICS" | sort -n | awk '{a[NR]=$1} END {if (NR%2) print a[(NR+1)/2]; else print (a[NR/2]+a[NR/2+1])/2}'
}

write_gate() {
  local window="$1"
  local swap_first load_first swap_last load_last swap_delta_pct load_delta
  swap_first=$(median_for 0 19 6)
  load_first=$(median_for 0 19 3)
  swap_last=$(median_for 41 60 6)
  load_last=$(median_for 41 60 3)
  swap_delta_pct=$(awk -v a="$swap_first" -v b="$swap_last" 'BEGIN {d=a-b; if (d<0) d=-d; if (a==0) print "nan"; else printf "%.4f", d/a*100}')
  load_delta=$(awk -v a="$load_first" -v b="$load_last" 'BEGIN {d=a-b; if (d<0) d=-d; printf "%.4f", d}')
  {
    printf 'window=%s\n' "$window"
    printf 'swap_first_third_median_mb=%s\n' "$swap_first"
    printf 'swap_last_third_median_mb=%s\n' "$swap_last"
    printf 'swap_abs_delta_pct=%s\n' "$swap_delta_pct"
    printf 'load1_first_third_median=%s\n' "$load_first"
    printf 'load1_last_third_median=%s\n' "$load_last"
    printf 'load1_abs_delta=%s\n' "$load_delta"
    awk -v d="$swap_delta_pct" -v l="$load_delta" 'BEGIN {if (d != "nan" && d <= 10 && l <= 0.5) print "gate=PASS"; else print "gate=FAIL"}'
  } >> "$GATE"
  awk -v d="$swap_delta_pct" -v l="$load_delta" 'BEGIN {if (d != "nan" && d <= 10 && l <= 0.5) exit 0; exit 1}'
}

load_gate_passes() {
  local snapshot="$1"
  local loads l1 l5
  loads=$(parse_loads "$snapshot")
  read -r l1 l5 _ <<< "$loads"
  awk -v a="$l1" -v b="$l5" 'BEGIN {if (a >= 2 && a >= 0.8*b) exit 0; exit 1}'
}

app_gate_passes() {
  [ "$(app_running 'Google Chrome' || true)" = "true" ] || return 1
  if [ "$(app_running 'Cursor' || true)" != "true" ] && [ "$(app_running 'Code' || true)" != "true" ]; then
    return 1
  fi
  [ "$(app_running 'OrbStack' || true)" = "true" ] || return 1
  [ "$(app_running 'T3 Code (Beta)' || true)" = "true" ] || return 1
}

printf 'Run mode: %s\n' "$MODE" >> "$PRECHECK"
printf 'Protocol: two-user session count is recorded by uptime; no usernames or home paths are written.\n' >> "$PRECHECK"
printf '%s initial\n' "$(utc_now)" >> "$PRECHECK"
snapshot_precheck "$(utc_now) initial"

sleep 30
printf '%s uptime_30s\n' "$(utc_now)" >> "$PRECHECK"
printf '%s\n' "$(uptime 2>&1)" >> "$PRECHECK"

sleep 30
printf '%s uptime_60s\n' "$(utc_now)" >> "$PRECHECK"
snapshot_precheck "$(utc_now) final_after_60s"

final_sysctl=$(sysctl_snapshot)
wait_count=0
while ! load_gate_passes "$final_sysctl"; do
  if [ "$wait_count" -ge 30 ]; then
    printf 'PRECHECK_STATUS=FAIL load gate did not reach load_1m >= 2 and >= 80%% of load_5m within 30 minutes\n' >> "$PRECHECK"
    exit 10
  fi
  wait_count=$((wait_count + 1))
  printf '%s load_wait_%02d\n' "$(utc_now)" "$wait_count" >> "$PRECHECK"
  sleep 60
  final_sysctl=$(sysctl_snapshot)
  snapshot_precheck "$(utc_now) after_wait_"$wait_count"m"
done

if ! app_gate_passes; then
  printf 'PRECHECK_STATUS=FAIL required application gate\n' >> "$PRECHECK"
  exit 10
fi

printf 'PRECHECK_STATUS=PASS\n' >> "$PRECHECK"
printf 'Final sysctl snapshot:\n%s\n' "$final_sysctl" >> "$PRECHECK"
printf '%s before_window_start\n' "$(utc_now)" >> "$ACTION"
collect_window "$BEFORE" "$BEFORE_FOOT"

if ! write_gate before; then
  printf 'BEFORE_GATE=FAIL; Chrome action was not performed.\n' >> "$ACTION"
  exit 20
fi

printf 'BEFORE_GATE=PASS\n' >> "$ACTION"

if [ "$MODE" = "close" ]; then
  action_stamp=$(utc_now)
  printf '%s graceful_quit_start\n' "$action_stamp" >> "$ACTION"
  osascript -e 'tell application "Google Chrome" to quit' >> "$ACTION" 2>&1
  quit_code=$?
  printf 'osascript_exit_code=%s\n' "$quit_code" >> "$ACTION"
  if [ "$quit_code" -ne 0 ]; then
    printf 'CHROME_CLOSE_STATUS=FAIL osascript returned non-zero; no forced action used.\n' >> "$ACTION"
    exit 30
  fi
  closed=0
  for _ in $(seq 1 30); do
    printf '%s check\n' "$(utc_now)" >> "$ACTION"
    if [ "$(app_running 'Google Chrome' || true)" != "true" ]; then
      closed=1
      break
    fi
    sleep 1
  done
  if [ "$closed" -ne 1 ]; then
    printf 'CHROME_CLOSE_STATUS=FAIL Chrome did not exit within 30 seconds; no forced action used.\n' >> "$ACTION"
    exit 30
  fi
  printf 'Chrome running=false\n' >> "$ACTION"
  printf 'CHROME_CLOSE_STATUS=PASS\n' >> "$ACTION"
else
  printf 'CONTROL_STATUS=PASS no application state changed\n' >> "$ACTION"
fi

printf '%s after_window_start\n' "$(utc_now)" >> "$ACTION"
collect_window "$AFTER" "$AFTER_FOOT"
if write_gate after; then
  printf 'AFTER_GATE=PASS\n' >> "$ACTION"
else
  printf 'AFTER_GATE=FAIL\n' >> "$ACTION"
fi

exit 0

