#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ ! -x ".venv/bin/uvicorn" ]; then
  echo "[ERROR] Virtual environment not found. Run ./install_pi.sh first."
  exit 1
fi

IP_ADDR="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Starting Raspberry Pi in MINIMAL CAMERA-ONLY mode (all actuators on Arduino Mega)..."
echo "  Health : http://${IP_ADDR:-<pi-ip>}:8001/health"
echo "  Camera : http://${IP_ADDR:-<pi-ip>}:8001/camera/mjpeg"
echo

export CAMERA_ONLY=1
exec .venv/bin/uvicorn server:app --host 0.0.0.0 --port 8001
