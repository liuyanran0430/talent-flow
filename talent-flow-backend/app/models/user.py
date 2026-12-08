from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class User(Base):
    """系统用户：HR / 面试官两类角色，账密登录，token 为登录凭证。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True, comment="登录用户名"
    )
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False, comment="密码哈希（bcrypt）")
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="姓名，页面展示用")
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="hr / interviewer")
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, comment="所属部门，面试官必填"
    )
    token: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True, index=True, comment="登录令牌，重新登录覆盖，登出作废"
    )
    token_created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="令牌签发时间")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
