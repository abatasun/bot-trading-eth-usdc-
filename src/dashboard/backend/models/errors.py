"""Error response models."""

from typing import Literal

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Generic error response body."""

    error: str
    details: dict | None = None


class FileError(BaseModel):
    """Describes a file-related error (missing, permission, invalid JSON)."""

    path: str
    reason: Literal["not_found", "permission_denied", "invalid_json"]
