#!/usr/bin/env bash
# Self-healing Bluetooth & Edge Health Watchdog for headless Raspberry Pi 3B+
# Monitors:
#   1. hci0 adapter UP RUNNING state
#   2. bluetooth.service active state
#   3. BlueZ SDP Serial Port Profile (0x1101) registration
#   4. robotic-arm-edge /health endpoint reporting "bluetooth_listening":true
set -u

CHECK_INTERVAL_SEC="${CHECK_INTERVAL_SEC:-15}"
EDGE_HEALTH_URL="${EDGE_HEALTH_URL:-http://127.0.0.1:8001/health}"
EDGE_SERVICE="${EDGE_SERVICE:-robotic-arm-edge.service}"
MAX_EDGE_FAILS="${MAX_EDGE_FAILS:-2}"

edge_fail_count=0

log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] [bt-watchdog] $*"
}

fetch_health_json() {
  if command -v curl >/dev/null 2>&1; then
    curl -sf --max-time 3 "$EDGE_HEALTH_URL" 2>/dev/null || true
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=3) as resp:
        sys.stdout.write(resp.read().decode("utf-8", errors="ignore"))
except Exception:
    pass
' "$EDGE_HEALTH_URL" 2>/dev/null || true
  else
    true
  fi
}

ensure_spp_sdp_record() {
  if ! sdptool browse local 2>/dev/null | grep -qiE "Serial Port|0x1101"; then
    sdptool add --channel=1 SP 2>/dev/null || true
  fi
  chmod 666 /var/run/sdp 2>/dev/null || true
}

recover_bluetooth_stack() {
  local reason="$1"
  log "Recovering Bluetooth stack (reason: $reason)..."

  if ! systemctl is-active --quiet bluetooth.service; then
    systemctl restart bluetooth.service || true
    sleep 2
  fi

  hciconfig hci0 reset 2>/dev/null || true
  hciconfig hci0 up 2>/dev/null || true
  sleep 1

  ensure_spp_sdp_record

  if systemctl list-unit-files | grep -q '^bt-pin-agent.service'; then
    systemctl restart bt-pin-agent.service 2>/dev/null || true
  fi

  # Re-bind RFCOMM socket in robotic-arm-edge after stack reset
  if systemctl is-enabled --quiet "$EDGE_SERVICE" 2>/dev/null || systemctl is-active --quiet "$EDGE_SERVICE" 2>/dev/null; then
    log "Restarting $EDGE_SERVICE to re-bind RFCOMM channel 1..."
    systemctl restart "$EDGE_SERVICE" || true
  fi

  edge_fail_count=0
  sleep 5
}

log "Started (interval=${CHECK_INTERVAL_SEC}s, health=${EDGE_HEALTH_URL})"

while true; do
  # 1. Check bluetooth.service
  if ! systemctl is-active --quiet bluetooth.service; then
    recover_bluetooth_stack "bluetooth.service inactive"
    sleep "$CHECK_INTERVAL_SEC"
    continue
  fi

  # 2. Check hci0 adapter is UP RUNNING
  if ! hciconfig hci0 2>/dev/null | grep -q "UP RUNNING"; then
    recover_bluetooth_stack "hci0 not UP RUNNING"
    sleep "$CHECK_INTERVAL_SEC"
    continue
  fi

  # 3. Check Serial Port Profile (SPP / 0x1101) SDP registration
  if ! sdptool browse local 2>/dev/null | grep -qiE "Serial Port|0x1101"; then
    log "SPP (0x1101) SDP record missing; re-registering channel 1..."
    ensure_spp_sdp_record
  fi

  # 4. Check robotic-arm-edge /health reports bluetooth_listening: true
  health_json="$(fetch_health_json)"
  if echo "$health_json" | grep -qE '"bluetooth_enabled"[[:space:]]*:[[:space:]]*false'; then
    edge_fail_count=0
  elif echo "$health_json" | grep -qE '"bluetooth_listening"[[:space:]]*:[[:space:]]*true'; then
    if [ "$edge_fail_count" -gt 0 ]; then
      log "$EDGE_SERVICE Bluetooth listener healthy again."
    fi
    edge_fail_count=0
  else
    edge_fail_count=$((edge_fail_count + 1))
    log "Edge Bluetooth health check failed ($edge_fail_count/$MAX_EDGE_FAILS)."
    if [ "$edge_fail_count" -ge "$MAX_EDGE_FAILS" ]; then
      recover_bluetooth_stack "$EDGE_SERVICE not listening on Bluetooth"
    fi
  fi

  sleep "$CHECK_INTERVAL_SEC"
done
