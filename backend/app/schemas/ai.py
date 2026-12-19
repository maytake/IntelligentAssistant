from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]


class StreamRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    conversation_id: int | None = Field(default=None, gt=0)
    request_id: UUID
    message: str = Field(min_length=1, max_length=6000)


class RenameRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
