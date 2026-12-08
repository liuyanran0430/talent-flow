from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..core.logging_config import (
    get_audit_logger,
    get_request_id,
    get_session_id,
    get_user_id,
    write_structured_event,
)
from ..deps import ensure_candidate_visible, get_current_user, require_hr
from ..models import Candidate, Department, Job, Match, User
from ..schemas.candidate import CandidateCreate, CandidateOut, CandidateUpdate
from ..schemas.common import ApiResponse, PageResponse
from ..services.candidate_service import CandidateNotFoundError, CandidateService

router = APIRouter(prefix="/candidates", tags=["candidates"])
audit = get_audit_logger("candidate")

# 采纳事件中参与 form_diff 的基础字段（信息正文 info 不入日志，避免大文本）
_DIFF_FIELDS = ("name", "phone", "email", "experience", "job_id")
_MASK_FIELDS = {"phone", "email"}


def _mask_value(field: str, value):
    """PII 打码：手机号保留前 3 后 4，邮箱保留首字符与域名。"""
    if value is None or field not in _MASK_FIELDS:
        return value
    text = str(value)
    if field == "phone":
        return f"{text[:3]}****{text[-4:]}" if len(text) >= 7 else "****"
    local, _, domain = text.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def _emit_adopt_event(
    db: Session,
    *,
    action: str,
    candidate_id: int,
    candidate_name: str | None,
    job_id: int | None,
    form_diff: dict,
    fit_changes: list,
    has_review_note: bool,
    result: str,
    error: str | None = None,
) -> None:
    """写入候选人确认采纳结构化事件（events-YYYY-MM-DD.log，JSON 单行）。"""
    job = db.get(Job, job_id) if job_id else None
    department = db.get(Department, job.department_id) if job and job.department_id else None
    scores = [m.score for m in db.query(Match).filter(Match.candidate_id == candidate_id) if m.score is not None]
    event = {
        "event": "candidate_adopt",
        "ts": datetime.now().isoformat(timespec="milliseconds"),
        "request_id": get_request_id(),
        "session_id": get_session_id(),
        "user_id": get_user_id(),
        "data": {
            "action": action,
            "candidate_id": candidate_id,
            "candidate_name": candidate_name,
            "job_id": job_id,
            "job_title": job.name if job else None,
            "department_id": job.department_id if job else None,
            "department_name": department.name if department else None,
            "match_score": max(scores) if scores else None,
            "form_diff": form_diff,
            "fit_diff": fit_changes,
            "has_review_note": has_review_note,
            "result": result,
            "error": error,
        },
    }
    write_structured_event(event)


@router.get("", response_model=ApiResponse[PageResponse[CandidateOut]], summary="候选人分页列表")
def list_candidates(
    search: str | None = Query(None, description="按姓名模糊搜索"),
    candidate_status: str | None = Query(None, alias="status"),
    job_id: int | None = Query(None, description="按意向职位筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=1000),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 面试官只能看到本部门职位的候选人
    department_id = user.department_id if user.role == "interviewer" else None
    items, total = CandidateService(db).list_candidates(
        search=search,
        status=candidate_status,
        job_id=job_id,
        department_id=department_id,
        page=page,
        page_size=page_size,
    )
    return ApiResponse.ok(PageResponse(total=total, page=page, page_size=page_size, items=items))


@router.get("/{candidate_id}", response_model=ApiResponse[CandidateOut], summary="候选人详情")
def get_candidate(
    candidate_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_candidate_visible(db, user, candidate_id)
    try:
        item = CandidateService(db).get_candidate(candidate_id)
    except CandidateNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return ApiResponse.ok(item)


@router.post(
    "",
    response_model=ApiResponse[CandidateOut],
    status_code=status.HTTP_201_CREATED,
    summary="新建候选人",
    dependencies=[Depends(require_hr)],
)
def create_candidate(payload: CandidateCreate, db: Session = Depends(get_db)):
    c = CandidateService(db).create_candidate(payload)
    audit.info(
        "候选人创建 id=%s job_id=%s name=%s status=%s",
        c.id, c.resume.job_id if c.resume else None, c.name, c.status,
    )
    return ApiResponse.ok(CandidateOut.model_validate(c))


@router.put(
    "/{candidate_id}",
    response_model=ApiResponse[CandidateOut],
    summary="更新候选人",
    dependencies=[Depends(require_hr)],
)
def update_candidate(candidate_id: int, payload: CandidateUpdate, db: Session = Depends(get_db)):
    changes = payload.model_dump(exclude_unset=True)
    action = changes.get("action")
    # 快照更新前的关键字段，用于采纳事件的 form_diff
    before = db.get(Candidate, candidate_id)
    if before is None:
        audit.warning("候选人更新失败：不存在 id=%s", candidate_id)
        if action:
            _emit_adopt_event(
                db,
                action=action,
                candidate_id=candidate_id,
                candidate_name=None,
                job_id=None,
                form_diff={},
                fit_changes=[],
                has_review_note=bool(changes.get("has_review_note")),
                result="failed",
                error="candidate not found",
            )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    before_values = {
        "name": before.name,
        "phone": before.phone,
        "email": before.email,
        "experience": before.resume.experience if before.resume else None,
        "job_id": before.resume.job_id if before.resume else None,
    }
    try:
        c = CandidateService(db).update_candidate(candidate_id, payload)
    except CandidateNotFoundError:
        audit.warning("候选人更新失败：不存在 id=%s", candidate_id)
        if action:
            _emit_adopt_event(
                db,
                action=action,
                candidate_id=candidate_id,
                candidate_name=before_values["name"],
                job_id=before_values["job_id"],
                form_diff={},
                fit_changes=[],
                has_review_note=bool(changes.get("has_review_note")),
                result="failed",
                error="candidate not found",
            )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")

    changed = list(k for k in changes if k not in ("action", "has_review_note", "fit_changes"))
    audit.info(
        "候选人更新 id=%s job_id=%s fields=%s status=%s",
        candidate_id, c.resume.job_id if c.resume else None, changed, c.status,
    )

    if not action:
        return ApiResponse.ok(CandidateOut.model_validate(c))

    # 组装采纳事件：form_diff 仅记录变化字段，PII 打码
    form_diff = {}
    for field in _DIFF_FIELDS:
        if field in changes and changes[field] != before_values[field]:
            form_diff[field] = {
                "before": _mask_value(field, before_values[field]),
                "after": _mask_value(field, changes[field]),
            }
    _emit_adopt_event(
        db,
        action=action,
        candidate_id=candidate_id,
        candidate_name=c.name,
        job_id=c.resume.job_id if c.resume else None,
        form_diff=form_diff,
        fit_changes=changes.get("fit_changes") or [],
        has_review_note=bool(changes.get("has_review_note")),
        result="success",
    )
    return ApiResponse.ok(CandidateOut.model_validate(c))


@router.delete(
    "/{candidate_id}",
    response_model=ApiResponse[None],
    summary="删除候选人",
    dependencies=[Depends(require_hr)],
)
def delete_candidate(candidate_id: int, db: Session = Depends(get_db)):
    try:
        CandidateService(db).delete_candidate(candidate_id)
    except CandidateNotFoundError:
        audit.warning("候选人删除失败：不存在 id=%s", candidate_id)
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    audit.info("候选人删除 id=%s", candidate_id)
    return ApiResponse.ok(None, message="deleted")
