"""Core data models shared across the pipelines."""

from datetime import datetime
from email.utils import parseaddr

from pydantic import BaseModel, Field, computed_field


class Email(BaseModel):
    id: str
    thread_id: str
    sender: str
    subject: str
    body_preview: str = ""
    list_unsubscribe: bool = False
    label_ids: list[str] = Field(default_factory=list)
    received_at: datetime | None = None  # when Gmail received it (UTC)

    @computed_field
    @property
    def sender_address(self) -> str:
        return parseaddr(self.sender)[1].lower()

    @computed_field
    @property
    def sender_domain(self) -> str:
        return self.sender_address.rpartition("@")[2]

    @computed_field
    @property
    def is_starred(self) -> bool:
        return "STARRED" in self.label_ids

    @computed_field
    @property
    def is_unread(self) -> bool:
        return "UNREAD" in self.label_ids

    @computed_field
    @property
    def is_sent(self) -> bool:
        return "SENT" in self.label_ids
