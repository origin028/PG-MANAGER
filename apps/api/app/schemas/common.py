from datetime import datetime, timezone
from typing import Annotated, Any, Generic, List, Optional, TypeVar
from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")

# An amount of money that fits the Numeric(10, 2) columns. Never negative, infinite or NaN.
Rupees = Annotated[float, Field(ge=0, le=99_999_999.99, allow_inf_nan=False)]


def sent_changes(payload: BaseModel, model: Any) -> dict:
    """The fields the caller sent. A null for a column that must have a value means "leave it as it is"."""
    columns = model.__table__.columns
    return {
        name: value for name, value in payload.model_dump(exclude_unset=True).items()
        if value is not None or name not in columns or columns[name].nullable
    }


class APIResponse(BaseModel, Generic[T]):
    success: bool = True
    message: str = "Operation completed successfully."
    data: Optional[T] = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(from_attributes=True)


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Optional[Any] = None


class ErrorResponse(BaseModel):
    success: bool = False
    error: ErrorDetail
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PaginatedData(BaseModel, Generic[T]):
    items: List[T]
    total: int
    page: int
    page_size: int
    total_pages: int
    next_cursor: Optional[str] = None  # cursor-paged lists: pass it back as `after` for the next page

    model_config = ConfigDict(from_attributes=True)
