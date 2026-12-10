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
- **Never** power servos from the Raspberry Pi's `5V` (Pins 2 & 4) or `3.3V` pins — peak servo current will brown out or damage the Pi.
- When driving all **9 servos** from the Pi (**6 heavy-duty arm servos + 3 sorting diverter gate servos**), connect all 9 servo **VCC (Red)** wires to an external regulated **5V–7.4V DC power supply** (rated for **15A+ peak** for 9 servos, or **10A+ peak** for 6 arm servos + separate 5V rail for the 3 gate servos).
- Connect all servo **GND (Brown/Black)** wires to the external power supply's `GND` **AND** run a jumper wire from that same `GND` rail to Raspberry Pi **Physical Pin 14 / 30 / 34 / 39 (`GND`)** (common ground reference for PWM signals).
- *(Optional)* Most heavy-duty servos accept 3.3V PWM logic directly from the Pi GPIO pins. If a specific servo needs 5V logic, place a simple 3.3V→5V logic level shifter on the signal lines.

### Camera Connection
- **CSI Ribbon Camera (Pi Camera v1 OV5647 / v2 IMX219 / v3 IMX708)**: Connect to the `CAMERA` CSI port between the HDMI and 3.5mm audio jacks on the Pi 3B+ (blue side of ribbon facing the Ethernet/USB ports). Handled automatically by `Picamera2`.
  - **Tuning File**: `Picamera2` uses its default sensor tuning automatically (so Pi Camera v2/v3 work out of the box) and auto-loads `ov5647_noir.json` only when an `ov5647` sensor is detected. To force a specific libcamera tuning file, set `CAMERA_TUNING_FILE` before starting the server (e.g., `CAMERA_TUNING_FILE=ov5647_noir.json ./start_pi.sh`).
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

The Raspberry Pi 3B+ edge server also runs a built-in **Bluetooth Classic SPP (RFCOMM channel 1)** listener automatically alongside the Wi-Fi server — supporting 6-DOF control, joint limits & inversions, conveyor/gates, 20 Hz telemetry, E-Stop, and an on-demand low-bandwidth MJPEG camera feed (`240×180 @ 3.5 FPS`).

1. **One-time Bluetooth setup on the Raspberry Pi**:
   ```bash
   chmod +x bluetooth_setup.sh
   ./bluetooth_setup.sh
   ```
   *(Optional)* Override the default pairing PIN (`1524`) with `BT_PIN=<your-pin> ./bluetooth_setup.sh`.
2. **Pair on Windows PC**:
   - Open **Settings → Bluetooth & devices → Add device → Bluetooth** and pair with **`raspberrypi`** using PIN **`1524`**.
   - Open **More Bluetooth settings → COM Ports** tab and note the **Outgoing** COM port (e.g., `COM5 — Standard Serial over Bluetooth link`).
3. **Connect from the Web UI**:
   - Start `./start_pi.sh` on the Raspberry Pi.
   - In the TopBar driver dropdown, select **Raspberry Pi (Bluetooth)**, choose the paired Bluetooth COM port (click Refresh if needed), and click **Connect**.

---

## Hybrid Mode: Arduino Mega (6 Arm Servos) + Raspberry Pi (Conveyor, 3 Gates & Camera)

To keep the Raspberry Pi's PWM load light (4 channels instead of 10), move the **6 arm servos** to an **Arduino Mega 2560** plugged into the PC via USB, while the Raspberry Pi handles the **TB6600 conveyor stepper, 3 sorting diverter gate servos, and camera**:

1. Move the 6 arm servo signal wires from Pi GPIOs `17, 18, 27, 22, 23, 24` to Arduino Mega pins `7, 6, 5, 4, 3, 2` (with external servo power and common ground to the Mega).
2. Keep the TB6600 stepper (`GPIO 5, 6, 13`), 3 sorting gate servos (`GPIO 19, 26, 25`), and camera connected to the Raspberry Pi.
3. Flash `drivers/arduino_mega/arm_controller/arm_controller.ino` to the Arduino Mega and plug it into the PC via USB.
4. *(Optional)* Start the Raspberry Pi edge node with `ARM_SERVOS_ENABLED=0` so the 6 arm GPIO pins are never claimed at boot (the PC also releases them automatically when connecting in Hybrid mode):
   ```bash
   ARM_SERVOS_ENABLED=0 ./start_pi.sh
   ```
5. In the PC web UI TopBar, select **Mega + Pi (Wi-Fi)** or **Mega + Pi (Bluetooth)**, choose the Mega COM port and Pi address/BT port, and click **Connect**.
