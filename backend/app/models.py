from typing import Annotated, Literal
from pydantic import BaseModel, Field

FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]

ArmState = Literal["DISCONNECTED", "READY", "MOVING", "ESTOPPED"]
DriverType = Literal["mock", "serial", "pi_edge", "pi_bluetooth", "mega_pi_wifi", "mega_pi_bt"]


class ArmTelemetry(BaseModel):
    type: Literal["telemetry"] = "telemetry"
    angles: list[float]
    targets: list[float]
    speed_dps: float
    state: ArmState
    driver: DriverType
    port: str | None = None
    camera_available: bool = False
    aux_connected: bool | None = None
    timestamp: float


class StatusMessage(BaseModel):
    type: Literal["status", "error"]
    message: str
    driver: DriverType | None = None


class SerialPortInfo(BaseModel):
    device: str
    description: str
    hwid: str


class SetJointsCommand(BaseModel):
    type: Literal["set_joints"]
    angles: list[FiniteFloat] = Field(..., min_length=6, max_length=6)
    speed_dps: float = Field(default=45.0, gt=0.0, le=360.0, allow_inf_nan=False)


class HomeCommand(BaseModel):
    type: Literal["home"]


class EstopCommand(BaseModel):
    type: Literal["estop"]


class ResetCommand(BaseModel):
    type: Literal["reset"]


class SwitchDriverCommand(BaseModel):
    type: Literal["switch_driver"]
    driver: DriverType
    port: str | None = None
    pi_url: str | None = None
    pi_port: str | None = None
