"""招聘知识问答接口：异步任务 + 前端轮询 GET /tasks/{request_id}。"""

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from ..core.logging_config import (
    get_audit_logger,
    get_logger,
    reset_session_id,
    set_request_id,
    set_session_id,
)
from ..database import SessionLocal, get_db
from ..deps import get_current_user
from ..models.user import User
from ..schemas.common import ApiResponse
from ..schemas.qa import (
    QaAskRequest,
    QaRenameRequest,
    QaSessionDetail,
    QaSessionItem,
)
from ..services.async_tasks import create_task, execute_task
from ..services.qa_service import answer_question
from ..services import qa_session_service

router = APIRouter(prefix="/qa", tags=["qa"], dependencies=[Depends(get_current_user)])

logger = get_logger("qa")
audit = get_audit_logger("qa")


@router.post(
    "/ask",
    response_model=ApiResponse[dict],
    summary="招聘知识问答提问（异步任务，凭 request_id 轮询结果）",
)
def ask(
    payload: QaAskRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    request_id = create_task(db, "qa_answer")
    # 触发接口属于 LLM 相关接口，本次请求日志绑定 request_id
    set_request_id(request_id)
    logger.info(
        "知识问答任务已入队 request_id=%s session_id=%s owner=user-%s question=%s",
        request_id, payload.session_id, user.id, payload.question[:60],
    )
    audit.info(
        "知识问答触发 request_id=%s session_id=%s owner=user-%s pending=%s",
        request_id, payload.session_id, user.id, bool(payload.pending_intent),
    )
    background_tasks.add_task(
        execute_task,
        request_id,
        lambda: _run_qa_task(payload, request_id, user.id),
    )
    return ApiResponse.ok({"request_id": request_id})


def _run_qa_task(payload: QaAskRequest, request_id: str, user_id: int) -> dict:
    """后台任务：执行分类、检索、生成与校验，返回任务结果结构；成功后落库会话（归属提问用户）。"""
    db = SessionLocal()
    session_token = set_session_id(payload.session_id)
    try:
        result = answer_question(
            db,
            payload.question,
            session_id=payload.session_id,
            history=payload.history,
            pending_intent=payload.pending_intent,
        )
        result["session_id"] = payload.session_id
        result["request_id"] = request_id
        try:
            qa_session_service.record_exchange(db, payload.session_id, payload.question, result, user_id=user_id)
        except Exception as e:  # 落库失败不影响问答返回
            logger.warning("问答会话落库失败 session_id=%s：%s", payload.session_id, e)
            db.rollback()
        audit.info(
            "知识问答完成 request_id=%s category=%s hit=%s answerable=%s latency_ms=%s",
            request_id,
            result.get("category"),
            result.get("hit"),
            (result.get("answer") or {}).get("answerable"),
            result.get("latency_ms"),
        )
        return result
    finally:
        reset_session_id(session_token)
        db.close()


@router.get(
    "/sessions",
    response_model=ApiResponse[list[QaSessionItem]],
    summary="会话历史列表（keyword 按标题过滤，软删除过滤）",
)
def list_sessions(
    keyword: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    return ApiResponse.ok(qa_session_service.list_sessions(db, keyword, user_id=user.id))


@router.get(
    "/sessions/{session_id}",
    response_model=ApiResponse[QaSessionDetail],
    summary="会话详情（含消息列表，assistant 消息含完整结果字段）",
)
def session_detail(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    detail = qa_session_service.get_session_detail(db, session_id, user_id=user.id)
    if detail is None:
        return ApiResponse.fail("会话不存在或已删除", code=404)
    return ApiResponse.ok(detail)


@router.patch(
    "/sessions/{session_id}",
    response_model=ApiResponse[QaSessionItem],
    summary="重命名会话",
)
def rename_session(
    session_id: str, payload: QaRenameRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    renamed = qa_session_service.rename_session(db, session_id, payload.title, user_id=user.id)
    if renamed is None:
        return ApiResponse.fail("会话不存在或已删除", code=404)
    return ApiResponse.ok(renamed)


@router.delete(
    "/sessions/{session_id}",
    response_model=ApiResponse[None],
    summary="删除会话（软删除，消息保留）",
)
def delete_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not qa_session_service.delete_session(db, session_id, user_id=user.id):
        return ApiResponse.fail("会话不存在或已删除", code=404)
    return ApiResponse.ok()
