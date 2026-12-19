import re
from typing import Annotated

from fastapi import Query
from pydantic import AfterValidator, BaseModel, ConfigDict

from app.core.responses import MAX_PAGE_SIZE

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email(value: str) -> str:
    value = value.strip()
    if len(value) > 255 or not _EMAIL_RE.match(value):
        raise ValueError("must be a valid email address")
    return value


# Plain check instead of EmailStr: email-validator rejects special-use domains such as `.local`,
# which the local seed users use.
Email = Annotated[str, AfterValidator(_email)]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page:
    """Query params for list endpoints. `page_size` is silently capped at 100."""

    def __init__(self, page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1)] = 20):
        self.page = page
        self.page_size = min(page_size, MAX_PAGE_SIZE)
