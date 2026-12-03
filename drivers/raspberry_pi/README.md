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
| **GND** | Common Ground | Brown / Black | `GND` | **Pin 14** *(or Pin 6 / 9 / 20)* | — |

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
4. In the PC web UI (`http://localhost:5173`), switch the TopBar driver dropdown to **Raspberry Pi**, enter `<pi-ip>:8001` (e.g., `192.168.1.50:8001`), and click **Connect**. Click **Camera** in the TopBar to open the live MJPEG video feed!
