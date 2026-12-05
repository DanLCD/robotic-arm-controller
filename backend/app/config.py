from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings


class JointConfig(BaseModel):
    id: int
    name: str
    min_angle: float = Field(..., ge=0.0, le=180.0)
    max_angle: float = Field(..., ge=0.0, le=180.0)
    home_angle: float = Field(..., ge=0.0, le=180.0)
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
    if len(joints) != len(DEFAULT_JOINTS):
        raise ValueError(f"Expected {len(DEFAULT_JOINTS)} joint configs, got {len(joints)}")
    for i, incoming in enumerate(joints):
        DEFAULT_JOINTS[i].min_angle = round(incoming.min_angle, 1)
        DEFAULT_JOINTS[i].max_angle = round(incoming.max_angle, 1)
        DEFAULT_JOINTS[i].home_angle = round(incoming.home_angle, 1)
        DEFAULT_JOINTS[i].inverted = bool(incoming.inverted)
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
