# Robotic Arm Controller

A multi-tier robotic arm & conveyor automation system for a **5-DOF + Gripper (6 heavy-duty servos)** arm, **TB6600 stepper conveyor belt**, **3 sorting diverter servos (Red / Blue / Yellow)**, and **live camera vision**:

- **`frontend/`**: Vite + React + TypeScript + Tailwind CSS + Three.js (`@react-three/fiber`) interactive GUI with live 3D kinematic visualization, joint sliders, E-Stop, live camera & color-sorting automation controls, and joint/gate calibration.
- **`backend/`**: Python 3.12 + FastAPI WebSocket ASGI server acting as the brain, supporting:
  - **Mock Simulator** (`MockArmDriver`)
  - **Arduino Mega (Serial)** (`SerialMegaDriver`)
  - **Raspberry Pi (Wi-Fi)** (`PiEdgeDriver` over WebSocket + MJPEG)
  - **Raspberry Pi (Bluetooth)** (`BluetoothPiDriver` over Classic BT SPP / RFCOMM + low-bandwidth camera frames)
  - **Hybrid Mega + Pi (Wi-Fi or Bluetooth)** (`HybridMegaPiDriver` — Arduino Mega drives the 6 arm servos over USB while the Raspberry Pi drives the conveyor belt, 3 sorting diverter gates, and camera)
  - **Automation & Vision Pipeline**: HSV color detection on the camera stream driving conveyor/gate sorting sequences and arm pick-and-place routines.
- **`drivers/arduino_mega/arm_controller/`**: Arduino Mega 2560 firmware (`arm_controller.ino` + `config.h`) using a deterministic framed ASCII serial protocol (`<...>`) with 500–2500 µs servo pulse width, non-blocking smooth motion ramping, mechanical joint clamping, and E-Stop.
- **`drivers/raspberry_pi/`**: Raspberry Pi 3B+ edge server (`pigpiod` hardware-timed DMA PWM for servos & TB6600 stepper, Picamera2/OpenCV MJPEG streaming, and built-in Bluetooth Classic SPP server).
- **`utils/`**: Self-healing Bluetooth & edge health watchdog systemd service for headless Raspberry Pi operation.

## Quick Start

### One-Step Install & Start
- **Windows**:
  ```powershell
  .\install.bat
  .\start.bat
  ```
- **Linux / macOS**:
  ```bash
  chmod +x install.sh start.sh
  ./install.sh
  ./start.sh
  ```

### Manual Start (Optional)
#### 1. Backend (FastAPI)
```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

#### 2. Frontend (Vite + React)
```powershell
cd frontend
npm run dev
```
Open `http://localhost:5173`. By default the backend starts in **Mock Simulator** mode so you can test the 3D arm and sliders immediately.

### 3. Arduino Mega Firmware
1. Open `drivers/arduino_mega/arm_controller/arm_controller.ino` in the Arduino IDE.
2. Adjust pins, pulse widths (`500–2500 µs`), and mechanical limits in `drivers/arduino_mega/arm_controller/config.h`.
3. **Power Safety**: Power all heavy-duty servos from an external regulated 5V–7.4V DC supply with common ground to the Arduino Mega (never from the Mega's 5V pin).
4. Flash to Arduino Mega 2560, then select **Arduino Mega (Serial)** (or **Mega + Pi (Wi-Fi / Bluetooth)** in Hybrid mode) and your COM port in the GUI top bar.

### 4. Raspberry Pi Edge Node (Wi-Fi, Bluetooth & Hybrid)
See [drivers/raspberry_pi/README.md](drivers/raspberry_pi/README.md) for Raspberry Pi 3B+ pinout, 9-servo power safety, `pigpiod` setup, Bluetooth SPP pairing, and Hybrid Mega + Pi configuration.
