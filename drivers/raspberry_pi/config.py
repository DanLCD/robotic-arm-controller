"""Raspberry Pi Model 3B+ robotic arm & camera edge configuration."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ServoPinConfig:
    joint_id: int
    name: str
    bcm_gpio: int
    physical_pin: int
    min_angle: float
    max_angle: float
    home_angle: float
    inverted: bool = False
    min_pulse_us: int = 500
    max_pulse_us: int = 2500


# Raspberry Pi Model 3B+ 40-pin header mapping (BCM GPIO -> Physical Pin)
# Uses hardware-timed DMA PWM via pigpiod (jitter-free on all GPIO pins).
# J1 (Shoulder), J2 (Elbow), and J3 (Wrist Pitch) are inverted (180 - deg)
# to match the re-assembled arm orientation.
SERVO_CONFIGS: list[ServoPinConfig] = [
    ServoPinConfig(0, "Base",        bcm_gpio=17, physical_pin=11, min_angle=0.0,  max_angle=180.0, home_angle=90.0,  inverted=False),
    ServoPinConfig(1, "Shoulder",    bcm_gpio=18, physical_pin=12, min_angle=0.0,  max_angle=180.0, home_angle=130.0, inverted=True),
    ServoPinConfig(2, "Elbow",       bcm_gpio=27, physical_pin=13, min_angle=0.0,  max_angle=180.0, home_angle=180.0, inverted=True),
    ServoPinConfig(3, "Wrist Pitch", bcm_gpio=22, physical_pin=15, min_angle=0.0,  max_angle=180.0, home_angle=0.0,   inverted=True),
    ServoPinConfig(4, "Wrist Roll",  bcm_gpio=23, physical_pin=16, min_angle=0.0,  max_angle=180.0, home_angle=90.0,  inverted=False),
    ServoPinConfig(5, "Gripper",     bcm_gpio=24, physical_pin=18, min_angle=75.0, max_angle=180.0, home_angle=75.0,  inverted=False),
]

DEFAULT_SPEED_DPS = 45.0
MIN_SPEED_DPS = 5.0
MAX_SPEED_DPS = 180.0

SERVO_UPDATE_HZ = 50.0   # 50 Hz smooth interpolation loop
TELEMETRY_HZ = 20.0      # 20 Hz telemetry stream to PC brain

CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 24
CAMERA_JPEG_QUALITY = 80

EDGE_HOST = "0.0.0.0"
EDGE_PORT = 8001

# ---------------------------------------------------------------------------
# Conveyor Belt (TB6600 Stepper Driver) & 3 Sorting Diverter Servos
# ---------------------------------------------------------------------------
TB6600_PUL_GPIO = 5    # Physical Pin 29 (Hardware-timed pigpio PWM)
TB6600_DIR_GPIO = 6    # Physical Pin 31 (0 = Forward, 1 = Reverse)
TB6600_ENA_GPIO = 13   # Physical Pin 33 (Active-low enable by default)
TB6600_ENA_ACTIVE_LOW = True
TB6600_MIN_HZ = 100
TB6600_MAX_HZ = 3000
TB6600_DEFAULT_HZ = 800


@dataclass(frozen=True)
class SortingServoConfig:
    color: str
    bcm_gpio: int
    physical_pin: int
    closed_angle: float = 0.0
    open_angle: float = 65.0
    min_pulse_us: int = 500
    max_pulse_us: int = 2500


SORTING_SERVOS: dict[str, SortingServoConfig] = {
    "red":    SortingServoConfig("red",    bcm_gpio=19, physical_pin=35),
    "blue":   SortingServoConfig("blue",   bcm_gpio=26, physical_pin=37),
    "yellow": SortingServoConfig("yellow", bcm_gpio=25, physical_pin=22),
}
