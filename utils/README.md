# Headless Raspberry Pi Utilities

## Bluetooth Health Watchdog (`bt_health_watchdog.sh`)
Automatically monitors and recovers the Raspberry Pi 3B+ Bluetooth SPP stack every 15 seconds when running headlessly without SSH/Wi-Fi:

1. Verifies `bluetooth.service` is active.
2. Verifies `hci0` is `UP RUNNING` (resets and brings up `hci0` if stuck).
3. Verifies the BlueZ Serial Port Profile (`0x1101`) is registered via `sdptool` (re-registers channel 1 if dropped).
4. Checks `http://127.0.0.1:8001/health` for `"bluetooth_listening":true` and restarts `robotic-arm-edge.service` after 2 consecutive failures.

### Install on Raspberry Pi
```bash
cd utils
chmod +x install_service.sh bt_health_watchdog.sh
./install_service.sh
```

### Useful Commands
- Check status: `sudo systemctl status bt-health-watchdog`
- View recovery logs: `sudo journalctl -u bt-health-watchdog -f`
- Stop & disable: `sudo systemctl disable --now bt-health-watchdog`
