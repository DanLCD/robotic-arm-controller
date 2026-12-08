#ifndef ARM_CONFIG_H
#define ARM_CONFIG_H

#include <Arduino.h>

// Number of joints: 5-DOF arm + 1 Gripper
constexpr uint8_t NUM_JOINTS = 6;

// PWM pins on Arduino Mega 2560
// J0: Base (7), J1: Shoulder (6), J2: Elbow (5), J3: Wrist Pitch (4), J4: Wrist Roll (3), J5: Gripper (2)
constexpr uint8_t SERVO_PINS[NUM_JOINTS] = {7, 6, 5, 4, 3, 2};

// Mechanical joint limits in degrees (tune to match your physical arm)
constexpr float MIN_ANGLES[NUM_JOINTS] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 75.0f};
constexpr float MAX_ANGLES[NUM_JOINTS] = {180.0f, 180.0f, 180.0f, 180.0f, 180.0f, 180.0f};

// Safe startup / Home pose in degrees
constexpr float HOME_ANGLES[NUM_JOINTS] = {90.0f, 130.0f, 180.0f, 0.0f, 90.0f, 75.0f};

// Per-joint PWM direction inversion (writes 180 - deg to servo when true)
// J1 (Shoulder), J2 (Elbow), and J3 (Wrist Pitch) inverted to match re-assembled arm orientation
constexpr bool INVERT_SERVO[NUM_JOINTS] = {false, true, true, true, false, false};

// Motion & communication parameters
constexpr float DEFAULT_SPEED_DPS = 45.0f;
constexpr float MIN_SPEED_DPS = 5.0f;
constexpr float MAX_SPEED_DPS = 180.0f;

constexpr unsigned long SERIAL_BAUD = 115200;
constexpr unsigned long TELEMETRY_INTERVAL_MS = 50;   // 20 Hz telemetry
constexpr unsigned long SERVO_UPDATE_INTERVAL_MS = 10; // 100 Hz interpolation

// Frame buffer size for deterministic, heap-free serial parsing
constexpr size_t RX_BUFFER_SIZE = 128;

// ---------------------------------------------------------------------------
// Conveyor Belt (TB6600 Stepper Driver) & 3 Sorting Diverter Servos
// ---------------------------------------------------------------------------
// Uses hardware Timer 2 via tone() for PUL (zero conflict with Servo.h Timer 5)
constexpr uint8_t BELT_PUL_PIN = 22;
constexpr uint8_t BELT_DIR_PIN = 24;
constexpr uint8_t BELT_ENA_PIN = 26;
constexpr bool BELT_ENA_ACTIVE_LOW = true;
constexpr bool BELT_INVERT_DIR = false;
constexpr unsigned int BELT_MIN_HZ = 100;
constexpr unsigned int BELT_MAX_HZ = 3000;
constexpr unsigned int BELT_DEFAULT_HZ = 800;

// 3 Sorting Gate Servos: [0]=Red (Pin 8), [1]=Blue (Pin 9), [2]=Yellow (Pin 10)
constexpr uint8_t NUM_GATES = 3;
constexpr uint8_t GATE_PINS[NUM_GATES] = {8, 9, 10};
constexpr float GATE_CLOSED_ANGLES[NUM_GATES] = {0.0f, 0.0f, 0.0f};

#endif // ARM_CONFIG_H
