"""LLM 熔断与错误码差异化处理单测（对照错误码处理表）。

- 401/403（auth_error）：不重试、不熔断，快速失败 + 告警
- 402（quota_error）：不重试、触发全局熔断，冷却期内 create_task 拒绝入队
"""

import httpx
import openai
import pytest
from fastapi import HTTPException

from app.llm.callback import _classify_error
from app.llm.circuit_breaker import check, reset_for_test, trip
from app.llm.client import llm_user_hint
from app.services.async_tasks import create_task


def _status_error(status_code: int) -> openai.APIStatusError:
    """构造带状态码的 openai APIStatusError（402 无专用异常类，用基类模拟）。"""
    request = httpx.Request("POST", "http://test")
    response = httpx.Response(status_code, request=request)
    return openai.APIStatusError("error", response=response, body=None)


@pytest.fixture(autouse=True)
def _clean_breaker():
    reset_for_test()
    yield
    reset_for_test()


# ---------- 错误分类 ----------

def test_classify_auth_errors():
    request = httpx.Request("POST", "http://test")
    resp = httpx.Response(401, request=request)
    assert _classify_error(openai.AuthenticationError("bad key", response=resp, body=None)) == "auth_error"
    resp403 = httpx.Response(403, request=request)
    assert _classify_error(openai.PermissionDeniedError("denied", response=resp403, body=None)) == "auth_error"


def test_classify_quota_error():
    assert _classify_error(_status_error(402)) == "quota_error"


def test_classify_other_errors_unchanged():
    assert _classify_error(RuntimeError("boom")) == "unknown"
    # 真实 5xx 由 SDK 抛 InternalServerError 子类
    request = httpx.Request("POST", "http://test")
    server_err = openai.InternalServerError("boom", response=httpx.Response(500, request=request), body=None)
    assert _classify_error(server_err) == "server_error"


# ---------- 熔断器 ----------

def test_trip_blocks_until_cooldown_expires():
    assert check() is None  # 初始可用
    assert trip("余额不足", cooldown_seconds=60) is True
    msg = check()
    assert msg is not None and "余额不足" in msg and "自动恢复" in msg
    # 熔断期内重复触发不刷新恢复点
    assert trip("余额不足", cooldown_seconds=999) is False


def test_recover_after_cooldown():
    assert trip("余额不足", cooldown_seconds=0) is True
    # cooldown=0 → 立即到期，check 返回 None 并记录一次恢复
    assert check() is None
    assert check() is None  # 恢复事件只记录一次，后续返回 None 且不再变化


# ---------- 用户提示 ----------

def test_llm_user_hint():
    request = httpx.Request("POST", "http://test")
    auth_err = openai.AuthenticationError("bad key", response=httpx.Response(401, request=request), body=None)
    assert "管理员" in llm_user_hint(auth_err)
    assert "余额不足" in llm_user_hint(_status_error(402))
    assert llm_user_hint(RuntimeError("boom")) is None


# ---------- 入队拦截 ----------

def test_create_task_blocked_during_breakdown(db):
    trip("余额不足", cooldown_seconds=60)
    with pytest.raises(HTTPException) as exc_info:
        create_task(db, "resume_parse")
    assert exc_info.value.status_code == 503
    assert "余额不足" in exc_info.value.detail


def test_create_task_allowed_when_available(db):
    request_id = create_task(db, "resume_parse")
    assert len(request_id) == 32
