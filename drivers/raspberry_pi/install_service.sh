#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(git -C "$DIR" rev-parse --show-toplevel 2>/dev/null || echo "$DIR")"
RUN_USER="${SUDO_USER:-$USER}"
CAMERA_ONLY_ENV=""
if [ "${1:-}" = "--camera-only" ]; then
  CAMERA_ONLY_ENV="Environment=CAMERA_ONLY=1"
fi

if [ ! -x "$DIR/.venv/bin/uvicorn" ]; then
  echo "[ERROR] Virtual environment not found at $DIR/.venv. Run ./install_pi.sh first."
  exit 1
fi

echo "========================================================"
echo "  Installing Robotic Arm Edge Autostart Service"
echo "  Repo Dir   : $REPO_DIR"
echo "  Working Dir: $DIR"
echo "  User       : $RUN_USER"
echo "========================================================"
echo

cat <<EOF | sudo tee /etc/systemd/system/robotic-arm-edge.service >/dev/null
[Unit]
Description=Robotic Arm Controller — Raspberry Pi 3B+ Edge Node
After=network-online.target pigpiod.service bluetooth.service
Wants=network-online.target pigpiod.service bluetooth.service

[Service]
Type=simple
User=$RUN_USER
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
$CAMERA_ONLY_ENV
# Best-effort git pull on boot (10s timeout; '-' allows booting offline over Bluetooth)
ExecStartPre=-/usr/bin/timeout 10 /usr/bin/git -C $REPO_DIR pull --ff-only
ExecStart=$DIR/.venv/bin/uvicorn server:app --host 0.0.0.0 --port 8001
Restart=always
RestartSec=3
TimeoutStopSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable robotic-arm-edge.service
sudo systemctl restart robotic-arm-edge.service

echo
echo "Autostart service installed and started (with auto git pull on boot)!"
echo "  Check status : sudo systemctl status robotic-arm-edge"
echo "  View logs    : sudo journalctl -u robotic-arm-edge -f"
echo "  Stop service : sudo systemctl stop robotic-arm-edge"
echo "  Disable boot : sudo systemctl disable robotic-arm-edge"
