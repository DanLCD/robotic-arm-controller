#!/usr/bin/env bash
set -euo pipefail

BT_NAME="${BT_NAME:-raspberrypi}"
BT_PIN="${BT_PIN:-1524}"

echo "========================================================"
echo "  Raspberry Pi 3B+ — Bluetooth SPP (RFCOMM) Setup"
echo "  Device Name: $BT_NAME"
echo "  Pairing PIN: $BT_PIN"
echo "========================================================"
if [ "$BT_PIN" = "1524" ]; then
  echo "[NOTE] Using default Bluetooth pairing PIN (1524)."
  echo "       For better security, override it with: BT_PIN=<your-pin> ./bluetooth_setup.sh"
fi
echo

echo "[1/5] Installing bluez-tools for fixed-PIN pairing agent..."
sudo apt-get update
sudo apt-get install -y bluez bluez-tools

echo "[2/5] Enabling BlueZ compatibility mode (--compat) and setting device name..."
echo "PRETTY_HOSTNAME=$BT_NAME" | sudo tee /etc/machine-info >/dev/null

BLUETOOTHD_BIN=""
for candidate in /usr/libexec/bluetooth/bluetoothd /usr/lib/bluetooth/bluetoothd; do
  if [ -x "$candidate" ]; then
    BLUETOOTHD_BIN="$candidate"
    break
  fi
done
if [ -z "$BLUETOOTHD_BIN" ]; then
  echo "[ERROR] Could not find bluetoothd binary in /usr/libexec/bluetooth or /usr/lib/bluetooth."
  exit 1
fi
echo "  Detected bluetoothd: $BLUETOOTHD_BIN"

OVERRIDE_DIR="/etc/systemd/system/bluetooth.service.d"
sudo mkdir -p "$OVERRIDE_DIR"
cat <<EOF | sudo tee "$OVERRIDE_DIR/spp-compat.conf" >/dev/null
[Service]
ExecStart=
ExecStart=$BLUETOOTHD_BIN --compat
ExecStartPost=/usr/bin/sdptool add --channel=1 SP
ExecStartPost=/bin/chmod 666 /var/run/sdp
EOF

echo "[3/5] Configuring persistent Bluetooth PIN ($BT_PIN)..."
sudo mkdir -p /etc/bluetooth
printf '* %s\n' "$BT_PIN" | sudo tee /etc/bluetooth/pin.conf >/dev/null
sudo chmod 600 /etc/bluetooth/pin.conf

cat <<'EOF' | sudo tee /etc/systemd/system/bt-pin-agent.service >/dev/null
[Unit]
Description=Bluetooth Fixed-PIN Pairing Agent
After=bluetooth.service
Requires=bluetooth.service

[Service]
Type=simple
ExecStart=/usr/bin/bt-agent -c DisplayOnly -p /etc/bluetooth/pin.conf
KillSignal=SIGKILL
TimeoutStopSec=3
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

echo "[4/5] Reloading and starting Bluetooth + PIN agent services..."
sudo systemctl daemon-reload
sudo systemctl enable bluetooth bt-pin-agent
sudo systemctl restart bluetooth
sudo systemctl restart bt-pin-agent

sudo sdptool add --channel=1 SP || true
sudo chmod 666 /var/run/sdp || true

echo "[5/5] Powering on Bluetooth as '$BT_NAME' (discoverable & pairable)..."
sudo hciconfig hci0 name "$BT_NAME" || true
sudo bluetoothctl <<EOF
power on
system-alias $BT_NAME
discoverable on
pairable on
EOF

echo
echo "Bluetooth SPP is ready!"
echo "  Device Name: $BT_NAME"
echo "  Pairing PIN: $BT_PIN"
echo "  1. On your Windows PC, open Settings -> Bluetooth & devices -> Add device."
echo "  2. Pair with '$BT_NAME' using PIN '$BT_PIN'."
echo "  3. In Windows 'More Bluetooth settings' -> 'COM Ports' tab, note the Outgoing COM port."
echo "  4. Start the Pi edge node with ./start_pi.sh, then select 'Raspberry Pi (Bluetooth)' in the web UI."
