"""Product families: which options a customer can ask for, per family.

Each family is a Pydantic model of its configuration, so a request with an impossible
option (a 7 kVA transformer, a "NEMA 9" enclosure) fails validation instead of being
priced. Five families since Step 4c (SPEC 1.2); the registry `FAMILIES` is what the rest
of the code uses.
"""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TransformerConfig(BaseModel):
    """A dry-type transformer, configured from a menu (configure-to-order)."""

    model_config = ConfigDict(extra="forbid")

    kva: float | None = Field(default=None, ge=15, le=1000, description="power rating in kVA")
    primary_v: Literal[480, 600, 4160] | None = None
    secondary_v: Literal["208/120", "480/277", "600/347"] | None = None
    phase: Literal[1, 3] | None = None
    winding: Literal["copper", "aluminum"] | None = None
    k_factor: Literal[1, 4, 13] | None = None
    enclosure: Literal["NEMA 1", "NEMA 3R"] | None = None
    efficiency: Literal["DOE 2016", "premium"] | None = None


NUMBER = r"(\d+(?:\.\d+)?)"
SIZE_PATTERN = re.compile(
    rf"^\s*{NUMBER}\s*[xX×]\s*{NUMBER}\s*[xX×]\s*{NUMBER}\s*(?:in|po|\"|inches|pouces)?\s*$"
)


class EnclosureConfig(BaseModel):
    """A steel electrical enclosure."""

    model_config = ConfigDict(extra="forbid")

    size: str | None = Field(default=None, description="e.g. '24x20x8' (inches)")
    gauge: Literal[12, 14, 16] | None = None
    finish: Literal["powder white", "powder gray", "galvanized"] | None = None
    nema_rating: Literal["NEMA 1", "NEMA 3R", "NEMA 4", "NEMA 12"] | None = None

    @field_validator("size")
    @classmethod
    def plain_size(cls, value: str | None) -> str | None:
        """Normalize '16 x 12 x 6 in' / '16X12X6 po' to '16x12x6' (inches), in code."""
        if value is None:
            return None
        match = SIZE_PATTERN.match(value)  # strict: three numbers, x between, a unit at most
        if not match:
            raise ValueError(f"size must be three dimensions like 24x20x8, got {value!r}")
        dims = match.groups()
        if any(float(d) <= 0 for d in dims):
            raise ValueError(f"size dimensions must be positive, got {value!r}")
        return "x".join(f"{float(d):g}" for d in dims)


class PanelboardConfig(BaseModel):
    """A lighting or power panelboard (North plant, configure-to-order)."""

    model_config = ConfigDict(extra="forbid")

    amps: Literal[100, 125, 225, 400, 600, 800] | None = Field(
        default=None, description="main bus rating in amps"
    )
    voltage: Literal["120/240", "208Y/120", "480Y/277", "600Y/347"] | None = None
    phase: Literal[1, 3] | None = None
    circuits: Literal[18, 24, 30, 42, 54, 66, 84] | None = None
    main_device: Literal["main breaker", "main lugs"] | None = None
    bus_material: Literal["copper", "aluminum"] | None = None
    mounting: Literal["surface", "flush"] | None = None


class SwitchboardConfig(BaseModel):
    """A distribution switchboard (Québec plant)."""

    model_config = ConfigDict(extra="forbid")

    sb_amps: Literal[800, 1200, 1600, 2000, 2500, 3000, 4000] | None = Field(
        default=None, description="main bus rating in amps"
    )
    sections: int | None = Field(default=None, ge=1, le=6, description="vertical sections")
    bus_material: Literal["copper", "aluminum"] | None = None
    sb_main: Literal["main breaker", "main switch", "main lugs"] | None = None
    metering: Literal["none", "utility", "digital"] | None = None
    kaic: Literal[42, 65, 100] | None = Field(default=None, description="short-circuit kA")


class ControlPanelConfig(BaseModel):
    """An industrial control panel built to UL/CSA 508A (Québec plant, engineered)."""

    model_config = ConfigDict(extra="forbid")

    io_points: Literal[16, 32, 64, 128, 256] | None = Field(
        default=None, description="PLC input/output points"
    )
    plc_size: Literal["micro", "compact", "modular"] | None = None
    starters: int | None = Field(default=None, ge=0, le=12, description="motor starters")
    drives: int | None = Field(default=None, ge=0, le=6, description="variable-speed drives")
    hmi: Literal["none", "7 in", "15 in"] | None = None
    panel_nema: Literal["NEMA 12", "NEMA 4X"] | None = None


FAMILIES: dict[str, type[BaseModel]] = {
    "transformer": TransformerConfig,
    "enclosure": EnclosureConfig,
    "panelboard": PanelboardConfig,
    "switchboard": SwitchboardConfig,
    "control_panel": ControlPanelConfig,
}


def catalog_config(family: str, row: dict[str, Any]) -> dict[str, Any]:
    """A catalog row's options as a valid config: blanks dropped, whole floats as ints
    (pandas stores 480 as 480.0 once a column has a blank)."""
    config = {}
    for name in FAMILIES[family].model_fields:
        value = row.get(name)
        if value is None or value != value:  # None or NaN
            continue
        if isinstance(value, float) and value.is_integer() and name != "kva":
            value = int(value)
        config[name] = value
    return FAMILIES[family].model_validate(config).model_dump()


def missing_options(family: str, config: BaseModel) -> list[str]:
    """Options the customer did not state (left empty), so the reply can ask for them."""
    return [name for name, value in config.model_dump().items() if value is None]
