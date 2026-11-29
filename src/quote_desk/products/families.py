"""Product families: which options a customer can ask for, per family.

Each family is a Pydantic model of its configuration, so a request with an impossible
option (a 7 kVA transformer, a "NEMA 9" enclosure) fails validation instead of being
priced. More families are added in Step 4; the registry `FAMILIES` is what the rest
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


FAMILIES: dict[str, type[BaseModel]] = {
    "transformer": TransformerConfig,
    "enclosure": EnclosureConfig,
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
