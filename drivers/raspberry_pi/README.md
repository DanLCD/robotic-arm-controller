# Raspberry Pi Model 3B+ Edge Driver

Runs on the Raspberry Pi Model 3B+ to drive all 6 heavy-duty servos using **hardware-timed DMA PWM (`pigpiod`)** (eliminating software-PWM servo jitter) and stream a live **MJPEG camera feed** over the network to the PC FastAPI backend.

---

## Physical Pinout Plan (Raspberry Pi Model 3B+ 40-Pin Header)

| Joint | Function | Signal Wire Color (Typical) | BCM GPIO | **Physical Pin** | Inverted (`180 - deg`) |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **J0** | Base | Orange / Yellow | `GPIO 17` | **Pin 11** | No |
| **J1** | Shoulder | Orange / Yellow | `GPIO 18` | **Pin 12** | Yes |
| **J2** | Elbow | Orange / Yellow | `GPIO 27` | **Pin 13** | Yes |
| **J3** | Wrist Pitch | Orange / Yellow | `GPIO 22` | **Pin 15** | Yes |
| **J4** | Wrist Roll | Orange / Yellow | `GPIO 23` | **Pin 16** | No |
| **J5** | Gripper | Orange / Yellow | `GPIO 24` | **Pin 18** | No |
| **TB6600** | Belt `PUL+` (Step) | Signal | `GPIO 5` | **Pin 29** | — |
| **TB6600** | Belt `DIR+` (Direction) | Signal | `GPIO 6` | **Pin 31** | — |
| **TB6600** | Belt `ENA+` (Enable) | Signal | `GPIO 13` | **Pin 33** | — |
| **Gate R** | Red Sorting Servo | Orange / Yellow | `GPIO 19` | **Pin 35** | No |
| **Gate B** | Blue Sorting Servo | Orange / Yellow | `GPIO 26` | **Pin 37** | No |
| **Gate Y** | Yellow Sorting Servo | Orange / Yellow | `GPIO 25` | **Pin 22** | No |
| **GND** | Common Ground | Brown / Black | `GND` | **Pin 14 / 30 / 34 / 39** | — |

### Power Safety (Critical)
- **Never** power heavy-duty servos from the Raspberry Pi's `5V` (Pins 2 & 4) or `3.3V` pins — peak servo current will brown out or damage the Pi.
- Connect all 6 servo **VCC (Red)** wires to an external regulated **5V–7.4V DC power supply** (rated for 10A+ peak).
- Connect all 6 servo **GND (Brown/Black)** wires to the external power supply's `GND` **AND** run one jumper wire from that same `GND` rail to Raspberry Pi **Physical Pin 14 (`GND`)** (common ground reference for PWM signals).
- *(Optional)* Most heavy-duty servos accept 3.3V PWM logic directly from the Pi GPIO pins. If a specific servo needs 5V logic, place a simple 3.3V→5V logic level shifter on the 6 signal lines.

### Camera Connection
- **CSI Ribbon Camera (Pi Camera v2 / v3)**: Connect to the `CAMERA` CSI port between the HDMI and 3.5mm audio jacks on the Pi 3B+ (blue side of ribbon facing the Ethernet/USB ports). Handled automatically by `Picamera2`.
- **USB Webcam**: Plug into any of the four USB-A ports. If using a USB webcam instead of CSI, install `opencv-python-headless` inside `.venv`:
  ```bash
  .venv/bin/pip install opencv-python-headless
  ```

---

## Setup & Run on the Raspberry Pi

1. Copy the `drivers/raspberry_pi` folder to your Raspberry Pi.
2. Run the installer:
   ```bash
   cd raspberry_pi
   chmod +x install_pi.sh start_pi.sh
   ./install_pi.sh
   ```
3. Start the edge node:
   ```bash
   ./start_pi.sh
   ```
   Or install it as a systemd service so it **automatically runs `git pull --ff-only` and starts on every boot** (safe offline too, with a 10s timeout):
   ```bash
   chmod +x install_service.sh
   ./install_service.sh
   ```
   Useful service commands:
   - Check status: `sudo systemctl status robotic-arm-edge`
   - View live logs: `sudo journalctl -u robotic-arm-edge -f`
   - Stop / disable: `sudo systemctl disable --now robotic-arm-edge`
4. **Connect over Wi-Fi / Ethernet**: In the PC web UI (`http://localhost:5173`), switch the TopBar driver dropdown to **Raspberry Pi (Wi-Fi)**, enter `<pi-ip>:8001` (e.g., `192.168.1.50:8001`), and click **Connect**. Click **Camera** in the TopBar to open the live MJPEG video feed.

---

## Connecting Over Bluetooth (No Wi-Fi Required)

The Raspberry Pi 3B+ edge server also runs a built-in **Bluetooth Classic SPP (RFCOMM channel 1)** listener automatically alongside the Wi-Fi server — supporting 6-DOF control, 20 Hz telemetry, E-Stop, and a live low-bandwidth MJPEG camera feed (`320×240 @ ~6 FPS`).

1. **One-time Bluetooth setup on the Raspberry Pi**:
   ```bash
   chmod +x bluetooth_setup.sh
   ./bluetooth_setup.sh
   ```
2. **Pair on Windows PC**:
   - Open **Settings → Bluetooth & devices → Add device → Bluetooth** and pair with **`raspberrypi`** using PIN **`1524`**.
   - Open **More Bluetooth settings → COM Ports** tab and note the **Outgoing** COM port (e.g., `COM5 — Standard Serial over Bluetooth link`).
3. **Connect from the Web UI**:
   - Start `./start_pi.sh` on the Raspberry Pi.
   - In the TopBar driver dropdown, select **Raspberry Pi (Bluetooth)**, choose the paired Bluetooth COM port (click Refresh if needed), and click **Connect**.

---

## Minimal Camera-Only Mode: Arduino Mega (All Actuators) + Raspberry Pi (Camera Only)

To eliminate all PWM and actuator load on the Raspberry Pi 3B+, move **every actuator** to the **Arduino Mega 2560** (plugged into the PC via USB) and run the Raspberry Pi strictly as a lightweight MJPEG camera server:

1. **Arduino Mega 2560 Wiring**:
   - **6 Arm Servos**: Pins `7` (Base), `6` (Shoulder), `5` (Elbow), `4` (Wrist Pitch), `3` (Wrist Roll), `2` (Gripper)
   - **3 Sorting Gate Servos**: Pins `8` (Red), `9` (Blue), `10` (Yellow)
   - **TB6600 Conveyor Stepper**: `PUL+` = Pin `22`, `DIR+` = Pin `24`, `ENA+` = Pin `26`
   - Power all 9 servos from an external regulated 5V–7.4V DC supply with common `GND` to the Arduino Mega.
2. Flash `drivers/arduino_mega/arm_controller/arm_controller.ino` to the Arduino Mega and plug it into the PC via USB.
3. Start the Raspberry Pi in minimal **camera-only** mode (skips `pigpio`, servos, conveyor, and Bluetooth):
   ```bash
   chmod +x start_pi_camera_only.sh
   ./start_pi_camera_only.sh
   ```
   Or install it as an autostart service in camera-only mode:
   ```bash
   ./install_service.sh --camera-only
   ```
4. In the PC web UI TopBar, select **Mega + Pi (Wi-Fi)** (or **Mega + Pi (Bluetooth)**), choose the Mega COM port and Pi address, and click **Connect**. All arm, belt, and gate commands go over USB to the Arduino Mega; the Raspberry Pi only serves the camera feed.
