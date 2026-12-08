"""鉴权依赖：解析 X-Auth-Token 得到当前用户；HR 校验；候选人数据归属校验。"""

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from .database import get_db
from .core.logging_config import set_user_id
from .models import Job, ResumeInfo, User
from .models.candidate import Candidate


async def get_current_user(
    x_auth_token: str | None = Header(default=None, alias="X-Auth-Token"),
    db: Session = Depends(get_db),
) -> User:
    """按登录令牌解析当前用户；缺失/无效一律 401。

    必须是 async：同步依赖会在线程池的上下文副本中执行，set_user_id 只改副本、
    路由处理器看不到，事件/审计/LLM 日志的 user_id 将永远是 "-"。
    async 依赖在事件循环主上下文执行，后续同步路由的线程池副本才能继承该值。
    （代价：此处 DB 查询短暂占用事件循环，本地内网场景可接受）
    """
    token = (x_auth_token or "").strip()
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录或登录已过期")
    user = db.query(User).filter(User.token == token).first()
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录或登录已过期")
    # 日志上下文带上操作人（users.id 数字主键，便于与业务表/事件日志关联；请求结束后由 main.py 中间件统一复位）
    set_user_id(str(user.id))
    return user


def require_hr(user: User = Depends(get_current_user)) -> User:
    """写操作与敏感操作仅限 HR。"""
    if user.role != "hr":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅 HR 可执行此操作")
    return user


def candidate_department_id(db: Session, candidate_id: int) -> int | None:
    """候选人所属部门：candidate → resume.job_id → job.department_id；无职位返回 None。"""
    resume = db.query(ResumeInfo).filter(ResumeInfo.candidate_id == candidate_id).first()
    if resume is None or resume.job_id is None:
        return None
    job = db.get(Job, resume.job_id)
    return job.department_id if job else None


def ensure_candidate_visible(db: Session, user: User, candidate_id: int) -> None:
    """面试官只能访问本部门候选人；不属本部门（或无职位归属）一律 404，不暴露存在性。"""
    if user.role != "interviewer":
        return
    if candidate_department_id(db, candidate_id) != user.department_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
