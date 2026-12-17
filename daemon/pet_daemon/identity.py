from pydantic import BaseModel, ConfigDict, Field

from .domain import SessionSource


class SessionBinding(BaseModel):
    model_config = ConfigDict(frozen=True)
    session_id: str = Field(min_length=1, max_length=256)
    instance_id: str = Field(min_length=1, max_length=256)


class WorkAssignment(BaseModel):
    model_config = ConfigDict(frozen=True)
    work_id: str | None = None
    ticket: str | None = None
    pr: str | None = None
    branch: str | None = None


class SessionIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)
    source: SessionSource
    native_id: str

    def __lt__(self, other: SessionIdentity) -> bool:
        return (self.source, self.native_id) < (other.source, other.native_id)


def session_data(identity: SessionIdentity) -> dict[str, object]:
    return identity.model_dump(mode="json")
