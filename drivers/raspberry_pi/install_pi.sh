#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "========================================================"
echo "  Robotic Arm Edge Node — Raspberry Pi 3B+ Installer"
echo "========================================================"
echo

echo "[1/3] Installing system packages (pigpio, picamera2, opencv, python3-venv)..."
sudo apt-get update
sudo apt-get install -y pigpio python3-pigpio python3-venv python3-pil python3-opencv
# Install Picamera2 if available on this Raspberry Pi OS release
sudo apt-get install -y python3-picamera2 || echo "[WARN] python3-picamera2 not available; install opencv-python-headless for USB webcam."

echo "[2/3] Enabling and starting pigpiod daemon (hardware-timed DMA PWM)..."
sudo mkdir -p /etc/systemd/system/pigpiod.service.d
cat <<'EOF' | sudo tee /etc/systemd/system/pigpiod.service.d/fast-stop.conf >/dev/null
[Service]
KillSignal=SIGKILL
TimeoutStopSec=3
EOF
sudo systemctl daemon-reload
sudo systemctl enable pigpiod
sudo systemctl restart pigpiod

echo "[3/3] Creating Python virtual environment (--system-site-packages)..."
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv --system-site-packages .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

echo
echo "Done! Start manually with ./start_pi.sh or enable autostart on boot with ./install_service.sh"
