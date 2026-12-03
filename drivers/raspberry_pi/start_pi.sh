#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ ! -x ".venv/bin/uvicorn" ]; then
  echo "[ERROR] Virtual environment not found. Run ./install_pi.sh first."
  exit 1
fi

# Ensure pigpiod daemon is running for jitter-free servo PWM
if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl start pigpiod || true
fi

IP_ADDR="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Starting Raspberry Pi 3B+ Robotic Arm Edge Node..."
echo "  Edge URL : http://${IP_ADDR:-<pi-ip>}:8001"
echo "  WebSocket: ws://${IP_ADDR:-<pi-ip>}:8001/ws/arm"
echo "  Camera   : http://${IP_ADDR:-<pi-ip>}:8001/camera/mjpeg"
echo

exec .venv/bin/uvicorn server:app --host 0.0.0.0 --port 8001
