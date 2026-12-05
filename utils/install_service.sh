#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$DIR/bt_health_watchdog.sh"

if [ ! -f "$SCRIPT" ]; then
  echo "[ERROR] Missing $SCRIPT"
  exit 1
fi

chmod +x "$SCRIPT"

echo "========================================================"
echo "  Installing Bluetooth Health Watchdog Service"
echo "  Script: $SCRIPT"
echo "========================================================"
echo

cat <<EOF | sudo tee /etc/systemd/system/bt-health-watchdog.service >/dev/null
[Unit]
Description=Self-Healing Bluetooth & Robotic Arm Edge Watchdog
After=bluetooth.service robotic-arm-edge.service
Wants=bluetooth.service

[Service]
Type=simple
User=root
Environment=CHECK_INTERVAL_SEC=15
ExecStart=$SCRIPT
KillSignal=SIGKILL
TimeoutStopSec=3
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable bt-health-watchdog.service
sudo systemctl restart bt-health-watchdog.service

echo
echo "Bluetooth Health Watchdog installed and running!"
echo "  Check status : sudo systemctl status bt-health-watchdog"
echo "  View logs    : sudo journalctl -u bt-health-watchdog -f"
echo "  Disable      : sudo systemctl disable --now bt-health-watchdog"
