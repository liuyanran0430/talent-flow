"""招聘知识问答会话持久化：问答落库、列表、详情、重命名、软删除。

会话在首问成功后自动创建（避免空会话垃圾）；删除为软删除，
历史消息与追问上下文事实源在 MySQL。
"""

import json
from datetime import datetime

from sqlalchemy.orm import Session

from ..models.qa_session import QaMessage, QaSession

TITLE_MAX_CHARS = 20


def _session_by_id(db: Session, session_id: str) -> QaSession | None:
    return (
        db.query(QaSession)
        .filter(QaSession.session_id == session_id, QaSession.deleted_at.is_(None))
        .first()
    )


def record_exchange(db: Session, session_id: str | None, question: str, result: dict) -> None:
    """问答后台任务完成后落库：一问一答两条消息，会话元数据同步更新。

    落库失败仅记录日志不影响问答返回（由调用方捕获）。
    """
    sid = (session_id or "").strip()
    text = (question or "").strip()
    if not sid or not text:
        return
    now = datetime.now()
    session = _session_by_id(db, sid)
    if session is None:
        session = QaSession(
            session_id=sid,
            title=text[:TITLE_MAX_CHARS],
            message_count=0,
            last_message_at=now,
        )
        db.add(session)
    db.add(QaMessage(session_id=sid, role="user", content=text, created_at=now))
    payload = {
        key: result.get(key)
        for key in ("category", "hit", "answer", "job", "pending_intent")
    }
    answer_text = str((result.get("answer") or {}).get("answer") or "")
    db.add(
        QaMessage(
            session_id=sid,
            role="assistant",
            content=answer_text,
            payload=json.dumps(payload, ensure_ascii=False, default=str),
            created_at=now,
        )
    )
    session.message_count = (
        db.query(QaMessage).filter(QaMessage.session_id == sid).count() + 2
    )
    session.last_message_at = now
    db.commit()


def list_sessions(db: Session, keyword: str | None = None, limit: int = 100) -> list[dict]:
    """会话列表：软删除过滤、标题关键词过滤、按最近消息倒序。"""
    query = db.query(QaSession).filter(QaSession.deleted_at.is_(None))
    keyword = (keyword or "").strip()
    if keyword:
        query = query.filter(QaSession.title.like(f"%{keyword}%"))
    rows = query.order_by(QaSession.last_message_at.desc(), QaSession.id.desc()).limit(limit).all()
    return [
        {
            "session_id": row.session_id,
            "title": row.title,
            "message_count": row.message_count,
            "last_message_at": row.last_message_at.isoformat() if row.last_message_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def get_session_detail(db: Session, session_id: str) -> dict | None:
    """会话详情：元数据 + 消息列表（assistant 返回完整 payload 以便前端原样恢复）。"""
    session = _session_by_id(db, session_id)
    if session is None:
        return None
    messages = (
        db.query(QaMessage)
        .filter(QaMessage.session_id == session_id)
        .order_by(QaMessage.created_at.asc(), QaMessage.id.asc())
        .all()
    )
    items = []
    for msg in messages:
        item = {
            "id": msg.id,
            "role": msg.role,
            "content": msg.content,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        }
        if msg.role == "assistant":
            payload = msg.payload_dict()
            item.update(
                {
                    "category": payload.get("category"),
                    "hit": payload.get("hit"),
                    "answer": payload.get("answer") or {},
                    "job": payload.get("job"),
                    "pending_intent": payload.get("pending_intent"),
                }
            )
        items.append(item)
    return {
        "session_id": session.session_id,
        "title": session.title,
        "message_count": session.message_count,
        "messages": items,
    }


def rename_session(db: Session, session_id: str, title: str) -> dict | None:
    """重命名会话；会话不存在或已删除返回 None。"""
    session = _session_by_id(db, session_id)
    if session is None:
        return None
    clean = (title or "").strip()
    if clean:
        session.title = clean[:128]
    db.commit()
    return {
        "session_id": session.session_id,
        "title": session.title,
    }


def delete_session(db: Session, session_id: str) -> bool:
    """软删除会话；消息保留不清理。返回是否存在并删除成功。"""
    session = _session_by_id(db, session_id)
    if session is None:
        return False
    session.deleted_at = datetime.now()
    db.commit()
    return True
