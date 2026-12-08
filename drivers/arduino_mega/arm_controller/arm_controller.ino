/*
 * Robotic Arm Controller - Arduino Mega 2560 Firmware
 *
 * Protocol (115200 baud, framed with '<' and '>'):
 *   PC -> Mega:
 *     <M:a0,a1,a2,a3,a4,a5,spd>       Move joints to angles (deg) at spd (deg/s)
 *     <H>                             Move to HOME_ANGLES
 *     <E>                             Emergency Stop (freeze arm + stop belt + close gates)
 *     <R>                             Reset from ESTOPPED to READY
 *     <I:f0,f1,f2,f3,f4,f5>           Set per-joint inversion flags (0 or 1)
 *     <L:lo0,hi0,...,lo5,hi5>         Set per-joint min/max angle limits (deg)
 *     <B:run(0/1),speed_hz,dir(1/-1)> Control TB6600 conveyor belt stepper
 *     <G:red|blue|yellow,angle>       Move sorting diverter gate servo (deg)
 *     <GC:red,blue,yellow>            Set sorting gate closed angles (deg)
 *     <P>                             Ping
 *
 *   Mega -> PC:
 *     <TEL:a0,a1,a2,a3,a4,a5,STATE>
 *     <OK:CMD>
 *     <ERR:REASON>
 *     <PONG>
 */

#include <Servo.h>
#include <stdlib.h>
#include <string.h>
#include "config.h"

enum ArmState {
  STATE_READY,
  STATE_MOVING,
  STATE_ESTOPPED
};

Servo servos[NUM_JOINTS];
Servo gateServos[NUM_GATES];
float gateClosedAngles[NUM_GATES];
float gateAngles[NUM_GATES];
bool beltRunning = false;
unsigned int beltSpeedHz = BELT_DEFAULT_HZ;
int beltDirection = 1;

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

const char* stateToString(ArmState s) {
  switch (s) {
    case STATE_READY: return "READY";
    case STATE_MOVING: return "MOVING";
    case STATE_ESTOPPED: return "ESTOPPED";
    default: return "UNKNOWN";
  }
}

void writeServos() {
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    int deg = (int)(currentAngles[i] + 0.5f);
    if (invertServo[i]) {
      deg = 180 - deg;
    }
    servos[i].write(deg);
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
    parsed[count++] = (float)atof(token);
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

void applyBeltHardware() {
  uint8_t enaOn = BELT_ENA_ACTIVE_LOW ? LOW : HIGH;
  uint8_t enaOff = BELT_ENA_ACTIVE_LOW ? HIGH : LOW;

  if (beltRunning) {
    digitalWrite(BELT_ENA_PIN, enaOn);
    bool forward = (beltDirection >= 0);
    if (BELT_INVERT_DIR) {
      forward = !forward;
    }
    digitalWrite(BELT_DIR_PIN, forward ? LOW : HIGH);
    tone(BELT_PUL_PIN, beltSpeedHz);
  } else {
    noTone(BELT_PUL_PIN);
    digitalWrite(BELT_PUL_PIN, LOW);
    digitalWrite(BELT_ENA_PIN, enaOff);
  }
}

void writeGateServo(uint8_t idx, float angle) {
  if (idx >= NUM_GATES) return;
  float clamped = clampFloat(angle, 0.0f, 180.0f);
  gateAngles[idx] = clamped;
  gateServos[idx].write((int)(clamped + 0.5f));
}

int gateNameToIndex(const char* name) {
  if (strcmp(name, "red") == 0 || strcmp(name, "0") == 0) return 0;
  if (strcmp(name, "blue") == 0 || strcmp(name, "1") == 0) return 1;
  if (strcmp(name, "yellow") == 0 || strcmp(name, "2") == 0) return 2;
  return -1;
}

void handleBeltCommand(char* payload) {
  char* tokRun = strtok(payload, ",");
  char* tokHz = strtok(nullptr, ",");
  char* tokDir = strtok(nullptr, ",");

  if (tokRun == nullptr) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  beltRunning = (atoi(tokRun) != 0);
  if (tokHz != nullptr) {
    long hz = atol(tokHz);
    if (hz < (long)BELT_MIN_HZ) hz = (long)BELT_MIN_HZ;
    if (hz > (long)BELT_MAX_HZ) hz = (long)BELT_MAX_HZ;
    beltSpeedHz = (unsigned int)hz;
  }
  if (tokDir != nullptr) {
    beltDirection = (atoi(tokDir) >= 0) ? 1 : -1;
  }

  applyBeltHardware();
  Serial.println("<OK:B>");
}

void handleGateCommand(char* payload) {
  char* tokColor = strtok(payload, ",");
  char* tokAngle = strtok(nullptr, ",");
  if (tokColor == nullptr || tokAngle == nullptr) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  int idx = gateNameToIndex(tokColor);
  if (idx < 0) {
    Serial.println("<ERR:UNKNOWN_GATE>");
    return;
  }

  writeGateServo((uint8_t)idx, (float)atof(tokAngle));
  Serial.println("<OK:G>");
}

void handleGateConfigCommand(char* payload) {
  float parsed[NUM_GATES];
  uint8_t count = 0;
  char* token = strtok(payload, ",");
  while (token != nullptr && count < NUM_GATES) {
    parsed[count++] = clampFloat((float)atof(token), 0.0f, 180.0f);
    token = strtok(nullptr, ",");
  }
  if (count != NUM_GATES) {
    Serial.println("<ERR:BAD_GC_COUNT>");
    return;
  }
  for (uint8_t i = 0; i < NUM_GATES; ++i) {
    gateClosedAngles[i] = parsed[i];
  }
  Serial.println("<OK:GC>");
}

void handleEstopCommand() {
  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    targetAngles[i] = currentAngles[i];
  }
  beltRunning = false;
  applyBeltHardware();
  for (uint8_t i = 0; i < NUM_GATES; ++i) {
    writeGateServo(i, gateClosedAngles[i]);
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
  bool parsed[NUM_JOINTS];
  uint8_t count = 0;
  char* token = strtok(payload, ",");

  while (token != nullptr && count < NUM_JOINTS) {
    parsed[count++] = (atoi(token) != 0);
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
  float parsed[NUM_JOINTS * 2];
  uint8_t count = 0;
  char* token = strtok(payload, ",");

  while (token != nullptr && count < (NUM_JOINTS * 2)) {
    parsed[count++] = (float)atof(token);
    token = strtok(nullptr, ",");
  }

  if (count != NUM_JOINTS * 2) {
    Serial.println("<ERR:BAD_ARG_COUNT>");
    return;
  }

  for (uint8_t i = 0; i < NUM_JOINTS; ++i) {
    float lo = clampFloat(parsed[i * 2], 0.0f, 180.0f);
    float hi = clampFloat(parsed[i * 2 + 1], lo, 180.0f);
    minAngles[i] = lo;
    maxAngles[i] = hi;
    currentAngles[i] = clampFloat(currentAngles[i], lo, hi);
    targetAngles[i] = clampFloat(targetAngles[i], lo, hi);
  }
  writeServos();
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
  } else if (strncmp(frame, "B:", 2) == 0) {
    handleBeltCommand(frame + 2);
  } else if (strncmp(frame, "GC:", 3) == 0) {
    handleGateConfigCommand(frame + 3);
  } else if (strncmp(frame, "G:", 2) == 0) {
    handleGateCommand(frame + 2);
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

  writeServos();
  armState = anyMoving ? STATE_MOVING : STATE_READY;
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
    servos[i].attach(SERVO_PINS[i]);
  }

  writeServos();

  // Initialize TB6600 conveyor belt pins (stopped & disabled at boot)
  pinMode(BELT_PUL_PIN, OUTPUT);
  pinMode(BELT_DIR_PIN, OUTPUT);
  pinMode(BELT_ENA_PIN, OUTPUT);
  beltRunning = false;
  applyBeltHardware();

  // Initialize 3 sorting gate servos at closed angles
  for (uint8_t i = 0; i < NUM_GATES; ++i) {
    gateClosedAngles[i] = GATE_CLOSED_ANGLES[i];
    gateServos[i].attach(GATE_PINS[i]);
    writeGateServo(i, gateClosedAngles[i]);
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
