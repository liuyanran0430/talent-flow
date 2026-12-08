"""登录与账号接口：账密登录签发 token、当前用户信息、修改密码。"""

import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from ..core.logging_config import get_audit_logger
from ..core.security import hash_password, verify_password
from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..schemas.auth import LoginRequest, PasswordChangeRequest, UserOut
from ..schemas.common import ApiResponse

router = APIRouter(prefix="/auth", tags=["auth"])
audit = get_audit_logger("auth")


def _user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


@router.post("/login", response_model=ApiResponse[dict], summary="登录：用户名 + 密码，返回 token 与用户信息")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username).first()
    # 用户不存在与密码错误返回同一文案，避免枚举用户名
    if user is None or not verify_password(payload.password, user.password_hash):
        audit.warning("登录失败 username=%s", payload.username)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    user.token = secrets.token_hex(32)
    user.token_created_at = datetime.now()
    db.commit()
    audit.info("登录成功 user_id=%s role=%s", user.id, user.role)
    return ApiResponse.ok(
        {
            "token": user.token,
            "user": _user_out(user).model_dump(),
        }
    )


@router.get("/me", response_model=ApiResponse[UserOut], summary="当前登录用户信息")
def me(user: User = Depends(get_current_user)):
    return ApiResponse.ok(_user_out(user))


@router.patch("/password", response_model=ApiResponse[None], summary="修改当前用户密码")
def change_password(
    payload: PasswordChangeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "旧密码不正确")
    user.password_hash = hash_password(payload.new_password)
    # 改密后作废旧 token，要求重新登录
    user.token = None
    user.token_created_at = None
    db.commit()
    audit.info("修改密码 user_id=%s", user.id)
    return ApiResponse.ok()
