import math
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings


class JointConfig(BaseModel):
    id: int
    name: str
    min_angle: float = Field(..., ge=0.0, le=180.0, allow_inf_nan=False)
    max_angle: float = Field(..., ge=0.0, le=180.0, allow_inf_nan=False)
    home_angle: float = Field(..., ge=0.0, le=180.0, allow_inf_nan=False)
    inverted: bool = False

    @model_validator(mode="after")
    def _validate_bounds(self) -> "JointConfig":
        if self.min_angle > self.max_angle:
            raise ValueError(
                f"Joint {self.name}: min_angle ({self.min_angle}) cannot exceed max_angle ({self.max_angle})"
            )
        if not (self.min_angle <= self.home_angle <= self.max_angle):
            raise ValueError(
                f"Joint {self.name}: home_angle ({self.home_angle}) must be within [{self.min_angle}, {self.max_angle}]"
            )
        return self


def factory_joints() -> list[JointConfig]:
    return [
        JointConfig(id=0, name="Base", min_angle=0.0, max_angle=180.0, home_angle=90.0, inverted=False),
        JointConfig(id=1, name="Shoulder", min_angle=0.0, max_angle=180.0, home_angle=130.0, inverted=True),
        JointConfig(id=2, name="Elbow", min_angle=0.0, max_angle=180.0, home_angle=180.0, inverted=True),
        JointConfig(id=3, name="Wrist Pitch", min_angle=0.0, max_angle=180.0, home_angle=0.0, inverted=True),
        JointConfig(id=4, name="Wrist Roll", min_angle=0.0, max_angle=180.0, home_angle=90.0, inverted=False),
        JointConfig(id=5, name="Gripper", min_angle=75.0, max_angle=180.0, home_angle=75.0, inverted=False),
    ]


# Active mutable joint configuration shared across drivers and clamping helpers
DEFAULT_JOINTS: list[JointConfig] = factory_joints()


def apply_joint_configs(joints: list[JointConfig]) -> list[JointConfig]:
    """Validate and apply updated joint configs in-place so all drivers pick them up immediately."""
    expected_count = len(DEFAULT_JOINTS)
    if len(joints) != expected_count:
        raise ValueError(f"Expected {expected_count} joint configs, got {len(joints)}")

    by_id: dict[int, JointConfig] = {}
    for incoming in joints:
        if incoming.id in by_id:
            raise ValueError(f"Duplicate joint id: {incoming.id}")
        by_id[incoming.id] = incoming

    expected_ids = set(range(expected_count))
    if set(by_id.keys()) != expected_ids:
        raise ValueError(f"Joint ids must be exactly {sorted(expected_ids)}, got {sorted(by_id.keys())}")

    validated: list[tuple[float, float, float, bool]] = []
    for i in range(expected_count):
        incoming = by_id[i]
        min_a = round(float(incoming.min_angle), 1)
        max_a = round(float(incoming.max_angle), 1)
        home_a = round(float(incoming.home_angle), 1)
        if not (math.isfinite(min_a) and math.isfinite(max_a) and math.isfinite(home_a)):
            raise ValueError(f"Joint {incoming.name}: angles must be finite")
        if not (0.0 <= min_a <= 180.0 and 0.0 <= max_a <= 180.0 and 0.0 <= home_a <= 180.0):
            raise ValueError(f"Joint {incoming.name}: angles must be within [0, 180]")
        if min_a > max_a:
            raise ValueError(
                f"Joint {incoming.name}: min_angle ({min_a}) cannot exceed max_angle ({max_a})"
            )
        if not (min_a <= home_a <= max_a):
            raise ValueError(
                f"Joint {incoming.name}: home_angle ({home_a}) must be within [{min_a}, {max_a}]"
            )
        validated.append((min_a, max_a, home_a, bool(incoming.inverted)))

    for i, (min_a, max_a, home_a, inverted) in enumerate(validated):
        DEFAULT_JOINTS[i].min_angle = min_a
        DEFAULT_JOINTS[i].max_angle = max_a
        DEFAULT_JOINTS[i].home_angle = home_a
        DEFAULT_JOINTS[i].inverted = inverted
    return DEFAULT_JOINTS


class Settings(BaseSettings):
    app_name: str = "Robotic Arm Controller"
    default_driver: str = "mock"  # "mock" | "serial" | "pi_edge" | "pi_bluetooth"
    serial_baud: int = 115200
    default_speed_dps: float = 45.0
    min_speed_dps: float = 5.0
    max_speed_dps: float = 180.0
    telemetry_hz: float = 20.0
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    pi_edge_url: str | None = None

    model_config = {"env_prefix": "ARM_"}


settings = Settings()
