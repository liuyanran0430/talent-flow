"""招聘知识问答接口：SSE 流式输出（POST /qa/ask/stream）+ 兼容保留的异步任务方式（POST /qa/ask）。"""

import json
import queue
import threading
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..core.logging_config import (
    get_audit_logger,
    get_logger,
    reset_request_id,
    reset_session_id,
    set_request_id,
    set_session_id,
)
from ..database import SessionLocal, get_db
from ..deps import get_current_user
from ..llm import circuit_breaker as llm_breaker
from ..models.user import User
from ..schemas.common import ApiResponse
from ..schemas.qa import (
    QaAskRequest,
    QaRenameRequest,
    QaSessionDetail,
    QaSessionItem,
)
from ..services.async_tasks import create_task, execute_task
from ..services.qa_service import answer_question, stream_answer_events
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


@router.post(
    "/ask/stream",
    summary="招聘知识问答提问（SSE 流式输出：meta → delta* → final，媒体类型 text/event-stream）",
)
def ask_stream(payload: QaAskRequest, user: User = Depends(get_current_user)):
    # 熔断期（402 余额耗尽触发的全局冷却）拒绝新提问，与异步任务入队口径一致
    blocked = llm_breaker.check()
    if blocked:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, blocked)
    request_id = uuid.uuid4().hex
    logger.info(
        "知识问答流式请求 request_id=%s session_id=%s owner=user-%s question=%s",
        request_id, payload.session_id, user.id, payload.question[:60],
    )
    audit.info(
        "知识问答触发（流式） request_id=%s session_id=%s owner=user-%s pending=%s",
        request_id, payload.session_id, user.id, bool(payload.pending_intent),
    )
    return StreamingResponse(
        _sse_events(payload, user.id, request_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _sse_events(payload: QaAskRequest, user_id: int, request_id: str):
    """SSE 响应体生成器：管道线程执行问答全流程，本生成器从队列取事件转 SSE 帧。

    管道跑在独立线程：contextvar（request_id/session_id/LLM 埋点）与现有后台任务
    一样在该线程内绑定生效，且不受生成器逐 chunk 换线程执行的影响。前端中途断开
    时管道线程会自然跑完（落库不中断），队列为无界不会阻塞。
    """
    events: queue.Queue = queue.Queue()

    def worker():
        db = SessionLocal()
        request_token = set_request_id(request_id)
        session_token = set_session_id(payload.session_id)
        final_result = None
        try:
            for event, data in stream_answer_events(
                db,
                payload.question,
                session_id=payload.session_id,
                history=payload.history,
                pending_intent=payload.pending_intent,
            ):
                if event == "final":
                    final_result = data
                events.put((event, data))
        except Exception as e:
            logger.exception("知识问答流式异常 request_id=%s：%s", request_id, e)
            events.put(("error", {"message": "问答服务异常，请稍后重试"}))
        finally:
            if final_result is not None:
                result = dict(final_result)
                result["session_id"] = payload.session_id
                result["request_id"] = request_id
                try:
                    qa_session_service.record_exchange(
                        db, payload.session_id, payload.question, result, user_id=user_id
                    )
                except Exception as e:  # 落库失败不影响问答返回
                    logger.warning("问答会话落库失败 session_id=%s：%s", payload.session_id, e)
                    db.rollback()
                audit.info(
                    "知识问答完成 request_id=%s category=%s hit=%s answerable=%s latency_ms=%s",
                    request_id,
                    final_result.get("category"),
                    final_result.get("hit"),
                    (final_result.get("answer") or {}).get("answerable"),
                    final_result.get("latency_ms"),
                )
            reset_session_id(session_token)
            reset_request_id(request_token)
            db.close()
            events.put(None)

    threading.Thread(target=worker, daemon=True, name=f"qa-stream-{request_id[:8]}").start()

    def gen():
        yield (
            "event: meta\n"
            f"data: {json.dumps({'request_id': request_id, 'session_id': payload.session_id}, ensure_ascii=False)}\n\n"
        )
        while True:
            item = events.get()
            if item is None:
                break
            event, data = item
            yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return gen()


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
