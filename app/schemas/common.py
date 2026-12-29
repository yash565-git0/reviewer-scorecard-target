"""Shared schema primitives and validators."""

from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


def build_page_meta(
    *,
    total: int,
    limit: int,
    offset: int,
    item_count: int,
) -> dict[str, int | bool | None]:
    """Compute pagination cursor metadata without altering the serialized Page fields."""
    if total < 0 or limit < 0 or offset < 0 or item_count < 0:
        raise ValueError("Pagination values must be non-negative")
    has_more = (offset + item_count) < total
    next_offset = (offset + item_count) if has_more and item_count > 0 else None
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_offset,
    }


class Page(BaseModel, Generic[T]):
    """Generic paginated list envelope."""

    items: list[T]
    total: int
    limit: int
    offset: int

    @property
    def has_more(self) -> bool:
        """Return True when additional items remain after the current page."""
        return (self.offset + len(self.items)) < self.total

    @property
    def next_offset(self) -> int | None:
        """Return the offset for the next page, or None when exhausted."""
        if not self.has_more or not self.items:
            return None
        return self.offset + len(self.items)
