from datetime import datetime

from sqlalchemy import ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Conversation(Base):
    __tablename__ = "ai_conversation"
    __table_args__ = (Index("ix_chat_recent", "user_id", "is_deleted", "last_message_time", "id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    last_message_time: Mapped[datetime]
    is_deleted: Mapped[bool] = mapped_column(default=False)


class Message(Base):
    __tablename__ = "ai_message"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id", "role"),
        Index("ix_chat_history", "conversation_id", "id"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    conversation_id: Mapped[int] = mapped_column(ForeignKey("ai_conversation.id"))
    request_id: Mapped[str] = mapped_column(String(36))
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(), "mysql"))
    status: Mapped[str] = mapped_column(String(16))
    tool_steps: Mapped[list] = mapped_column(JSON, default=list)


class PendingAction(Base):
    __tablename__ = "ai_pending_action"

    message_id: Mapped[int] = mapped_column(ForeignKey("ai_message.id"), unique=True)
    params: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    expire_time: Mapped[datetime]
    result_id: Mapped[int | None] = mapped_column(ForeignKey("reservations.id"))
