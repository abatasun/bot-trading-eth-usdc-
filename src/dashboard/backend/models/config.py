"""Bot configuration models."""

from pydantic import BaseModel, Field


class ParamMeta(BaseModel):
    """Metadata for a single bot configuration parameter."""

    name: str
    type: str  # "int", "float", "bool", "str"
    value: str | int | float | bool
    default: str | int | float | bool
    min: float | None = None
    max: float | None = None
    description: str = Field(max_length=500)


class ConfigUpdateResult(BaseModel):
    """Result of a bot configuration update operation."""

    bot_id: str
    updated_params: list[str]
    reload_confirmed: bool
    warning: str | None = None
