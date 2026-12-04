#!/usr/bin/env bash
set -euo pipefail

echo "========================================================"
echo "  Raspberry Pi 3B+ — Bluetooth SPP (RFCOMM) Setup"
echo "========================================================"
echo

echo "[1/4] Enabling BlueZ compatibility mode (--compat) for Serial Port Profile..."
OVERRIDE_DIR="/etc/systemd/system/bluetooth.service.d"
sudo mkdir -p "$OVERRIDE_DIR"
cat <<'EOF' | sudo tee "$OVERRIDE_DIR/spp-compat.conf" >/dev/null
[Service]
ExecStart=
ExecStart=/usr/libexec/bluetooth/bluetoothd --compat
ExecStartPost=/usr/bin/sdptool add --channel=1 SP
EOF

echo "[2/4] Reloading and restarting bluetooth service..."
sudo systemctl daemon-reload
sudo systemctl enable bluetooth
sudo systemctl restart bluetooth

echo "[3/4] Registering Serial Port Profile (RFCOMM channel 1)..."
sudo sdptool add --channel=1 SP || true
sudo chmod 666 /var/run/sdp || true

echo "[4/4] Powering on Bluetooth and making Pi discoverable for pairing..."
sudo bluetoothctl <<'EOF'
power on
discoverable on
pairable on
agent NoInputNoOutput
default-agent
EOF

echo
echo "Bluetooth SPP is ready!"
echo "  1. On your Windows PC, open Settings -> Bluetooth & devices -> Add device."
echo "  2. Pair with this Raspberry Pi ($(hostname))."
echo "  3. In Windows 'More Bluetooth settings' -> 'COM Ports' tab, note the Outgoing COM port."
echo "  4. Start the Pi edge node with ./start_pi.sh, then select 'Raspberry Pi (Bluetooth)' in the web UI."
