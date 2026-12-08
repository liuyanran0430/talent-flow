import json
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class QaSession(Base):
    """招聘知识问答会话：仅元数据，消息正文在 qa_messages，MySQL 为唯一事实源。"""

    __tablename__ = "qa_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True, comment="前端生成的会话 id"
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True, comment="归属用户 users.id；历史数据由启动迁移归属 hr_admin"
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False, comment="会话标题，默认取首问前 20 字")
    message_count: Mapped[int] = mapped_column(Integer, default=0, comment="消息条数（含问答双方）")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="最近一条消息时间")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="软删除时间，NULL 表示未删除")


class QaMessage(Base):
    """招聘知识问答消息：一问一答各存一条，assistant 存完整结果 JSON 以便原样恢复。"""

    __tablename__ = "qa_messages"
    __table_args__ = (Index("ix_qa_messages_session_created", "session_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="所属会话 id")
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="user/assistant")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="用户问题或回答正文")
    payload: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="assistant 完整任务结果 JSON（category/hit/answer/job/pending_intent）"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    def payload_dict(self) -> dict:
        try:
            data = json.loads(self.payload) if self.payload else None
        except ValueError:
            data = None
        return data if isinstance(data, dict) else {}
