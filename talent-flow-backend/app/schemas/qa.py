from pydantic import BaseModel, Field, field_validator


class QaAskRequest(BaseModel):
    """问答入参；history / pending_intent 由前端回传，问答成功后落库会话。"""

    question: str = Field(..., min_length=1, max_length=2000, description="用户问题")
    session_id: str | None = Field(None, max_length=64, description="前端生成的会话 id，用于日志串联与会话持久化")
    history: list[dict] | None = Field(None, description="最近若干轮问答摘要，默认最多 3 轮")
    pending_intent: dict | None = Field(None, description="上一轮追问意图，原样回传")


class QaSessionItem(BaseModel):
    """会话历史列表项。"""

    session_id: str
    title: str
    message_count: int = 0
    last_message_at: str | None = None
    created_at: str | None = None


class QaMessageItem(BaseModel):
    """会话消息：assistant 附带完整结果字段以原样恢复卡片。"""

    id: int
    role: str
    content: str
    created_at: str | None = None
    category: str | None = None
    hit: bool | None = None
    answer: dict = {}
    job: dict | None = None
    pending_intent: dict | None = None


class QaSessionDetail(BaseModel):
    """会话详情：元数据 + 消息列表。"""

    session_id: str
    title: str
    message_count: int = 0
    messages: list[QaMessageItem] = []


class QaRenameRequest(BaseModel):
    """会话重命名入参。"""

    title: str = Field(..., min_length=1, max_length=128, description="新标题")

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("标题不能为空")
        return value
