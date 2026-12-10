/*
 * Robotic Arm Controller - Arduino Mega 2560 Firmware
 *
 * Protocol (115200 baud, framed with '<' and '>'):
 *   PC -> Mega:
 *     <M:a0,a1,a2,a3,a4,a5,spd>       Move joints to angles (deg) at spd (deg/s)
 *     <H>                             Move to HOME_ANGLES
 *     <E>                             Emergency Stop (freeze motion, enter ESTOPPED)
 *     <R>                             Reset from ESTOPPED to READY
 *     <I:f0,f1,f2,f3,f4,f5>           Set per-joint inversion flags (0 or 1)
 *     <L:lo0,hi0,...,lo5,hi5>         Set per-joint min/max angle limits (deg)
 *     <P>                             Ping
 *
 *   Mega -> PC:
 *     <TEL:a0,a1,a2,a3,a4,a5,STATE>
 *     <OK:CMD>
 *     <ERR:REASON>
 *     <PONG>
 */

#include <Servo.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "config.h"

enum ArmState {
  STATE_READY,
  STATE_MOVING,
  STATE_ESTOPPED
};

Servo servos[NUM_JOINTS];
float minAngles[NUM_JOINTS];
float maxAngles[NUM_JOINTS];
bool invertServo[NUM_JOINTS];
float currentAngles[NUM_JOINTS];
float targetAngles[NUM_JOINTS];
float motionSpeedDps = DEFAULT_SPEED_DPS;
ArmState armState = STATE_READY;

char rxBuffer[RX_BUFFER_SIZE];
size_t rxIndex = 0;
bool receivingFrame = false;

unsigned long lastServoUpdateMs = 0;
unsigned long lastTelemetryMs = 0;

float clampFloat(float val, float minVal, float maxVal) {
  if (val < minVal) return minVal;
  if (val > maxVal) return maxVal;
  return val;
}

bool parseFloatStrict(const char* token, float& out) {
  if (token == nullptr || *token == '\0') {
    return false;
  }
  char* endptr = nullptr;
  double val = strtod(token, &endptr);
  if (endptr == token) {
    return false;
  }
  while (*endptr == ' ' || *endptr == '\t') {
    ++endptr;
  }
  if (*endptr != '\0' || !isfinite(val)) {
    return false;
  }
  out = (float)val;
  return true;
}

const char* stateToString(ArmState s) {
  switch (s) {
    case STATE_READY: return "READY";
    case STATE_MOVING: return "MOVING";
    case STATE_ESTOPPED: return "ESTOPPED";
    default: return "UNKNOWN";
  }
}

void writeServo(uint8_t i) {
  int deg = (int)(currentAngles[i] + 0.5f);
  if (invertServo[i]) {
    deg = 180 - deg;
  }
  if (deg < 0) deg = 0;
  if (deg > 180) deg = 180;
  servos[i].write(deg);
}

void writeServos() {
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    writeServo(i);
  }
}

void sendTelemetry() {
  Serial.print("<TEL:");
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    Serial.print(currentAngles[i], 1);
    Serial.print(',');
  }
  Serial.print(stateToString(armState));
  Serial.println('>');
}

void handleMoveCommand(char* payload) {
  if (armState == STATE_ESTOPPED) {
    Serial.println("<ERR:ESTOPPED>");
    return;
  }

  float parsed[NUM_JOINTS + 1];
  uint8_t count = 0;
  char* token = strtok(payload, ",");

  while (token != nullptr && count < (NUM_JOINTS + 1)) {
    float val = 0.0f;
    if (!parseFloatStrict(token, val)) {
      Serial.println("<ERR:BAD_ARG>");
      return;
    }
    parsed[count++] = val;
    token = strtok(nullptr, ",");
  }

  if (count < NUM_JOINTS) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    targetAngles[i] = clampFloat(parsed[i], minAngles[i], maxAngles[i]);
  }

  if (count == NUM_JOINTS + 1) {
    motionSpeedDps = clampFloat(parsed[NUM_JOINTS], MIN_SPEED_DPS, MAX_SPEED_DPS);
  }

  armState = STATE_MOVING;
  Serial.println("<OK:M>");
}

void handleHomeCommand() {
  if (armState == STATE_ESTOPPED) {
    Serial.println("<ERR:ESTOPPED>");
    return;
  }

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    targetAngles[i] = clampFloat(HOME_ANGLES[i], minAngles[i], maxAngles[i]);
  }
  motionSpeedDps = DEFAULT_SPEED_DPS;
  armState = STATE_MOVING;
  Serial.println("<OK:H>");
}

void handleEstopCommand() {
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    targetAngles[i] = currentAngles[i];
  }
  armState = STATE_ESTOPPED;
  Serial.println("<OK:E>");
  sendTelemetry();
}

void handleResetCommand() {
  if (armState == STATE_ESTOPPED) {
    for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
      targetAngles[i] = currentAngles[i];
    }
    armState = STATE_READY;
  }
  Serial.println("<OK:R>");
  sendTelemetry();
}

void handleInvertCommand(char* payload) {
  if (armState == STATE_ESTOPPED) {
    Serial.println("<ERR:ESTOPPED>");
    return;
  }

  bool parsed[NUM_JOINTS];
  uint8_t count = 0;
  char* token = strtok(payload, ",");

  while (token != nullptr && count < NUM_JOINTS) {
    char* endptr = nullptr;
    long val = strtol(token, &endptr, 10);
    if (endptr == token) {
      Serial.println("<ERR:BAD_ARG>");
      return;
    }
    while (*endptr == ' ' || *endptr == '\t') {
      ++endptr;
    }
    if (*endptr != '\0') {
      Serial.println("<ERR:BAD_ARG>");
      return;
    }
    parsed[count++] = (val != 0);
    token = strtok(nullptr, ",");
  }

  if (count != NUM_JOINTS) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    invertServo[i] = parsed[i];
  }
  writeServos();
  Serial.println("<OK:I>");
}

void handleLimitsCommand(char* payload) {
  if (armState == STATE_ESTOPPED) {
    Serial.println("<ERR:ESTOPPED>");
    return;
  }

  float parsed[NUM_JOINTS * 2];
  uint8_t count = 0;
  char* token = strtok(payload, ",");

  while (token != nullptr && count < (NUM_JOINTS * 2)) {
    float val = 0.0f;
    if (!parseFloatStrict(token, val)) {
      Serial.println("<ERR:BAD_ARG>");
      return;
    }
    parsed[count++] = val;
    token = strtok(nullptr, ",");
  }

  if (count != NUM_JOINTS * 2) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  bool needsMove = false;
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    float lo = clampFloat(parsed[i * 2], 0.0f, 180.0f);
    float hi = clampFloat(parsed[i * 2 + 1], lo, 180.0f);
    minAngles[i] = lo;
    maxAngles[i] = hi;
    targetAngles[i] = clampFloat(targetAngles[i], lo, hi);
    if (fabs(targetAngles[i] - currentAngles[i]) > 0.05f) {
      needsMove = true;
    }
  }
  if (needsMove) {
    armState = STATE_MOVING;
  }
  Serial.println("<OK:L>");
}

void processFrame(char* frame) {
  if (frame[0] == '\0') {
    return;
  }

  if (strncmp(frame, "M:", 2) == 0) {
    handleMoveCommand(frame + 2);
  } else if (strcmp(frame, "H") == 0) {
    handleHomeCommand();
  } else if (strcmp(frame, "E") == 0) {
    handleEstopCommand();
  } else if (strcmp(frame, "R") == 0) {
    handleResetCommand();
  } else if (strncmp(frame, "I:", 2) == 0) {
    handleInvertCommand(frame + 2);
  } else if (strncmp(frame, "L:", 2) == 0) {
    handleLimitsCommand(frame + 2);
  } else if (strcmp(frame, "P") == 0) {
    Serial.println("<PONG>");
  } else {
    Serial.println("<ERR:UNKNOWN_CMD>");
  }
}

void pollSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();

    if (c == '<') {
      receivingFrame = true;
      rxIndex = 0;
    } else if (c == '>' && receivingFrame) {
      rxBuffer[rxIndex] = '\0';
      receivingFrame = false;
      processFrame(rxBuffer);
    } else if (receivingFrame) {
      if (rxIndex < RX_BUFFER_SIZE - 1) {
        rxBuffer[rxIndex++] = c;
      } else {
        // Buffer overflow protection: discard malformed frame
        receivingFrame = false;
        rxIndex = 0;
        Serial.println("<ERR:FRAME_OVERFLOW>");
      }
    }
  }
}

void updateMotion(unsigned long nowMs) {
  if (nowMs - lastServoUpdateMs < SERVO_UPDATE_INTERVAL_MS) {
    return;
  }

  float dt = (nowMs - lastServoUpdateMs) / 1000.0f;
  if (dt > 0.1f) {
    dt = 0.1f;
  }
  lastServoUpdateMs = nowMs;

  if (armState == STATE_ESTOPPED) {
    return;
  }

  float maxStep = motionSpeedDps * dt;
  bool anyMoving = false;

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    float diff = targetAngles[i] - currentAngles[i];
    if (fabs(diff) > 0.05f) {
      anyMoving = true;
      if (fabs(diff) <= maxStep) {
        currentAngles[i] = targetAngles[i];
      } else {
        currentAngles[i] += (diff > 0.0f ? maxStep : -maxStep);
      }
    } else {
      currentAngles[i] = targetAngles[i];
    }
  }

  ArmState nextState = anyMoving ? STATE_MOVING : STATE_READY;
  bool stateChanged = (nextState != armState);
  armState = nextState;
  if (anyMoving || stateChanged) {
    writeServos();
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    minAngles[i] = MIN_ANGLES[i];
    maxAngles[i] = MAX_ANGLES[i];
    invertServo[i] = INVERT_SERVO[i];
    float home = clampFloat(HOME_ANGLES[i], minAngles[i], maxAngles[i]);
    currentAngles[i] = home;
    targetAngles[i] = home;
    // Write initial home position before attach() to avoid 90-degree power-on twitch
    writeServo(i);
    servos[i].attach(SERVO_PINS[i], SERVO_MIN_US, SERVO_MAX_US);
  }

  lastServoUpdateMs = millis();
  lastTelemetryMs = millis();

  Serial.println("<OK:BOOT>");
  sendTelemetry();
}

void loop() {
  pollSerial();

  unsigned long nowMs = millis();
  updateMotion(nowMs);

  if (nowMs - lastTelemetryMs >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryMs = nowMs;
    sendTelemetry();
  }
}
